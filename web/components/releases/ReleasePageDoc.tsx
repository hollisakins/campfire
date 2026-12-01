import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { markdownComponents } from '@/components/docs/markdown-components';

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
    a: ({ href, children }) => (
      <a href={href} className="text-primary hover:underline" target={href && isExternal(href) ? '_blank' : undefined} rel="noreferrer">
        {children}
      </a>
    ),
  };
  return (
    <div className="prose-campfire">
      <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml components={components}>
        {markdown}
      </ReactMarkdown>
    </div>
  );
}
