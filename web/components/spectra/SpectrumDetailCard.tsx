'use client';

import React, { useState, useCallback, useEffect, useRef } from 'react';
import { ChevronDown, ChevronRight, AlertCircle, Loader2, Download, Info } from 'lucide-react';
import { Popover, isInsidePopover } from '@/components/ui/Popover';
import { FilterChip, type FilterOption } from '@/components/ui/FilterChip';
import { SpectrumPlot } from './SpectrumPlot';
import { downloadSingleFile } from './DownloadButtons';
import { formatExposureTime } from './plotting-utils';
import { DQ_FLAGS, decodeBitmask, encodeBitmask } from '@/lib/flags';
import { useAuth } from '@/lib/contexts/AuthContext';
import { useCatalogSource, useReadOnly } from '@/lib/sources/client';
import { useFileAvailability } from './release-files';
import { disperserLabel, type Spectrum } from '@/lib/types';

const DQ_OPTIONS: FilterOption[] = DQ_FLAGS.map(f => ({
  value: f.value,
  label: f.label,
  icon: f.icon,
  color: f.color,
}));

interface SpectrumDetailCardProps {
  spectrum: Spectrum;
  targetName: string;
  expanded: boolean;
  onToggle: () => void;
  /** Color dot keyed to member target (sidebar palette). */
  color?: string;
  /** Object-level redshift used to overlay emission lines on the spectrum. */
  objectRedshift: number | null;
  /** Cycles through inspection-mode shortcuts; safe to leave undefined. */
  cardId?: string;
}

