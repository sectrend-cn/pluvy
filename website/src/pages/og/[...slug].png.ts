import type { APIRoute, GetStaticPaths } from 'astro';
import { getAllOgCardSpecs } from '../../og/catalog.ts';
import { renderOgCardPng, type OgCardSpec } from '../../og/templates.ts';

interface StaticPathProps {
  readonly spec: OgCardSpec;
}

export const getStaticPaths: GetStaticPaths = async () => {
  const specs = await getAllOgCardSpecs();
  return specs.map((spec) => ({
    params: { slug: spec.key },
    props: { spec },
  }));
};

export const GET: APIRoute<StaticPathProps> = async ({ props }) => {
  const { spec } = props;
  const png = await renderOgCardPng(spec);
  return new Response(new Uint8Array(png), {
    headers: {
      'Content-Type': 'image/png',
      'Cache-Control': 'public, max-age=31536000, immutable',
    },
  });
};
