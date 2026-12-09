import { basePath, type Language } from '../i18n.ts';

export const OG_IMAGE_WIDTH = 1200;
export const OG_IMAGE_HEIGHT = 630;
export const OG_SITE_NAME = 'Pluvy';
export const DEFAULT_SITE_ORIGIN = 'https://sectrend-cn.github.io';

export type OgType = 'website' | 'article';

export interface OgArticleMeta {
  readonly publishedTime: Date;
  readonly modifiedTime?: Date;
  readonly authors: readonly string[];
  readonly tags: readonly string[];
}

export interface OgMetaInput {
  readonly title: string;
  readonly description: string;
  readonly imageKey: string;
  readonly imageAlt: string;
  readonly canonical: URL;
  readonly site: URL | undefined;
  readonly lang?: Language;
  readonly type?: OgType;
  readonly article?: OgArticleMeta;
  readonly alternateLocales?: readonly string[];
}

export interface ResolvedSocialMeta {
  readonly title: string;
  readonly description: string;
  readonly url: string;
  readonly siteName: string;
  readonly type: OgType;
  readonly locale: string;
  readonly alternateLocales: readonly string[];
  readonly imageUrl: string;
  readonly imageWidth: string;
  readonly imageHeight: string;
  readonly imageType: string;
  readonly imageAlt: string;
  readonly twitterCard: 'summary_large_image';
  readonly article?: OgArticleMeta;
}

export function ogLocaleFor(lang: Language): string {
  return lang === 'zh-CN' ? 'zh_CN' : 'en_US';
}

export function resolveSiteOrigin(site: URL | undefined, fallback: URL): string {
  if (site) return site.origin;
  if (fallback.origin && fallback.origin !== 'null') return fallback.origin;
  return DEFAULT_SITE_ORIGIN;
}

export function ogImageUrlFor(imageKey: string, site: URL | undefined, fallback: URL): string {
  const normalizedKey = imageKey.replace(/^\/+/, '').replace(/\.png$/, '');
  const origin = resolveSiteOrigin(site, fallback);
  return new URL(`${basePath()}og/${normalizedKey}.png`, origin).href;
}

export function resolveSocialMeta(input: OgMetaInput): ResolvedSocialMeta {
  const lang = input.lang ?? 'en';
  const cleanTitle = input.title.replace(/\s*[—|]\s*Pluvy$/, '').trim() || OG_SITE_NAME;
  return {
    title: cleanTitle,
    description: input.description,
    url: input.canonical.href,
    siteName: OG_SITE_NAME,
    type: input.type ?? 'website',
    locale: ogLocaleFor(lang),
    alternateLocales: input.alternateLocales ?? [],
    imageUrl: ogImageUrlFor(input.imageKey, input.site, input.canonical),
    imageWidth: String(OG_IMAGE_WIDTH),
    imageHeight: String(OG_IMAGE_HEIGHT),
    imageType: 'image/png',
    imageAlt: input.imageAlt,
    twitterCard: 'summary_large_image',
    article: input.article,
  };
}
