'use client';

import React, { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Check, ChevronDown, Info } from 'lucide-react';
import { useAuth } from '@/lib/contexts/AuthContext';
import { formatUpdateDate } from '@/lib/updates/format';

export interface VersionOption {
  tag: string;
  /** The version as shown: "v1.3". */
  label: string;
  date: string | null;
  published: boolean;
  /** A retired release: on record, its files deleted. */
  retired?: boolean;
}

/**
 * The version switcher of a page that can be browsed live or under a
 * release: "Version Live ▾", the field selector's shape. Live is the most
 * recent deploy and can change; a release is a fixed, versioned set. Renders
 * nothing when there is no release to choose.
 */
export function ReleaseSelector({
  options,
  current,
  hrefFor,
  align = 'left',
  className = '',
}: {
  /** Newest first. */
  options: VersionOption[];
  /** The release being browsed, or null on live. */
  current: string | null;
  /** Where a choice goes (null = live). */
  hrefFor: (tag: string | null) => string;
  /** The edge of the button the menu hangs from. */
  align?: 'left' | 'right';
  className?: string;
}) {
  const router = useRouter();
  const { liveAccess } = useAuth();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onClick = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onClick);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onClick);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  if (options.length === 0) return null;
  const selected = current ? options.find((o) => o.tag === current) : undefined;

  const choose = (tag: string | null) => {
    setOpen(false);
    if (tag !== current) router.push(hrefFor(tag), { scroll: false });
  };

  const row = (active: boolean) =>
    `w-full flex items-center justify-between gap-3 px-2.5 py-2 rounded-lg text-sm text-left transition-colors ${
      active ? 'bg-primary/10 text-primary' : 'text-text-primary hover:bg-card-hover'
    }`;
  const aside = (active: boolean) => `text-[11px] ${active ? 'text-primary/75' : 'text-text-tertiary'}`;

  return (
    <div ref={rootRef} className={`relative inline-block ${className}`}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="listbox"
        aria-expanded={open}
        className={`inline-flex items-center gap-2 px-3 py-1.5 rounded-lg border text-sm font-semibold transition-colors ${
          current
            ? 'border-primary/50 bg-primary/10 text-primary hover:bg-primary/15'
            : 'border-border-strong bg-surface-2 text-text-primary hover:bg-card-hover'
        }`}
      >
        <span className={`text-[11px] font-medium uppercase tracking-wider ${current ? 'text-primary/75' : 'text-text-tertiary'}`}>
          Version
        </span>
        <span>{current ? `Release ${selected?.label ?? current}` : 'Live'}</span>
        <ChevronDown className={`w-3.5 h-3.5 ${current ? 'text-primary/75' : 'text-text-tertiary'}`} />
      </button>

      {open && (
        <div className={`absolute ${align === 'right' ? 'right-0' : 'left-0'} top-full mt-1.5 w-72 bg-card border border-border-strong rounded-xl shadow-xl z-30 overflow-hidden`}>
          <div className="max-h-72 overflow-auto p-1" role="listbox">
            {liveAccess && <button type="button" role="option" aria-selected={current === null} onClick={() => choose(null)} className={row(current === null)}>
              <span className="flex items-center gap-2 font-medium">
                <Check className={`w-3.5 h-3.5 ${current === null ? '' : 'invisible'}`} />
                Live
              </span>
              <span className={aside(current === null)}>latest, can change</span>
            </button>}
            {options.map((o) => {
              const active = o.tag === current;
              return (
                <div key={o.tag} className="flex items-center gap-0.5">
                  <button type="button" role="option" aria-selected={active} onClick={() => choose(o.tag)} className={`${row(active)} min-w-0 flex-1`}>
                    <span className="flex items-center gap-2 font-medium">
                      <Check className={`w-3.5 h-3.5 ${active ? '' : 'invisible'}`} />
                      Release {o.label}
                    </span>
                    <span className={aside(active)}>
                      {o.retired ? 'retired' : o.published ? (o.date ? formatUpdateDate(o.date) : '') : 'not published'}
                    </span>
                  </button>
                  {/* what the release is: its page (notes, downloads, citation) */}
                  <Link
                    href={`/releases/${encodeURIComponent(o.tag)}`}
                    onClick={() => setOpen(false)}
                    aria-label={`About release ${o.label}`}
                    title={`About release ${o.label}`}
                    className="shrink-0 rounded-lg p-2 text-text-tertiary transition-colors hover:bg-card-hover hover:text-primary"
                  >
                    <Info className="h-3.5 w-3.5" />
                  </Link>
                </div>
              );
            })}
          </div>
          <Link
            href="/releases"
            onClick={() => setOpen(false)}
            className="block border-t border-border px-3.5 py-2 text-xs text-text-secondary hover:text-text-primary hover:bg-card-hover"
          >
            All releases
          </Link>
        </div>
      )}
    </div>
  );
}
