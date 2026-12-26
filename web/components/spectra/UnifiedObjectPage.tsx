'use client';

import React, { Suspense, use, useState, useMemo, useCallback, useRef, useEffect } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import type { ObjectHeader, ObjectMemberTarget, ObjectPhotometry, Spectrum } from '@/lib/types';
import { MEMBER_COLORS, GRATINGS, disperserLabel } from '@/lib/types';
import { useInspectionState, type InspectionInitialData } from '@/lib/hooks/useInspectionState';
import { MetricCards } from '@/components/spectra/MetricCards';
import { DownloadButtons } from '@/components/spectra/DownloadButtons';
import { CopyLinkButton } from '@/components/spectra/CopyLinkButton';
import { CoordinateDisplay } from '@/components/spectra/CoordinateDisplay';
import { ShowOnMapLink } from '@/components/map/ShowOnMapLink';
import { FloatingInspectionPanel } from './FloatingInspectionPanel';
import { TileThumbnailWithToggle } from './TileThumbnailWithToggle';
import { ObjectSidebar } from './ObjectSidebar';
import { MultiSpectrumViewer, type SpectrumSource } from './MultiSpectrumViewer';
import { getSpectrumShade } from './plotting-utils';
import { SpectraDetailSection } from './SpectraDetailSection';
import { RedshiftFitSummary } from './RedshiftFitSummary';
import { EmissionLinesSection } from './EmissionLinesSection';
import { PhotometrySED } from './PhotometrySED';
import { ObjectComments } from './ObjectComments';
import { NearbyObjects } from './NearbyObjects';
import { StalenessBadge } from './StalenessBadge';
import { useAuth } from '@/lib/contexts/AuthContext';
import Link from 'next/link';
import { useCatalogLinks, useCatalogSource, useReadOnly } from '@/lib/sources/client';
import { ReleaseFilesProvider, type ReleaseFiles } from './release-files';

interface UnifiedObjectPageProps {
  object: ObjectHeader;
  /** Streamed behind a Suspense boundary (perf T2-E, #510): the server
   *  renders the header without waiting for it. Settles to null when the
   *  object has no photometry row; never rejects. */
  photometry: Promise<ObjectPhotometry | null>;
  /** Under a release (P6c-2): which member files the release holds
   *  archived. Null for the live catalog. */
  releaseFiles?: ReleaseFiles | null;
}

function buildInitialVisibility(members: ObjectMemberTarget[]): Record<number, boolean> {
  const v: Record<number, boolean> = {};
  for (const m of members) for (const s of m.spectra) v[s.spectrum_id] = true;
  return v;
}

