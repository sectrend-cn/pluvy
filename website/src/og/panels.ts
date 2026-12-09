import { box, FONTS, PALETTE, span, type OgElement } from './elements.ts';

export interface CodeLineSpec {
  readonly number: string;
  readonly code: string;
  readonly rule?: string;
  readonly reason?: string;
}

export interface CodePanelSpec {
  readonly file: string;
  readonly badge: string;
  readonly badgeTone: 'blocked' | 'resolved';
  readonly lines: readonly CodeLineSpec[];
  readonly footerCommand: string;
  readonly footerNote: string;
}

export interface BenchmarkBarSpec {
  readonly label: string;
  readonly sublabel: string;
  readonly count: number;
  readonly total: number;
  readonly color: string;
}

export interface BenchmarkPanelSpec {
  readonly header: string;
  readonly badge: string;
  readonly headlineFrom: string;
  readonly headlineTo: string;
  readonly subtitle: string;
  readonly bars: readonly BenchmarkBarSpec[];
  readonly footerLeft: string;
  readonly footerRight: string;
}

export interface DocTerminalSpec {
  readonly routeLabel: string;
  readonly statusLabel: string;
  readonly command: string;
  readonly lines: readonly { readonly key: string; readonly value: string; readonly accent?: boolean }[];
  readonly footer: string;
}

