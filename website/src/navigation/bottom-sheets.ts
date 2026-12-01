function openSheet(dialog: HTMLDialogElement): void {
  dialog.showModal();
  const current = dialog.querySelector('[aria-current]');
  requestAnimationFrame(() => current?.scrollIntoView({ block: 'center' }));
}

/**
 * Opens `dialog[data-sheet]` elements from `[data-sheet-open]` buttons and closes
 * them on an entry tap, the `[data-sheet-close]` button, an outside tap or Esc.
 */
export function initializeBottomSheets(): void {
  document.querySelectorAll<HTMLButtonElement>('[data-sheet-open]').forEach((button) => {
    button.addEventListener('click', () => {
      const dialog = document.getElementById(button.dataset.sheetOpen ?? '');
      if (dialog instanceof HTMLDialogElement) openSheet(dialog);
    });
  });
  document.querySelectorAll<HTMLDialogElement>('dialog[data-sheet]').forEach((dialog) => {
    dialog.querySelector('[data-sheet-close]')?.addEventListener('click', () => dialog.close());
    dialog.addEventListener('click', (event) => {
      const target = event.target;
      if (target === dialog || (target instanceof Element && target.closest('a'))) dialog.close();
    });
  });
}
