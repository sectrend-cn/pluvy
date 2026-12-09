import { getCollection, type CollectionEntry } from 'astro:content';
import { docPages, type DocPageSpec } from '../llms-docs.ts';
import { PALETTE } from './elements.ts';
import type { BenchmarkPanelSpec, CodePanelSpec, DocTerminalSpec } from './panels.ts';
import type { BlogCardSpec, DocCardSpec, LandingCardSpec, OgCardSpec } from './templates.ts';

const LANGUAGES = ['Python', 'Go', 'Java', 'TypeScript', 'JavaScript', 'Rust'] as const;

const LANDING_CODE_EN: CodePanelSpec = {
  file: 'src/orders.ts',
  badge: '3 findings · exit 1',
  badgeTone: 'blocked',
  lines: [
    {
      number: '1',
      code: '// @ts-ignore -- unblock build',
      rule: 'type.suppression',
      reason: 'foreign directive',
    },
    {
      number: '2',
      code: 'export function parseOrder(raw: any): any {',
      rule: 'type.broad',
      reason: 'erases contract with any',
    },
    { number: '3', code: '  try {' },
    { number: '4', code: '    const [total, ccy] = raw.split(" ");' },
    { number: '5', code: '    return { total: Number(total), ccy };' },
    {
      number: '6',
      code: '  } catch (error) { return null; }',
      rule: 'flow.swallow',
      reason: 'swallows failure',
    },
    { number: '7', code: '}' },
  ],
  footerCommand: 'pluvy --base HEAD',
  footerNote: 'Read-only policy gate',
};

const LANDING_CODE_ZH: CodePanelSpec = {
  file: 'src/orders.ts',
  badge: '拦截 3 处 · exit 1',
  badgeTone: 'blocked',
  lines: [
    {
      number: '1',
      code: '// @ts-ignore -- unblock build',
      rule: 'type.suppression',
      reason: '禁止压制诊断',
    },
    {
      number: '2',
      code: 'export function parseOrder(raw: any): any {',
      rule: 'type.broad',
      reason: '用 any 擦除类型契约',
    },
    { number: '3', code: '  try {' },
    { number: '4', code: '    const [total, ccy] = raw.split(" ");' },
    { number: '5', code: '    return { total: Number(total), ccy };' },
    {
      number: '6',
      code: '  } catch (error) { return null; }',
      rule: 'flow.swallow',
      reason: '捕获后吞掉异常',
    },
    { number: '7', code: '}' },
  ],
  footerCommand: 'pluvy --base HEAD',
  footerNote: '只读策略门禁 · 6 种语言',
};

const CODEX_BENCHMARK_PANEL: BenchmarkPanelSpec = {
  header: '120 Codex runs · 40 tasks',
  badge: '38 / 40 tests kept',
  headlineFrom: '25',
  headlineTo: '0',
  subtitle: 'POLICY FAILURES AFTER FEEDBACK',
  bars: [
    { label: 'Without Pluvy', sublabel: 'arm A', count: 25, total: 40, color: PALETTE.armA },
    { label: 'Generic review', sublabel: 'arm C', count: 23, total: 40, color: PALETTE.armC },
    { label: 'Pluvy feedback', sublabel: 'arm B', count: 0, total: 40, color: PALETTE.acid },
  ],
  footerLeft: 'pluvy --base HEAD',
  footerRight: '0 suppressions added',
};

const SHORTCUTS_CODE_PANEL: CodePanelSpec = {
  file: 'orders.py',
  badge: 'Blocked · exit 1',
  badgeTone: 'blocked',
  lines: [
    {
      number: '1',
      code: 'def parse_order(raw: Any) -> Any:',
      rule: 'type.broad',
      reason: 'widens signature to Any',
    },
    { number: '2', code: '    try:' },
    { number: '3', code: '        amount, ccy = raw.split(" ")' },
    { number: '4', code: '        return Order(Decimal(amount), ccy)' },
    {
      number: '5',
      code: '    except Exception:  # noqa: BLE001',
      rule: 'flow.swallow',
      reason: '+ type.suppression',
    },
    { number: '6', code: '        return None' },
  ],
  footerCommand: 'pluvy --base HEAD',
  footerNote: 'Tests green · gate failed',
};

