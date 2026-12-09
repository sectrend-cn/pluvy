import { spawn } from 'node:child_process';
import { mkdir, rm } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { chromium } from 'playwright-core';

const here = path.dirname(fileURLToPath(import.meta.url));
const output = path.resolve(here, '../public/media');
const frames = path.join(here, '.frames');
const variants = {
  blog: { name: 'codex-with-and-without-pluvy', query: '' },
  landing: { name: 'agent-with-and-without-pluvy', query: '&variant=agent' },
};
const fps = 30;
const chrome = process.env.CHROME_PATH ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';

function run(command, args) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { stdio: ['ignore', 'ignore', 'inherit'] });
    child.on('error', reject);
    child.on('exit', (code) => (code === 0 ? resolve() : reject(new Error(`${command} exited with ${code}`))));
  });
}

async function captureFrames(variant) {
  await rm(frames, { recursive: true, force: true });
  await mkdir(frames, { recursive: true });
  const browser = await chromium.launch({ executablePath: chrome });
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
  await page.goto(pathToFileURL(path.join(here, 'scene.html')).href + `?t=0${variant.query}`);
  await page.evaluate(() => document.fonts.ready);
  const duration = await page.evaluate(() => window.sceneDuration);
  const total = Math.round(duration * fps);
  const poster = await page.evaluate(() => window.posterTime);
  for (let index = 0; index < total; index += 1) {
    await page.evaluate((seconds) => window.renderAt(seconds), index / fps);
    await page.screenshot({ path: path.join(frames, `${String(index).padStart(5, '0')}.png`) });
  }
  await browser.close();
  return { total, posterFrame: Math.round(poster * fps) };
}

async function encode(variant, posterFrame) {
  await mkdir(output, { recursive: true });
  const input = ['-y', '-loglevel', 'error', '-framerate', String(fps), '-i', path.join(frames, '%05d.png')];
  await run('ffmpeg', [
    ...input, '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-preset', 'slow', '-crf', '31',
    '-tune', 'animation', '-movflags', '+faststart', path.join(output, `${variant.name}.mp4`),
  ]);
  await run('ffmpeg', [
    '-y', '-loglevel', 'error', '-i', path.join(frames, `${String(posterFrame).padStart(5, '0')}.png`),
    '-vf', 'scale=1280:-1', path.join(output, `${variant.name}-poster.png`),
  ]);
}

const selected = process.argv.slice(2);
for (const key of selected.length > 0 ? selected : Object.keys(variants)) {
  const variant = variants[key];
  if (!variant) throw new Error(`Unknown variant ${key}; expected one of ${Object.keys(variants).join(', ')}`);
  const { total, posterFrame } = await captureFrames(variant);
  await encode(variant, posterFrame);
  await rm(frames, { recursive: true, force: true });
  console.log(`Rendered ${key}: ${total} frames to ${path.relative(process.cwd(), output)}/${variant.name}.mp4`);
}
