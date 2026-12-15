'use client';

import React, { useMemo, useState, useEffect, useRef } from 'react';
import Link from 'next/link';
import {
  useReactTable,
  getCoreRowModel,
  getSortedRowModel,
  getPaginationRowModel,
  flexRender,
  SortingState,
  ColumnDef,
  VisibilityState,
} from '@tanstack/react-table';
import { ArrowUpDown, ArrowUp, ArrowDown, Download, ScanEye, HelpCircle } from 'lucide-react';
import { useAuth } from '@/lib/contexts/AuthContext';
import { SpectrumTarget, QUALITY_LABELS } from '@/lib/types';
import { TileThumbnail } from './TileThumbnail';
import { SpectrumThumbnailInline } from './SpectrumThumbnailInline';
import { SpectraTableRow } from './SpectraTableRow';
import { StalenessBadge } from './StalenessBadge';
import { PinButton } from './PinButton';
import { DQ_FLAGS, decodeBitmask } from '@/lib/flags';
import { lineLabel } from '@/lib/linelist';
import type { SortColumn, SortDirection, ViewMode } from '@/lib/actions/spectra-types';
import { defaultSortColumn, measurementSort } from '@/lib/actions/spectra-types';
import { Card } from '@/components/ui/Card';
import { TablePagination } from '@/components/ui/TablePagination';
import { formatDistance } from '@/lib/utils/coordinate-parser';
import { setNavCache } from '@/lib/navigation-cache';
import { useCatalogLinks, useCatalogSource, useReadOnly } from '@/lib/sources/client';
import { hiddenListColumns } from '@/lib/sources/source';
import { sourceUrl, type CatalogSource } from '@/lib/sources/source';
import { fetchJson } from '@/lib/fetch-json';
import { downloadFilesAsZip, type ProxyFile } from '@/lib/utils/zip-download';
import {
  ColumnVisibilityDropdown,
  useColumnVisibility,
  type ColumnDefinition,
} from '@/components/ui/ColumnVisibilityDropdown';
import { DownloadDropdown } from './DownloadTableButtons';
import type { AdvancedFilterOptions } from './SpectraFilterBar';

// Column visibility configuration — spectra mode (per-grating rows).
// Only per-spectrum info belongs here; inherited object fields (redshift,
// redshift_quality) live in objects mode. Spectrum thumbnail is rendered
// last to avoid squeezing textual columns when the table is narrow.
const SPECTRA_MODE_COLUMNS: ColumnDefinition[] = [
  { id: 'rgb_thumbnail', label: 'RGB Image', defaultVisible: true },
  { id: 'spectrum_name', label: 'Spectrum ID', alwaysVisible: true },
  { id: 'field', label: 'Field', defaultVisible: true },
  { id: 'ra', label: 'RA', defaultVisible: true },
  { id: 'dec', label: 'Dec', defaultVisible: true },
  { id: 'distance', label: 'Distance', defaultVisible: true },
  { id: 'program', label: 'Program', defaultVisible: true },
  { id: 'grating', label: 'Grating', defaultVisible: true },
  { id: 'redshift_auto', label: 'Redshift (auto)', defaultVisible: true },
  { id: 'signal_to_noise', label: 'S/N', defaultVisible: true },
  { id: 'exposure_time', label: 'Exp. Time', defaultVisible: true },
  { id: 'dq_flags', label: 'DQ', defaultVisible: true },
  { id: 'observation', label: 'Observation', defaultVisible: false },
  { id: 'spectrum_thumbnail', label: 'Spectrum', defaultVisible: true },
];

// Map TanStack Table column IDs to server column names — spectra mode
const SPECTRA_COLUMN_TO_SERVER: Record<string, SortColumn> = {
  'spectrum_name': 'spectrum_name',
  'field': 'field',
  'observation': 'observation',
  'program': 'program_slug',
  'ra': 'ra',
  'dec': 'dec',
  'redshift': 'redshift',
  'redshift_quality': 'redshift_quality',
  'redshift_auto': 'redshift_auto',
  'signal_to_noise': 'signal_to_noise',
  'exposure_time': 'exposure_time',
  'grating': 'grating',
  'distance': 'distance',
};

// Column visibility configuration — objects mode (unique sky positions).
const OBJECTS_COLUMNS: ColumnDefinition[] = [
  { id: 'target_name', label: 'Object ID', alwaysVisible: true },
  { id: 'field', label: 'Field', defaultVisible: true },
  { id: 'ra', label: 'RA', defaultVisible: true },
  { id: 'dec', label: 'Dec', defaultVisible: true },
  { id: 'distance', label: 'Distance', defaultVisible: true },
  { id: 'redshift', label: 'Redshift', alwaysVisible: true },
  { id: 'redshift_quality', label: 'Quality', alwaysVisible: true },
  { id: 'photo_z', label: 'Photo-z', defaultVisible: false },
  { id: 'n_targets', label: '# Observations', defaultVisible: true },
  { id: 'n_spectra', label: '# Spectra', defaultVisible: false },
  { id: 'obj_programs', label: 'Programs', defaultVisible: true },
  { id: 'obj_gratings', label: 'Gratings', defaultVisible: true },
  { id: 'obj_lists', label: 'Tags', defaultVisible: false },
  { id: 'max_snr', label: 'Max S/N', defaultVisible: true },
  { id: 'max_exposure_time', label: 'Max Exp. Time', defaultVisible: false },
  { id: 'staleness', label: 'Status', defaultVisible: false },
];

// Map TanStack Table column IDs to server column names — objects mode.
const OBJECTS_COLUMN_TO_SERVER: Record<string, SortColumn> = {
  'target_name': 'object_name',
  'field': 'field',
  'ra': 'ra',
  'dec': 'dec',
  'redshift': 'redshift',
  'redshift_quality': 'redshift_quality',
  'n_targets': 'n_targets',
  'n_spectra': 'n_spectra',
  'max_snr': 'max_snr',
  'max_exposure_time': 'max_exposure_time',
  'photo_z': 'photo_z',
  'distance': 'distance',
};

const EMPTY_KEYS: string[] = [];