const DOC_TERMINALS: Readonly<Record<string, Omit<DocTerminalSpec, 'routeLabel'>>> = {
  'getting-started': {
    statusLabel: 'Quickstart',
    command: 'pluvy --base HEAD',
    lines: [
      { key: 'INSTALL', value: 'uv tool install pluvy', accent: true },
      { key: 'POLICY FILE', value: '.pluvy/pluvy.json' },
      { key: 'RUN MODES', value: '--all  |  --base <ref>  |  --staged' },
      { key: 'EXIT CODES', value: '0 pass  ·  1 findings  ·  2 error' },
    ],
    footer: 'Read-only CLI',
  },
  'checker-configuration': {
    statusLabel: '22 Checkers',
    command: 'pluvy --all',
    lines: [
      { key: 'SCHEMA', value: '.pluvy/pluvy.json (v2)', accent: true },
      { key: 'DIAGNOSTICS', value: '29 parser-backed IDs' },
      { key: 'SIZE LIMITS', value: '50 lines · complexity 10 · nesting 3' },
      { key: 'TEST INTEGRITY', value: 'tautology · vacuous · deletion' },
    ],
    footer: '6 languages',
  },
  'serialization-boundaries': {
    statusLabel: 'Boundaries',
    command: 'pluvy --all --format json',
    lines: [
      { key: 'THIRD-PARTY', value: 'third_party_modules ingress / egress', accent: true },
      { key: 'SERIALIZERS', value: 'json.dumps · JSON.stringify · serde' },
      { key: 'USAGE', value: 'cross-file field & return resolution' },
      { key: 'ENCODING', value: 'type.broad.encoding.outputs' },
    ],
    footer: 'Typed contracts',
  },
  'comment-suppressions': {
    statusLabel: 'Exceptions',
    command: 'pluvy --base HEAD',
    lines: [
      { key: 'SYNTAX', value: '// pluvy: ignore-next-line <id> -- <why>', accent: true },
      { key: 'PYTHON', value: '# pluvy: ignore-next-line <id> -- <why>' },
      { key: 'SCOPE', value: 'Single next physical line only' },
      { key: 'FOREIGN', value: 'type: ignore / noqa / eslint rejected' },
    ],
    footer: 'Auditable reasons',
  },
  'engineering-standards': {
    statusLabel: 'Policy Spec',
    command: 'pluvy --all',
    lines: [
      { key: 'OWNERSHIP', value: 'architecture.owner + placement', accent: true },
      { key: 'CONTRACTS', value: 'Concrete types end to end' },
      { key: 'PROJECTIONS', value: 'structure.guarded_projection' },
      { key: 'GUARANTEE', value: 'Read-only · never edits or reverts' },
    ],
    footer: 'Shared standard',
  },
  'plugin-architecture': {
    statusLabel: 'Architecture',
    command: 'pluvy --all',
    lines: [
      { key: 'PARSING', value: 'Shared tree-sitter context', accent: true },
      { key: 'LANGUAGES', value: 'Independently registered adapters' },
      { key: 'RULES', value: 'Consume typed capabilities only' },
      { key: 'BOUNDARY', value: 'Zero concrete grammar leaks' },
    ],
    footer: 'Decoupled plugins',
  },
  'analysis-capabilities': {
    statusLabel: 'Analysis',
    command: 'pluvy --base HEAD',
    lines: [
      { key: 'DATA FLOW', value: 'Shared alias & output-flow engine', accent: true },
      { key: 'CHANGED MODE', value: 'Full snapshot · scoped reporting' },
      { key: 'TEST GATE', value: 'Baseline diff for test.deletion' },
      { key: 'LIMITS', value: 'Conservative, explicit gaps' },
    ],
    footer: 'Parser-backed',
  },
  'go-consumed-fields': {
    statusLabel: 'Go Adapter',
    command: 'pluvy --all',
    lines: [
      { key: 'IMPLICIT READS', value: 'encoding/json · reflect.DeepEqual', accent: true },
      { key: 'EQUALITY', value: 'Structural struct comparisons' },
      { key: 'TARGET RULE', value: 'Prevents false unused.field' },
      { key: 'OWNER', value: 'GoConsumedFields adapter' },
    ],
    footer: 'Go semantics',
  },
};

function formatDate(date: Date): string {
  return new Intl.DateTimeFormat('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    timeZone: 'UTC',
  }).format(date);
}

function buildLandingSpecs(): readonly LandingCardSpec[] {
  return [
    {
      kind: 'landing',
      key: 'home-en',
      lang: 'en',
      lead: 'Agent-written code,',
      emphasisBefore: 'checked by ',
      brandWord: 'Pluvy.',
      emphasisAfter: '',
      subtitle:
        'Blocks fake tests, erased type contracts, swallowed errors, and architecture drift against your committed policy.',
      sectionLabel: 'Policy Gate',
      installCommand: 'uv tool install pluvy',
      languages: LANGUAGES,
      codePanel: LANDING_CODE_EN,
      footerRight: 'sectrend-cn.github.io/pluvy',
    },
    {
      kind: 'landing',
      key: 'home-zh',
      lang: 'zh-CN',
      lead: 'Agent 写的代码，',
      emphasisBefore: '交给 ',
      brandWord: 'Pluvy',
      emphasisAfter: ' 检查。',
      subtitle:
        '按仓库策略拦下无效测试、擦除的类型契约、吞掉的异常与架构漂移，只读检查、绝不擅自改代码。',
      sectionLabel: '工程策略门禁',
      installCommand: 'uv tool install pluvy',
      languages: LANGUAGES,
      codePanel: LANDING_CODE_ZH,
      footerRight: 'sectrend-cn.github.io/pluvy/zh',
    },
  ];
}

