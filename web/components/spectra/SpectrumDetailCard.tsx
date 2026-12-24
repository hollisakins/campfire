'use client';

import React, { useState, useCallback } from 'react';
import { ChevronDown, ChevronRight, AlertCircle, Loader2, Download } from 'lucide-react';
import { DoNotUseControl } from './DoNotUseControl';
import { SpectrumDetails } from './SpectrumDetails';
import { SpectrumPlot } from './SpectrumPlot';
import { downloadSingleFile } from './DownloadButtons';
import { formatExposureTime } from './plotting-utils';
import { useAuth } from '@/lib/contexts/AuthContext';
import { useCatalogSource, useReadOnly } from '@/lib/sources/client';
import { useFileAvailability } from './release-files';
import { disperserLabel, type Spectrum } from '@/lib/types';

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
  /** After the do-not-use mark changed, with the object's review state. */
  onMarkSaved?: (needsReview: boolean | null) => void;
}

export const SpectrumDetailCard: React.FC<SpectrumDetailCardProps> = ({
  spectrum,
  targetName,
  expanded,
  onToggle,
  color,
  objectRedshift,
  cardId,
  onMarkSaved,
}) => {
  const { user, userProfile } = useAuth();
  // Release browsing: read-only; the plot and the download exist only for
  // the members whose archived copies the release holds (P6c-2).
  const source = useCatalogSource();
  const readOnly = useReadOnly();
  const files = useFileAvailability(spectrum.fits_path);
  const canEdit = !!(user && userProfile?.can_inspect) && !readOnly;

  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);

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

  return (
    <div
      id={cardId}
      className="border border-border rounded-lg overflow-hidden bg-card"
    >
      {/* Header row, always visible: the summary (a click expands it), then
          the do-not-use mark, the reduction details and the FITS file. */}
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
          <DoNotUseControl spectrumId={spectrum.spectrum_id} mark={spectrum} canEdit={canEdit} onSaved={onMarkSaved} />
          <SpectrumDetails spectrum={spectrum} />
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

      {downloadError && (
        <div className="px-4 py-1.5 bg-red-50 dark:bg-red-950/40 border-t border-red-200 dark:border-red-900 flex items-center gap-2 text-xs text-red-800 dark:text-red-300">
          <AlertCircle className="w-3.5 h-3.5 flex-shrink-0" />
          {downloadError}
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
