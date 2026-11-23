'use client';

import Link from 'next/link';
import { ArrowRight } from 'lucide-react';
import type { FieldRelease } from '@/lib/server/field-releases';
import { formatUpdateDate } from '@/lib/updates/format';

/**
 * The browsed release in one line under the field header: its date, its
 * notes (the field's changelog) and the way to its release page.
 */
export function FieldReleaseNote({ release }: { release: FieldRelease }) {
  const when = release.published_at ?? release.frozen_at;
  return (
    <div className="mb-6 -mt-2 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-[13px]">
      <span className="text-text-tertiary">
        {when ? formatUpdateDate(when) : '—'}
        {release.state !== 'published' && ' · not published'}
      </span>
      {release.notes && <span className="text-text-secondary">{release.notes}</span>}
      {release.known_issues && <span className="text-warning">Known issues: {release.known_issues}</span>}
      <Link
        href={`/releases/${encodeURIComponent(release.tag)}`}
        className="inline-flex items-center gap-1 text-primary hover:underline"
      >
        Release page <ArrowRight className="h-3.5 w-3.5" />
      </Link>
    </div>
  );
}
