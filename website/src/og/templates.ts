import satori from 'satori';
import type { Language } from '../i18n.ts';
import {
  box,
  FONTS,
  PALETTE,
  renderCardFrame,
  span,
  type OgElement,
} from './elements.ts';
import { loadCjkFontsForSegment, loadLatinFonts, renderSvgToPng } from './fonts.ts';
import { OG_IMAGE_HEIGHT, OG_IMAGE_WIDTH } from './meta.ts';
import {
  renderBenchmarkPanel,
  renderCodePanel,
  renderDocTerminal,
  type BenchmarkPanelSpec,
  type CodePanelSpec,
  type DocTerminalSpec,
} from './panels.ts';

export interface LandingCardSpec {
  readonly kind: 'landing';
  readonly key: string;
  readonly lang: Language;
  readonly lead: string;
  readonly emphasisBefore: string;
  readonly brandWord: string;
  readonly emphasisAfter: string;
  readonly subtitle: string;
  readonly sectionLabel: string;
  readonly installCommand: string;
  readonly languages: readonly string[];
  readonly codePanel: CodePanelSpec;
  readonly footerRight: string;
}

export interface BlogCardSpec {
  readonly kind: 'blog';
  readonly key: string;
  readonly title: string;
  readonly description: string;
  readonly sectionLabel: string;
  readonly dateLabel: string;
  readonly tags: readonly string[];
  readonly footerRight: string;
  readonly visual:
    | { readonly kind: 'benchmark'; readonly panel: BenchmarkPanelSpec }
    | { readonly kind: 'code'; readonly panel: CodePanelSpec }
    | { readonly kind: 'terminal'; readonly panel: DocTerminalSpec };
}

export interface DocCardSpec {
  readonly kind: 'doc';
  readonly key: string;
  readonly title: string;
  readonly description: string;
  readonly sectionLabel: string;
  readonly terminal: DocTerminalSpec;
  readonly footerRight: string;
}

export type OgCardSpec = LandingCardSpec | BlogCardSpec | DocCardSpec;

function clampText(text: string, maxChars: number): string {
  const normalized = text.replace(/\s+/g, ' ').trim();
  if (normalized.length <= maxChars) return normalized;
  const candidate = normalized.slice(0, maxChars);
  const sentenceEnd = Math.max(candidate.lastIndexOf('. '), candidate.lastIndexOf('。'));
  if (sentenceEnd >= Math.floor(maxChars * 0.48)) {
    return candidate.slice(0, sentenceEnd + 1).trim();
  }
  const sliced = normalized.slice(0, maxChars - 1);
  const lastBreak = sliced.lastIndexOf(' ');
  const cutoff = lastBreak > maxChars * 0.65 ? sliced.slice(0, lastBreak) : sliced;
  return `${cutoff.replace(/[,:;.\-\s]+$/, '')}…`;
}

function titleFontSize(title: string, compact: boolean): number {
  const length = title.length;
  if (compact) {
    if (length <= 24) return 46;
    if (length <= 36) return 40;
    return 35;
  }
  if (length <= 26) return 52;
  if (length <= 42) return 44;
  return 38;
}

function renderLandingCard(spec: LandingCardSpec): OgElement {
  const isZh = spec.lang === 'zh-CN';
  const headlineSize = isZh ? 48 : 50;

  const leftColumn = box(
    {
      width: '512px',
      flexDirection: 'column',
      justifyContent: 'space-between',
      gap: '24px',
      paddingRight: '8px',
    },
    box(
      { flexDirection: 'column', gap: '18px' },
      box(
        {
          flexDirection: 'column',
          fontSize: `${headlineSize}px`,
          fontWeight: 700,
          letterSpacing: isZh ? '-0.02em' : '-0.04em',
          lineHeight: isZh ? 1.2 : 1.06,
          color: PALETTE.ink,
        },
        box({}, spec.lead),
        box(
          { flexDirection: 'row', alignItems: 'baseline', flexWrap: 'wrap' },
          spec.emphasisBefore && span({}, spec.emphasisBefore.trim()),
          span(
            {
              fontFamily: FONTS.serif,
              fontStyle: 'italic',
              fontWeight: 600,
              fontSize: `${headlineSize + 4}px`,
              color: PALETTE.accent,
              letterSpacing: '-0.02em',
              marginLeft: spec.emphasisBefore ? (isZh ? '10px' : '14px') : '0px',
              marginRight: spec.emphasisAfter ? '10px' : '0px',
            },
            spec.brandWord,
          ),
          spec.emphasisAfter && span({}, spec.emphasisAfter.trim()),
        ),
      ),
      box(
        {
          fontSize: isZh ? '19px' : '20px',
          fontWeight: 400,
          lineHeight: 1.54,
          color: PALETTE.muted,
        },
        clampText(spec.subtitle, isZh ? 66 : 130),
      ),
    ),
    box(
      { flexDirection: 'column', gap: '14px' },
      box(
        {
          alignSelf: 'flex-start',
          alignItems: 'center',
          gap: '10px',
          padding: '10px 16px',
          borderRadius: '6px',
          backgroundColor: PALETTE.terminalBg,
          border: `1px solid ${PALETTE.terminalBorder}`,
          fontFamily: FONTS.mono,
          fontSize: '14.5px',
          fontWeight: 500,
        },
        span({ color: PALETTE.acid }, '$'),
        span({ color: PALETTE.terminalText }, spec.installCommand),
      ),
      box(
        { flexDirection: 'row', flexWrap: 'wrap', gap: '8px' },
        ...spec.languages.map((language) =>
          box(
            {
              padding: '4px 10px',
              borderRadius: '4px',
              border: `1px solid ${PALETTE.line}`,
              backgroundColor: PALETTE.paperBright,
              fontFamily: FONTS.mono,
              fontSize: '12px',
              fontWeight: 600,
              color: PALETTE.muted,
            },
            language,
          ),
        ),
      ),
    ),
  );

  const rightColumn = box(
    { width: '544px', flexDirection: 'column', justifyContent: 'center' },
    renderCodePanel(spec.codePanel),
  );

  return renderCardFrame({
    sectionLabel: spec.sectionLabel,
    sectionBadgeAccent: true,
    footerRight: spec.footerRight,
    body: box(
      {
        width: '100%',
        flexDirection: 'row',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: '32px',
      },
      leftColumn,
      rightColumn,
    ),
  });
}

