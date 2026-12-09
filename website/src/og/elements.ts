import rawLogoSvg from '../assets/pluvy-natural-neck.svg?raw';
import rawBirdSvg from '../../design/images/pluvy-bird.svg?raw';

export type OgStyle = Readonly<Record<string, string | number | undefined>>;
export type OgChild = OgElement | string | number | false | null | undefined;

export interface OgElement {
  readonly type: string;
  readonly props: {
    readonly style?: OgStyle;
    readonly src?: string;
    readonly width?: number | string;
    readonly height?: number | string;
    readonly viewBox?: string;
    readonly fill?: string;
    readonly d?: string;
    readonly cx?: number | string;
    readonly cy?: number | string;
    readonly r?: number | string;
    readonly x1?: number | string;
    readonly y1?: number | string;
    readonly x2?: number | string;
    readonly y2?: number | string;
    readonly stroke?: string;
    readonly strokeWidth?: number | string;
    readonly children?: OgChild | readonly OgChild[];
  };
}

export const PALETTE = {
  paper: '#f8faf8',
  paperWarm: '#f2f5f0',
  paperBright: '#fcfdfc',
  ink: '#1d211c',
  muted: '#525851',
  subtle: '#7a8078',
  line: '#d7dad7',
  lineSoft: '#e4e8e3',
  accent: '#5c7c2f',
  accentDeep: '#37401c',
  accentSoft: '#eef6d6',
  accentBorder: '#c8dda0',
  acid: '#bdee63',
  terminalBg: '#191e18',
  terminalHeader: '#141813',
  terminalBorder: '#31392e',
  terminalText: '#edf2ea',
  terminalMuted: '#99a395',
  terminalDim: '#6d7769',
  alarm: '#f07167',
  alarmBg: 'rgba(240, 113, 103, 0.14)',
  alarmBorder: '#d96459',
  note: '#f2c97d',
  kw: '#c9a5ff',
  type: '#7dd8e8',
  str: '#c3df9b',
  lit: '#ffbc8b',
  comment: '#9ba6b2',
  armA: '#4a98f0',
  armC: '#17b296',
} as const;

export const FONTS = {
  sans: 'Inter',
  serif: 'Newsreader',
  mono: 'JetBrains Mono',
} as const;

const inkedLogoSvg = rawLogoSvg
  .replaceAll('fill="#000"', `fill="${PALETTE.ink}"`)
  .replaceAll('fill="#fff"', `fill="${PALETTE.paper}"`);
export const PLUVY_LOGO_DATA_URI = `data:image/svg+xml;base64,${Buffer.from(inkedLogoSvg, 'utf8').toString('base64')}`;

const watermarkBirdSvg = rawBirdSvg.replaceAll('fill="#1d211c"', 'fill="#cfd8cb"');
export const PLUVY_BIRD_WATERMARK_URI = `data:image/svg+xml;base64,${Buffer.from(watermarkBirdSvg, 'utf8').toString('base64')}`;

export function box(style: OgStyle, ...children: OgChild[]): OgElement {
  const filtered = children.filter((child): child is OgElement | string | number =>
    child !== false && child !== null && child !== undefined,
  );
  return {
    type: 'div',
    props: {
      style: { display: 'flex', boxSizing: 'border-box', ...style },
      children: filtered.length === 1 ? filtered[0] : filtered,
    },
  };
}

export function span(style: OgStyle, text: string): OgElement {
  return {
    type: 'span',
    props: {
      style: { display: 'flex', boxSizing: 'border-box', ...style },
      children: text,
    },
  };
}

export function img(src: string, width: number, height: number, style?: OgStyle): OgElement {
  return {
    type: 'img',
    props: { src, width, height, style },
  };
}

export interface CardFrameOptions {
  readonly sectionLabel: string;
  readonly sectionBadgeAccent?: boolean;
  readonly footerRight: string;
  readonly body: OgElement;
}

export function renderBrandLockup(): OgElement {
  return box(
    { alignItems: 'center', gap: '14px' },
    img(PLUVY_LOGO_DATA_URI, 46, 46, { width: '46px', height: '46px' }),
    box(
      {
        fontFamily: FONTS.sans,
        fontSize: '19px',
        fontWeight: 700,
        letterSpacing: '0.24em',
        color: PALETTE.ink,
      },
      'PLUVY',
    ),
  );
}

export function renderCardFrame(options: CardFrameOptions): OgElement {
  const dotGrid =
    'radial-gradient(circle, rgba(29, 33, 28, 0.11) 1px, transparent 1px)';

  return box(
    {
      position: 'relative',
      width: '1200px',
      height: '630px',
      flexDirection: 'column',
      justifyContent: 'space-between',
      backgroundColor: PALETTE.paper,
      backgroundImage: `linear-gradient(155deg, ${PALETTE.paperBright} 0%, ${PALETTE.paper} 58%, ${PALETTE.paperWarm} 100%)`,
      color: PALETTE.ink,
      fontFamily: FONTS.sans,
      overflow: 'hidden',
    },
    box({
      position: 'absolute',
      inset: 0,
      backgroundImage: dotGrid,
      backgroundSize: '26px 26px',
      opacity: 0.45,
    }),
    box(
      {
        position: 'absolute',
        top: 0,
        left: 0,
        right: 0,
        height: '6px',
        flexDirection: 'row',
      },
      box({ width: '240px', height: '6px', backgroundColor: PALETTE.acid }),
      box({ flexGrow: 1, height: '6px', backgroundColor: PALETTE.ink }),
    ),
    img(PLUVY_BIRD_WATERMARK_URI, 152, 81, {
      position: 'absolute',
      left: '430px',
      bottom: '16px',
      opacity: 0.34,
    }),
    box(
      {
        position: 'relative',
        flexDirection: 'column',
        justifyContent: 'space-between',
        width: '1200px',
        height: '630px',
        padding: '42px 56px 38px 56px',
      },
      box(
        {
          width: '100%',
          alignItems: 'center',
          justifyContent: 'space-between',
          paddingBottom: '18px',
          borderBottom: `1px solid ${PALETTE.line}`,
        },
        renderBrandLockup(),
        box(
          {
            alignItems: 'center',
            gap: '8px',
            padding: '7px 14px',
            borderRadius: '4px',
            border: `1px solid ${options.sectionBadgeAccent ? PALETTE.accentBorder : PALETTE.line}`,
            backgroundColor: options.sectionBadgeAccent ? PALETTE.accentSoft : PALETTE.paperBright,
            fontFamily: FONTS.mono,
            fontSize: '14px',
            fontWeight: 600,
            color: options.sectionBadgeAccent ? PALETTE.accentDeep : PALETTE.muted,
          },
          options.sectionLabel,
        ),
      ),
      box(
        {
          width: '100%',
          flexGrow: 1,
          alignItems: 'center',
          paddingTop: '20px',
          paddingBottom: '16px',
        },
        options.body,
      ),
      box(
        {
          width: '100%',
          alignItems: 'center',
          justifyContent: 'flex-end',
          paddingTop: '12px',
          borderTop: `1px solid ${PALETTE.lineSoft}`,
        },
        box(
          {
            fontFamily: FONTS.mono,
            fontSize: '13px',
            fontWeight: 500,
            color: PALETTE.subtle,
          },
          options.footerRight,
        ),
      ),
    ),
  );
}
