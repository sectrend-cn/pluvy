const ENTER_MS = 320;
const EXIT_MS = 120;

type HeaderMode = 'page' | 'entering' | 'floating' | 'exiting';

/**
 * Returns a per-frame update that turns the header into a floating bar once the
 * page opening has left the viewport, using `<prefix>--floating`,
 * `<prefix>--entering` and `<prefix>--exiting` classes for the CSS states.
 */
export function createFloatingHeader(header: HTMLElement, opening: HTMLElement, prefix: string): () => void {
  const floating = `${prefix}--floating`;
  const entering = `${prefix}--entering`;
  const exiting = `${prefix}--exiting`;
  let mode: HeaderMode = 'page';
  let timer = 0;
  const settle = (next: HeaderMode, remove: string[]): void => {
    header.classList.remove(...remove);
    mode = next;
  };
  return () => {
    const shouldFloat = opening.getBoundingClientRect().bottom <= 0;
    if (shouldFloat && mode === 'exiting') {
      window.clearTimeout(timer);
      settle('floating', [exiting]);
    } else if (shouldFloat && mode === 'page') {
      mode = 'entering';
      header.classList.add(floating, entering);
      timer = window.setTimeout(() => settle('floating', [entering]), ENTER_MS);
    } else if (!shouldFloat && (mode === 'entering' || mode === 'floating')) {
      window.clearTimeout(timer);
      mode = 'exiting';
      header.classList.remove(entering);
      header.classList.add(exiting);
      timer = window.setTimeout(() => settle('page', [floating, exiting]), EXIT_MS);
    }
  };
}
