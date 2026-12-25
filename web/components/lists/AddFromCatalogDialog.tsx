'use client';

/**
 * Add to a tag the objects that match a catalog of the user's own (issue
 * #468): paste it or choose a text file, match by position, uncheck what
 * should not go in. The catalog itself is not kept.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { Loader2, X } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { addObjectsToOwnList } from '@/lib/actions/lists';
import type { ObjectMatchRequest, ObjectMatchResponse } from '@/app/api/objects/match/route';
import {
  DEFAULT_MATCH_RADIUS_ARCSEC,
  MAX_MATCH_RADIUS_ARCSEC,
  medianOffset,
  parseCatalog,
  resolveMatches,
  type CatalogRow,
  type ObjectMatch,
} from '@/lib/catalog-match';

interface AddFromCatalogDialogProps {
  list: { id: number; slug: string };
  onClose: () => void;
  /** Objects were added; the dialog may still be open. */
  onAdded: () => void;
}

interface Result {
  rows: CatalogRow[];
  skipped: number[];
  matches: ObjectMatch[];
  /** Sources with at least one object in the radius. */
  matched: number;
  radius: number;
}

const PLACEHOLDER = 'id, RA, Dec\n101, 150.11632, 2.20583\n102, 10:00:31.20, +02:14:05.1';
const MAX_FILE_BYTES = 50 * 1024 * 1024;
const NAMES_PER_CALL = 1000;
/** Table lines drawn at first, and per "Show more": the doubtful ones come first. */
const LINES_PER_STEP = 500;

const signed = (arcsec: number) => `${arcsec < 0 ? '−' : '+'}${Math.abs(arcsec).toFixed(2)}″`;
const plural = (n: number, noun: string) => `${n.toLocaleString('en-US')} ${noun}${n === 1 ? '' : 's'}`;

/** Unclear matches first, each source's together; then the widest; then what is tagged already. */
function inReviewOrder(a: ObjectMatch, b: ObjectMatch): number {
  if (a.tagged !== b.tagged) return a.tagged ? 1 : -1;
  if (a.clear !== b.clear) return a.clear ? 1 : -1;
  if (!a.clear) return a.row - b.row || a.separation - b.separation;
  return b.separation - a.separation;
}

async function match(rows: CatalogRow[], radius: number, list: number): Promise<ObjectMatchResponse> {
  const request: ObjectMatchRequest = { ra: rows.map((r) => r.ra), dec: rows.map((r) => r.dec), radius, list };
  const res = await fetch('/api/objects/match', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request),
  });
  const body = await res.json().catch(() => null);
  if (!res.ok || !body) throw new Error(body?.error ?? `Request failed (${res.status})`);
  return body as ObjectMatchResponse;
}