export const UnifiedObjectPage: React.FC<UnifiedObjectPageProps> = ({ object, photometry, releaseFiles = null }) => {
  const { userProfile } = useAuth();
  // Release browsing (P6c-1/2): the page is read-only; its file-driven parts
  // show for the members whose archived copies the release holds.
  const source = useCatalogSource();
  const links = useCatalogLinks();
  const readOnly = useReadOnly();
  const plottable = useMemo(() => (readOnly ? new Set(releaseFiles?.plottable ?? []) : null), [readOnly, releaseFiles]);
  const downloadable = useMemo(() => (readOnly ? new Set(releaseFiles?.downloadable ?? []) : null), [readOnly, releaseFiles]);
  // The review state after a change made on this page: "Mark as reviewed" in
  // the StalenessBadge clears it, and a do-not-use mark can clear or keep it
  // (the server decides). Null until then, and again on object change (see the
  // navigation effect below).
  const [needsReviewNow, setNeedsReviewNow] = useState<boolean | null>(null);
  const handleMarkSaved = useCallback((needsReview: boolean | null) => {
    if (needsReview !== null) setNeedsReviewNow(needsReview);
  }, []);

  const colors = useMemo(() => {
    const c: Record<string, string> = {};
    object.member_targets.forEach((m, i) => {
      c[m.target_name] = MEMBER_COLORS[i % MEMBER_COLORS.length];
    });
    return c;
  }, [object.member_targets]);

  const programNames = useMemo(() => {
    const names: Record<string, string> = {};
    for (const m of object.member_targets) {
      if (!names[m.program_slug]) names[m.program_slug] = m.program_name;
    }
    return names;
  }, [object.member_targets]);

  // Per-spectrum visibility — drives both the comparison plot and Section 2 cards.
  // Target-level visibility (and shutter visibility) is derived: a target is "off" when
  // ALL of its child spectra are off, "on" when all are on, "partial" otherwise.
  const [spectrumVisibility, setSpectrumVisibility] = useState<Record<number, boolean>>(
    () => buildInitialVisibility(object.member_targets)
  );

  const handleSpectrumVisibility = useCallback((spectrumId: number, visible: boolean) => {
    setSpectrumVisibility(prev => ({ ...prev, [spectrumId]: visible }));
  }, []);

  const handleTargetVisibility = useCallback((targetName: string, visible: boolean) => {
    const member = object.member_targets.find(m => m.target_name === targetName);
    if (!member) return;
    setSpectrumVisibility(prev => {
      const next = { ...prev };
      for (const s of member.spectra) next[s.spectrum_id] = visible;
      return next;
    });
  }, [object.member_targets]);

  // Section 2 expansion state — all cards collapsed by default; user opens via
  // sidebar jump links, the card header, or the Expand-all toggle.
  const [expandedSpectra, setExpandedSpectra] = useState<Set<number>>(() => new Set());

  const handleToggleExpand = useCallback((spectrumId: number) => {
    setExpandedSpectra(prev => {
      const next = new Set(prev);
      if (next.has(spectrumId)) next.delete(spectrumId);
      else next.add(spectrumId);
      return next;
    });
  }, []);

  const handleExpandAll = useCallback(() => {
    const all = new Set<number>();
    for (const m of object.member_targets) for (const s of m.spectra) all.add(s.spectrum_id);
    setExpandedSpectra(all);
  }, [object.member_targets]);

  const handleCollapseAll = useCallback(() => {
    setExpandedSpectra(new Set());
  }, []);

  // Sidebar → Section 2: jump to (and auto-expand) a specific spectrum card.
  const handleJumpToSpectrum = useCallback((spectrumId: number) => {
    setExpandedSpectra(prev => {
      if (prev.has(spectrumId)) return prev;
      const next = new Set(prev);
      next.add(spectrumId);
      return next;
    });
    // Wait a tick so the freshly-expanded card has a height before scrolling.
    requestAnimationFrame(() => {
      const el = document.getElementById(`spec-card-${spectrumId}`);
      el?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  }, []);

  // Deep-link from the spectra table: ?spectrum=<spectrum_name> auto-opens that
  // card on first paint. Fires once per (object, spectrum_name) pair.
  const searchParams = useSearchParams();
  const spectrumParam = searchParams?.get('spectrum') ?? null;
  const jumpedRef = useRef<string | null>(null);
  useEffect(() => {
    if (!spectrumParam) return;
    const key = `${object.object_id}:${spectrumParam}`;
    if (jumpedRef.current === key) return;
    const match = object.member_targets
      .flatMap(m => m.spectra)
      .find(s => s.spectrum_name === spectrumParam);
    if (!match) return;
    jumpedRef.current = key;
    handleJumpToSpectrum(match.spectrum_id);
  }, [spectrumParam, object.object_id, object.member_targets, handleJumpToSpectrum]);

  // Section 1 filter pills.
  const sortedGratings = useMemo(() =>
    GRATINGS.filter(g => object.gratings.includes(g)),
    [object.gratings]
  );
  const [selectedGrating, setSelectedGrating] = useState<string | null>(null);
  const [selectedProgram, setSelectedProgram] = useState<string | null>(null);

  const filteredMembers = useMemo(() =>
    selectedProgram
      ? object.member_targets.filter(m => m.program_slug === selectedProgram)
      : object.member_targets,
    [object.member_targets, selectedProgram]
  );

  // MultiSpectrumViewer source list. Hidden spectra are passed with
  // visible: false (not dropped): the viewer keeps them loaded and in the
  // y-range so toggling a checkbox doesn't rescale the plot. Each spectrum
  // trace uses the same shade as its sidebar checkbox so the sidebar doubles
  // as a legend. Index is the spectrum's position in the member's FULL list
  // (not the filtered list) so a grating filter doesn't reshuffle shades.
  const sources: SpectrumSource[] = useMemo(() =>
    filteredMembers.flatMap(m =>
      m.spectra
        .map((s, i) => ({ s, i }))
        .filter(({ s }) => !selectedGrating || s.grating === selectedGrating)
        .filter(({ s }) => !plottable || plottable.has(s.fits_path))
        .map(({ s, i }) => ({
          fitsPath: s.fits_path,
          // a selected grating goes unsaid unless the filter is the less usual one
          label: selectedGrating && disperserLabel(s.grating, s.filter) === s.grating
            ? m.target_name
            : `${m.target_name} (${disperserLabel(s.grating, s.filter)})`,
          color: getSpectrumShade(colors[m.target_name], i),
          visible: spectrumVisibility[s.spectrum_id] ?? true,
        }))
    ),
    [filteredMembers, spectrumVisibility, selectedGrating, colors, plottable]
  );

  // Section 3 — flat list of all member spectra for object-level redshift fit summary.
  // Each spectrum is annotated with its parent member's observation so the summary
  // table can show which obs each fit came from.
  const allMemberSpectra: (Spectrum & { observation: string })[] = useMemo(
    () =>
      object.member_targets.flatMap(m =>
        m.spectra.map(s => ({ ...s, observation: m.observation }))
      ),
    [object.member_targets]
  );
  // The release's archived FITS of this object (every spectrum, live).
  const downloadableSpectra = useMemo(
    () => (downloadable ? allMemberSpectra.filter(s => downloadable.has(s.fits_path)) : allMemberSpectra),
    [allMemberSpectra, downloadable]
  );
  const anyPlottable = plottable ? plottable.size > 0 : true;

  // Section 6 — exclude object's own member targets from nearby search.
  const excludeTargetIds = useMemo(
    () => object.member_targets.map(m => m.target_name),
    [object.member_targets]
  );

  const initialInspection = useMemo((): InspectionInitialData => ({
    redshift_auto: object.redshift_auto,
    redshift_inspected: object.redshift_inspected,
    redshift_quality: object.redshift_quality,
    inspected_used_auto: object.inspected_used_auto,
    last_inspected_at: object.last_inspected_at,
    last_inspected_by: object.last_inspected_by,
    version: object.version,
  }), [object.redshift_auto, object.redshift_inspected, object.redshift_quality, object.inspected_used_auto, object.last_inspected_at, object.last_inspected_by, object.version]);

  const inspection = useInspectionState(object.object_id, initialInspection);

  // A saved inspection changes values all over the page: ask the server for them again.
  const router = useRouter();
  const { saveSuccess } = inspection;
  useEffect(() => {
    if (saveSuccess) router.refresh();
  }, [saveSuccess, router]);

  // Reset inspection + expansion when navigating between objects.
  const prevObjectIdRef = useRef(object.object_id);
  useEffect(() => {
    if (object.object_id !== prevObjectIdRef.current) {
      prevObjectIdRef.current = object.object_id;
      inspection.resetState(initialInspection);
      setExpandedSpectra(new Set());
      setSpectrumVisibility(buildInitialVisibility(object.member_targets));
      setNeedsReviewNow(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [object.object_id]);

  // Block accidental nav with unsaved inspection state.
  useEffect(() => {
    const handler = (e: BeforeUnloadEvent) => {
      if (inspection.isDirty()) e.preventDefault();
    };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Cutout shutter colors: include any member with at least one visible spectrum.
  const cutoutMemberColors = useMemo(() => {
    const mc: Record<string, string> = {};
    for (const m of object.member_targets) {
      const anyVisible = m.spectra.some(s => spectrumVisibility[s.spectrum_id] ?? true);
      if (anyVisible) mc[m.target_name] = colors[m.target_name];
    }
    return mc;
  }, [object.member_targets, spectrumVisibility, colors]);

  return (
    <ReleaseFilesProvider value={releaseFiles}>
    <div>
      <div className="flex flex-col lg:flex-row gap-6 pb-56 md:pb-24">
        {/* Cutout (+ members control panel on desktop). ONE mount: the cutout
            used to be rendered twice — a `hidden lg:block` desktop copy and a
            `lg:hidden` mobile copy — and React runs both trees' effects, so
            every object view fired getNearbyShutters and the tile render
            twice (#499). The container reflows instead: stacked above the
            content on small screens, a sticky sidebar from lg up. */}
        <div className="lg:w-[260px] lg:flex-shrink-0 lg:sticky lg:top-4 lg:max-h-[calc(100vh-6rem)] lg:overflow-y-auto lg:border-r lg:border-border lg:pr-3">
          <div className="mb-3">
            <TileThumbnailWithToggle
              targetName={object.object_name}
              kind="object"
              size={600}
              displaySize={240}
              fov={3.2}
              ra={object.ra}
              dec={object.dec}
              field={object.field}
              linkToMap={{ field: object.field, ra: object.ra, dec: object.dec }}
              memberColors={cutoutMemberColors}
            />
          </div>
          <div className="hidden lg:block">
            <ObjectSidebar
              members={object.member_targets}
              colors={colors}
              spectrumVisibility={spectrumVisibility}
              onSpectrumVisibility={handleSpectrumVisibility}
              onTargetVisibility={handleTargetVisibility}
              onJumpToSpectrum={handleJumpToSpectrum}
            />
          </div>
        </div>

        <div className="flex-1 min-w-0">
          {/* === Header === */}
          <div className="mb-6">
            <div className="flex items-center gap-3 mb-2 flex-wrap">
              <h1 className="text-3xl font-bold font-mono text-text-primary">
                {object.object_name}
              </h1>
              <StalenessBadge
                needsReview={needsReviewNow ?? object.needs_review}
                objectId={object.object_id}
                version={inspection.version}
                canMarkReviewed={!readOnly && !!userProfile?.can_inspect}
                onReviewed={() => setNeedsReviewNow(false)}
              />
              {!object.is_active && (
                <span className="inline-flex items-center px-2 py-0.5 rounded text-xs font-medium bg-surface-2 text-text-secondary">
                  Inactive
                </span>
              )}
            </div>
            <div className="flex items-center gap-2 text-sm text-text-secondary mb-3">
              <span>Field:</span>
              <Link
                href={links.list(`view=objects&fields=${object.field}`)}
                className="inline-flex items-center hover:bg-card-hover px-2 py-1 rounded transition-colors text-text-primary"
              >
                {object.field}
              </Link>
              <span>&middot;</span>
              <span>
                {object.n_spectra === 1 ? '1 spectrum' : `${object.n_spectra} spectra`}
                {' across '}
                {object.n_targets === 1 ? '1 observation' : `${object.n_targets} observations`}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 mb-3">
              <CoordinateDisplay ra={object.ra} dec={object.dec} />
              <ShowOnMapLink ra={object.ra} dec={object.dec} field={object.field} objectId={object.object_name} />
            </div>
            <div className="flex items-end justify-between gap-4 flex-wrap">
              <MetricCards
                maxSnr={object.max_snr}
                redshift={object.redshift}
                redshiftQuality={object.redshift_quality}
                numGratings={object.gratings.length}
              />
              <div className="flex flex-wrap gap-4">
                {downloadableSpectra.length > 0 && <DownloadButtons spectra={downloadableSpectra} targetId={object.object_name} />}
                <CopyLinkButton
                  targetId={object.object_name}
                  url={links.object(object.object_name)}
                />
              </div>
            </div>
          </div>

          {/* === Section 1: Spectrum Comparison === */}
          {anyPlottable && (
          <section className="mb-8">
            <div className="flex flex-wrap gap-5 items-center mb-4">
              <h2 className="text-lg font-semibold text-text-primary">
                Spectrum Comparison{selectedGrating ? ` — ${selectedGrating}` : ''}
              </h2>
              {object.programs.length > 1 && (
                <div className="flex items-center gap-2">
                  <span className="text-sm text-text-secondary">Program:</span>
                  <div className="flex items-center bg-surface-2 rounded-md p-0.5">
                    <button
                      onClick={() => setSelectedProgram(null)}
                      className={`px-2.5 py-1 text-xs font-medium rounded transition-colors ${
                        selectedProgram === null
                          ? 'bg-card text-text-primary shadow-sm'
                          : 'text-text-secondary hover:text-text-primary'
                      }`}
                    >
                      All
                    </button>
                    {object.programs.map(p => (
                      <button
                        key={p}
                        onClick={() => setSelectedProgram(selectedProgram === p ? null : p)}
                        className={`px-2.5 py-1 text-xs font-medium rounded transition-colors ${
                          selectedProgram === p
                            ? 'bg-card text-text-primary shadow-sm'
                            : 'text-text-secondary hover:text-text-primary'
                        }`}
                      >
                        {programNames[p] || p}
                      </button>
                    ))}
                  </div>
                </div>
              )}
              <div className="flex items-center gap-2">
                <span className="text-sm text-text-secondary">Grating:</span>
                <div className="flex items-center bg-surface-2 rounded-md p-0.5">
                  <button
                    onClick={() => setSelectedGrating(null)}
                    className={`px-2.5 py-1 text-xs font-medium rounded transition-colors ${
                      selectedGrating === null
                        ? 'bg-card text-text-primary shadow-sm'
                        : 'text-text-secondary hover:text-text-primary'
                    }`}
                  >
                    All
                  </button>
                  {sortedGratings.map(g => (
                    <button
                      key={g}
                      onClick={() => setSelectedGrating(selectedGrating === g ? null : g)}
                      className={`px-2.5 py-1 text-xs font-medium font-mono rounded transition-colors ${
                        g === selectedGrating
                          ? 'bg-card text-text-primary shadow-sm'
                          : 'text-text-secondary hover:text-text-primary'
                      }`}
                    >
                      {g}
                    </button>
                  ))}
                </div>
              </div>
            </div>
            <div className="border border-border rounded-lg overflow-hidden">
              {/* Keyed on the object: the page stays mounted across object
                  navigation, and without a remount the viewer's uirevision
                  would carry one object's zoom onto the next object's plot. */}
              <MultiSpectrumViewer
                key={object.object_id}
                sources={sources}
                grating={selectedGrating}
                redshift={object.redshift}
              />
            </div>
          </section>
          )}

          {/* === Section 2: Spectra Detail Cards === */}
          <section className="mb-8">
            <SpectraDetailSection
              members={object.member_targets}
              spectrumVisibility={spectrumVisibility}
              colors={colors}
              objectRedshift={object.redshift}
              expanded={expandedSpectra}
              onToggleExpand={handleToggleExpand}
              onExpandAll={handleExpandAll}
              onCollapseAll={handleCollapseAll}
              onMarkSaved={handleMarkSaved}
            />
          </section>

          {/* === Section 3: Redshift Fits (catalog scalars; the zfit sidecar
              only where the row lacks them — under a release, the archived copy) === */}
          <section className="mb-8">
            <RedshiftFitSummary
              spectra={allMemberSpectra}
              redshift_auto={object.redshift_auto}
            />
          </section>

          {/* === Section 3b: Emission lines (fetched in view) === */}
          <section className="mb-8">
            <EmissionLinesSection spectra={allMemberSpectra} />
          </section>

          {/* === Section 4: Photometry & SED === */}
          {source.capabilities.photometry && object.has_photometry && (
            <Suspense fallback={<PhotometrySectionFallback />}>
              <PhotometrySection
                photometry={photometry}
                objectId={object.object_name}
                bestRedshift={object.redshift}
              />
            </Suspense>
          )}

          {/* === Section 5: Discussion === */}
          {/* comments belong to the live catalog: a release or snapshot has none */}
          {source.capabilities.edit && (
            <section className="mb-8">
              <ObjectComments objectDbId={object.object_id} memberTargets={object.member_targets} />
            </section>
          )}

          {/* === Section 6: Nearby Objects === */}
          <section className="mb-8">
            <NearbyObjects
              ra={object.ra}
              dec={object.dec}
              currentTargetId={object.object_name}
              excludeTargetIds={excludeTargetIds}
            />
          </section>
        </div>
      </div>

      {!readOnly && (
        <FloatingInspectionPanel
          objectId={object.object_id}
          ra={object.ra}
          dec={object.dec}
          inspection={inspection}
        />
      )}
    </div>
    </ReleaseFilesProvider>
  );
};

/**
 * Section 4, once the streamed photometry settles. The `<section>` lives in
 * here (not around the Suspense boundary) so an object whose row flag says
 * has_photometry but whose photometry row is gone leaves no empty gap.
 */
const PhotometrySection: React.FC<{
  photometry: Promise<ObjectPhotometry | null>;
  objectId: string;
  bestRedshift: number | null;
}> = ({ photometry, objectId, bestRedshift }) => {
  const data = use(photometry);
  if (!data) return null;
  return (
    <section className="mb-8">
      <PhotometrySED photometry={data} objectId={objectId} bestRedshift={bestRedshift} />
    </section>
  );
};

/**
 * Placeholder with PhotometrySED's shape — header row, photo-z summary line,
 * the 400 px plot row and a band table — so the discussion and nearby-object
 * cards below it sit close to their final position while the promise
 * settles. The table's true height follows the band count (NIRCam-only
 * catalogs run ~10 rows, HST+JWST ones ~20), so a residual shift of a few
 * rows is possible; those sections are below the fold and viewport-gated,
 * and the promise usually settles within the server render anyway.
 */
const PhotometrySectionFallback: React.FC = () => (
  <section className="mb-8 animate-pulse space-y-3" aria-busy="true" aria-label="Loading photometry">
    <div className="flex items-center gap-2">
      <div className="h-5 w-5 bg-surface-2 dark:bg-card-hover rounded" />
      <div className="h-5 bg-surface-2 dark:bg-card-hover rounded w-44" />
    </div>
    <div className="h-4 bg-surface-2 dark:bg-card-hover rounded w-72 mx-1" />
    <div className="h-[400px] bg-card border border-border rounded-lg" />
    <div className="space-y-2">
      <div className="h-4 bg-surface-2 dark:bg-card-hover rounded w-32" />
      <div className="bg-card border border-border rounded-lg p-3 space-y-2">
        {Array.from({ length: 12 }, (_, i) => (
          <div key={i} className="h-3.5 bg-surface-2 dark:bg-card-hover rounded" />
        ))}
      </div>
    </div>
  </section>
);
