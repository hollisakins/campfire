'use client';

import Link from 'next/link';
import type { FieldRelease } from '@/lib/server/field-releases';
import { formatUpdateDate } from '@/lib/updates/format';

/**
 * A field's releases, newest first: the version, the date and the notes (the
 * field's changelog). Each row opens the field page on that release. A
 * release is a fixed, versioned set of files; the live page is the most
 * recent deploy and can change.
 */
export function FieldReleases({
  field,
  releases,
  current,
}: {
  field: string;
  releases: FieldRelease[];
  /** The release being browsed, or null on the live page. */
  current: string | null;
}) {
  if (releases.length === 0) return null;
  return (
    <div className="bg-card border border-border rounded-xl p-5 mb-7">
      <h3 className="text-xs font-semibold uppercase tracking-wider text-text-tertiary mb-3">
        Releases
      </h3>
      <ul className="text-[13px]">
        {releases.map((r, i) => {
          const viewing = r.tag === current;
          const when = r.published_at ?? r.frozen_at;
          return (
            <li
              key={r.tag}
              className={`flex flex-wrap items-baseline gap-x-4 gap-y-1 py-2 ${
                i < releases.length - 1 ? 'border-b border-border' : ''
              }`}
            >
              <Link
                href={`/nircam/${encodeURIComponent(field)}?dr=${encodeURIComponent(r.tag)}`}
                aria-current={viewing ? 'page' : undefined}
                className={`font-medium hover:underline ${viewing ? 'text-primary' : 'text-text-primary'}`}
              >
                Release {r.version_label ?? r.tag}
              </Link>
              <span className="text-text-tertiary">
                {when ? formatUpdateDate(when) : '—'}
                {r.state !== 'published' && ' · not published'}
              </span>
              {r.notes && <span className="basis-full text-text-secondary sm:basis-0 sm:flex-1">{r.notes}</span>}
              {r.known_issues && (
                <span className="basis-full text-warning">Known issues: {r.known_issues}</span>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
