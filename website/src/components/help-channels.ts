/** A real place to ask for help, shown at the end of docs pages and blog posts. */
export interface HelpChannel {
  label: string;
  href: string;
}

/** Returns the help channels for the end-of-article card, with site links resolved against `base`. */
export function helpChannels(base: string): HelpChannel[] {
  return [
    { label: 'Open an issue', href: 'https://github.com/sectrend-cn/pluvy/issues' },
    { label: 'Report a false positive', href: 'https://github.com/sectrend-cn/pluvy/issues/new?template=false-positive.md' },
    { label: 'llms.txt', href: `${base}llms.txt` },
  ];
}