const TOKEN_PATTERN =
  /(\/\/.*$|#.*$)|("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|\b(?:import|from|export|interface|readonly|function|const|return|if|try|catch|throw|def|except|as|assert|with)\b|\b(?:any|Any|unknown|number|string|str|Order|Decimal|Currency|Exception|None|ValueError)\b|\b(?:null|undefined|true|false|\d+(?:\.\d+)?)\b/g;

const KEYWORD_PATTERN =
  /^(?:import|from|export|interface|readonly|function|const|return|if|try|catch|throw|def|except|as|assert|with)$/;
const LITERAL_PATTERN = /^(?:null|undefined|true|false|\d+(?:\.\d+)?)$/;

function preserveSpaces(text: string): string {
  return text.replaceAll(' ', '\u00A0');
}

function colorForToken(token: string): string {
  if (token.startsWith('//') || token.startsWith('#')) return PALETTE.comment;
  if (token.startsWith('"') || token.startsWith("'")) return PALETTE.str;
  if (KEYWORD_PATTERN.test(token)) return PALETTE.kw;
  if (LITERAL_PATTERN.test(token)) return PALETTE.lit;
  return PALETTE.type;
}

function renderCodeTokens(source: string): OgElement[] {
  const parts: OgElement[] = [];
  let cursor = 0;
  for (const match of source.matchAll(TOKEN_PATTERN)) {
    const start = match.index ?? 0;
    if (start > cursor) {
      parts.push(
        span({ color: PALETTE.terminalText }, preserveSpaces(source.slice(cursor, start))),
      );
    }
    const text = match[0];
    parts.push(
      span(
        {
          color: colorForToken(text),
          fontWeight: KEYWORD_PATTERN.test(text) ? 600 : 400,
        },
        preserveSpaces(text),
      ),
    );
    cursor = start + text.length;
  }
  if (cursor < source.length) {
    parts.push(span({ color: PALETTE.terminalText }, preserveSpaces(source.slice(cursor))));
  }
  if (parts.length === 0) {
    parts.push(span({ color: PALETTE.terminalText }, '\u00A0'));
  }
  return parts;
}

function renderTerminalShell(
  headerLeft: string,
  badgeText: string,
  badgeColor: string,
  badgeBg: string,
  badgeBorder: string,
  content: OgElement,
  footerLeft: string,
  footerRight: string,
): OgElement {
  return box(
    {
      width: '100%',
      flexDirection: 'column',
      borderRadius: '10px',
      border: `1px solid ${PALETTE.terminalBorder}`,
      backgroundColor: PALETTE.terminalBg,
      boxShadow: '0 22px 44px -18px rgba(29, 33, 28, 0.32)',
      overflow: 'hidden',
    },
    box(
      {
        width: '100%',
        alignItems: 'center',
        justifyContent: 'space-between',
        padding: '13px 18px',
        backgroundColor: PALETTE.terminalHeader,
        borderBottom: `1px solid ${PALETTE.terminalBorder}`,
      },
      box(
        { alignItems: 'center', gap: '10px' },
        box({
          width: '8px',
          height: '8px',
          borderRadius: '999px',
          backgroundColor: badgeColor,
        }),
        box(
          {
            fontFamily: FONTS.mono,
            fontSize: '14px',
            fontWeight: 600,
            color: PALETTE.terminalText,
          },
          headerLeft,
        ),
      ),
      box(
        {
          padding: '4px 10px',
          borderRadius: '4px',
          border: `1px solid ${badgeBorder}`,
          backgroundColor: badgeBg,
          fontFamily: FONTS.mono,
          fontSize: '12px',
          fontWeight: 600,
          color: badgeColor,
        },
        badgeText,
      ),
    ),
    content,
    box(
      {
        width: '100%',
        alignItems: 'center',
        justifyContent: 'space-between',
        padding: '12px 18px',
        backgroundColor: PALETTE.terminalHeader,
        borderTop: `1px solid ${PALETTE.terminalBorder}`,
        fontFamily: FONTS.mono,
        fontSize: '13px',
      },
      box(
        { alignItems: 'center', gap: '8px', color: PALETTE.acid, fontWeight: 600 },
        span({ color: PALETTE.terminalMuted }, '$'),
        span({ color: PALETTE.acid }, footerLeft),
      ),
      box({ color: PALETTE.terminalMuted, fontSize: '12px' }, footerRight),
    ),
  );
}

export function renderCodePanel(spec: CodePanelSpec): OgElement {
  const isBlocked = spec.badgeTone === 'blocked';
  const badgeColor = isBlocked ? PALETTE.alarm : PALETTE.acid;
  const badgeBg = isBlocked ? 'rgba(240, 113, 103, 0.14)' : 'rgba(189, 238, 99, 0.14)';
  const badgeBorder = isBlocked ? 'rgba(240, 113, 103, 0.45)' : 'rgba(189, 238, 99, 0.4)';

  const body = box(
    {
      width: '100%',
      flexDirection: 'column',
      padding: '12px 0',
      gap: '3px',
    },
    ...spec.lines.map((line) => {
      const flagged = Boolean(line.rule);
      return box(
        {
          width: '100%',
          flexDirection: 'column',
          padding: flagged ? '6px 16px 7px 14px' : '4px 16px 4px 17px',
          backgroundColor: flagged ? PALETTE.alarmBg : 'transparent',
          borderLeft: flagged ? `3px solid ${PALETTE.alarmBorder}` : 'none',
          gap: '5px',
        },
        box(
          {
            width: '100%',
            alignItems: 'center',
            gap: '12px',
            fontFamily: FONTS.mono,
            fontSize: '13.5px',
            lineHeight: 1.4,
          },
          box(
            { width: '18px', color: PALETTE.terminalDim, fontSize: '12px', justifyContent: 'flex-end' },
            line.number,
          ),
          box({ alignItems: 'center', flexWrap: 'nowrap' }, ...renderCodeTokens(line.code)),
        ),
        flagged &&
          box(
            {
              paddingLeft: '30px',
              alignItems: 'center',
              gap: '8px',
              fontFamily: FONTS.mono,
              fontSize: '11.5px',
            },
            box(
              {
                padding: '2px 7px',
                borderRadius: '3px',
                backgroundColor: 'rgba(242, 201, 125, 0.14)',
                border: '1px solid rgba(242, 201, 125, 0.34)',
                color: PALETTE.note,
                fontWeight: 600,
              },
              line.rule ?? '',
            ),
            line.reason && span({ color: '#d7cdb9', fontWeight: 400 }, line.reason),
          ),
      );
    }),
  );

  return renderTerminalShell(
    spec.file,
    spec.badge,
    badgeColor,
    badgeBg,
    badgeBorder,
    body,
    spec.footerCommand,
    spec.footerNote,
  );
}

export function renderBenchmarkPanel(spec: BenchmarkPanelSpec): OgElement {
  const body = box(
    {
      width: '100%',
      flexDirection: 'column',
      padding: '20px 22px 22px',
      gap: '20px',
    },
    box(
      { width: '100%', alignItems: 'center', justifyContent: 'space-between' },
      box(
        {
          fontFamily: FONTS.mono,
          fontSize: '12px',
          fontWeight: 600,
          color: PALETTE.terminalMuted,
        },
        spec.subtitle,
      ),
      box(
        { alignItems: 'baseline', gap: '10px', fontFamily: FONTS.mono, fontWeight: 600 },
        span({ fontSize: '34px', color: PALETTE.alarm, lineHeight: 1 }, spec.headlineFrom),
        span({ fontSize: '22px', color: PALETTE.terminalMuted, lineHeight: 1 }, '→'),
        span({ fontSize: '40px', color: PALETTE.acid, lineHeight: 1 }, spec.headlineTo),
      ),
    ),
    box(
      { width: '100%', flexDirection: 'column', gap: '15px' },
      ...spec.bars.map((bar) => {
        const ratio = Math.max(bar.count / bar.total, 0);
        const widthPercent = ratio === 0 ? 1.5 : Math.round(ratio * 100);
        return box(
          { width: '100%', flexDirection: 'column', gap: '6px' },
          box(
            { width: '100%', alignItems: 'center', justifyContent: 'space-between', fontFamily: FONTS.mono },
            box(
              { alignItems: 'baseline', gap: '10px' },
              span({ fontSize: '14px', fontWeight: 600, color: PALETTE.terminalText }, bar.label),
              span({ fontSize: '12px', color: PALETTE.terminalMuted }, bar.sublabel),
            ),
            span(
              {
                fontSize: '14px',
                fontWeight: 600,
                color: bar.count === 0 ? PALETTE.acid : PALETTE.terminalText,
              },
              `${bar.count} / ${bar.total}`,
            ),
          ),
          box(
            {
              width: '100%',
              height: '16px',
              borderRadius: '4px',
              backgroundColor: 'rgba(255, 255, 255, 0.07)',
              overflow: 'hidden',
            },
            box({
              width: `${widthPercent}%`,
              height: '100%',
              borderRadius: '4px',
              backgroundColor: bar.color,
            }),
          ),
        );
      }),
    ),
  );

  return renderTerminalShell(
    spec.header,
    spec.badge,
    PALETTE.acid,
    'rgba(189, 238, 99, 0.14)',
    'rgba(189, 238, 99, 0.38)',
    body,
    spec.footerLeft,
    spec.footerRight,
  );
}

export function renderDocTerminal(spec: DocTerminalSpec): OgElement {
  const body = box(
    {
      width: '100%',
      flexDirection: 'column',
      padding: '16px 20px',
      gap: '11px',
    },
    ...spec.lines.map((entry, index) =>
      box(
        {
          width: '100%',
          flexDirection: 'column',
          gap: '3px',
          paddingBottom: index === spec.lines.length - 1 ? '0px' : '10px',
          borderBottom:
            index === spec.lines.length - 1 ? 'none' : '1px solid rgba(255, 255, 255, 0.07)',
        },
        box(
          {
            fontFamily: FONTS.mono,
            fontSize: '11px',
            fontWeight: 500,
            color: PALETTE.terminalMuted,
          },
          entry.key,
        ),
        box(
          {
            fontFamily: FONTS.mono,
            fontSize: '13.5px',
            fontWeight: 600,
            color: entry.accent ? PALETTE.acid : PALETTE.terminalText,
          },
          entry.value,
        ),
      ),
    ),
  );

  return renderTerminalShell(
    spec.routeLabel,
    spec.statusLabel,
    PALETTE.acid,
    'rgba(189, 238, 99, 0.14)',
    'rgba(189, 238, 99, 0.38)',
    body,
    spec.command,
    spec.footer,
  );
}