export function AddFromCatalogDialog({ list, onClose, onAdded }: AddFromCatalogDialogProps) {
  const [text, setText] = useState('');
  const [file, setFile] = useState<{ name: string; text: string } | null>(null);
  const [radius, setRadius] = useState(String(DEFAULT_MATCH_RADIUS_ARCSEC));
  const [result, setResult] = useState<Result | null>(null);
  const [checked, setChecked] = useState<ReadonlySet<string>>(new Set());
  const [busy, setBusy] = useState<'matching' | 'adding' | null>(null);
  const [lines, setLines] = useState(LINES_PER_STEP);
  const [error, setError] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape' && !busy) onClose(); };
    document.addEventListener('keydown', onKey);
    document.body.style.overflow = 'hidden';
    return () => {
      document.removeEventListener('keydown', onKey);
      document.body.style.overflow = '';
    };
  }, [onClose, busy]);

  /** The matches belong to the input they were made from. */
  const inputChanged = () => { setResult(null); setError(null); };

  const chooseFile = async (chosen: File | undefined) => {
    if (!chosen) return;
    inputChanged();
    if (chosen.size > MAX_FILE_BYTES) { setError('This file is larger than 50 MB.'); return; }
    try {
      setFile({ name: chosen.name, text: await chosen.text() });
    } catch {
      setError('This file could not be read.');
    }
  };

  const handleMatch = async () => {
    inputChanged();
    const r = Number(radius);
    if (!(r > 0 && r <= MAX_MATCH_RADIUS_ARCSEC)) {
      setError(`The radius must be between 0 and ${MAX_MATCH_RADIUS_ARCSEC}″.`);
      return;
    }
    const catalog = parseCatalog(file?.text ?? text);
    if ('error' in catalog) { setError(catalog.error); return; }
    setBusy('matching');
    try {
      const pairs = (await match(catalog.rows, r, list.id)).matches;
      const matches = resolveMatches(pairs).sort(inReviewOrder);
      setResult({ ...catalog, matches, matched: new Set(pairs.map((p) => p.row)).size, radius: r });
      setChecked(new Set(matches.filter((m) => m.clear && !m.tagged).map((m) => m.object_name)));
      setLines(LINES_PER_STEP);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The catalog could not be matched.');
    } finally {
      setBusy(null);
    }
  };

  const handleAdd = async () => {
    const names = [...checked];
    setBusy('adding');
    setError(null);
    let added = 0;
    const refused: string[] = [];
    let failure: string | undefined;
    try {
      for (let i = 0; i < names.length && !failure; i += NAMES_PER_CALL) {
        const res = await addObjectsToOwnList(list.slug, names.slice(i, i + NAMES_PER_CALL));
        added += res.added;
        refused.push(...res.refused);
        failure = res.error;
      }
    } catch {
      failure = 'The objects could not be added to this tag';
    }
    setBusy(null);
    if (added > 0) onAdded();
    if (!failure && refused.length === 0) { onClose(); return; }
    setError([
      failure && `${failure}.`,
      added > 0 && `${plural(added, 'object')} added.`,
      refused.length > 0 && `Not added: ${refused.join(', ')}.`,
    ].filter(Boolean).join(' '));
  };

  const open = useMemo(() => result?.matches.filter((m) => !m.tagged) ?? [], [result]);
  const toggle = (name: string) => setChecked((prev) => {
    const next = new Set(prev);
    if (!next.delete(name)) next.add(name);
    return next;
  });

  const field = 'rounded-lg border border-border bg-background text-text-primary focus:outline-none focus:ring-2 focus:ring-primary';

  return (
    <div className="fixed inset-0 z-[10000]">
      <div className="absolute inset-0 bg-slate-900/60 dark:bg-black/70" />
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Add from a catalog"
        className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 w-[min(640px,94vw)] max-h-[88vh] flex flex-col bg-background border border-border rounded-2xl shadow-2xl overflow-hidden"
      >
        <div className="flex items-center justify-between px-5 py-3 border-b border-border bg-surface-2">
          <h2 className="text-base font-semibold text-text-primary">Add from a catalog</h2>
          <button
            type="button"
            onClick={onClose}
            disabled={!!busy}
            className="p-2 rounded-lg text-text-secondary hover:bg-card-hover hover:text-text-primary transition-colors"
            aria-label="Close"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-5 py-4 space-y-3">
          {file ? (
            <div className="flex items-center justify-between rounded-lg border border-border bg-card px-3 py-2 text-sm text-text-primary">
              <span className="truncate">{file.name}</span>
              <button
                type="button"
                onClick={() => { setFile(null); inputChanged(); }}
                disabled={!!busy}
                className="p-2 -my-1 rounded text-text-secondary hover:text-text-primary"
                aria-label="Remove file"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          ) : (
            <textarea
              autoFocus
              value={text}
              onChange={(e) => { setText(e.target.value); inputChanged(); }}
              disabled={!!busy}
              placeholder={PLACEHOLDER}
              aria-label="Catalog"
              rows={5}
              spellCheck={false}
              className={`${field} w-full px-3 py-2 font-mono text-xs placeholder:text-text-tertiary`}
            />
          )}

          <div className="flex flex-wrap items-center gap-3">
            <input
              ref={fileInput}
              type="file"
              accept=".csv,.tsv,.txt,.dat,.cat,.ascii,text/*"
              className="hidden"
              onChange={(e) => { void chooseFile(e.target.files?.[0]); e.target.value = ''; }}
            />
            <Button variant="secondary" size="sm" onClick={() => fileInput.current?.click()} disabled={!!busy}>
              Choose file
            </Button>
            <span className="flex-1" />
            <label className="inline-flex items-center gap-2 text-sm text-text-secondary">
              Radius
              <input
                type="number"
                min={0.1}
                max={MAX_MATCH_RADIUS_ARCSEC}
                step={0.1}
                value={radius}
                onChange={(e) => { setRadius(e.target.value); inputChanged(); }}
                disabled={!!busy}
                className={`${field} w-20 px-2 py-1.5 text-sm`}
              />
              ″
            </label>
            <Button size="sm" onClick={handleMatch} disabled={!!busy || !(file || text.trim())}>
              {busy === 'matching' && <Loader2 className="w-4 h-4 mr-1.5 animate-spin" />}
              Match
            </Button>
          </div>

          {result && <Summary result={result} />}

          {result && result.matches.length > 0 && (
            <div className="rounded-lg border border-border overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="bg-table-header border-b border-border text-text-secondary">
                    <th className="w-10 px-3 py-2 text-left">
                      <input
                        type="checkbox"
                        className="w-4 h-4 accent-primary align-middle"
                        aria-label="Select all"
                        checked={open.length > 0 && open.every((m) => checked.has(m.object_name))}
                        disabled={!!busy || open.length === 0}
                        onChange={(e) => setChecked(new Set(e.target.checked ? open.map((m) => m.object_name) : []))}
                      />
                    </th>
                    <th className="px-3 py-2 text-left font-medium">Source</th>
                    <th className="px-3 py-2 text-left font-medium">Object</th>
                    <th className="px-3 py-2 text-right font-medium">Separation</th>
                    <th className="px-3 py-2" />
                  </tr>
                </thead>
                <tbody>
                  {result.matches.slice(0, lines).map((m) => (
                    <tr key={m.object_name} className="border-b border-border last:border-0">
                      <td className="px-3 py-1.5">
                        <input
                          type="checkbox"
                          className="w-4 h-4 accent-primary align-middle"
                          aria-label={`Add ${m.object_name}`}
                          checked={m.tagged || checked.has(m.object_name)}
                          disabled={!!busy || m.tagged}
                          onChange={() => toggle(m.object_name)}
                        />
                      </td>
                      <td className="px-3 py-1.5 text-text-primary">{result.rows[m.row].id}</td>
                      <td className="px-3 py-1.5">
                        <a
                          href={`/nirspec/objects/${encodeURIComponent(m.object_name)}`}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="font-mono text-xs text-primary hover:underline"
                        >
                          {m.object_name}
                        </a>
                      </td>
                      <td className="px-3 py-1.5 text-right font-mono text-xs text-text-primary">
                        {m.separation.toFixed(2)}″
                      </td>
                      <td className="px-3 py-1.5 text-xs whitespace-nowrap">
                        {m.tagged ? (
                          <span className="text-text-tertiary">Already tagged</span>
                        ) : !m.clear && (
                          <span
                            className="text-amber-700 dark:text-amber-400"
                            title="This source lies near more than one object"
                          >
                            Ambiguous
                          </span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {result.matches.length > lines && (
                <button
                  type="button"
                  onClick={() => setLines(lines + LINES_PER_STEP)}
                  className="w-full px-3 py-2 text-left text-sm text-text-secondary border-t border-border hover:bg-card-hover hover:text-text-primary transition-colors"
                >
                  Show more ({(result.matches.length - lines).toLocaleString('en-US')})
                </button>
              )}
            </div>
          )}

          {error && <p role="alert" className="text-sm text-red-600 dark:text-red-400">{error}</p>}
        </div>

        {result && open.length > 0 && (
          <div className="flex justify-end px-5 py-3 border-t border-border bg-card">
            <Button size="sm" onClick={handleAdd} disabled={!!busy || checked.size === 0}>
              {busy === 'adding' && <Loader2 className="w-4 h-4 mr-1.5 animate-spin" />}
              Add {plural(checked.size, 'object')}
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}

function Summary({ result }: { result: Result }) {
  const { rows, skipped, matches, matched, radius } = result;
  const offset = medianOffset(rows, matches);
  return (
    <div className="text-sm text-text-secondary">
      <p>
        {matched === 0
          ? `None of ${plural(rows.length, 'source')} within ${radius}″ of an object. The first was read as RA ${rows[0].ra.toFixed(5)}, Dec ${rows[0].dec.toFixed(5)}.`
          : `${matched.toLocaleString('en-US')} of ${plural(rows.length, 'source')} matched`}
        {offset && (
          <span title="Median of object minus source">
            {' · '}offset {signed(offset.ra)} RA, {signed(offset.dec)} Dec
          </span>
        )}
      </p>
      {skipped.length > 0 && (
        <p>
          No position in {plural(skipped.length, 'line')}: {skipped.slice(0, 5).join(', ')}{skipped.length > 5 && ', …'}
        </p>
      )}
    </div>
  );
}
