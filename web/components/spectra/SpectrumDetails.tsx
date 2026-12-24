'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Info } from 'lucide-react';
import { Popover, isInsidePopover } from '@/components/ui/Popover';
import { formatExposureTime } from './plotting-utils';
import type { Spectrum, CombinedExposure } from '@/lib/types';

const microns = (a: number | null | undefined, b: number | null | undefined): string | null =>
  a != null && b != null ? `${a.toFixed(3)}–${b.toFixed(3)} µm` : null;

function Row({ label, title, children }: { label: string; title?: string; children: React.ReactNode }) {
  return (
    <>
      <dt className="text-text-secondary">{label}</dt>
      <dd className="select-all font-mono text-text-primary" title={title}>{children}</dd>
    </>
  );
}

function ExposureTable({ exposures }: { exposures: CombinedExposure[] }) {
  return (
    <table className="mt-3 w-full border-t border-border">
      <thead>
        <tr className="text-left text-text-secondary">
          <th className="pb-1 pr-4 pt-2 font-normal">Exposure</th>
          <th className="pb-1 pr-4 pt-2 text-right font-normal">Time</th>
          <th className="pb-1 pr-4 pt-2 font-normal" title="Exposure numbers subtracted as background">Background</th>
          <th className="pb-1 pt-2 font-normal" title="Shutters of the slitlet masked as stuck closed, numbered from 1">Stuck shutters</th>
        </tr>
      </thead>
      <tbody className="font-mono text-text-primary">
        {exposures.map((e) => (
          <tr key={e.name}>
            <td className="py-0.5 pr-4">{e.name}</td>
            <td className="py-0.5 pr-4 text-right">{formatExposureTime(e.exptime)}</td>
            <td className="whitespace-nowrap py-0.5 pr-4">
              {e.bkg === null ? '—' : e.bkg.length === 0 ? 'excluded' : e.bkg.join(', ')}
              {e.bkg_override && <span className="ml-1.5 font-sans text-warning">override</span>}
            </td>
            <td className="py-0.5">{e.stuck.length === 0 ? '—' : <span className="text-warning">{e.stuck.join(', ')}</span>}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** How a spectrum was made: its file, wavelength range, extraction and exposures. */
export const SpectrumDetailsList: React.FC<{ spectrum: Spectrum }> = ({ spectrum }) => {
  const range = microns(spectrum.wave_min, spectrum.wave_max);
  const gap = microns(spectrum.gap_min, spectrum.gap_max);
  const exposures = spectrum.exposures ?? [];
  return (
    <>
      <dl className="grid grid-cols-[auto_1fr] items-baseline gap-x-4 gap-y-1.5">
        <Row label="File" title={spectrum.fits_path}>{spectrum.fits_path.split('/').pop()}</Row>
        <Row label="cfpipe">{spectrum.cfpipe_version || '—'}</Row>
        {range && <Row label="Wavelength">{range}</Row>}
        {gap && <Row label="Detector gap">{gap}</Row>}
        {spectrum.extraction && <Row label="Extraction">{spectrum.extraction}</Row>}
        {/* a release keeps the summary, not the exposures */}
        {exposures.length === 0 && spectrum.has_stuck_shutter && <Row label="Stuck shutter">yes</Row>}
        {exposures.length === 0 && spectrum.has_bkg_override && <Row label="Background override">yes</Row>}
      </dl>
      {exposures.length > 0 && <ExposureTable exposures={exposures} />}
    </>
  );
};

/** The details behind an info button. */
export const SpectrumDetails: React.FC<{ spectrum: Spectrum }> = ({ spectrum }) => {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const close = useCallback(() => setOpen(false), []);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => { if (!isInsidePopover(e.target, ref.current)) setOpen(false); };
    document.addEventListener('pointerdown', onDown);
    return () => document.removeEventListener('pointerdown', onDown);
  }, [open]);

  return (
    <div ref={ref} className="relative inline-flex">
      <button
        type="button"
        title="File and reduction"
        aria-label="File and reduction"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className={`inline-flex h-7 w-7 items-center justify-center rounded transition-colors hover:text-text-primary ${open ? 'bg-card-hover text-text-primary' : 'text-text-secondary'}`}
      >
        <Info className="h-4 w-4" />
      </button>
      {open && (
        <Popover anchorRef={ref} open={open} onClose={close} align="end" className="max-w-[calc(100vw-1rem)] rounded-lg border border-border bg-card px-3.5 py-3 text-xs shadow-lg">
          <SpectrumDetailsList spectrum={spectrum} />
        </Popover>
      )}
    </div>
  );
};
