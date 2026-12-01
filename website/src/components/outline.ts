import type { MarkdownHeading } from 'astro';

/** One outline entry; Starlight's TocItem and Markdown headings both map onto it. */
export interface OutlineItem {
  slug: string;
  text: string;
  children: OutlineItem[];
}

/** Nests Markdown headings between `minDepth` and `maxDepth` into an outline tree. */
export function buildOutline(headings: MarkdownHeading[], minDepth = 2, maxDepth = 3): OutlineItem[] {
  const root: OutlineItem[] = [];
  const parents: Array<{ depth: number; item: OutlineItem }> = [];
  for (const heading of headings) {
    if (heading.depth < minDepth || heading.depth > maxDepth) continue;
    const item: OutlineItem = { slug: heading.slug, text: heading.text, children: [] };
    while (parents.length > 0 && (parents.at(-1)?.depth ?? 0) >= heading.depth) parents.pop();
    const parent = parents.at(-1);
    (parent ? parent.item.children : root).push(item);
    parents.push({ depth: heading.depth, item });
  }
  return root;
}
