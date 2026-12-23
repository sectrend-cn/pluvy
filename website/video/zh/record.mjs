import { spawn } from 'node:child_process';
import { mkdir, rm } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { chromium } from 'playwright-core';

const here = path.dirname(fileURLToPath(import.meta.url));
const output = path.join(here, 'out');
const published = path.resolve(here, '../../public/media');
const frames = path.join(here, '.frames');
const name = 'codex-with-and-without-pluvy-zh';
const fps = 30;
const workers = 6;
const chrome = process.env.CHROME_PATH ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';

function run(command, args) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { stdio: ['ignore', 'ignore', 'inherit'] });
    child.on('error', reject);
    child.on('exit', (code) => (code === 0 ? resolve() : reject(new Error(`${command} exited with ${code}`))));
  });
}

async function capture(worker) {
  const browser = await chromium.launch({ executablePath: chrome });
  try {
    const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
    await page.goto(pathToFileURL(path.join(here, 'scene.html')).href);
    await page.evaluate(() => document.fonts.ready);
    const timeline = await page.evaluate(() => window.timeline);
    const total = Math.round(timeline.duration * fps);
    for (let index = worker; index < total; index += workers) {
      await page.evaluate((seconds) => window.renderAt(seconds), index / fps);
      await page.screenshot({
        path: path.join(frames, `${String(index).padStart(5, '0')}.jpg`), type: 'jpeg', quality: 95,
      });
    }
    return timeline;
  } finally {
    await browser.close();
  }
}

async function encode({ duration, hits }) {
  await run('uv', [
    'run', '--no-project', '--python', '3.12', '--with', 'numpy', '--with', 'scipy', '--with', 'soundfile',
    'python', path.join(here, 'music.py'), path.join(output, 'music.wav'),
  ]);
  const encoding = (crf, audio) => [
    '-map', '0:v', '-map', '1:a', '-t', String(duration),
    '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-preset', 'slow', '-crf', String(crf), '-tune', 'animation',
    '-c:a', 'aac', '-b:a', audio, '-movflags', '+faststart',
  ];
  await run('ffmpeg', [
    '-y', '-loglevel', 'error', '-framerate', String(fps), '-i', path.join(frames, '%05d.jpg'),
    '-i', path.join(output, 'music.wav'),
    ...encoding(26, '192k'), path.join(output, `${name}.mp4`),
    ...encoding(31, '128k'), path.join(published, `${name}.mp4`),
  ]);
  const poster = String(Math.round((hits.drop + 1) * fps)).padStart(5, '0');
  await run('ffmpeg', [
    '-y', '-loglevel', 'error', '-i', path.join(frames, `${poster}.jpg`),
    '-vf', 'scale=1280:-1', path.join(published, `${name}-poster.png`),
  ]);
}

await rm(frames, { recursive: true, force: true });
await mkdir(frames, { recursive: true });
await mkdir(output, { recursive: true });
const [timeline] = await Promise.all(Array.from({ length: workers }, (_, worker) => capture(worker)));
await encode(timeline);
await rm(frames, { recursive: true, force: true });
console.log(`Rendered ${timeline.duration.toFixed(1)} s to ${path.relative(process.cwd(), output)}/${name}.mp4`);