// Shown (in both modes) while lines / bands are filtered on (phase 3c,
// #660): one S/N column per shown line, a magnitude and an S/N column per
// shown band, each a server sort key ('line_snr:<line>', 'band_mag:<band>',
// 'band_snr:<band>'; the column id is the sort key).
function measurementColumnDefs(lines: string[], bands: string[]): ColumnDefinition[] {
  return [
    ...lines.map((l) => ({ id: `line_snr:${l}`, label: `${lineLabel(l)} S/N`, defaultVisible: true })),
    ...bands.flatMap((b) => [
      { id: `band_mag:${b}`, label: `${b.toUpperCase()} mag`, defaultVisible: true },
      { id: `band_snr:${b}`, label: `${b.toUpperCase()} S/N`, defaultVisible: true },
    ]),
  ];
}

interface SpectraTableProps {
  spectra: SpectrumTarget[];
  // Pagination props
  total: number;
  page: number;
  pageSize: number;
  totalPages: number;
  onPageChange: (page: number) => void;
  onPageSizeChange: (pageSize: number) => void;
  // Adaptive sorting props
  isFullDataset: boolean; // true = client-side sort, false = server-side sort
  sortColumn: SortColumn;
  sortDirection: SortDirection;
  onSortChange: (column: SortColumn, direction: SortDirection) => void;
  // View mode
  viewMode?: ViewMode;
  onViewModeChange?: (mode: ViewMode) => void;
  // Coordinate search (to show distance column)
  hasCoordinateSearch?: boolean;
  // Current filter params to preserve in detail page links
  currentFilterParams?: URLSearchParams;
  // Loading and error states
  loading?: boolean;
  error?: string | null;
  // Download props
  filters?: AdvancedFilterOptions;
  /** Catalog line of the active emission-line filter (adds the Line S/N column). */
  activeLines?: string[];
  /** Band of the active photometry filter (adds the Mag and Band S/N columns). */
  activeBands?: string[];
}

// Helper to get quality label and color
const getQualityInfo = (quality: number) => {
  const def = QUALITY_LABELS.find((q) => q.value === quality);
  return {
    label: def?.label || 'Unknown',
    short: def?.short_label || '?',
    icon: def?.icon || '',
    color: def?.color || '#e0e0e0',
  };
};

// Column header component with sort indicator
const SortableHeader: React.FC<{
  column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void };
  children: React.ReactNode;
  className?: string;
}> = ({ column, children, className = '' }) => {
  const sorted = column.getIsSorted();

  return (
    <button
      onClick={() => column.toggleSorting(sorted === 'asc')}
      className={`flex items-center gap-1 group ${className}`}
    >
      <span>{children}</span>
      {sorted === 'asc' ? (
        <ArrowUp className="w-3.5 h-3.5 text-primary" />
      ) : sorted === 'desc' ? (
        <ArrowDown className="w-3.5 h-3.5 text-primary" />
      ) : (
        <ArrowUpDown className="w-3.5 h-3.5 text-text-secondary opacity-0 group-hover:opacity-100 transition-opacity" />
      )}
    </button>
  );
};

// Skeleton row component for loading state
const TableSkeletonRow: React.FC<{ columns: ColumnDef<SpectrumTarget>[] }> = ({ columns }) => (
  <tr className="animate-pulse">
    {columns.map((col, i) => (
      <td
        key={i}
        className="px-4 py-3 whitespace-nowrap"
        style={{ width: `${col.minSize || 150}px` }}
      >
        <div className="h-4 bg-surface-2 rounded w-full"></div>
      </td>
    ))}
  </tr>
);

// Skeleton component showing multiple loading rows
const TableSkeleton: React.FC<{ rows: number; columns: ColumnDef<SpectrumTarget>[] }> = ({ rows, columns }) => (
  <>
    {Array.from({ length: rows }).map((_, i) => (
      <TableSkeletonRow key={i} columns={columns} />
    ))}
  </>
);

// Popup tooltip for the view mode toggle
const ViewModeTooltip: React.FC = () => {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const handleClick = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', handleClick);
    return () => document.removeEventListener('mousedown', handleClick);
  }, [open]);

  return (
    <div ref={ref} className="relative flex items-center">
      <button
        onClick={() => setOpen(!open)}
        className="text-text-secondary hover:text-text-primary transition-colors"
        aria-label="View mode help"
      >
        <HelpCircle className="w-3.5 h-3.5" />
      </button>
      {open && (
        <div className="absolute left-0 top-full mt-1.5 z-50 w-64 px-3 py-2 text-xs text-text-secondary bg-card border border-border rounded-lg shadow-lg">
          <p><span className="font-medium text-text-primary">Objects</span> = unique sources across programs</p>
          <p><span className="font-medium text-text-primary">Spectra</span> = individual grating exposures</p>
        </div>
      )}
    </div>
  );
};

/** The FITS of the filtered list of a release or snapshot, zipped in the browser. */
function SourceFitsButton({ source, params, viewMode }: { source: CatalogSource; params?: URLSearchParams; viewMode: ViewMode }) {
  const [state, setState] = useState<{ busy: boolean; note: string | null }>({ busy: false, note: null });
  const run = async () => {
    if (state.busy) return;
    setState({ busy: true, note: null });
    try {
      const p = new URLSearchParams(params?.toString() ?? '');
      p.set('view', viewMode);
      p.delete('page');
      p.delete('pageSize');
      const r = await fetchJson<{ files: ProxyFile[] | null; zipFilename: string | null; error?: string }>(
        sourceUrl(source, `/api/download/list?${p.toString()}`));
      if (r.error || !r.files) {
        setState({ busy: false, note: r.error ?? 'Download failed' });
        return;
      }
      const out = await downloadFilesAsZip(r.files, r.zipFilename ?? 'campfire_spectra.zip', (done, n) => setState({ busy: true, note: `${done}/${n}` }));
      setState({ busy: false, note: out.ok ? (out.failed.length ? `${out.failed.length} failed` : null) : out.error ?? 'Download failed' });
    } catch (err) {
      setState({ busy: false, note: err instanceof Error ? err.message : 'Download failed' });
    }
  };
  return (
    <button
      type="button"
      onClick={run}
      disabled={state.busy}
      title={state.note ?? undefined}
      className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-medium rounded-lg border border-border text-text-secondary hover:text-text-primary hover:bg-card-hover disabled:opacity-60 transition-colors"
    >
      <Download className="w-3.5 h-3.5" />
      {state.busy ? `FITS ${state.note ?? '…'}` : state.note ? `FITS · ${state.note}` : 'FITS'}
    </button>
  );
}