export const SpectrumDetailCard: React.FC<SpectrumDetailCardProps> = ({
  spectrum,
  targetName,
  expanded,
  onToggle,
  color,
  objectRedshift,
  cardId,
}) => {
  const { user, userProfile } = useAuth();
  // Release browsing: read-only; the plot and the download exist only for
  // the members whose archived copies the release holds (P6c-2).
  const source = useCatalogSource();
  const readOnly = useReadOnly();
  const files = useFileAvailability(spectrum.fits_path);
  const canEdit = !!(user && userProfile?.can_inspect) && !readOnly;

  // Local DQ bitmask: optimistic state mirrors the server, snapped back on failure.
  const [dqBitmask, setDqBitmask] = useState<number>(spectrum.dq_flags ?? 0);
  const [dqSaving, setDqSaving] = useState(false);
  const [dqError, setDqError] = useState<string | null>(null);
  const inflight = useRef<AbortController | null>(null);

  const [downloading, setDownloading] = useState(false);
  const [infoOpen, setInfoOpen] = useState(false);
  const infoRef = useRef<HTMLDivElement>(null);
  const closeInfo = useCallback(() => setInfoOpen(false), []);
  useEffect(() => {
    if (!infoOpen) return;
    const onDown = (e: PointerEvent) => { if (!isInsidePopover(e.target, infoRef.current)) setInfoOpen(false); };
    document.addEventListener('pointerdown', onDown);
    return () => document.removeEventListener('pointerdown', onDown);
  }, [infoOpen]);
  const [downloadError, setDownloadError] = useState<string | null>(null);

  const handleDqChange = useCallback(async (next: (string | number)[]) => {
    if (!canEdit) return;
    const nextMask = encodeBitmask(next);
    const prevMask = dqBitmask;
    setDqBitmask(nextMask);
    setDqError(null);
    setDqSaving(true);

    inflight.current?.abort();
    const ctl = new AbortController();
    inflight.current = ctl;

    try {
      const res = await fetch(`/api/spectra/${spectrum.spectrum_id}/dq`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ dq_flags: nextMask }),
        signal: ctl.signal,
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.error || `Failed to save DQ flags (${res.status})`);
      }
    } catch (err) {
      if ((err as Error).name === 'AbortError') return;
      setDqBitmask(prevMask);
      setDqError(err instanceof Error ? err.message : 'Failed to save DQ flags');
    } finally {
      if (inflight.current === ctl) {
        setDqSaving(false);
        inflight.current = null;
      }
    }
  }, [canEdit, dqBitmask, spectrum.spectrum_id]);

  const handleDownload = useCallback(async () => {
    setDownloading(true);
    setDownloadError(null);
    try {
      await downloadSingleFile(spectrum.fits_path, source);
    } catch (err) {
      setDownloadError(err instanceof Error ? err.message : 'Download failed');
    } finally {
      setDownloading(false);
    }
  }, [spectrum.fits_path, source]);

  const dqSelected = decodeBitmask(dqBitmask, DQ_FLAGS);

  return (
    <div
      id={cardId}
      className="border border-border rounded-lg overflow-hidden bg-card"
    >
      {/* Header row, always visible: the summary (a click expands it), then
          the spectrum's own actions: DQ flags, provenance, the FITS file. */}
      <div className="flex items-center gap-2 pr-3 transition-colors hover:bg-card-hover">
        <button
          onClick={onToggle}
          className="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 gap-y-2 py-3 pl-4 pr-1 text-left"
          aria-expanded={expanded}
        >
          <span className="flex items-center gap-2 text-text-primary">
            {expanded ? (
              <ChevronDown className="w-4 h-4 text-text-secondary" />
            ) : (
              <ChevronRight className="w-4 h-4 text-text-secondary" />
            )}
            <span
              className="inline-block w-2.5 h-2.5 rounded-full flex-shrink-0"
              style={{ backgroundColor: color ?? '#94a3b8' }}
            />
            <span className="text-sm font-mono font-semibold tracking-tight">
              {disperserLabel(spectrum.grating, spectrum.filter)}
            </span>
          </span>

          <span className="text-sm font-mono text-text-primary">
            {targetName}
          </span>

          <div className="flex items-center gap-3 text-sm text-text-secondary ml-auto">
            <span>
              <span className="opacity-70">z=</span>
              <span className="font-mono text-text-primary">
                {spectrum.redshift_auto != null ? spectrum.redshift_auto.toFixed(4) : '—'}
              </span>
            </span>
            <span>
              <span className="opacity-70">S/N=</span>
              <span className="font-mono text-text-primary">
                {spectrum.signal_to_noise != null ? spectrum.signal_to_noise.toFixed(1) : '—'}
              </span>
            </span>
            <span>
              <span className="opacity-70">t=</span>
              <span className="font-mono text-text-primary">
                {formatExposureTime(spectrum.exposure_time)}
              </span>
            </span>
          </div>
        </button>

        <span className="h-5 w-px shrink-0 bg-border-strong" aria-hidden />
        <div className="flex shrink-0 items-center gap-0.5">
          <span className="mr-1 flex items-center gap-1">
            <FilterChip
              label="DQ"
              size="sm"
              options={DQ_OPTIONS}
              selected={dqSelected}
              onChange={handleDqChange}
              disabled={!canEdit || dqSaving}
            />
            {dqSaving && <Loader2 className="w-3.5 h-3.5 animate-spin text-text-secondary" />}
          </span>
          <div ref={infoRef} className="relative">
            <button
              type="button"
              title="File and pipeline"
              aria-label="File and pipeline"
              aria-expanded={infoOpen}
              onClick={() => setInfoOpen((o) => !o)}
              className={`inline-flex h-7 w-7 items-center justify-center rounded transition-colors hover:text-text-primary ${infoOpen ? 'bg-card-hover text-text-primary' : 'text-text-secondary'}`}
            >
              <Info className="w-4 h-4" />
            </button>
            {infoOpen && (
              <Popover anchorRef={infoRef} open={infoOpen} onClose={closeInfo} align="end" className="rounded-lg border border-border bg-card px-3.5 py-3 text-xs shadow-lg">
                <dl className="grid grid-cols-[auto_1fr] items-baseline gap-x-4 gap-y-1.5">
                  <dt className="text-text-secondary">File</dt>
                  <dd className="select-all font-mono text-text-primary" title={spectrum.fits_path}>{spectrum.fits_path.split('/').pop()}</dd>
                  <dt className="text-text-secondary">cfpipe</dt>
                  <dd className="font-mono text-text-primary">{spectrum.cfpipe_version || '—'}</dd>
                </dl>
              </Popover>
            )}
          </div>
          {files.download && (
            <button
              type="button"
              onClick={handleDownload}
              disabled={downloading}
              title="Download FITS"
              aria-label="Download FITS"
              className="inline-flex h-7 w-7 items-center justify-center rounded text-text-secondary transition-colors hover:text-text-primary disabled:opacity-50"
            >
              {downloading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Download className="w-4 h-4" />}
            </button>
          )}
        </div>
      </div>

      {(dqError || downloadError) && (
        <div className="px-4 py-1.5 bg-red-50 dark:bg-red-950/40 border-t border-red-200 dark:border-red-900 flex items-center gap-2 text-xs text-red-800 dark:text-red-300">
          <AlertCircle className="w-3.5 h-3.5 flex-shrink-0" />
          {dqError || downloadError}
        </div>
      )}

      {/* Expandable body — single border-t separator, no nested card. */}
      {expanded && (
        <div className="border-t border-border">
          {files.plot && (
            <SpectrumPlot
              bare
              fitsPath={spectrum.fits_path}
              grating={spectrum.grating}
              spectrumId={spectrum.spectrum_id}
              initialRedshift={objectRedshift}
            />
          )}
        </div>
      )}
    </div>
  );
};
