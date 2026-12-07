'use client';

import Link from 'next/link';
import { ArrowRight } from 'lucide-react';
import type { FieldLiveChange, FieldRelease } from '@/lib/server/field-releases';
import { releaseReadable } from '@/lib/dr-releases';
import { imagingInstrumentLabel } from '@/lib/imaging-instruments';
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
        {!releaseReadable(release.state) && ' · not published'}
      </span>
      {release.state === 'retired' && (
        <span className="text-warning">
          Retired{release.retired_at ? ` ${formatUpdateDate(release.retired_at)}` : ''}. Its files are no longer
          available for download.
        </span>
      )}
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

/** Entries shown before the rest fold away. */
const LIVE_SHOWN = 3;

/**
 * The live changelog under the field header: what the deploys since the
 * latest release said changed, newest first. Nothing when no deploy said.
 */
export function FieldLiveChanges({ changes, since }: { changes: FieldLiveChange[]; since: string | null }) {
  if (changes.length === 0) return null;
  // The instrument is named only when the entries span more than one.
  const several = new Set(changes.map((c) => c.instrument ?? 'nircam')).size > 1;
  const line = (c: FieldLiveChange) => (
    <li key={c.id} className="flex flex-wrap items-baseline gap-x-3">
      <span className="text-text-tertiary tabular-nums">{formatUpdateDate(c.at)}</span>
      {several && <span className="text-text-tertiary">{imagingInstrumentLabel(c.instrument ?? 'nircam')}</span>}
      <span className="whitespace-pre-line text-text-secondary">{c.text}</span>
    </li>
  );
  const rest = changes.slice(LIVE_SHOWN);
  return (
    <div className="mb-6 -mt-2 text-[13px]">
      <div className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-text-tertiary">
        {since ? `Changes since ${since}` : 'Changes'}
      </div>
      <ul className="space-y-1">{changes.slice(0, LIVE_SHOWN).map(line)}</ul>
      {rest.length > 0 && (
        <details className="mt-1">
          <summary className="cursor-pointer text-text-tertiary hover:text-text-primary">
            {rest.length} earlier
          </summary>
          <ul className="mt-1 space-y-1">{rest.map(line)}</ul>
        </details>
      )}
    </div>
  );
}