function buildBlogVisual(post: CollectionEntry<'blog'>): BlogCardSpec['visual'] {
  if (post.id === 'codex-with-and-without-pluvy') {
    return { kind: 'benchmark', panel: CODEX_BENCHMARK_PANEL };
  }
  if (post.id === 'why-existing-tools-miss-agent-shortcuts') {
    return { kind: 'code', panel: SHORTCUTS_CODE_PANEL };
  }
  const tagsLine = post.data.tags.length > 0 ? post.data.tags.join(' · ') : 'engineering · policy';
  return {
    kind: 'terminal',
    panel: {
      routeLabel: `blog/${post.id}`,
      statusLabel: 'Essay',
      command: 'pluvy --base HEAD',
      lines: [
        { key: 'PUBLISHED', value: formatDate(post.data.pubDate), accent: true },
        { key: 'AUTHORS', value: post.data.authors.join(', ') },
        { key: 'TOPICS', value: tagsLine },
        { key: 'LANGUAGES', value: 'Python · Go · Java · TS · JS · Rust' },
      ],
      footer: 'Pluvy Blog',
    },
  };
}

function buildBlogIndexSpec(posts: readonly CollectionEntry<'blog'>[]): BlogCardSpec {
  const latest = posts[0];
  return {
    kind: 'blog',
    key: 'blog',
    title: 'Engineering essays & policy notes',
    description:
      'Design decisions, benchmarks, and field notes on policy gating for people and coding agents.',
    sectionLabel: 'Blog',
    dateLabel: `${posts.length} PUBLISHED ARTICLES`,
    tags: ['evaluation', 'agents', 'testing', 'architecture'],
    footerRight: 'sectrend-cn.github.io/pluvy/blog',
    visual: {
      kind: 'terminal',
      panel: {
        routeLabel: 'blog/index',
        statusLabel: 'Articles',
        command: 'pluvy --base HEAD',
        lines: [
          {
            key: 'LATEST POST',
            value: latest ? latest.data.title : 'Pluvy Engineering Notes',
            accent: true,
          },
          { key: 'EXPERIMENT', value: '25 / 40 to 0 / 40 policy failures' },
          { key: 'COVERAGE', value: '22 checkers · 6 languages' },
          { key: 'RSS FEED', value: '/pluvy/rss.xml' },
        ],
        footer: 'Pluvy Blog',
      },
    },
  };
}

function buildDocSpec(
  docId: string,
  title: string,
  frontmatterDescription: string | undefined,
  metaBySlug: ReadonlyMap<string, DocPageSpec>,
): DocCardSpec {
  const slug = docId.replace(/^docs\//, '').replace(/\/+$/, '');
  const canonical = metaBySlug.get(slug);
  const section = canonical?.section ?? 'Reference';
  const description =
    canonical?.summary ??
    frontmatterDescription ??
    'Read-only, parser-backed engineering policy gate documentation.';
  const preset = DOC_TERMINALS[slug] ?? {
    statusLabel: 'Docs',
    command: 'pluvy --all',
    lines: [
      { key: 'SECTION', value: section, accent: true },
      { key: 'POLICY', value: '.pluvy/pluvy.json' },
      { key: 'RAW MARKDOWN', value: `docs/${slug}.md` },
      { key: 'LANGUAGES', value: 'Python · Go · Java · TS · JS · Rust' },
    ],
    footer: 'Pluvy Docs',
  };

  return {
    kind: 'doc',
    key: `docs/${slug}`,
    title,
    description,
    sectionLabel: `Docs · ${section}`,
    terminal: {
      routeLabel: `docs/${slug}`,
      ...preset,
    },
    footerRight: `sectrend-cn.github.io/pluvy/docs/${slug}`,
  };
}

export async function getAllOgCardSpecs(): Promise<readonly OgCardSpec[]> {
  const posts = (await getCollection('blog', ({ data }) => !data.draft)).sort(
    (left, right) => right.data.pubDate.getTime() - left.data.pubDate.getTime(),
  );
  const docs = await getCollection('docs');
  const metaBySlug = new Map<string, DocPageSpec>(docPages.map((entry) => [entry.slug, entry]));

  const blogSpecs: BlogCardSpec[] = [
    buildBlogIndexSpec(posts),
    ...posts.map(
      (post): BlogCardSpec => ({
        kind: 'blog',
        key: `blog/${post.id}`,
        title: post.data.title,
        description: post.data.description,
        sectionLabel: 'Blog',
        dateLabel: formatDate(post.data.pubDate),
        tags: post.data.tags,
        footerRight: `sectrend-cn.github.io/pluvy/blog/${post.id}`,
        visual: buildBlogVisual(post),
      }),
    ),
  ];

  const docSpecs: DocCardSpec[] = docs.map((entry) =>
    buildDocSpec(entry.id, entry.data.title, entry.data.description, metaBySlug),
  );

  return [...buildLandingSpecs(), ...blogSpecs, ...docSpecs];
}
