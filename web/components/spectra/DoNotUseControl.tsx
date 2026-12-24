'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Ban } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { Popover, isInsidePopover } from '@/components/ui/Popover';
import type { SpectrumMark } from '@/lib/types';
import type { MarkResponse } from '@/app/api/spectra/[id]/mark/route';

const LABEL = 'Do not use';
const MEANING = 'Do not use for measurements';

/** The mark as text, for the places that only show it. */
export const DoNotUseBadge: React.FC<{ note?: string | null }> = ({ note }) => (
  <span
    title={note ?? MEANING}
    className="inline-flex items-center gap-1 whitespace-nowrap rounded-full border border-current px-2 py-0.5 text-[11px] font-medium text-danger"
  >
    <Ban className="h-3 w-3" aria-hidden />
    {LABEL}
  </span>
);

interface DoNotUseControlProps {
  spectrumId: number;
  /** The mark as served. A refetched object (a new identity) replaces what was saved here. */
  mark: SpectrumMark;
  canEdit: boolean;
  /** Icon only. */
  compact?: boolean;
  /** After a save, with the object's review state (null when unknown). */
  onSaved?: (needsReview: boolean | null) => void;
}

/**
 * A spectrum's do-not-use mark: shown to everyone when it is set, with its
 * note, author and date behind a click; set, edited and removed by inspectors.
 */
export const DoNotUseControl: React.FC<DoNotUseControlProps> = ({ spectrumId, mark: served, canEdit, compact = false, onSaved }) => {
  const [saved, setSaved] = useState<{ base: SpectrumMark; mark: SpectrumMark } | null>(null);
  const mark = saved?.base === served ? saved.mark : served;
  const marked = mark.do_not_use === true;

  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLSpanElement>(null);
  const close = useCallback(() => setOpen(false), []);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => { if (!isInsidePopover(e.target, ref.current)) setOpen(false); };
    document.addEventListener('pointerdown', onDown);
    return () => document.removeEventListener('pointerdown', onDown);
  }, [open]);

  if (!marked && !canEdit) return null;

  return (
    <span ref={ref} className="inline-flex">
      <button
        type="button"
        aria-expanded={open}
        aria-label={marked ? LABEL : 'Mark as do not use'}
        title={marked ? (mark.do_not_use_note ?? MEANING) : 'Mark as do not use'}
        onClick={() => setOpen((o) => !o)}
        className={
          marked && !compact
            ? 'inline-flex h-7 items-center gap-1 whitespace-nowrap rounded-full border border-current px-2.5 text-xs font-medium text-danger transition-colors hover:bg-card-hover'
            : `inline-flex h-7 w-7 items-center justify-center rounded transition-colors ${marked ? 'text-danger' : `hover:text-text-primary ${open ? 'bg-card-hover text-text-primary' : 'text-text-secondary'}`}`
        }
      >
        <Ban className={marked && !compact ? 'h-3.5 w-3.5' : 'h-4 w-4'} aria-hidden />
        {marked && !compact && LABEL}
      </button>
      {open && (
        <Popover anchorRef={ref} open={open} onClose={close} align="end" className="w-72 rounded-lg border border-border bg-card px-3.5 py-3 text-xs shadow-lg">
          <p className="font-medium text-text-primary">{MEANING}</p>
          {marked && <MarkDetails mark={mark} hideNote={canEdit} />}
          {canEdit && (
            <MarkForm
              spectrumId={spectrumId}
              mark={mark}
              onSaved={(res) => {
                setSaved({ base: served, mark: res.mark });
                setOpen(false);
                onSaved?.(res.needs_review);
              }}
            />
          )}
        </Popover>
      )}
    </span>
  );
};

function MarkDetails({ mark, hideNote }: { mark: SpectrumMark; hideNote: boolean }) {
  const date = mark.do_not_use_at
    ? new Date(mark.do_not_use_at).toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric' })
    : null;
  const who = [mark.do_not_use_by, date].filter(Boolean).join(' · ');
  return (
    <>
      {mark.do_not_use_note && !hideNote && <p className="mt-1.5 whitespace-pre-wrap break-words text-text-primary">{mark.do_not_use_note}</p>}
      {who && <p className="mt-1.5 text-text-secondary">{who}</p>}
      {mark.do_not_use_changed && <p className="mt-1.5 text-warning">Reprocessed since</p>}
    </>
  );
}

function MarkForm({ spectrumId, mark, onSaved }: { spectrumId: number; mark: SpectrumMark; onSaved: (res: MarkResponse) => void }) {
  const marked = mark.do_not_use === true;
  const [note, setNote] = useState(mark.do_not_use_note ?? '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const unchanged = marked && !mark.do_not_use_changed && note.trim() === (mark.do_not_use_note ?? '');

  const save = async (doNotUse: boolean) => {
    setSaving(true);
    setError(null);
    try {
      const res = await fetch(`/api/spectra/${spectrumId}/mark`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(doNotUse ? { do_not_use: true, note } : { do_not_use: false }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) throw new Error(data?.error);
      onSaved(data as MarkResponse);
    } catch (err) {
      setError((err instanceof Error && err.message) || 'Not saved');
      setSaving(false);
    }
  };

  return (
    <form className="mt-2.5" onSubmit={(e) => { e.preventDefault(); save(true); }}>
      <textarea
        value={note}
        onChange={(e) => setNote(e.target.value)}
        maxLength={1000}
        rows={2}
        aria-label="Note"
        placeholder="Note (optional)"
        disabled={saving}
        className="w-full resize-none rounded-md border border-border-strong bg-background px-2.5 py-1.5 text-xs text-text-primary placeholder:text-text-tertiary focus:border-transparent focus:outline-none focus:ring-2 focus:ring-primary"
      />
      {error && <p role="alert" className="mt-1.5 text-danger">{error}</p>}
      <div className="mt-2 flex justify-end gap-2">
        {marked && <Button type="button" variant="ghost" size="sm" disabled={saving} onClick={() => save(false)}>Remove</Button>}
        <Button type="submit" size="sm" disabled={saving || unchanged}>
          {!marked ? 'Mark' : mark.do_not_use_changed ? 'Keep' : 'Save'}
        </Button>
      </div>
    </form>
  );
}
