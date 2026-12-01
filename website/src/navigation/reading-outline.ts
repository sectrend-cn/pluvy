const READING_LINE = 0.2;

function outlineHeadings(links: HTMLAnchorElement[]): HTMLElement[] {
  const ids = new Set(links.map((link) => link.dataset.outlineHeading));
  return Array.from(ids)
    .map((id) => (id ? document.getElementById(id) : null))
    .filter((heading): heading is HTMLElement => heading instanceof HTMLElement);
}

/**
 * Returns a per-frame update that marks the outline link of the last heading
 * above a line 20% down the viewport with `aria-current="location"` and writes
 * its title into every `[data-current-section]` label.
 */
export function createReadingOutline(): () => void {
  const links = Array.from(document.querySelectorAll<HTMLAnchorElement>('[data-outline-heading]'));
  const labels = Array.from(document.querySelectorAll<HTMLElement>('[data-current-section]'));
  const headings = outlineHeadings(links);
  let currentId = '';
  return () => {
    const line = window.innerHeight * READING_LINE;
    const current = headings.filter((heading) => heading.getBoundingClientRect().top <= line).at(-1) ?? headings[0];
    if (!current || current.id === currentId) return;
    currentId = current.id;
    let label = '';
    for (const link of links) {
      if (link.dataset.outlineHeading !== currentId) {
        link.removeAttribute('aria-current');
        continue;
      }
      link.setAttribute('aria-current', 'location');
      label ||= link.textContent?.trim() ?? '';
    }
    for (const element of labels) element.textContent = label;
  };
}
