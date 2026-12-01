import { initializeBottomSheets } from '../../navigation/bottom-sheets.ts';
import { createFloatingHeader } from '../../navigation/floating-header.ts';
import { createReadingOutline } from '../../navigation/reading-outline.ts';
import { runOnScrollFrame } from '../../navigation/scroll-frame.ts';
import { initializeSidebar } from './docs-sidebar.ts';

function initializeSearchShortcut(): void {
  document.addEventListener('keydown', (event) => {
    if (event.key !== '/' || event.metaKey || event.ctrlKey || event.altKey) return;
    const target = event.target;
    if (target instanceof HTMLElement && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName))) return;
    if (document.querySelector('dialog[open]')) return;
    const opener = document.querySelector<HTMLButtonElement>('site-search button[data-open-modal]');
    if (!opener || opener.disabled) return;
    event.preventDefault();
    opener.click();
  });
}

/** Wires the floating header, reading-position outline, page list, search shortcut and narrow-screen sheets. */
function initializeDocsNavigation(): void {
  const header = document.querySelector<HTMLElement>('.page > .header');
  const opening = document.querySelector<HTMLElement>('main .content-panel');
  const updates = [createReadingOutline()];
  if (header && opening) updates.unshift(createFloatingHeader(header, opening, 'header'));
  initializeSidebar();
  initializeSearchShortcut();
  initializeBottomSheets();
  runOnScrollFrame(updates);
}

initializeDocsNavigation();
