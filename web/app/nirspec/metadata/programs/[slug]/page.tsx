'use client';

import React, { useState } from 'react';
import { useParams } from 'next/navigation';
import Link from 'next/link';
import { SignInLink } from '@/components/auth/SignInLink';
import { Breadcrumbs } from '@/components/ui/Breadcrumbs';
import { Badge } from '@/components/ui/Badge';
import { Card } from '@/components/ui/Card';
import { LoadingState } from '@/components/ui/LoadingState';
import { MarkdownRenderer } from '@/components/docs';
import { useProgramDetailQuery, useProgramExposuresQuery } from '@/lib/hooks/useProgramsQuery';
import { LogIn, Telescope, ExternalLink, ArrowRight, AlertCircle, ChevronRight, ChevronDown, Download } from 'lucide-react';
import { useCatalogLinks, useCatalogSource, useSourceAccess, useSourceCrumbs } from '@/lib/sources/client';
import { pointingsToCsv, pointingsToDs9, flattenPointings, downloadBlob } from '@/lib/pointings';
import { ProvenanceCell } from '@/components/metadata/ProvenanceCell';
import { ExposuresSubtable } from '@/components/metadata/ExposuresSubtable';
import type { ProgramExposure } from '@/app/api/metadata/programs/[slug]/exposures/route';
import type { Pointing } from '@/lib/types';

// Editorial content registry — add imports as markdown files are authored
import ember from '@/lib/docs/content/programs/7076.md';
const programContent: Record<string, string> = {
  ember: ember,
};

function formatBytes(bytes: number): string {
  if (bytes === 0) return '0 B';
  const k = 1024;
  const sizes = ['B', 'KB', 'MB', 'GB', 'TB'];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return `${(bytes / Math.pow(k, i)).toFixed(1)} ${sizes[i]}`;
}


