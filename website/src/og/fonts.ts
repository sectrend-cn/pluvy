import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import path from 'node:path';
import { initWasm, Resvg } from '@resvg/resvg-wasm';
import type { Font, FontStyle, FontWeight } from 'satori';

const websitePackageJson = existsSync(path.join(process.cwd(), 'package.json'))
  ? path.join(process.cwd(), 'package.json')
  : path.resolve(process.cwd(), 'website', 'package.json');
const require = createRequire(existsSync(websitePackageJson) ? websitePackageJson : import.meta.url);

interface UnicodeRange {
  readonly start: number;
  readonly end: number;
}

interface CjkSubsetEntry {
  readonly weight: FontWeight;
  readonly filePath: string;
  readonly ranges: readonly UnicodeRange[];
}

interface LatinFontDescriptor {
  readonly name: string;
  readonly weight: FontWeight;
  readonly style: FontStyle;
  readonly specifier: string;
}

const LATIN_FONTS: readonly LatinFontDescriptor[] = [
  { name: 'Inter', weight: 400, style: 'normal', specifier: '@fontsource/inter/files/inter-latin-400-normal.woff' },
  { name: 'Inter', weight: 500, style: 'normal', specifier: '@fontsource/inter/files/inter-latin-500-normal.woff' },
  { name: 'Inter', weight: 600, style: 'normal', specifier: '@fontsource/inter/files/inter-latin-600-normal.woff' },
  { name: 'Inter', weight: 700, style: 'normal', specifier: '@fontsource/inter/files/inter-latin-700-normal.woff' },
  { name: 'Newsreader', weight: 600, style: 'italic', specifier: '@fontsource/newsreader/files/newsreader-latin-600-italic.woff' },
  { name: 'JetBrains Mono', weight: 400, style: 'normal', specifier: '@fontsource/jetbrains-mono/files/jetbrains-mono-latin-400-normal.woff' },
  { name: 'JetBrains Mono', weight: 500, style: 'normal', specifier: '@fontsource/jetbrains-mono/files/jetbrains-mono-latin-500-normal.woff' },
  { name: 'JetBrains Mono', weight: 600, style: 'normal', specifier: '@fontsource/jetbrains-mono/files/jetbrains-mono-latin-600-normal.woff' },
];

const CJK_WEIGHTS: readonly FontWeight[] = [400, 500, 700];

let latinFontsPromise: Promise<readonly Font[]> | undefined;
let cjkIndexPromise: Promise<readonly CjkSubsetEntry[]> | undefined;
let wasmInitPromise: Promise<void> | undefined;
const cjkBufferCache = new Map<string, Promise<Buffer>>();

function parseUnicodeRanges(raw: string): UnicodeRange[] {
  const ranges: UnicodeRange[] = [];
  for (const part of raw.split(',')) {
    const cleaned = part.trim().replace(/^U\+/i, '');
    if (!cleaned) continue;
    const [startHex, endHex] = cleaned.split('-');
    if (!startHex) continue;
    const start = Number.parseInt(startHex, 16);
    const end = endHex ? Number.parseInt(endHex, 16) : start;
    if (!Number.isNaN(start) && !Number.isNaN(end)) {
      ranges.push({ start, end });
    }
  }
  return ranges;
}

async function parseCjkCss(weight: FontWeight): Promise<CjkSubsetEntry[]> {
  const cssPath = require.resolve(`@fontsource/noto-sans-sc/${weight}.css`);
  const cssDir = path.dirname(cssPath);
  const css = await readFile(cssPath, 'utf8');
  const entries: CjkSubsetEntry[] = [];
  const facePattern = /@font-face\s*\{([\s\S]*?)\}/g;
  for (const match of css.matchAll(facePattern)) {
    const block = match[1] ?? '';
    const woffMatch = block.match(/url\(([^)]+\.woff)\)\s*format\(['"]woff['"]\)/);
    const rangeMatch = block.match(/unicode-range:\s*([^;]+);/);
    if (!woffMatch?.[1] || !rangeMatch?.[1]) continue;
    const relativeFile = woffMatch[1].replace(/^['"]|['"]$/g, '');
    entries.push({
      weight,
      filePath: path.resolve(cssDir, relativeFile),
      ranges: parseUnicodeRanges(rangeMatch[1]),
    });
  }
  return entries;
}

async function getCjkIndex(): Promise<readonly CjkSubsetEntry[]> {
  if (!cjkIndexPromise) {
    cjkIndexPromise = Promise.all(CJK_WEIGHTS.map((weight) => parseCjkCss(weight))).then((groups) =>
      groups.flat(),
    );
  }
  return cjkIndexPromise;
}

function readCachedBuffer(filePath: string): Promise<Buffer> {
  const existing = cjkBufferCache.get(filePath);
  if (existing) return existing;
  const loaded = readFile(filePath);
  cjkBufferCache.set(filePath, loaded);
  return loaded;
}

function containsAnyCodePoint(ranges: readonly UnicodeRange[], codePoints: readonly number[]): boolean {
  for (const codePoint of codePoints) {
    for (const range of ranges) {
      if (codePoint >= range.start && codePoint <= range.end) return true;
    }
  }
  return false;
}

export async function loadLatinFonts(): Promise<Font[]> {
  if (!latinFontsPromise) {
    latinFontsPromise = Promise.all(
      LATIN_FONTS.map(async (descriptor): Promise<Font> => ({
        name: descriptor.name,
        weight: descriptor.weight,
        style: descriptor.style,
        data: await readFile(require.resolve(descriptor.specifier)),
      })),
    );
  }
  return [...(await latinFontsPromise)];
}

export async function loadCjkFontsForSegment(segment: string): Promise<Font[]> {
  const codePoints = Array.from(new Set(Array.from(segment, (char) => char.codePointAt(0) ?? 0))).filter(
    (codePoint) => codePoint > 0x7f,
  );
  if (codePoints.length === 0) return [];
  const index = await getCjkIndex();
  const matched = index.filter((entry) => containsAnyCodePoint(entry.ranges, codePoints));
  return Promise.all(
    matched.map(async (entry, slot): Promise<Font> => ({
      name: `Noto Sans SC ${slot}`,
      weight: entry.weight,
      style: 'normal',
      data: await readCachedBuffer(entry.filePath),
    })),
  );
}

async function ensureResvgInitialized(): Promise<void> {
  if (!wasmInitPromise) {
    const wasmPath = require.resolve('@resvg/resvg-wasm/index_bg.wasm');
    wasmInitPromise = readFile(wasmPath).then((wasmBuffer) => initWasm(wasmBuffer));
  }
  await wasmInitPromise;
}

export async function renderSvgToPng(svg: string): Promise<Uint8Array> {
  await ensureResvgInitialized();
  const resvg = new Resvg(svg, {
    fitTo: { mode: 'width', value: 1200 },
  });
  const rendered = resvg.render();
  const png = rendered.asPng();
  rendered.free();
  resvg.free();
  return png;
}
