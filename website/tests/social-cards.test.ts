import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import test from 'node:test';

const output = process.env.TYPOGRAPHY_DIST ?? 'dist';
const PNG_SIGNATURE = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);

function metaValues(html: string, attribute: 'property' | 'name', key: string): string[] {
  const pattern = new RegExp(`<meta\\b[^>]*\\b${attribute}="${key}"[^>]*>`, 'gi');
  const results: string[] = [];
  for (const match of html.matchAll(pattern)) {
    const content = match[0].match(/\bcontent="([^"]*)"/i)?.[1];
    if (content !== undefined) results.push(content);
  }
  return results;
}

function singleMeta(html: string, attribute: 'property' | 'name', key: string, route: string): string {
  const values = metaValues(html, attribute, key);
  assert.equal(values.length, 1, `${route} must declare exactly one ${attribute}="${key}"`);
  assert.ok(values[0].trim().length > 0, `${route} ${attribute}="${key}" must not be empty`);
  return values[0];
}

const ROUTES: readonly {
  readonly html: string;
  readonly expectedOgPath: string;
  readonly expectedType: 'website' | 'article';
  readonly expectedLocale: string;
}[] = [
  { html: 'index.html', expectedOgPath: '/pluvy/og/home-en.png', expectedType: 'website', expectedLocale: 'en_US' },
  { html: 'zh/index.html', expectedOgPath: '/pluvy/og/home-zh.png', expectedType: 'website', expectedLocale: 'zh_CN' },
  { html: 'blog/index.html', expectedOgPath: '/pluvy/og/blog.png', expectedType: 'website', expectedLocale: 'en_US' },
  {
    html: 'blog/codex-with-and-without-pluvy/index.html',
    expectedOgPath: '/pluvy/og/blog/codex-with-and-without-pluvy.png',
    expectedType: 'article',
    expectedLocale: 'en_US',
  },
  {
    html: 'blog/why-existing-tools-miss-agent-shortcuts/index.html',
    expectedOgPath: '/pluvy/og/blog/why-existing-tools-miss-agent-shortcuts.png',
    expectedType: 'article',
    expectedLocale: 'en_US',
  },
  {
    html: 'docs/getting-started/index.html',
    expectedOgPath: '/pluvy/og/docs/getting-started.png',
    expectedType: 'article',
    expectedLocale: 'en',
  },
  {
    html: 'docs/checker-configuration/index.html',
    expectedOgPath: '/pluvy/og/docs/checker-configuration.png',
    expectedType: 'article',
    expectedLocale: 'en',
  },
  {
    html: 'docs/comment-suppressions/index.html',
    expectedOgPath: '/pluvy/og/docs/comment-suppressions.png',
    expectedType: 'article',
    expectedLocale: 'en',
  },
  {
    html: 'docs/engineering-standards/index.html',
    expectedOgPath: '/pluvy/og/docs/engineering-standards.png',
    expectedType: 'article',
    expectedLocale: 'en',
  },
  { html: '404.html', expectedOgPath: '/pluvy/og/home-en.png', expectedType: 'website', expectedLocale: 'en_US' },
];

test('every route declares valid Open Graph and X summary_large_image tags backed by a 1200x630 PNG', async () => {
  for (const route of ROUTES) {
    const html = await readFile(path.join(output, route.html), 'utf8');
    assert.equal(singleMeta(html, 'name', 'twitter:card', route.html), 'summary_large_image');
    assert.equal(singleMeta(html, 'property', 'og:type', route.html), route.expectedType);
    assert.equal(singleMeta(html, 'property', 'og:site_name', route.html), 'Pluvy');
    assert.equal(singleMeta(html, 'property', 'og:locale', route.html), route.expectedLocale);
    assert.equal(singleMeta(html, 'property', 'og:image:width', route.html), '1200');
    assert.equal(singleMeta(html, 'property', 'og:image:height', route.html), '630');
    assert.equal(singleMeta(html, 'property', 'og:image:type', route.html), 'image/png');

    singleMeta(html, 'property', 'og:title', route.html);
    singleMeta(html, 'property', 'og:description', route.html);
    singleMeta(html, 'property', 'og:image:alt', route.html);
    singleMeta(html, 'name', 'twitter:title', route.html);
    singleMeta(html, 'name', 'twitter:description', route.html);
    singleMeta(html, 'name', 'twitter:image:alt', route.html);

    const ogImage = singleMeta(html, 'property', 'og:image', route.html);
    const twitterImage = singleMeta(html, 'name', 'twitter:image', route.html);
    assert.equal(twitterImage, ogImage, `${route.html} twitter:image must match og:image`);

    const parsed = new URL(ogImage);
    assert.equal(parsed.origin, 'https://sectrend-cn.github.io');
    assert.equal(parsed.pathname, route.expectedOgPath);

    const relativePng = parsed.pathname.replace(/^\/pluvy\//, '');
    const pngBuffer = await readFile(path.join(output, relativePng));
    assert.equal(pngBuffer.subarray(0, 8).compare(PNG_SIGNATURE), 0, `${relativePng} must be a valid PNG`);
    assert.equal(pngBuffer.readUInt32BE(16), 1200, `${relativePng} width must be 1200`);
    assert.equal(pngBuffer.readUInt32BE(20), 630, `${relativePng} height must be 630`);
  }
});

test('doc pages emit page-specific descriptions instead of repeating the generic site tagline', async () => {
  const gettingStarted = await readFile(path.join(output, 'docs/getting-started/index.html'), 'utf8');
  const checkerConfig = await readFile(path.join(output, 'docs/checker-configuration/index.html'), 'utf8');
  const gsDesc = singleMeta(gettingStarted, 'property', 'og:description', 'docs/getting-started/index.html');
  const ccDesc = singleMeta(checkerConfig, 'property', 'og:description', 'docs/checker-configuration/index.html');
  assert.notEqual(gsDesc, ccDesc);
  assert.match(gsDesc, /installing the CLI/i);
  assert.match(ccDesc, /\.pluvy\/pluvy\.json/);
});

test('blog articles include article:published_time and article:tag metadata', async () => {
  const post = await readFile(path.join(output, 'blog/codex-with-and-without-pluvy/index.html'), 'utf8');
  const published = singleMeta(post, 'property', 'article:published_time', 'blog/codex-with-and-without-pluvy/index.html');
  assert.match(published, /^2026-12-09T/);
  const tags = metaValues(post, 'property', 'article:tag');
  assert.deepEqual(tags, ['evaluation', 'agents', 'benchmark']);
});
