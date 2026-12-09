import { mkdir, readFile, readdir, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const websiteRoot = path.dirname(fileURLToPath(new URL('../package.json', import.meta.url)));
const sourceRoot = path.join(websiteRoot, '..', 'docs');
const outputRoot = path.join(websiteRoot, 'src', 'content', 'docs');
const repository = 'https://github.com/sectrend-cn/pluvy/blob/main';
const siteBase = (process.env.ASTRO_BASE ?? '/pluvy').replace(/\/+$/, '');

const publishedDocs = new Set([
  'getting-started.md',
  'checker-configuration.md',
  'serialization-boundaries.md',
  'comment-suppressions.md',
  'engineering-standards.md',
  'plugin-architecture.md',
  'analysis-capabilities.md',
  'go-consumed-fields.md',
]);

function escapeYaml(value) {
  return value.replaceAll('\\', '\\\\').replaceAll('"', '\\"');
}

function extractDescription(source) {
  const withoutHeading = source.replace(/^#\s+.+(?:\r?\n)+/, '');
  const paragraphs = withoutHeading.split(/\r?\n\s*\r?\n/);
  for (const raw of paragraphs) {
    const trimmed = raw.trim();
    if (!trimmed || /^(?:#|```|>|\||[-*]\s|\d+\.\s)/.test(trimmed)) continue;
    const plain = trimmed
      .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
      .replace(/`([^`]+)`/g, '$1')
      .replace(/\*\*([^*]+)\*\*/g, '$1')
      .replace(/\*([^*]+)\*/g, '$1')
      .replace(/\s+/g, ' ')
      .trim();
    if (!plain) continue;
    if (plain.length <= 180) return plain;
    const sliced = plain.slice(0, 179);
    const cutoff = sliced.lastIndexOf(' ');
    return `${(cutoff > 110 ? sliced.slice(0, cutoff) : sliced).replace(/[,:;.\-\s]+$/, '')}…`;
  }
  return '';
}

function frontmatter(source, filename) {
  const heading = escapeYaml(source.match(/^#\s+(.+)$/m)?.[1] ?? filename);
  const slug = `docs/${filename.replace(/\.md$/, '')}`;
  const description = extractDescription(source);
  const descriptionLine = description ? `description: "${escapeYaml(description)}"\n` : '';
  return `---\ntitle: "${heading}"\n${descriptionLine}slug: ${slug}\n---\n\n`;
}

function rewriteTarget(target) {
  const [file, anchor] = target.split('#');
  const suffix = anchor ? `#${anchor}` : '';
  if (file.startsWith('../')) {
    return `${repository}/${file.slice(3)}${suffix}`;
  }
  if (/^[\w-]+\.md$/.test(file)) {
    return `${siteBase}/docs/${file.replace(/\.md$/, '')}/${suffix}`;
  }
  return target;
}

function transformBody(source) {
  return source
    .replace(/^#\s+.+(?:\r?\n)+/, '')
    .replace(/\]\(([^)\s]+)\)/g, (match, target) => {
      if (/^(?:[a-z]+:|#|\/)/.test(target)) return match;
      return `](${rewriteTarget(target)})`;
    });
}

await rm(outputRoot, { recursive: true, force: true });
await mkdir(outputRoot, { recursive: true });
const entries = await readdir(sourceRoot, { withFileTypes: true });
for (const entry of entries) {
  if (!entry.isFile() || !publishedDocs.has(entry.name)) continue;
  const source = await readFile(path.join(sourceRoot, entry.name), 'utf8');
  const transformed = frontmatter(source, entry.name) + transformBody(source);
  await writeFile(path.join(outputRoot, entry.name), transformed);
}