export const SpectraTable: React.FC<SpectraTableProps> = ({
  spectra,
  total,
  page,
  pageSize,
  totalPages,
  onPageChange,
  onPageSizeChange,
  isFullDataset,
  sortColumn,
  sortDirection,
  onSortChange,
  viewMode = 'objects',
  onViewModeChange,
  hasCoordinateSearch = false,
  currentFilterParams,
  loading = false,
  error = null,
  filters,
  activeLines = EMPTY_KEYS,
  activeBands: shownBands = EMPTY_KEYS,
}) => {
  const { user, userProfile } = useAuth();
  // Release browsing (P6c-1): pins, inspection and bulk downloads are live-only.
  const readOnly = useReadOnly();
  const links = useCatalogLinks();
  const source = useCatalogSource();
  const canInspect = !!(user && userProfile?.can_inspect) && !readOnly;
  const isSpectraMode = viewMode === 'spectra';
  const isObjectsMode = viewMode === 'objects';
  // a source without photometry shows no band or Photo-z column
  const photometry = source.capabilities.photometry;
  const activeBands = photometry ? shownBands : EMPTY_KEYS;

  // Column config and server-name mapping depend on view mode (Objects | Spectra).
  const columnConfig = useMemo(
    () => {
      const hidden = hiddenListColumns(source.capabilities);
      return [
        ...(isObjectsMode ? OBJECTS_COLUMNS : SPECTRA_MODE_COLUMNS).filter((c) => !hidden.includes(c.id)),
        ...measurementColumnDefs(activeLines, activeBands),
      ];
    },
    [isObjectsMode, activeLines, activeBands, source.capabilities],
  );
  const COLUMN_TO_SERVER_NAME = isObjectsMode ? OBJECTS_COLUMN_TO_SERVER : SPECTRA_COLUMN_TO_SERVER;

  // Reverse mapping: server column name → TanStack column ID (needed for effectiveSorting)
  const SERVER_TO_COLUMN_NAME = useMemo(() => {
    const reverse: Record<string, string> = {};
    for (const [clientId, serverId] of Object.entries(COLUMN_TO_SERVER_NAME)) {
      reverse[serverId as string] = clientId;
    }
    return reverse;
  }, [COLUMN_TO_SERVER_NAME]);

  // Column visibility state with localStorage persistence (separate keys per mode)
  const visibilityKey = isObjectsMode
    ? 'campfire-spectra-columns-objects'
    : 'campfire-spectra-columns-spectra';
  const [columnVisibility, setColumnVisibility] = useColumnVisibility(
    columnConfig,
    visibilityKey
  );

  // Internal sorting state for client-side mode
  // Initialize from props, then manage independently
  // When coordinate search is active, default to sorting by distance
  const [internalSorting, setInternalSorting] = useState<SortingState>(() => {
    if (hasCoordinateSearch) {
      return [{ id: 'distance', desc: false }]; // Sort by distance ascending (nearest first)
    }
    return sortColumn ? [{ id: sortColumn, desc: sortDirection === 'desc' }] : [];
  });

  // Track previous hasCoordinateSearch to detect when it becomes active
  const prevHasCoordinateSearch = useRef(hasCoordinateSearch);

  // Sync internal state when switching from server-side to client-side mode
  // or when props change in server-side mode
  // Also reset to distance sorting when coordinate search becomes active
  useEffect(() => {
    // Reset to distance sort when coordinate search becomes active
    if (hasCoordinateSearch && !prevHasCoordinateSearch.current) {
      setInternalSorting([{ id: 'distance', desc: false }]);
      prevHasCoordinateSearch.current = hasCoordinateSearch;
      return;
    }

    prevHasCoordinateSearch.current = hasCoordinateSearch;

    // In server-side mode, sync from props
    // Map server column name back to client column ID
    if (!isFullDataset) {
      const clientId = sortColumn ? (SERVER_TO_COLUMN_NAME[sortColumn] || sortColumn) : null;
      setInternalSorting(clientId ? [{ id: clientId, desc: sortDirection === 'desc' }] : []);
    }
  }, [isFullDataset, sortColumn, sortDirection, hasCoordinateSearch, SERVER_TO_COLUMN_NAME]);

  // Use internal state for client-side, props for server-side
  const effectiveSorting = useMemo(() => {
    if (isFullDataset) return internalSorting;
    const clientId = sortColumn ? (SERVER_TO_COLUMN_NAME[sortColumn] || sortColumn) : null;
    return clientId ? [{ id: clientId, desc: sortDirection === 'desc' }] : [];
  }, [isFullDataset, internalSorting, sortColumn, sortDirection, SERVER_TO_COLUMN_NAME]);

  // Handle sorting change
  const handleSortingChange = (updater: SortingState | ((old: SortingState) => SortingState)) => {
    const newSorting = typeof updater === 'function' ? updater(effectiveSorting) : updater;

    if (isFullDataset) {
      // Client-side mode: update internal state only
      setInternalSorting(newSorting);
      // Still notify parent for URL sync (but parent will skip refetch)
      if (newSorting.length > 0) {
        const columnId = newSorting[0].id;
        const serverColumn = COLUMN_TO_SERVER_NAME[columnId] ?? (measurementSort(columnId) ? (columnId as SortColumn) : undefined);
        if (serverColumn) {
          onSortChange(serverColumn, newSorting[0].desc ? 'desc' : 'asc');
        }
      }
    } else {
      // Server-side mode: notify parent to trigger refetch
      if (newSorting.length > 0) {
        const columnId = newSorting[0].id;
        const serverColumn = COLUMN_TO_SERVER_NAME[columnId] ?? (measurementSort(columnId) ? (columnId as SortColumn) : undefined);
        if (serverColumn) {
          onSortChange(serverColumn, newSorting[0].desc ? 'desc' : 'asc');
        }
      } else {
        onSortChange(defaultSortColumn(viewMode), 'asc');
      }
    }
  };

  // Distance column definition (conditional)
  const distanceColumn: ColumnDef<SpectrumTarget> = {
    accessorKey: 'distance',
    minSize: 100,
    header: ({ column }) => (
      <SortableHeader column={column}>Distance</SortableHeader>
    ),
    cell: ({ row }) => (
      <span className="text-sm font-mono text-text-primary">
        {row.original.distance != null ? formatDistance(row.original.distance) : 'N/A'}
      </span>
    ),
    sortingFn: (rowA, rowB) => {
      const a = rowA.original.distance ?? Infinity;
      const b = rowB.original.distance ?? Infinity;
      return a - b;
    },
  };

  // Define columns
  const columns = useMemo<ColumnDef<SpectrumTarget>[]>(
    () => [
      // Pin column: always first, never in the visibility dropdown. The button
      // is revealed on row hover (group/row on the <tr>). Pinning always
      // targets the parent object — in spectra mode a row pins the object the
      // spectrum belongs to; rows without a parent object pin the target
      // itself (route: 'targets') so the bucket card links somewhere real.
      // Only the id + route are stored (no metadata snapshot): preferences
      // are readable by all authenticated users, so cached catalog fields
      // would leak proprietary-program data past the targets/objects RLS.
      ...(readOnly ? [] : [{
        id: 'pin',
        size: 40,
        minSize: 40,
        maxSize: 40,
        header: () => <span className="sr-only">Pin</span>,
        cell: ({ row }: { row: { original: SpectrumTarget } }) => {
          const o = row.original;
          // Pins store a NAME (object or target) under the preference key `target_id`.
          const pinName = isObjectsMode ? o.target_name : (o.parent_object_name ?? o.target_name);
          const route = isObjectsMode || o.parent_object_name ? 'objects' as const : 'targets' as const;
          return <PinButton pin={{ target_id: pinName, route }} />;
        },
        enableSorting: false,
      } satisfies ColumnDef<SpectrumTarget>]),
      {
        id: 'rgb_thumbnail',
        size: 56,
        minSize: 56,
        maxSize: 56,
        header: () => <span className="sr-only">Image</span>,
        cell: ({ row }) => (
          <TileThumbnail
            targetName={row.original.target_name}
            kind={isObjectsMode ? 'object' : 'target'}
            field={row.original.field}
            ra={row.original.ra}
            dec={row.original.dec}
            size={48}
          />
        ),
        enableSorting: false,
      },
      // Objects mode: Object ID column (links to object detail page).
      ...(isObjectsMode ? [{
        accessorKey: 'target_name' as const,
        id: 'target_name',
        minSize: 260,
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column}>Object ID</SortableHeader>
        ),
        cell: ({ row, table }: { row: { original: SpectrumTarget }; table: ReturnType<typeof useReactTable<SpectrumTarget>> }) => {
          const filterStr = currentFilterParams?.toString() || '';
          return (
            <Link
              href={links.object(row.original.target_name, filterStr)}
              className="text-sm font-mono text-primary hover:underline"
              onClick={() => {
                const rows = table.getRowModel().rows;
                const visibleIds = rows.map(r => r.original.target_name);
                const pageIndex = table.getState().pagination.pageIndex;
                const ps = table.getState().pagination.pageSize;
                setNavCache({
                  ids: visibleIds,
                  filters: filterStr,
                  sort: `${sortColumn}_${sortDirection}`,
                  pageStart: pageIndex * ps,
                  total,
                }, source.key);
              }}
            >
              {row.original.target_name}
            </Link>
          );
        },
        sortingFn: 'alphanumeric' as const,
      } satisfies ColumnDef<SpectrumTarget>] : []),
      ...(isSpectraMode ? [{
        id: 'spectrum_name',
        minSize: 320,
        accessorFn: (row: SpectrumTarget) => row.spectra[0]?.spectrum_name ?? '',
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column}>Spectrum ID</SortableHeader>
        ),
        cell: ({ row, table }: { row: { original: SpectrumTarget }; table: ReturnType<typeof useReactTable<SpectrumTarget>> }) => {
          const rows = table.getRowModel().rows;
          const visibleIds = [...new Set(rows.map(r => r.original.target_name))];
          const pageIndex = table.getState().pagination.pageIndex;
          const ps = table.getState().pagination.pageSize;
          const filterStr = currentFilterParams?.toString() || '';
          const spectrumName = row.original.spectra[0]?.spectrum_name ?? row.original.target_name;
          const fitsPath = row.original.spectra[0]?.fits_path;
          const parentObjectName = row.original.parent_object_name;

          const linkParams = [filterStr, spectrumName ? `spectrum=${encodeURIComponent(spectrumName)}` : '']
            .filter(Boolean)
            .join('&');
          const href = parentObjectName
            ? links.object(parentObjectName, linkParams)
            : `/nirspec/targets/${encodeURIComponent(row.original.target_name)}${linkParams ? `?${linkParams}` : ''}`;

          return (
            <Link
              href={href}
              onClick={() => setNavCache({
                ids: visibleIds,
                filters: filterStr,
                sort: `${sortColumn}_${sortDirection}`,
                pageStart: pageIndex * ps,
                total,
              }, source.key)}
              className="text-sm font-mono text-primary hover:underline"
              title={fitsPath}
            >
              {spectrumName}
            </Link>
          );
        },
        sortingFn: 'alphanumeric' as const,
      } satisfies ColumnDef<SpectrumTarget>] : []),
      {
        accessorKey: 'field',
        minSize: 80,
        header: ({ column }) => (
          <SortableHeader column={column}>Field</SortableHeader>
        ),
        cell: ({ row }) => (
          <span className="text-sm text-text-primary uppercase">{row.original.field}</span>
        ),
        sortingFn: 'alphanumeric',
      },
      {
        accessorKey: 'ra',
        minSize: 110,
        header: ({ column }) => (
          <SortableHeader column={column}>RA</SortableHeader>
        ),
        cell: ({ row }) => (
          <span className="text-sm font-mono text-text-primary">
            {row.original.ra.toFixed(6)}
          </span>
        ),
        sortingFn: 'basic',
      },
      {
        accessorKey: 'dec',
        minSize: 110,
        header: ({ column }) => (
          <SortableHeader column={column}>Dec</SortableHeader>
        ),
        cell: ({ row }) => (
          <span className="text-sm font-mono text-text-primary">
            {row.original.dec.toFixed(6)}
          </span>
        ),
        sortingFn: 'basic',
      },
      // Distance column (only shown when coordinate search is active)
      ...(hasCoordinateSearch ? [distanceColumn] : []),
      // Redshift column: objects mode only. In spectra mode this value is
      // inherited from the parent object (all spectra of the same object share
      // it), so showing it per-row is duplicated; the per-spectrum auto-fit
      // redshift lives in the `redshift_auto` column instead.
      ...(isObjectsMode ? [{
        accessorKey: 'redshift' as const,
        minSize: 90,
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column}>Redshift</SortableHeader>
        ),
        cell: ({ row }: { row: { original: SpectrumTarget } }) => (
          <span className="text-sm font-mono text-text-primary">
            {row.original.redshift !== null ? row.original.redshift.toFixed(4) : 'N/A'}
          </span>
        ),
        sortingFn: (rowA: { original: SpectrumTarget }, rowB: { original: SpectrumTarget }) => {
          const a = rowA.original.redshift ?? -1;
          const b = rowB.original.redshift ?? -1;
          return a - b;
        },
      } satisfies ColumnDef<SpectrumTarget>] : []),
      // Program column (spectra mode only — objects mode uses obj_programs).
      // `normal-case` opts out of the table's uppercase header style since
      // program slugs read awkwardly in all-caps.
      ...(!isObjectsMode ? [{
        id: 'program',
        minSize: 120,
        accessorFn: (row: SpectrumTarget) => row.program_name || row.program_slug,
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column} className="normal-case">Program</SortableHeader>
        ),
        cell: ({ row }: { row: { original: SpectrumTarget } }) => {
          const name = row.original.program_name;
          return (
            <span className="text-sm text-text-primary">
              {name || row.original.program_slug}
            </span>
          );
        },
        sortingFn: 'alphanumeric' as const,
      } satisfies ColumnDef<SpectrumTarget>] : []),
      // Quality column: objects mode only. Spectra inherit redshift_quality
      // from their parent object (we don't inspect spectra individually), so
      // showing it per-row in spectra mode is duplicated and confusing.
      ...(isObjectsMode ? [{
        accessorKey: 'redshift_quality' as const,
        minSize: 90,
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column}>Quality</SortableHeader>
        ),
        cell: ({ row }: { row: { original: SpectrumTarget } }) => {
          const quality = getQualityInfo(row.original.redshift_quality);
          return (
            <div className="flex items-center gap-1.5">
              <span>{quality.icon}</span>
              <span className="text-sm text-text-primary">{quality.short}</span>
            </div>
          );
        },
        sortingFn: 'basic' as const,
      } satisfies ColumnDef<SpectrumTarget>] : []),
      // Spectra mode: per-spectrum redshift_auto column
      ...(isSpectraMode ? [{
        id: 'redshift_auto',
        minSize: 120,
        accessorFn: (row: SpectrumTarget) => row.spectra[0]?.redshift_auto ?? null,
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column} className="normal-case">Redshift (auto)</SortableHeader>
        ),
        cell: ({ row }: { row: { original: SpectrumTarget } }) => {
          const z = row.original.spectra[0]?.redshift_auto;
          return (
            <span className="text-sm font-mono text-text-primary">
              {z != null ? z.toFixed(4) : '—'}
            </span>
          );
        },
        sortingFn: (a, b) => ((a.original.spectra[0]?.redshift_auto ?? -1) - (b.original.spectra[0]?.redshift_auto ?? -1)),
      } satisfies ColumnDef<SpectrumTarget>] : []),
      // Spectra mode: per-spectrum DQ flags column
      ...(isSpectraMode ? [{
        id: 'dq_flags',
        minSize: 130,
        accessorFn: (row: SpectrumTarget) => row.spectra[0]?.dq_flags ?? 0,
        header: () => <span>DQ</span>,
        cell: ({ row }: { row: { original: SpectrumTarget } }) => {
          const mask = row.original.spectra[0]?.dq_flags ?? 0;
          if (mask === 0) {
            return <span className="text-xs text-text-secondary dark:text-text-tertiary">—</span>;
          }
          const active = decodeBitmask(mask, DQ_FLAGS);
          const defs = DQ_FLAGS.filter(f => active.includes(f.value));
          return (
            <div className="flex flex-wrap gap-1 max-w-[180px]">
              {defs.map(f => (
                <span
                  key={f.key}
                  className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-[10px] font-medium"
                  style={{ backgroundColor: f.color, color: '#1a1a1a' }}
                  title={f.description}
                >
                  {f.icon} {f.short}
                </span>
              ))}
            </div>
          );
        },
        enableSorting: false,
      } satisfies ColumnDef<SpectrumTarget>] : []),
      // Objects mode: n_targets column
      ...(isObjectsMode ? [{
        id: 'n_targets',
        minSize: 90,
        accessorFn: (row: SpectrumTarget) => row.n_targets ?? 0,
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column} className="justify-center"># Observations</SortableHeader>
        ),
        cell: ({ row }: { row: { original: SpectrumTarget } }) => (
          <span className="text-sm text-text-primary text-center block">
            {row.original.n_targets ?? 0}
          </span>
        ),
        sortingFn: 'basic' as const,
      } satisfies ColumnDef<SpectrumTarget>] : []),
      // Objects mode: n_spectra column
      ...(isObjectsMode ? [{
        id: 'n_spectra',
        minSize: 90,
        accessorFn: (row: SpectrumTarget) => row.n_spectra ?? 0,
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column} className="justify-center"># Spectra</SortableHeader>
        ),
        cell: ({ row }: { row: { original: SpectrumTarget } }) => (
          <span className="text-sm text-text-primary text-center block">
            {row.original.n_spectra ?? 0}
          </span>
        ),
        sortingFn: 'basic' as const,
      } satisfies ColumnDef<SpectrumTarget>] : []),
      // Objects mode: photo_z column
      ...(isObjectsMode && photometry ? [{
        id: 'photo_z',
        minSize: 100,
        accessorFn: (row: SpectrumTarget) => row.photo_z ?? null,
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column} className="justify-end">Photo-z</SortableHeader>
        ),
        cell: ({ row }: { row: { original: SpectrumTarget } }) => (
          <span className="text-sm font-mono text-text-primary text-right block">
            {row.original.photo_z != null ? row.original.photo_z.toFixed(4) : '—'}
          </span>
        ),
        sortingFn: 'basic' as const,
      } satisfies ColumnDef<SpectrumTarget>] : []),
      // Objects mode: programs column
      ...(isObjectsMode ? [{
        id: 'obj_programs',
        minSize: 140,
        header: () => <span className="normal-case">Programs</span>,
        cell: ({ row }: { row: { original: SpectrumTarget } }) => {
          const programs = row.original.programs ?? [];
          return (
            <div className="flex flex-wrap gap-1">
              {programs.map((p) => (
                <span key={p} className="inline-flex items-center px-1.5 py-0.5 rounded text-xs font-medium bg-surface-2 text-text-secondary">
                  {p}
                </span>
              ))}
            </div>
          );
        },
        enableSorting: false,
      } satisfies ColumnDef<SpectrumTarget>] : []),
      // Objects mode: gratings column
      ...(isObjectsMode ? [{
        id: 'obj_gratings',
        minSize: 140,
        header: () => <span className="normal-case">Gratings</span>,
        cell: ({ row }: { row: { original: SpectrumTarget } }) => {
          const gratings = row.original.gratings ?? [];
          return (
            <div className="flex flex-wrap gap-1">
              {gratings.map((g) => (
                <span key={g} className="inline-flex items-center px-1.5 py-0.5 rounded text-xs font-medium bg-surface-2 text-text-secondary">
                  {g}
                </span>
              ))}
            </div>
          );
        },
        enableSorting: false,
      } satisfies ColumnDef<SpectrumTarget>] : []),
      // Objects mode: lists column
      ...(isObjectsMode ? [{
        id: 'obj_lists',
        minSize: 160,
        header: () => <span className="normal-case">Tags</span>,
        cell: ({ row }: { row: { original: SpectrumTarget } }) => {
          const lists = row.original.lists ?? [];
          if (lists.length === 0) return <span className="text-xs text-text-secondary dark:text-text-tertiary">---</span>;
          return (
            <div className="flex flex-wrap gap-1 max-w-[200px]">
              {lists.map((l) => (
                <Link
                  key={l.id}
                  href={`/nirspec/tags/${l.slug}`}
                  className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-full text-[10px] font-medium hover:opacity-80 transition-opacity"
                  style={{
                    backgroundColor: l.color ? `${l.color}40` : 'var(--color-surface-secondary)',
                    color: l.color || 'var(--color-text-secondary)',
                  }}
                  onClick={(e) => e.stopPropagation()}
                >
                  {l.icon && <span>{l.icon}</span>}
                  {l.name}
                </Link>
              ))}
            </div>
          );
        },
        enableSorting: false,
      } satisfies ColumnDef<SpectrumTarget>] : []),
      // Objects mode: max_snr column
      ...(isSpectraMode ? [] : [{
        id: 'max_snr',
        minSize: 90,
        accessorFn: (row: SpectrumTarget) => row.max_snr ?? 0,
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column}>S/N</SortableHeader>
        ),
        cell: ({ row }: { row: { original: SpectrumTarget } }) => (
          <span className="text-sm font-mono text-text-primary">
            {row.original.max_snr ? row.original.max_snr.toFixed(1) : 'N/A'}
          </span>
        ),
        sortingFn: 'basic' as const,
      } satisfies ColumnDef<SpectrumTarget>]),
      // Both modes: S/N in the filtered emission line, only while a line filter
      // is active (objects: the best member spectrum). Sorted server-side.
      //
      // sortUndefined 'last' rather than a +/-Infinity sentinel, here and on
      // the band columns below. TanStack returns early for 'first'/'last',
      // BEFORE the desc inversion, so a missing value sorts last in BOTH
      // directions — which is what the server's `NULLS LAST` does. A sentinel
      // is only right in one direction (its default sortUndefined: 1 falls
      // through to the inversion), so the client-side sort taken for small
      // result sets (isFullDataset) disagreed with the paginated order, with
      // adjacent-object navigation and with the CSV.
      ...activeLines.map((line) => ({
        id: `line_snr:${line}`,
        minSize: 100,
        accessorFn: (row: SpectrumTarget) => row.line_columns?.[line]?.snr ?? undefined,
        sortUndefined: 'last' as const,
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column} className="normal-case">{lineLabel(line)} S/N</SortableHeader>
        ),
        cell: ({ row }: { row: { original: SpectrumTarget } }) => {
          const snr = row.original.line_columns?.[line]?.snr;
          if (snr == null) return <span className="text-xs text-text-secondary dark:text-text-tertiary">—</span>;
          return (
            <span className={`text-sm font-mono ${snr >= 3 ? 'text-text-primary' : 'text-text-secondary'}`}>
              {snr.toFixed(1)}
            </span>
          );
        },
        sortingFn: 'basic' as const,
      } satisfies ColumnDef<SpectrumTarget>)),
      // Both modes: AB magnitude and S/N in each shown photometry band.
      // Object-level in both modes (photometry belongs to the sky position),
      // sorted server-side. A non-detection has no magnitude, so an em dash
      // there is data, not a missing value — its S/N, which can be negative,
      // is the cell next door. sortUndefined 'last' as for the lines above.
      ...activeBands.flatMap((band) => [{
        id: `band_mag:${band}`,
        minSize: 90,
        accessorFn: (row: SpectrumTarget) => row.band_columns?.[band]?.mag ?? undefined,
        sortUndefined: 'last' as const,
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column} className="normal-case">{band.toUpperCase()} mag</SortableHeader>
        ),
        cell: ({ row }: { row: { original: SpectrumTarget } }) => {
          const mag = row.original.band_columns?.[band]?.mag;
          if (mag == null) return <span className="text-xs text-text-secondary dark:text-text-tertiary">—</span>;
          return <span className="text-sm font-mono text-text-primary">{mag.toFixed(2)}</span>;
        },
        sortingFn: 'basic' as const,
      } satisfies ColumnDef<SpectrumTarget>, {
        id: `band_snr:${band}`,
        minSize: 100,
        accessorFn: (row: SpectrumTarget) => row.band_columns?.[band]?.snr ?? undefined,
        sortUndefined: 'last' as const,
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column} className="normal-case">{band.toUpperCase()} S/N</SortableHeader>
        ),
        cell: ({ row }: { row: { original: SpectrumTarget } }) => {
          const snr = row.original.band_columns?.[band]?.snr;
          if (snr == null) return <span className="text-xs text-text-secondary dark:text-text-tertiary">—</span>;
          return (
            <span className={`text-sm font-mono ${snr >= 3 ? 'text-text-primary' : 'text-text-secondary'}`}>
              {snr.toFixed(1)}
            </span>
          );
        },
        sortingFn: 'basic' as const,
      } satisfies ColumnDef<SpectrumTarget>]),
      // Spectra mode: signal_to_noise column (per-spectrum)
      ...(isSpectraMode ? [{
        id: 'signal_to_noise',
        minSize: 90,
        accessorFn: (row: SpectrumTarget) => row.spectra[0]?.signal_to_noise ?? 0,
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column}>S/N</SortableHeader>
        ),
        cell: ({ row }: { row: { original: SpectrumTarget } }) => {
          const snr = row.original.spectra[0]?.signal_to_noise;
          return (
            <span className="text-sm font-mono text-text-primary">
              {snr != null ? snr.toFixed(1) : 'N/A'}
            </span>
          );
        },
        sortingFn: 'basic' as const,
      } satisfies ColumnDef<SpectrumTarget>] : []),
      // Objects mode: max_exposure_time column
      ...(isSpectraMode ? [] : [{
        id: 'max_exposure_time',
        minSize: 110,
        accessorFn: (row: SpectrumTarget) => row.max_exposure_time ?? 0,
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column}>Exp. Time</SortableHeader>
        ),
        cell: ({ row }: { row: { original: SpectrumTarget } }) => (
          <span className="text-sm font-mono text-text-primary">
            {row.original.max_exposure_time ? `${row.original.max_exposure_time.toFixed(0)}s` : 'N/A'}
          </span>
        ),
        sortingFn: 'basic' as const,
      } satisfies ColumnDef<SpectrumTarget>]),
      // Spectra mode: exposure_time column (per-spectrum)
      ...(isSpectraMode ? [{
        id: 'exposure_time',
        minSize: 110,
        accessorFn: (row: SpectrumTarget) => row.spectra[0]?.exposure_time ?? 0,
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column}>Exp. Time</SortableHeader>
        ),
        cell: ({ row }: { row: { original: SpectrumTarget } }) => {
          const expTime = row.original.spectra[0]?.exposure_time;
          return (
            <span className="text-sm font-mono text-text-primary">
              {expTime != null ? `${expTime.toFixed(0)}s` : 'N/A'}
            </span>
          );
        },
        sortingFn: 'basic' as const,
      } satisfies ColumnDef<SpectrumTarget>] : []),
      // Grating column (spectra mode only) — sits next to Observation since
      // both describe the exposure setup.
      ...(isSpectraMode ? [{
        id: 'grating',
        minSize: 90,
        accessorFn: (row: SpectrumTarget) => row.spectra[0]?.grating ?? '',
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column}>Grating</SortableHeader>
        ),
        cell: ({ row }: { row: { original: SpectrumTarget } }) => (
          <span className="text-sm font-mono text-text-primary">
            {row.original.spectra[0]?.grating ?? 'N/A'}
          </span>
        ),
        sortingFn: 'alphanumeric' as const,
      } satisfies ColumnDef<SpectrumTarget>] : []),
      // Observation column (hidden in objects mode — objects span observations)
      ...(!isObjectsMode ? [{
        accessorKey: 'observation' as const,
        minSize: 150,
        header: ({ column }: { column: { getIsSorted: () => false | 'asc' | 'desc'; toggleSorting: (desc?: boolean) => void } }) => (
          <SortableHeader column={column}>Observation</SortableHeader>
        ),
        cell: ({ row }: { row: { original: SpectrumTarget } }) => (
          <span className="text-sm font-mono text-text-primary">
            {row.original.observation || 'N/A'}
          </span>
        ),
        sortingFn: 'alphanumeric' as const,
      } satisfies ColumnDef<SpectrumTarget>] : []),
      // Spectrum thumbnail (spectra mode only — no per-object thumbnails in
      // objects mode). Rendered last so the wide image cell doesn't squeeze
      // the textual columns when the viewport is narrow.
      ...(!isObjectsMode ? [{
        id: 'spectrum_thumbnail',
        minSize: 130,
        header: () => <span className="normal-case">Spectrum</span>,
        cell: ({ row }: { row: { original: SpectrumTarget } }) => (
          <SpectrumThumbnailInline
            spectra={isSpectraMode ? row.original.spectra.slice(0, 1) : row.original.spectra}
            width={120}
            height={40}
          />
        ),
        enableSorting: false,
      } satisfies ColumnDef<SpectrumTarget>] : []),
      // Status column (objects mode only). Hidden by default; auto-revealed
      // when the "Needs review only" filter is on.
      ...(isObjectsMode ? [{
        id: 'staleness',
        minSize: 110,
        header: () => <>Status</>,
        cell: ({ row }: { row: { original: SpectrumTarget } }) => (
          <StalenessBadge needsReview={row.original.needs_review ?? false} compact />
        ),
        enableSorting: false,
      } satisfies ColumnDef<SpectrumTarget>] : []),
    ],
    // readOnly (P6c-1) toggles the pin column; the rest were already omitted upstream
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [hasCoordinateSearch, currentFilterParams, isSpectraMode, isObjectsMode, activeLines, activeBands, readOnly, links, photometry]
  );

  // Convert column visibility state to TanStack Table format.
  // When the "Needs review only" filter is on, force-show the Status column
  // regardless of the user's saved preference — otherwise filtering down to
  // a queue of needs-review objects would hide the reason for the filter.
  const tableColumnVisibility = useMemo<VisibilityState>(() => {
    const visibility: VisibilityState = {};
    const forceStatusVisible = filters?.needs_review === true;
    columnConfig.forEach(col => {
      // Distance column is special - only include in visibility state when coordinate search is active
      // (avoids TanStack Table warning about referencing a non-existent column)
      if (col.id === 'distance') {
        if (hasCoordinateSearch) {
          visibility[col.id] = columnVisibility[col.id] !== false;
        }
      } else if (col.id === 'staleness' && forceStatusVisible) {
        visibility[col.id] = true;
      } else {
        visibility[col.id] = columnVisibility[col.id] !== false;
      }
    });
    return visibility;
  }, [columnVisibility, hasCoordinateSearch, columnConfig, filters?.needs_review]);

  // Internal pagination state for client-side mode
  const [internalPagination, setInternalPagination] = useState({
    pageIndex: 0,
    pageSize: 25,
  });

  const table = useReactTable({
    data: spectra,
    columns,
    state: {
      sorting: effectiveSorting,
      pagination: isFullDataset ? internalPagination : {
        pageIndex: page - 1, // TanStack uses 0-based index
        pageSize,
      },
      columnVisibility: tableColumnVisibility,
    },
    // Adaptive pagination: client-side for full dataset, server-side otherwise
    manualPagination: !isFullDataset,
    // Adaptive sorting: client-side for full dataset, server-side otherwise
    manualSorting: !isFullDataset,
    pageCount: isFullDataset ? undefined : totalPages,
    onSortingChange: handleSortingChange,
    onPaginationChange: isFullDataset ? setInternalPagination : undefined,
    getCoreRowModel: getCoreRowModel(),
    // Only use client-side sorting/pagination when we have the full dataset
    getSortedRowModel: isFullDataset ? getSortedRowModel() : undefined,
    getPaginationRowModel: isFullDataset ? getPaginationRowModel() : undefined,
  });

  // Count visible columns for colspan calculations
  const visibleColumnCount = table.getVisibleLeafColumns().length;

  // Get visible column IDs string for row memoization
  const visibleColumnIds = table.getVisibleLeafColumns().map(c => c.id).join(',');

  // Filter columns for visibility dropdown - exclude distance when not in coord search mode
  const availableColumnsForDropdown = useMemo(() => {
    return columnConfig.filter(col => col.id !== 'distance' || hasCoordinateSearch);
  }, [hasCoordinateSearch, columnConfig]);

  return (
    <Card className="overflow-hidden">
      {/* Table header with view mode toggle, column visibility, and download dropdowns */}
      <div className="flex items-center justify-between px-4 py-2 bg-surface-2 border-b border-border">
        <div className="flex items-center gap-3">
          <span className="text-sm text-text-secondary">
            {loading ? 'Loading...' : `${total.toLocaleString()} ${isObjectsMode ? 'unique objects' : 'spectra'}`}
          </span>
          {/* View mode toggle */}
          {onViewModeChange && (
            <>
              <div className="flex items-center bg-card-hover rounded-md p-0.5">
                {(['objects', 'spectra'] as const).map((mode) => (
                  <button
                    key={mode}
                    onClick={() => onViewModeChange(mode)}
                    className={`px-2.5 py-1 text-xs font-medium rounded transition-colors ${
                      viewMode === mode
                        ? 'bg-card text-text-primary shadow-sm'
                        : 'text-text-secondary hover:text-text-primary'
                    }`}
                  >
                    {mode.charAt(0).toUpperCase() + mode.slice(1)}
                  </button>
                ))}
              </div>
              <ViewModeTooltip />
            </>
          )}
        </div>
        <div className="flex items-center gap-1">
          {canInspect && isObjectsMode && spectra.length > 0 && (
            <Link
              href={`/inspect?start=${encodeURIComponent(spectra[0].target_name)}&${currentFilterParams?.toString() || ''}`}
              onClick={() => {
                const rows = table.getRowModel().rows;
                const visibleIds = rows.map(r => r.original.target_name);
                const pageIndex = table.getState().pagination.pageIndex;
                const ps = table.getState().pagination.pageSize;
                setNavCache({
                  ids: visibleIds,
                  filters: currentFilterParams?.toString() || '',
                  sort: `${sortColumn}_${sortDirection}`,
                  pageStart: pageIndex * ps,
                  total,
                }, source.key);
              }}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-medium rounded-lg bg-primary hover:bg-primary-hover text-on-primary transition-colors"
              title="Streamlined fullscreen view for rapid quality inspection. Auto-filters to uninspected objects and supports keyboard shortcuts for efficient review."
            >
              <ScanEye className="w-3.5 h-3.5" />
              Inspect
            </Link>
          )}
          {filters && !readOnly && (
            <DownloadDropdown
              totalCount={total}
              filters={filters}
              sortColumn={sortColumn}
              sortDirection={sortDirection}
              viewMode={viewMode}
              loading={loading}
            />
          )}
          {/* a release or snapshot: the filtered list as CSV (a snapshot's is the reader's own rows) */}
          {source.api && total > 0 && (
            <a
              href={sourceUrl(source, `/api/export?${(() => {
                const p = new URLSearchParams(currentFilterParams?.toString() ?? '');
                p.set('view', viewMode);
                p.delete('page');
                p.delete('pageSize');
                return p.toString();
              })()}`)}
              download
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-medium rounded-lg border border-border text-text-secondary hover:text-text-primary hover:bg-card-hover transition-colors"
            >
              <Download className="w-3.5 h-3.5" />
              CSV
            </a>
          )}
          {source.api && total > 0 && <SourceFitsButton source={source} params={currentFilterParams} viewMode={viewMode} />}
          <ColumnVisibilityDropdown
            columns={availableColumnsForDropdown}
            visibility={columnVisibility}
            onChange={setColumnVisibility}
          />
        </div>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full">
          <thead className="bg-table-header border-b border-border">
            {table.getHeaderGroups().map((headerGroup) => (
              <tr key={headerGroup.id}>
                {headerGroup.headers.map((header) => (
                  <th
                    key={header.id}
                    className="px-4 py-3 text-left text-xs font-medium text-text-secondary uppercase tracking-wider"
                    style={{ width: `${header.getSize()}px` }}
                  >
                    {header.isPlaceholder
                      ? null
                      : flexRender(header.column.columnDef.header, header.getContext())}
                  </th>
                ))}
              </tr>
            ))}
          </thead>
          <tbody className="bg-card divide-y divide-border">
            {loading ? (
              // Loading state: show skeleton rows matching visible columns
              <TableSkeleton
                rows={isFullDataset ? Math.min(pageSize, 10) : pageSize}
                columns={table.getVisibleLeafColumns().map(c => c.columnDef)}
              />
            ) : error ? (
              // Error state: show error message
              <tr>
                <td colSpan={visibleColumnCount} className="px-4 py-16 text-center">
                  <div className="bg-red-50 dark:bg-red-950 border border-red-200 dark:border-red-900 rounded-lg p-4 inline-block">
                    <p className="text-red-800 dark:text-red-400">{error}</p>
                  </div>
                </td>
              </tr>
            ) : spectra.length === 0 ? (
              // Empty state: show message
              <tr>
                <td colSpan={visibleColumnCount} className="px-4 py-12 text-center text-text-secondary">
                  No results found.
                  <p className="text-sm mt-2">
                    If you&apos;re looking for proprietary data, you may need to enter an access code on your profile page.
                  </p>
                </td>
              </tr>
            ) : (
              // Data rows - using memoized row component to prevent unnecessary re-renders
              table.getRowModel().rows.map((row) => (
                <SpectraTableRow
                  key={row.id}
                  row={row}
                  visibleColumnIds={visibleColumnIds}
                />
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* Always show pagination footer */}
      <div className="border-t border-border">
        <TablePagination
          pageIndex={table.getState().pagination.pageIndex}
          pageSize={table.getState().pagination.pageSize}
          totalRows={total}
          loading={loading}
          onPageChange={(pageIndex) => {
            if (isFullDataset) {
              // Client-side pagination - update internal state
              setInternalPagination(prev => ({ ...prev, pageIndex }));
            } else {
              // Server-side pagination - notify parent
              onPageChange(pageIndex + 1);
            }
          }}
          onPageSizeChange={(newPageSize) => {
            if (isFullDataset) {
              // Client-side pagination - update internal state
              setInternalPagination({ pageIndex: 0, pageSize: newPageSize });
            } else {
              // Server-side pagination - notify parent
              onPageSizeChange(newPageSize);
            }
          }}
        />
      </div>
    </Card>
  );
};
