const STORAGE_KEY = 'sl-sidebar-state';
const FADE_TOP = 40;
const FADE_BOTTOM = 56;

interface StoredSidebarState {
  hash: string;
  open: boolean[];
  scroll: number;
}

function smoothBehavior(): ScrollBehavior {
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth';
}

function readOpenState(hash: string): boolean[] {
  try {
    const stored: unknown = JSON.parse(sessionStorage.getItem(STORAGE_KEY) ?? 'null');
    const matches = stored && typeof stored === 'object' && 'hash' in stored && stored.hash === hash;
    if (matches && 'open' in stored && Array.isArray(stored.open)) {
      return stored.open.filter((value): value is boolean => typeof value === 'boolean');
    }
  } catch {
    return [];
  }
  return [];
}

function storeScroll(pane: HTMLElement): void {
  const hash = pane.querySelector<HTMLElement>('sl-sidebar-state-persist')?.dataset.hash ?? '';
  const state: StoredSidebarState = { hash, open: readOpenState(hash), scroll: pane.scrollTop };
  try {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(state));
  } catch {
    return;
  }
}

function updateEdges(nav: HTMLElement, pane: HTMLElement): void {
  const hasOverflow = pane.scrollHeight > pane.clientHeight + 1;
  nav.toggleAttribute('data-more-above', hasOverflow && pane.scrollTop > 1);
  nav.toggleAttribute('data-more-below', hasOverflow && pane.scrollTop + pane.clientHeight < pane.scrollHeight - 1);
}

function revealCurrentPage(pane: HTMLElement): void {
  const link = pane.querySelector<HTMLElement>('a[aria-current="page"]');
  if (!link || pane.scrollHeight <= pane.clientHeight) return;
  const offset = link.getBoundingClientRect().top - pane.getBoundingClientRect().top;
  const fullyVisible = offset >= FADE_TOP && offset + link.offsetHeight <= pane.clientHeight - FADE_BOTTOM;
  if (fullyVisible) return;
  pane.scrollTop += offset - (pane.clientHeight - link.offsetHeight) / 2;
}

function createArrow(pane: HTMLElement, direction: 'above' | 'below'): HTMLButtonElement {
  const button = document.createElement('button');
  button.type = 'button';
  button.tabIndex = -1;
  button.className = `sidebar-scroll-arrow sidebar-scroll-arrow--${direction}`;
  button.setAttribute('aria-hidden', 'true');
  button.textContent = direction === 'above' ? '↑' : '↓';
  button.addEventListener('click', () => {
    const distance = pane.clientHeight * 0.6;
    pane.scrollBy({ top: direction === 'above' ? -distance : distance, behavior: smoothBehavior() });
  });
  return button;
}

/** Hides the page list scrollbar, fades edges with more entries and keeps its scroll position across pages. */
export function initializeSidebar(): void {
  const pane = document.querySelector<HTMLElement>('#starlight__sidebar');
  const nav = pane?.parentElement;
  if (!pane || !nav) return;
  nav.append(createArrow(pane, 'above'), createArrow(pane, 'below'));
  let frameRequested = false;
  const onScrollFrame = (): void => {
    frameRequested = false;
    updateEdges(nav, pane);
    storeScroll(pane);
  };
  pane.addEventListener('scroll', () => {
    if (frameRequested) return;
    frameRequested = true;
    requestAnimationFrame(onScrollFrame);
  }, { passive: true });
  window.addEventListener('resize', () => requestAnimationFrame(() => updateEdges(nav, pane)));
  revealCurrentPage(pane);
  updateEdges(nav, pane);
}
