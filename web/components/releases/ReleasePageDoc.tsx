import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { markdownComponents } from '@/components/docs/markdown-components';
import { parseDrTag } from '@/lib/dr/tag';
import { releaseSource } from '@/lib/sources/source';

/**
 * The release page document (P6b-3 / P6c-2): the markdown an admin pushed
 * with `campfire dr page push`, set in the docs' typography. Figures
 * are referenced by bare name or `./name` and resolve to the page-asset
 * route, which authorizes through the viewer's manifest rows and redirects
 * to the archived object. Raw HTML is skipped; react-markdown's default url
 * transform keeps links to http(s)/mailto only.
 */
export function pageAssetHref(tag: string, src: string): string | null {
  const name = src.replace(/^\.\//, '');
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(name)) return null;
  return `/api/dr/page-asset?tag=${encodeURIComponent(tag)}&name=${encodeURIComponent(name)}`;
}

/** Links may go anywhere react-markdown's url transform allows; images are
 * stricter: a page asset (bare name or `./name`) or an absolute `https:` url.
 * Protocol-relative, site-relative (`/api/...` would be fetched with the
 * viewer's cookies), `http:` and `data:` sources are dropped. */
export function imageSource(tag: string, src: string, assets: ReadonlySet<string>): string | null {
  if (/^https:\/\//i.test(src)) return src;
  if (/^[a-z][a-z0-9+.-]*:/i.test(src) || src.startsWith('/')) return null;
  const name = src.replace(/^\.\//, '');
  return assets.has(name) ? pageAssetHref(tag, name) : null;
}

/** A link to one of the release's own docs pages, written `docs/<slug>` (or
 * `./docs/<slug>`, with or without `.md`) in the page markdown: the page
 * lives at /releases/<tag>, so a relative link would not resolve there. */
export function releaseDocHref(tag: string, href: string): string | null {
  const m = /^(?:\.\/)?docs\/(?:\d+[-_.])?([A-Za-z0-9][A-Za-z0-9._-]*?)(?:\.md)?(#.*)?$/.exec(href);
  if (!m) return null;
  const slug = m[1].toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
  return slug ? `/releases/${encodeURIComponent(tag)}/docs/${slug}${m[2] ?? ''}` : null;
}

/**
 * A link of the old form, to a live page with `?dr=<tag>` (how a release was
 * browsed before it had an address of its own): the same page of the
 * release. Pages drafted then keep working. Null for any other link.
 */
export function releaseBrowseHref(tag: string, href: string): string | null {
  if (!href.startsWith('/') || href.startsWith('//')) return null;
  const hashAt = href.indexOf('#');
  const hash = hashAt >= 0 ? href.slice(hashAt) : '';
  const [path, query = ''] = (hashAt >= 0 ? href.slice(0, hashAt) : href).split('?', 2);
  const params = new URLSearchParams(query);
  if (!params.has('dr')) return null;
  const named = parseDrTag(params.get('dr'));
  params.delete('dr');
  const base = releaseSource(named ?? tag).base;
  const clean = path.replace(/\/+$/, '');
  let page: string | null = null;
  if (clean === '/nirspec' || clean.startsWith('/nirspec/')) {
    const rest = clean.slice('/nirspec'.length);
    // the pages a release has: an object, the metadata, a program
    page = /^\/objects\/[^/]+$|^\/metadata$|^\/metadata\/programs\/[^/]+$/.test(rest) ? rest : '';
  } else if (/^\/imaging\/[^/]+$/.test(clean)) {
    page = '';      // a field release's browser is its field page
  }
  if (page === null) return null;
  const qs = params.toString();
  return `${base}${page}${qs ? `?${qs}` : ''}${hash}`;
}

function isExternal(href: string): boolean {
  return /^(https?:)?\/\//i.test(href);
}

export function ReleasePageDoc({ tag, markdown, assets }: { tag: string; markdown: string; assets: ReadonlySet<string> }) {
  const components: Components = {
    ...markdownComponents,
    img: ({ src, alt }) => {
      const s = typeof src === 'string' ? src : '';
      if (!s) return null;
      const href = imageSource(tag, s, assets);
      if (!href) return null;
      // eslint-disable-next-line @next/next/no-img-element
      return <img src={href} alt={alt ?? ''} className="my-6 max-w-full rounded-lg border border-border" loading="lazy" />;
    },
    a: ({ href, children }) => {
      const target = (href && (releaseDocHref(tag, href) ?? releaseBrowseHref(tag, href))) || href;
      return (
        <a href={target} className="text-primary hover:underline" target={target && isExternal(target) ? '_blank' : undefined} rel="noreferrer">
          {children}
        </a>
      );
    },
  };
  return (
    <div className="prose-campfire">
      <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml components={components}>
        {markdown}
      </ReactMarkdown>
    </div>
  );
}