function renderBlogCard(spec: BlogCardSpec): OgElement {
  const rightPanel =
    spec.visual.kind === 'benchmark'
      ? renderBenchmarkPanel(spec.visual.panel)
      : spec.visual.kind === 'code'
        ? renderCodePanel(spec.visual.panel)
        : renderDocTerminal(spec.visual.panel);

  const leftColumn = box(
    {
      width: '512px',
      flexDirection: 'column',
      justifyContent: 'space-between',
      gap: '22px',
      paddingRight: '8px',
    },
    box(
      { flexDirection: 'column', gap: '16px' },
      spec.dateLabel &&
        box(
          {
            fontFamily: FONTS.mono,
            fontSize: '14px',
            fontWeight: 600,
            color: PALETTE.accent,
          },
          spec.dateLabel,
        ),
      box(
        {
          fontSize: `${titleFontSize(spec.title, true)}px`,
          fontWeight: 700,
          letterSpacing: '-0.035em',
          lineHeight: 1.08,
          color: PALETTE.ink,
        },
        spec.title,
      ),
      box(
        {
          fontSize: '19px',
          fontWeight: 400,
          lineHeight: 1.54,
          color: PALETTE.muted,
        },
        clampText(spec.description, 155),
      ),
    ),
    spec.tags.length > 0 &&
      box(
        { flexDirection: 'row', flexWrap: 'wrap', gap: '8px' },
        ...spec.tags.slice(0, 4).map((tag) =>
          box(
            {
              padding: '5px 11px',
              borderRadius: '4px',
              border: `1px solid ${PALETTE.accentBorder}`,
              backgroundColor: PALETTE.accentSoft,
              fontFamily: FONTS.mono,
              fontSize: '12px',
              fontWeight: 600,
              color: PALETTE.accentDeep,
            },
            tag,
          ),
        ),
      ),
  );

  const rightColumn = box(
    { width: '544px', flexDirection: 'column', justifyContent: 'center' },
    rightPanel,
  );

  return renderCardFrame({
    sectionLabel: spec.sectionLabel,
    sectionBadgeAccent: false,
    footerRight: spec.footerRight,
    body: box(
      {
        width: '100%',
        flexDirection: 'row',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: '32px',
      },
      leftColumn,
      rightColumn,
    ),
  });
}

function renderDocCard(spec: DocCardSpec): OgElement {
  const leftColumn = box(
    {
      width: '560px',
      flexDirection: 'column',
      justifyContent: 'center',
      gap: '20px',
      paddingRight: '8px',
    },
    box(
      {
        fontSize: `${titleFontSize(spec.title, false)}px`,
        fontWeight: 700,
        letterSpacing: '-0.035em',
        lineHeight: 1.08,
        color: PALETTE.ink,
      },
      spec.title,
    ),
    box(
      {
        fontSize: '21px',
        fontWeight: 400,
        lineHeight: 1.54,
        color: PALETTE.muted,
      },
      clampText(spec.description, 175),
    ),
  );

  const rightColumn = box(
    { width: '496px', flexDirection: 'column', justifyContent: 'center' },
    renderDocTerminal(spec.terminal),
  );

  return renderCardFrame({
    sectionLabel: spec.sectionLabel,
    sectionBadgeAccent: false,
    footerRight: spec.footerRight,
    body: box(
      {
        width: '100%',
        flexDirection: 'row',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: '32px',
      },
      leftColumn,
      rightColumn,
    ),
  });
}

export function buildOgTree(spec: OgCardSpec): OgElement {
  switch (spec.kind) {
    case 'landing':
      return renderLandingCard(spec);
    case 'blog':
      return renderBlogCard(spec);
    case 'doc':
      return renderDocCard(spec);
  }
}

export async function renderOgCardPng(spec: OgCardSpec): Promise<Uint8Array> {
  const fonts = await loadLatinFonts();
  const tree = buildOgTree(spec);
  const svg = await satori(tree, {
    width: OG_IMAGE_WIDTH,
    height: OG_IMAGE_HEIGHT,
    fonts,
    loadAdditionalAsset: async (_languageCode: string, segment: string) => {
      return loadCjkFontsForSegment(segment);
    },
  });
  return renderSvgToPng(svg);
}
