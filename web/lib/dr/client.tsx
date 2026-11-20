'use client';

import React from 'react';
import Link from 'next/link';
import { withDr } from './tag';

/**
 * The release being browsed, as the SERVER decided it (P6c-1): the root
 * layout reads the header middleware stamped from `?dr=` and provides it
 * here. Client code never derives the mode from the URL, so the banner,
 * the read-only switches, the query keys and the links all agree with the
 * data the server actually read. Null = the live catalog.
 */
const DrContext = React.createContext<string | null>(null);

/**
 * What the browsed release is, beyond its tag: a release has one scope (the
 * NIRSpec catalog, or one NIRCam field) and a version label. Null for the
 * live catalog, and when the server could not read the release row.
 */
export interface DrRelease {
  tag: string;
  scope: 'nirspec' | 'nircam' | null;
  field: string | null;
  version_label: string | null;
}
const DrReleaseContext = React.createContext<DrRelease | null>(null);

export function DrProvider({
  tag,
  release = null,
  children,
}: {
  tag: string | null;
  release?: DrRelease | null;
  children: React.ReactNode;
}) {
  return (
    <DrContext.Provider value={tag}>
      <DrReleaseContext.Provider value={tag && release?.tag === tag ? release : null}>
        {children}
      </DrReleaseContext.Provider>
    </DrContext.Provider>
  );
}

export function useDrTag(): string | null {
  return React.useContext(DrContext);
}

/** The browsed release's scope, field and version label (null on live). */
export function useDrRelease(): DrRelease | null {
  return React.useContext(DrReleaseContext);
}

/** `href => href carrying the current release`. */
export function useWithDr(): (href: string) => string {
  const tag = useDrTag();
  return React.useCallback((href: string) => withDr(href, tag), [tag]);
}

type DrLinkProps = React.ComponentProps<typeof Link> & {
  /** Opt out: the target is live-only (map, lists, inspection). */
  live?: boolean;
};

/**
 * next/link that carries `?dr=` while a release is selected. Catalog links
 * use this; links to live-only surfaces pass `live`.
 */
export const DrLink = React.forwardRef<HTMLAnchorElement, DrLinkProps>(function DrLink(
  { href, live, ...rest },
  ref,
) {
  const tag = useDrTag();
  const target = !live && tag && typeof href === 'string' ? withDr(href, tag) : href;
  return <Link ref={ref} href={target} {...rest} />;
});