export default function ProgramDetailPage() {
  const params = useParams();
  const programSlug = params.slug as string;
  const access = useSourceAccess();
  const live = useCatalogSource().kind === 'live';
  const links = useCatalogLinks();
  const crumbs = useSourceCrumbs();
  const METADATA_HREF = links.metadata();
  const { data, isLoading } = useProgramDetailQuery(programSlug, access.enabled);
  const program = data?.program ?? null;
  const observations = data?.observations ?? [];
  const error = data?.error ?? null;
  const loading = isLoading;
  const { data: exposuresData, error: exposuresError } =
    useProgramExposuresQuery(programSlug, access.enabled && live && !!program);
  const exposuresByObs = React.useMemo(() => {
    const m = new Map<string, ProgramExposure[]>();
    for (const e of exposuresData?.exposures ?? []) {
      const list = m.get(e.observation);
      if (list) list.push(e);
      else m.set(e.observation, [e]);
    }
    return m;
  }, [exposuresData]);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());

  const toggleExpanded = (obsName: string) => {
    setExpanded(prev => {
      const next = new Set(prev);
      if (next.has(obsName)) next.delete(obsName);
      else next.add(obsName);
      return next;
    });
  };

  const totalPointings = observations.reduce((acc, o) => acc + (o.pointings?.length ?? 0), 0);

  const downloadAllCsv = () => {
    const rows = flattenPointings(observations);
    if (rows.length === 0) return;
    downloadBlob(pointingsToCsv(rows), `${programSlug}_pointings.csv`, 'text/csv');
  };

  const downloadAllDs9 = () => {
    const rows = flattenPointings(observations);
    if (rows.length === 0) return;
    downloadBlob(pointingsToDs9(rows), `${programSlug}_pointings.reg`, 'text/plain');
  };

  const downloadObsCsv = (obsName: string, pointings: Pointing[]) => {
    const rows = flattenPointings([{ observation: obsName, pointings }]);
    downloadBlob(pointingsToCsv(rows), `${obsName}_pointings.csv`, 'text/csv');
  };

  const downloadObsDs9 = (obsName: string, pointings: Pointing[]) => {
    const rows = flattenPointings([{ observation: obsName, pointings }]);
    downloadBlob(pointingsToDs9(rows), `${obsName}_pointings.reg`, 'text/plain');
  };

  const breadcrumbs = (label: string) => (
    <Breadcrumbs
      items={[...crumbs, { label: 'Metadata', href: METADATA_HREF }, { label }]}
      className="mb-6"
    />
  );

  // Auth gate
  if (access.signIn) {
    return (
      <div className="container mx-auto px-4 py-8">
        {breadcrumbs(programSlug)}
        <div className="flex flex-col items-center justify-center py-16 text-center">
          <div className="w-16 h-16 bg-card rounded-full flex items-center justify-center mb-6">
            <LogIn className="w-8 h-8 text-text-secondary" />
          </div>
          <h2 className="text-2xl font-semibold text-text-primary mb-2">
            Sign in to view program details
          </h2>
          <p className="text-text-secondary mb-6 max-w-md">
            Access to program information requires authentication.
          </p>
          <SignInLink
            className="inline-flex items-center gap-2 px-6 py-3 bg-primary text-on-primary rounded-lg hover:bg-primary-hover transition-colors"
          >
            <LogIn className="w-5 h-5" />
            Sign In
          </SignInLink>
        </div>
      </div>
    );
  }

  // Loading
  if (loading) {
    return (
      <div className="container mx-auto px-4 py-8">
        {breadcrumbs('...')}
        <LoadingState label="Loading program..." />
      </div>
    );
  }

  // Error / not found
  if (error || !program) {
    return (
      <div className="container mx-auto px-4 py-8">
        {breadcrumbs(programSlug)}
        <div className="flex flex-col items-center justify-center py-16 text-center">
          <div className="w-16 h-16 bg-red-100 dark:bg-red-950 rounded-full flex items-center justify-center mb-4">
            <AlertCircle className="w-8 h-8 text-red-600 dark:text-red-400" />
          </div>
          <h2 className="text-2xl font-semibold text-text-primary mb-2">
            {error === 'Access denied' ? 'Access Denied' : 'Program Not Found'}
          </h2>
          <p className="text-text-secondary mb-6">
            {error === 'Access denied'
              ? 'You do not have access to this program.'
              : 'The program you are looking for does not exist.'}
          </p>
          <Link
            href={METADATA_HREF}
            className="inline-flex items-center gap-2 px-6 py-3 bg-primary text-on-primary rounded-lg hover:bg-primary-hover transition-colors"
          >
            Back to Metadata
          </Link>
        </div>
      </div>
    );
  }

  const editorialContent = programContent[program.program_slug];

  return (
    <div className="container mx-auto px-4 py-8 max-w-5xl">
      {breadcrumbs(program.program_name || program.program_slug)}

      {/* Header */}
      <div className="mb-8">
        <div className="flex items-start justify-between mb-3">
          <div className="flex items-center gap-3">
            <Telescope className="w-8 h-8 text-primary flex-shrink-0" />
            <div>
              <h1 className="text-2xl font-bold text-text-primary">
                {program.program_name || program.program_slug}
              </h1>
              <p className="text-sm text-text-secondary">
                {program.jwst_pids && program.jwst_pids.length > 0 && (
                  <>PID{program.jwst_pids.length > 1 ? 's' : ''} {program.jwst_pids.join(', ')}</>
                )}
                {program.cycle != null && <> &middot; Cycle {program.cycle}</>}
                {program.pi_name && <> &middot; PI: {program.pi_name}</>}
              </p>
            </div>
          </div>
          {program.jwst_pids && program.jwst_pids.length > 0 && (
            <div className="flex gap-2">
              {program.jwst_pids.map((pid) => (
                <a
                  key={pid}
                  href={`https://www.stsci.edu/jwst-program-info/program/?program=${pid}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-sm text-text-secondary hover:text-primary border border-border rounded-lg transition-colors"
                >
                  <ExternalLink className="w-4 h-4" />
                  {program.jwst_pids.length > 1 ? `PID ${pid}` : 'STScI'}
                </a>
              ))}
            </div>
          )}
        </div>

        {program.description && (
          <p className="text-text-secondary mb-6">
            {program.description}
          </p>
        )}

        {/* Stat Badges */}
        <div className="flex flex-wrap gap-3">
          <Badge value={program.target_count.toLocaleString()} label="Targets" compact />
          <Badge value={program.gratings.length} label="Gratings" compact />
          <Badge value={program.fields.length} label="Fields" compact />
          <Badge value={program.observations.length} label="Observations" compact />
        </div>
      </div>

      {/* Editorial Content */}
      {editorialContent && (
        <Card className="p-6 mb-8">
          <MarkdownRenderer content={editorialContent} />
        </Card>
      )}

      {/* Observations Table */}
      {observations.length > 0 && (
        <div className="mb-8">
          <div className="flex items-center justify-between mb-4">
            <div>
              <h2 className="text-lg font-semibold text-text-primary">
                Observations
              </h2>
              {exposuresError && <p className="text-xs text-red-500">Exposures could not be loaded</p>}
            </div>
            {totalPointings > 0 && (
              <div className="flex gap-2 text-xs">
                <button
                  onClick={downloadAllCsv}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-text-secondary hover:text-primary border border-border rounded transition-colors"
                  title={`Download all ${totalPointings} pointings as CSV`}
                >
                  <Download className="w-3.5 h-3.5" />
                  Pointings CSV
                </button>
                <button
                  onClick={downloadAllDs9}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-text-secondary hover:text-primary border border-border rounded transition-colors"
                  title={`Download all ${totalPointings} pointings as DS9 region file`}
                >
                  <Download className="w-3.5 h-3.5" />
                  Pointings DS9
                </button>
              </div>
            )}
          </div>
          <Card className="overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border bg-surface-2">
                    <th className="px-2 py-3 w-8"></th>
                    <th className="text-left px-4 py-3 font-medium text-text-secondary">Observation</th>
                    <th className="text-left px-4 py-3 font-medium text-text-secondary">Field</th>
                    <th className="text-right px-4 py-3 font-medium text-text-secondary">Pointings</th>
                    <th className="text-right px-4 py-3 font-medium text-text-secondary">Targets</th>
                    <th className="text-right px-4 py-3 font-medium text-text-secondary">Spectra</th>
                    <th className="text-right px-4 py-3 font-medium text-text-secondary">Total Size</th>
                    <th className="text-left px-4 py-3 font-medium text-text-secondary">Reduction</th>
                    <th className="text-right px-4 py-3 font-medium text-text-secondary"></th>
                  </tr>
                </thead>
                <tbody>
                  {observations.map((obs) => {
                    const hasPointings = obs.pointings != null && obs.pointings.length > 0;
                    const exposures = exposuresByObs.get(obs.observation) ?? [];
                    const hasDetails = hasPointings || exposures.length > 0;
                    const isExpanded = expanded.has(obs.observation);
                    return (
                      <React.Fragment key={obs.observation}>
                        <tr
                          id={obs.observation}
                          className="border-b border-border last:border-b-0 hover:bg-card-hover transition-colors"
                        >
                          <td className="px-2 py-3 text-center">
                            {hasDetails ? (
                              <button
                                onClick={() => toggleExpanded(obs.observation)}
                                className="text-text-secondary hover:text-primary transition-colors"
                                title={isExpanded ? 'Collapse' : 'Show pointings and exposures'}
                              >
                                {isExpanded ? (
                                  <ChevronDown className="w-4 h-4" />
                                ) : (
                                  <ChevronRight className="w-4 h-4" />
                                )}
                              </button>
                            ) : (
                              <span className="text-text-secondary/40">—</span>
                            )}
                          </td>
                          <td className="px-4 py-3 text-text-primary font-medium">
                            {obs.observation}
                          </td>
                          <td className="px-4 py-3 text-text-secondary">
                            {obs.field}
                          </td>
                          <td className="px-4 py-3 text-right text-text-primary">
                            {hasPointings ? obs.pointings!.length : '—'}
                          </td>
                          <td className="px-4 py-3 text-right text-text-primary">
                            {obs.target_count.toLocaleString()}
                          </td>
                          <td className="px-4 py-3 text-right text-text-primary">
                            {obs.spectrum_count.toLocaleString()}
                          </td>
                          <td className="px-4 py-3 text-right text-text-secondary">
                            {formatBytes(obs.total_size_bytes)}
                          </td>
                          <td className="px-4 py-3">
                            <ProvenanceCell provenance={obs} />
                          </td>
                          <td className="px-4 py-3 text-right">
                            <Link
                              href={links.list(`programs=${program.program_slug}&observations=${obs.observation}`)}
                              className="text-primary hover:text-primary-hover transition-colors"
                              title="View spectra"
                            >
                              <ArrowRight className="w-4 h-4" />
                            </Link>
                          </td>
                        </tr>
                        {isExpanded && hasDetails && (
                          <tr className="border-b border-border bg-surface-2">
                            <td colSpan={9} className="px-4 py-3 space-y-4">
                              {hasPointings && (
                                <PointingsSubtable
                                  obsName={obs.observation}
                                  pointings={obs.pointings!}
                                  onDownloadCsv={() => downloadObsCsv(obs.observation, obs.pointings!)}
                                  onDownloadDs9={() => downloadObsDs9(obs.observation, obs.pointings!)}
                                />
                              )}
                              {exposures.length > 0 && <ExposuresSubtable exposures={exposures} />}
                            </td>
                          </tr>
                        )}
                      </React.Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Card>
        </div>
      )}

      {/* View All Link */}
      <div className="text-center">
        <Link
          href={links.list(`programs=${program.program_slug}`)}
          className="inline-flex items-center gap-2 px-6 py-3 bg-primary text-on-primary rounded-lg hover:bg-primary-hover transition-colors"
        >
          View all spectra from this program
          <ArrowRight className="w-4 h-4" />
        </Link>
      </div>
    </div>
  );
}

interface PointingsSubtableProps {
  obsName: string;
  pointings: Pointing[];
  onDownloadCsv: () => void;
  onDownloadDs9: () => void;
}

function PointingsSubtable({ pointings, onDownloadCsv, onDownloadDs9 }: PointingsSubtableProps) {
  return (
    <div>
      <div className="flex items-center justify-between mb-2">
        <span className="text-xs font-medium text-text-secondary uppercase tracking-wide">
          Pointings ({pointings.length})
        </span>
        <div className="flex gap-2">
          <button
            onClick={onDownloadCsv}
            className="inline-flex items-center gap-1 px-2 py-1 text-xs text-text-secondary hover:text-primary border border-border rounded transition-colors"
            title="Download these pointings as CSV"
          >
            <Download className="w-3 h-3" />
            CSV
          </button>
          <button
            onClick={onDownloadDs9}
            className="inline-flex items-center gap-1 px-2 py-1 text-xs text-text-secondary hover:text-primary border border-border rounded transition-colors"
            title="Download these pointings as DS9 region file"
          >
            <Download className="w-3 h-3" />
            DS9
          </button>
        </div>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="border-b border-border/60 text-text-secondary">
              <th className="text-left px-2 py-2 font-medium">Visits</th>
              <th className="text-left px-2 py-2 font-medium">MSA Design</th>
              <th className="text-right px-2 py-2 font-medium">RA</th>
              <th className="text-right px-2 py-2 font-medium">Dec</th>
              <th className="text-right px-2 py-2 font-medium">PA</th>
              <th className="text-left px-2 py-2 font-medium">Gratings</th>
              <th className="text-right px-2 py-2 font-medium">Dithers</th>
              <th className="text-right px-2 py-2 font-medium">Exptime</th>
              <th className="text-left px-2 py-2 font-medium">Date</th>
            </tr>
          </thead>
          <tbody>
            {pointings.map((p) => (
              <tr key={`${p.visit_ids?.[0] ?? ''}_${p.msametid}`} className="border-b border-border/30 last:border-b-0">
                <td className="px-2 py-1.5 text-text-primary font-mono">
                  {p.visit_ids?.join(', ') ?? '—'}
                </td>
                <td className="px-2 py-1.5 text-text-primary font-mono">
                  {p.msametid}
                </td>
                <td className="px-2 py-1.5 text-right text-text-primary font-mono">
                  {p.ra_center.toFixed(5)}
                </td>
                <td className="px-2 py-1.5 text-right text-text-primary font-mono">
                  {p.dec_center.toFixed(5)}
                </td>
                <td className="px-2 py-1.5 text-right text-text-primary font-mono">
                  {p.pa_aper.toFixed(2)}
                </td>
                <td className="px-2 py-1.5 text-text-secondary">
                  {p.gratings.join(', ')}
                </td>
                <td className="px-2 py-1.5 text-right text-text-primary">
                  {p.n_dithers}
                </td>
                <td className="px-2 py-1.5 text-right text-text-secondary">
                  {p.exptime_total.toFixed(0)}s
                </td>
                <td className="px-2 py-1.5 text-text-secondary">
                  {p.date_obs_start}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
