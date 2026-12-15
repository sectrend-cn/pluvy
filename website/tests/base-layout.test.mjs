import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { access, mkdtemp, readFile, rm } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const website = fileURLToPath(new URL('../', import.meta.url));
const astro = fileURLToPath(new URL('../node_modules/astro/bin/astro.mjs', import.meta.url));
const cases = [
  { name: 'root base', base: '/', favicon: '/favicon.svg', ogPrefix: 'https://sectrend-cn.github.io/og/' },
  { name: 'default GitHub Pages base', base: undefined, favicon: '/pluvy/favicon.svg', ogPrefix: 'https://sectrend-cn.github.io/pluvy/og/' },
  { name: 'nested base', base: '/nested/site', favicon: '/nested/site/favicon.svg', ogPrefix: 'https://sectrend-cn.github.io/nested/site/og/' },
  { name: 'trailing-slash base', base: '/nested/site/', favicon: '/nested/site/favicon.svg', ogPrefix: 'https://sectrend-cn.github.io/nested/site/og/' },
];

for (const { name, base, favicon, ogPrefix } of cases) {
  test(`${name} renders themed pages with a favicon and OG image on the configured base`, async () => {
    const output = await mkdtemp(path.join(os.tmpdir(), 'pluvy-favicon-'));
    try {
      const env = { PATH: `${path.dirname(process.execPath)}:/usr/bin:/bin`, CI: 'true' };
      execFileSync(process.execPath, [astro, 'build', '--outDir', output], {
        cwd: website,
        env: base === undefined ? env : { ...env, ASTRO_BASE: base },
        timeout: 60_000,
        stdio: 'pipe',
      });
      await access(path.join(output, 'favicon.svg'));
      await access(path.join(output, 'og/home-en.png'));
      for (const route of ['index.html', 'zh/index.html', 'blog/index.html', 'docs/getting-started/index.html', '404.html']) {
        const html = await readFile(path.join(output, route), 'utf8');
        const colors = Array.from(
          html.matchAll(/<meta\b[^>]*\bname="theme-color"[^>]*\bcontent="([^"]*)"/g),
          (match) => match[1],
        );
        assert.deepEqual(colors, ['#f8faf8'], `${route} must expose one initial browser theme color`);
        const icon = route.startsWith('docs/')
          ? /<link\b[^>]*\brel="shortcut icon"[^>]*\bhref="([^"]+)"/
          : /<link\b[^>]*\brel="icon"[^>]*\bhref="([^"]+)"/;
        const href = html.match(icon)?.[1];
        assert.ok(href, `${route} must declare its favicon`);
        assert.equal(href, favicon, `${route} must respect its configured base`);
        assert.equal(new URL(href, 'https://preview.example').origin, 'https://preview.example');
        const ogImage = html.match(/<meta\b[^>]*\bproperty="og:image"[^>]*\bcontent="([^"]+)"/)?.[1];
        assert.ok(ogImage, `${route} must declare og:image`);
        assert.ok(ogImage.startsWith(ogPrefix), `${route} og:image (${ogImage}) must start with ${ogPrefix}`);
      }
    } finally {
      await rm(output, { recursive: true, force: true });
    }
  });
}
