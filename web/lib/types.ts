// TypeScript type definitions for CAMPFIRE
// Matches the Supabase database schema

import type { ImagingInstrument } from './imaging-instruments';
import { REDSHIFT_QUALITY } from '@/lib/flags';

// ============================================
// Database Tables
// ============================================

export interface UserProfile {
  user_id: string;
  username: string;
  full_name: string;
  created_at: string;
  is_group_account: boolean;
  can_comment: boolean;
  can_inspect: boolean;
  is_admin?: boolean;
  // Share links: a synthetic principal backing
  // one share_links row. Read-only by CHECK constraint, scoped to one field or
  // observation by RLS, and shown a stripped nav.
  is_link_account?: boolean;
  // Reads the live catalog once live_needs_internal() is on (admin-set, or by a proprietary grant).
  is_internal: boolean;
  preferences?: UserPreferences;
}

// ============================================
// User Preferences
// ============================================

export type ThemeSetting = 'light' | 'dark' | 'system';
export type FluxUnit = 'fnu' | 'flambda';
export type Colorscale2D = 'Viridis' | 'Plasma' | 'Inferno' | 'Magma' | 'Cividis' | 'Greys';
// Canonical option list for UI pickers (Settings, plot controls)
export const COLORSCALE_2D_OPTIONS: Colorscale2D[] = ['Viridis', 'Plasma', 'Inferno', 'Magma', 'Cividis', 'Greys'];

// ============================================
// Accent Color System
// ============================================

export type AccentColorName = 'ember' | 'magenta' | 'blue' | 'emerald' | 'red' | 'orange' | 'violet' | 'cyan' | 'lime';

export interface AccentColor {
  name: AccentColorName;
  label: string;
  light: string;      // Vibrant for light mode
  dark: string;       // Muted/pale for dark mode
  hover: {
    light: string;
    dark: string;
  };
}

// Accent colors with light/dark mode variants
// Dark mode uses more muted/pale versions for better contrast
export const ACCENT_COLORS: AccentColor[] = [
  // Ember — Direction 2 (Ember & Dusk) signature accent. AA-verified on card/dusk surfaces.
  { name: 'ember', label: 'Ember', light: '#c63f0c', dark: '#fb923c', hover: { light: '#ad3408', dark: '#fdba74' } },
  { name: 'magenta', label: 'Magenta', light: '#c026d3', dark: '#e879f9', hover: { light: '#a21caf', dark: '#f0abfc' } },
  { name: 'blue', label: 'Blue', light: '#2563eb', dark: '#60a5fa', hover: { light: '#1d4ed8', dark: '#93c5fd' } },
  { name: 'emerald', label: 'Emerald', light: '#059669', dark: '#34d399', hover: { light: '#047857', dark: '#6ee7b7' } },
  { name: 'red', label: 'Red', light: '#dc2626', dark: '#f87171', hover: { light: '#b91c1c', dark: '#fca5a5' } },
  { name: 'orange', label: 'Orange', light: '#ea580c', dark: '#fb923c', hover: { light: '#c2410c', dark: '#fdba74' } },
  { name: 'violet', label: 'Violet', light: '#7c3aed', dark: '#a78bfa', hover: { light: '#6d28d9', dark: '#c4b5fd' } },
  { name: 'cyan', label: 'Cyan', light: '#0891b2', dark: '#22d3ee', hover: { light: '#0e7490', dark: '#67e8f9' } },
  { name: 'lime', label: 'Lime', light: '#65a30d', dark: '#a3e635', hover: { light: '#4d7c0f', dark: '#bef264' } },
];

export const DEFAULT_ACCENT_COLOR: AccentColorName = 'ember';

// Helper to get accent color by name
export function getAccentColor(name: AccentColorName): AccentColor {
  return ACCENT_COLORS.find(c => c.name === name) || ACCENT_COLORS[0];
}

// ============================================
// User Preferences
// ============================================

export interface SpectrumPreferences {
  fluxUnit: FluxUnit;
  colorscale2D: Colorscale2D;
  snrMin: number;
  snrMax: number;
}

// Reference to an object pinned from the NIRSpec table. Deliberately minimal:
// user_profiles is readable by all authenticated users (see policies.sql), so
// preferences must not cache catalog metadata (coordinates, redshift, …) that
// the targets/objects RLS policies would hide from other users. Display
// metadata is resolved at render time via getPinnedObjectsMetadata, which
// runs under the viewer's own RLS scope. `route` records which detail page
// the id belongs to — spectra-mode rows without a parent object pin the
// target itself.
export interface PinnedObject {
  target_id: string;
  route: 'objects' | 'targets';
  pinned_at: string;
}

// Display metadata for a pinned object, resolved per-viewer at render time.
export interface PinnedObjectMetadata {
  field: string;
  redshift: number | null;
  redshift_quality: number;
}

export const MAX_PINNED_OBJECTS = 12;

export interface UserPreferences {
  theme: ThemeSetting;
  accentColor: AccentColorName;
  spectrum: SpectrumPreferences;
  pinnedObjects: PinnedObject[];
}

export const DEFAULT_SPECTRUM_PREFERENCES: SpectrumPreferences = {
  fluxUnit: 'flambda',
  colorscale2D: 'Viridis',
  snrMin: -5,
  snrMax: 10,
};

export const DEFAULT_USER_PREFERENCES: UserPreferences = {
  theme: 'system',
  accentColor: DEFAULT_ACCENT_COLOR,
  spectrum: DEFAULT_SPECTRUM_PREFERENCES,
  pinnedObjects: [],
};

export interface AccessCode {
  id: string;
  code: string;
  description: string | null;
  grants_all_programs: boolean;
  program_slugs: string[] | null;
  created_by: string | null;
  created_at: string;
  expires_at: string | null;
  max_uses: number | null;
  use_count: number;
  is_active: boolean;
}

export interface CodeRedemption {
  id: string;
  code_id: string;
  user_id: string;
  redeemed_at: string;
}

export interface Program {
  program_slug: string;
  program_name: string | null;
  pi_name: string | null;
  description: string | null;
  is_public: boolean;
  cycle: number | null;
  jwst_pids?: number[];
  created_at: string;
}

export interface UserProgramAccess {
  user_id: string;
  program_slug: string;
  granted_at: string;
  granted_by: string | null;
}

// Account request status types
export type AccountRequestStatus = 'pending' | 'approved' | 'rejected';

export interface AccountRequest {
  id: number;
  email: string;
  full_name: string;
  status: AccountRequestStatus;
  is_admin: boolean;
  can_comment: boolean;
  program_slugs: string[];
  created_at: string;
  reviewed_at: string | null;
  reviewed_by: string | null;
  reviewed_by_name?: string; // Joined from user_profiles
  rejection_reason: string | null;
}

// Spectra-mode rows: redshift / redshift_quality / last_inspected_* fields
// are pulled from the parent object by the spectra RPC and surfaced here so
// the table renderer can type them as `DbTarget`.
//
// `target_id` is the row's integer key: the target's (targets.target_id) for
// the live spectra RPC, the spectrum's for a release or snapshot in spectra
// mode. In objects mode the table reuses this shape for an object row:
// `target_id` then holds the object's key and `target_name` the object's name.
export interface DbTarget {
  target_id: number;
  target_name: string;
  program_slug: string;
  field: string;
  observation: string;
  ra: number;
  dec: number;
  redshift: number | null;           // From parent object
  redshift_auto: number | null;      // The object's (objects mode) or the spectrum's (spectra mode)
  redshift_inspected: number | null; // From parent object
  redshift_quality: number;          // From parent object
  last_inspected_at: string | null;  // From parent object
  last_inspected_by: string | null;
  created_at: string;
  updated_at: string;
  distance?: number | null;          // Only present when coordinate search is active (in degrees)
}

/** An inspector's mark: do not use this spectrum for measurements. It is
 *  separate from the object's redshift quality. */
export interface SpectrumMark {
  do_not_use?: boolean;
  do_not_use_note?: string | null;
  do_not_use_by?: string | null;
  do_not_use_at?: string | null;
  /** Reprocessed since the mark was set or last reviewed. */
  do_not_use_changed?: boolean;
}

/** One exposure of a spectrum as its file records it (an entry of `spectra.exposures`). */
export interface CombinedExposure {
  name: string;
  exptime: number | null;
  /** The exposure numbers subtracted as background; empty for an exposure
   *  left out of the spectrum, null when not recorded. */
  bkg: number[] | null;
  /** The background was chosen by hand. */
  bkg_override: boolean;
  /** The slitlet's shutters masked as stuck closed, numbered from 1. */
  stuck: number[];
}

export interface Spectrum extends SpectrumMark {
  /** spectra.spectrum_id, the integer key. */
  spectrum_id: number;
  /** Stable filename-derived name (basename of fits_path with `_spec.fits` stripped). */
  spectrum_name: string;
  target_name: string;  // FK to targets.target_name
  grating: string;
  /** NIRSpec filter paired with the grating (#683); null until backfilled. */
  filter?: string | null;
  fits_path: string;
  cfpipe_version: string | null;
  /** Science-content sha256 (P0b); null until backfilled / redeployed. */
  science_hash?: string | null;
  signal_to_noise: number | null;
  exposure_time: number | null;
  created_at: string;
  redshift_auto?: number | null;
  /** zfit scalars persisted at deploy (perf T2-D2, #508); null = no fit, or a
   *  row that predates the columns (the fit summary then fetches the sidecar). */
  chi2_min?: number | null;
  confidence?: number | null;
  /** Microns: the valid range, and the detector gap when there is one. Null
   *  (or absent, in an older release) when not recorded. */
  wave_min?: number | null;
  wave_max?: number | null;
  gap_min?: number | null;
  gap_max?: number | null;
  /** `optimal`, the boxcar used instead, or `aperture` for an IFU spectrum. */
  extraction?: string | null;
  exposures?: CombinedExposure[] | null;
  has_stuck_shutter?: boolean | null;
  has_bkg_override?: boolean | null;
  // Pre-generated SVG thumbnails (included when p_include_thumbnails=true in RPC)
  thumbnail_svg_fnu?: string | null;
  thumbnail_svg_flambda?: string | null;
}

export interface Comment {
  id: number;
  target_id: number | null;
  object_id: number | null;
  user_id: string;
  content: string;
  created_at: string;
  edited_at: string | null;
  is_deleted: boolean;
}

// Object lists (replaces object_flags bitmask)
export interface ObjectList {
  id: number;
  name: string;
  slug: string;
  description: string | null;
  visibility: 'private' | 'public_read' | 'public_edit';
  is_system: boolean;
  color: string | null;
  icon: string | null;
  created_by: string | null;
  created_at: string;
  updated_at: string;
  // Role granted to the CURRENT user via object_list_shares (issue #450).
  // Attached by the list server actions; null/undefined when not shared.
  shared_role?: ListShareRole | null;
}

// Per-user sharing grants on lists (issue #450)
export type ListShareRole = 'viewer' | 'editor';

export interface ObjectListShare {
  id: number;
  list_id: number;
  user_id: string;
  role: ListShareRole;
  granted_by: string | null;
  granted_at: string;
}

export interface ObjectListShareWithUser extends ObjectListShare {
  username: string | null;
  full_name: string | null;
}

export interface ObjectListMember {
  id: number;
  list_id: number;
  object_id: number | null;
  ra: number;
  dec: number;
  notes: string | null;
  added_by: string | null;
  added_at: string;
}

export interface ObjectListWithMembership extends ObjectList {
  is_member: boolean;
}

export interface ObjectListOverview extends ObjectList {
  member_count: number;
  creator_name: string | null;
}

export interface ObjectListMemberWithObject extends ObjectListMember {
  object: {
    object_id: number;
    object_name: string;
    field: string;
    ra: number;
    dec: number;
    redshift: number | null;
    redshift_quality: number;
    n_spectra: number;
    max_snr: number | null;
  } | null;
}

export interface FlagAuditLog {
  id: number;
  // Exactly one of these three is non-null (check constraint).
  target_id: number | null;
  object_id: number | null;
  spectrum_id: number | null;
  user_id: string;
  field_name: string;
  old_value: number | null;
  new_value: number | null;
  changed_at: string;
}

export interface FlagDefinition {
  category: string;
  bit_position: number | null;
  value: number;
  label: string;
  short_label: string | null;
  icon: string | null;
  color: string | null;
  description: string | null;
}

// A row of `mosaics` (the mosaic index of every imaging instrument; the type
// keeps its name from when the table was NIRCam's alone).
export interface NircamImage {
  mosaic_id?: number;
  /** Imaging instrument token (lib/imaging-instruments.ts). */
  instrument?: string;
  field: string;
  tile: string;
  filter: string;
  pixel_scale: string;
  extension: string;  // sci, err, rms, srcmask
  epoch?: string;     // exposure-subset name ('' = full field)
  file_path: string;
  file_size?: number; // logical (uncompressed) bytes, if available
  /** Bytes as stored in the bucket for gzipped mosaics (registry
   *  stored_size_bytes); undefined = stored verbatim or not yet recorded. */
  file_size_stored?: number;
}

// A per-(field, instrument, filter) exposure-coverage map (product_type
// '<instrument>_expmap', sourced from the storage_objects registry). Unlike
// mosaics there is one fiducial map per field/instrument/filter — no
// tile/extension axes.
export interface NircamExpmap {
  field: string;
  /** Imaging instrument token (lib/imaging-instruments.ts). */
  instrument: string;
  filter: string;
  storage_key: string;
  file_size?: number; // size_bytes from the registry, if available
  /** Expmap grid scale, formatted like the mosaic column ('500mas'). Comes from
   *  the field's coverage of that instrument (one grid per instrument of a
   *  field, not per object); null when the deploy recorded none. */
  pixel_scale: string | null;
}

/** One instrument's sky coverage of a field, from its layout JSON at deploy
 *  (the SQL field_coverage() map's values). */
export interface FieldCoverage {
  area_arcmin2?: number;
  area_deg2?: number;
  pixel_scale_arcsec?: number;
  deployment_id?: number;
}

// One row of the /imaging landing grid (get_nircam_fields RPC + a presigned
// layout-plot URL). Coverage areas and center come from the `fields` table
// and are null until the field's first post-redesign deploy.
export interface NircamFieldCard {
  field: string;
  display_name: string;
  center_ra: number | null;
  center_dec: number | null;
  coverage_area_arcmin2: number | null;
  coverage_area_deg2: number | null;
  n_filters: number;
  n_tiles: number;
  n_files: number;
  total_bytes: number;
  last_updated: string | null;
  layout_url: string | null;  // presigned <field>_layout.png GET, if deployed
  /** The imaging instruments with a visible mosaic of the field. */
  instruments?: string[];
  /** Sky coverage per instrument. `coverage_area_*` above are NIRCam's; a
   *  field without NIRCam has its area here only. */
  coverage?: Record<string, FieldCoverage> | null;
}

/** Reduction provenance of one instrument's latest published deployment. */
export interface ImagingProvenance {
  cfpipe_version: string | null;
  /** The calibration software's version: jwst for a JWST instrument, the
   *  HST calibration software's for an HST one. */
  cal_version: string | null;
  crds_context: string | null;
}

// The /imaging/[field] overview (get_nircam_field_summary RPC): the card fields
// plus the per-field facet arrays that drive the metadata grid.
export interface NircamFieldSummary extends Omit<NircamFieldCard, 'layout_url'> {
  filters: string[];
  tiles: string[];
  pixel_scales: string[];
  extensions: string[];
  epochs: string[];
  /** Provenance of the latest published deployment (deployments table);
   *  null when no deployment row is visible. */
  cfpipe_version: string | null;
  /** Science-content sha256 (P0b); null until backfilled / redeployed. */
  science_hash?: string | null;
  cal_version: string | null;
  crds_context: string | null;
  /** The same, per instrument (each instrument is deployed on its own); the
   *  three fields above are NIRCam's when the field has NIRCam mosaics. */
  provenance_by_instrument?: Record<string, ImagingProvenance>;
}

// One row of the field-page data-products table: a mosaic (from mosaics)
// or an exposure map folded in as a synthetic `extension: 'exp'` row with no
// tile/scale axes. `file_path` doubles as the canonical storage key for both
// kinds — the download action routes on `kind`.
export interface NircamProductRow {
  kind: 'mosaic' | 'expmap';
  /** Imaging instrument token (lib/imaging-instruments.ts). */
  instrument: string;
  field: string;
  filter: string;
  tile: string | null;        // null on expmap rows
  pixel_scale: string | null; // null on expmap rows
  extension: string;          // sci, err, wht, srcmask, exp (per-tile), ... or 'exp' (field expmap)
  epoch?: string;             // '' = full field (mosaics only)
  file_path: string;          // canonical storage key
  file_size?: number;         // logical (uncompressed) bytes
  file_size_stored?: number;  // bucket bytes for gzipped mosaics (else undefined)
}

// NIRCam pipeline step names. Matches campfire_pipeline.common.cfp.CFP_KEYS
// order: 'uncal' means raw exists but no canonical file yet; each subsequent
// value is the name of the highest-completed step (process phase →
// detector1..jhat, combine phase → apply_mask..outlier).
export const NIRCAM_STAGES = [
  'uncal',
  'detector1',
  'jackknife',
  'persistence',
  'wisp',
  'image2',
  'edge',
  'bkg',
  'diag_striping',
  'wcs_shift',
  'preview',
  'jhat',
  'apply_mask',
  'bad_pixel',
  'outlier',
] as const;
export type NircamStage = typeof NIRCAM_STAGES[number];

// A polygon in image-pixel coordinates, FITS 1-indexed (DS9 `image` frame),
// suitable for round-tripping through ds9 .reg files and the `regions` library.
export interface MaskPolygon {
  id: string;                      // client-generated uuid
  vertices: [number, number][];    // [[x, y], ...] in DS9 image coords (1-indexed)
  label?: string;
  source: 'imported' | 'web';
  original_frame?: 'fk5' | 'icrs' | 'image' | string;
  imported_from?: string;
  imported_at?: string;
  copied_from?: string;            // exposure filename this polygon was pasted from
  copied_at?: string;
  created_at?: string;
  modified_at?: string;
}

export interface MaskRegionsPayload {
  version: 1;
  polygons: MaskPolygon[];
}

// A row of the `exposures` review table, any imaging instrument. (The name is
// from when the table was NIRCam's alone; `stage` is NIRCam's list for a NIRCam
// row and the instrument's own step name for another.)
export interface NircamExposure {
  id: number;
  instrument: ImagingInstrument;
  field: string;
  filter: string;
  detector: string;
  filename: string;
  visit: string | null;
  date_obs: string | null;
  ra_center: number | null;
  dec_center: number | null;
  stage: NircamStage | (string & {});
  review_status: 'pending' | 'approved' | 'excluded';
  correction: 'none' | 'needed' | 'done';
  png_path: string | null;
  full_png_path: string | null;
  image_width: number | null;
  image_height: number | null;
  mask_regions: MaskRegionsPayload | null;
  notes: string | null;
  /**
   * When the review fields were last decided (client decision time, ISO).
   * Last-writer-wins token for the triage review API: a retried or duplicated
   * save carrying an older stamp is rejected server-side. Null until the row
   * has been triaged through the outbox path.
   */
  review_decided_at: string | null;
  created_at: string;
  updated_at: string;
}

// NIRSpec rate-file detector triage (NIRSpec review loop, P2/P3). Detector-grain
// analogue of NircamExposure: source-independent rate-level masks reviewed on the
// web. Mirrors the supabase nirspec_rate_exposures table.
export interface NirspecRateExposure {
  id: number;
  observation: string;
  exposure_root: string;
  detector: string;               // 'nrs1' | 'nrs2'
  filename: string;
  grating: string | null;
  image_width: number | null;
  image_height: number | null;
  storage_key: string | null;     // canonical nirspec_rate key for the FITS proxy
  stage: string;
  review_status: 'pending' | 'approved' | 'excluded';
  mask_regions: MaskRegionsPayload | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

// NIRSpec nods-renderer grid row (review loop P4/P5). One per canonical per-source
// spectrum-exposure; the web nods renderer groups these as rows=(exp_group, nod) ×
// cols=detector per source. Mirrors the supabase spectrum_exposures table. NB:
// exposure_root here is the 2-token pipeline root (nod split out) — different
// semantics from NirspecRateExposure.exposure_root (3 tokens).
export interface SpectrumExposure {
  id: number;
  observation: string;
  exposure_root: string;
  nod: string;
  detector: string;               // 'nrs1' | 'nrs2'
  source_id: number;
  exp_group: number | null;
  grating: string | null;
  filename: string;
  storage_key: string | null;     // canonical nirspec_spectrum_exposure key
  image_width: number | null;
  image_height: number | null;
  stage: string;
  review_status: 'pending' | 'approved' | 'excluded';
  notes: string | null;
  created_at: string;
  updated_at: string;
}

// Source-scoped editable review flags for the NIRSpec nods loop (P6). One row per
// (observation, exposure_root, source_id). Both jsonb channels mirror the local
// reference/nirspec/<obs>/ TOMLs 1:1: stuck_shutters is an ordinal list [1,2,3];
// bkg_overrides is {nod: [bkg nods]} keyed by exposure-sequence number (e.g. {"3":[1]}).
export interface NirspecSourceReview {
  id: number;
  observation: string;
  exposure_root: string;
  source_id: number;
  // null = no entry; [] = reviewed, none stuck (the auto-detector respects it).
  stuck_shutters: number[] | null;
  // Who wrote the stuck entry: typed into the TOML, set here, or auto-detected.
  // null beside a list = unknown (older rows); the CLI reads it as 'hand'.
  stuck_source: 'hand' | 'web' | 'auto' | null;
  bkg_overrides: Record<string, number[]> | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

// One entry in observations.pointings — a NIRSpec MSA pointing.
export interface Pointing {
  msametid: number; // smallest of the mask's MSAMETIDs; unique only with visit_ids[0]
  msametfl: string;
  visit_ids?: string[]; // absent on pointings grouped by MSAMETID alone
  ra_center: number;
  dec_center: number;
  pa_aper: number;
  gratings: string[];
  filters: string[];
  jwst_program: number;
  jwst_obs_ids: string[];
  n_exposures: number;
  n_dithers: number;
  exptime_total: number;
  date_obs_start: string;
  date_obs_end: string;
  footprint: number[][][]; // 4 quadrants × 4 corners × [ra, dec]
}

// ============================================
// Frontend-specific Types
// ============================================

// Extended target with joined data for display
export interface SpectrumTarget extends DbTarget {
  program_name?: string;
  spectra: Spectrum[];
  max_snr?: number;
  max_exposure_time?: number;
  /** S/N in the filtered emission line (objects: best member spectrum);
   *  present only while a line filter is active. */
  line_snr?: number | null;
  /** AB magnitude and S/N in the filtered photometry band; present only while
   *  a band filter is active. Object-level in both view modes — photometry
   *  belongs to the sky position, so every grating of one object reports the
   *  same pair. */
  band_mag?: number | null;
  band_snr?: number | null;
  /** The shown lines' S/N and flux keyed by line (phase 3c, #660; objects:
   *  the best member spectrum's); null when none is shown. */
  line_columns?: Record<string, { snr: number | null; flux: number | null }> | null;
  /** The shown bands' magnitude and S/N keyed by band; null when none is shown. */
  band_columns?: Record<string, { mag: number | null; snr: number | null }> | null;
  num_gratings?: number;
  comments?: CommentWithUser[];
  /** The parent object's name (spectra mode). */
  parent_object_name?: string;
  // Objects mode fields (populated when viewing objects)
  n_targets?: number;
  n_spectra?: number;
  programs?: string[];
  gratings?: string[];
  photo_z?: number | null;
  has_photometry?: boolean;
  member_targets?: { target_name: string; program_slug: string; observation: string }[];
  lists?: { id: number; name: string; slug: string; icon: string | null; color: string | null }[];
  last_data_change_at?: string | null;
  /** P3: the server-maintained badge flag. */
  needs_review?: boolean;
}

// Member targets are stateless provenance — inspection state lives on the
// parent object.
export interface ObjectMemberTarget {
  /** targets.target_id, the integer key. */
  target_id: number;
  target_name: string;
  program_slug: string;
  program_name: string;
  observation: string;
  ra: number;
  dec: number;
  max_snr: number | null;
  max_exposure_time: number | null;
  spectra: Spectrum[];
}

// Photometry band measurement
export interface PhotometryBand {
  flux: number;
  flux_err: number;
  wav?: number;
  wav_min?: number;
  wav_max?: number;
}

// Photometric catalog cross-match data
export interface ObjectPhotometry {
  catalog_name: string;
  catalog_id: string;
  match_distance_arcsec: number;
  photometry: {
    flux_unit: string;
    bands: Record<string, PhotometryBand>;
  };
  photo_z: number | null;
  photo_z_err_lo: number | null;
  photo_z_err_hi: number | null;
  has_pz: boolean;
}

export interface ObjectDetail {
  /** objects.object_id, the integer key. */
  object_id: number;
  object_name: string;
  field: string;
  ra: number;
  dec: number;
  n_targets: number;
  n_spectra: number;
  programs: string[];
  gratings: string[];
  max_snr: number | null;
  max_exposure_time: number | null;
  redshift: number | null;
  redshift_quality: number;
  redshift_inspected: number | null;
  redshift_auto: number | null;
  // True when redshift_inspected was auto-pinned from redshift_auto at sign-off
  // (inspector accepted the auto-fit rather than typing a number). The UI
  // suppresses the "(overridden)" hint and shows an empty override input when
  // this is true. False for explicit user-typed overrides and for
  // uninspected/impossible rows.
  inspected_used_auto: boolean;
  last_inspected_at: string | null;
  last_inspected_by: string | null;
  last_data_change_at: string | null;
  /** P3: true iff a quality 1-3 object's published
   *  member spectra differ from the set the inspector saw at sign-off. Maintained
   *  by the database. */
  needs_review: boolean;
  version: number;
  is_active: boolean;
  photo_z: number | null;
  photo_z_err_lo: number | null;
  photo_z_err_hi: number | null;
  has_photometry: boolean;
  created_at: string;
  member_targets: ObjectMemberTarget[];
  photometry: ObjectPhotometry | null;
}

/**
 * What the object page renders first (perf T2-E, #510): the object row plus
 * its access-scoped member targets and spectra — everything the header, the
 * sidebar and the comparison plot need. Photometry streams behind it as a
 * promise (see loadObjectPhotometry in lib/server/objects.ts); ObjectDetail
 * is the two joined, for the inspection-mode callers that want one payload.
 */
export type ObjectHeader = Omit<ObjectDetail, 'photometry'>;

// Comment with user profile info
export interface CommentWithUser extends Comment {
  user_profile?: UserProfile;
}

export interface FilterState {
  programs: string[];
  fields: string[];
  gratings: string[];
  redshift_quality: number[];
  snr_range: [number, number];
  flags: number[];
}

// ============================================
// Profile Stats & Activity Types
// ============================================

export interface ProfileStats {
  targets_inspected: number;
  comments_posted: number;
  last_activity: string | null;
}

export interface CommentHistoryItem {
  id: number;
  content: string;
  created_at: string;
  edited_at: string | null;
  target_db_id: number | null;
  target_display_id: string | null;
  object_db_id: number | null;
  object_display_id: string | null;
}

export interface ProfileRecentComments {
  items: CommentHistoryItem[];
  total_count: number;
}

// ============================================
// Constants
// ============================================

// Derived from REDSHIFT_QUALITY so the two exports can't drift apart.
// Consumers of QUALITY_LABELS expect the FlagDefinition shape (`short_label`,
// nullable fields); REDSHIFT_QUALITY uses `short` with non-nullable fields.
export const QUALITY_LABELS: FlagDefinition[] = REDSHIFT_QUALITY.map(q => ({
  category: 'redshift_quality',
  bit_position: null,
  value: q.value,
  label: q.label,
  short_label: q.short,
  icon: q.icon,
  color: q.color,
  description: q.description,
}));

// Map-marker color per redshift_quality (0–4).
export const MARKER_QUALITY_COLORS: Record<number, string> = {
  0: '#9ca3af', // Not inspected - gray
  1: '#ef4444', // Impossible - red
  2: '#f97316', // Tentative - orange
  3: '#f59e0b', // Probable - amber
  4: '#22c55e', // Secure - green
};

export const GRATINGS = ['PRISM', 'G140H', 'G140M', 'G235H', 'G235M', 'G395H', 'G395M'] as const;
/** NIRSpec filters, the other half of a spectrum's disperser setup (`spectra.filter`, #683). */
export const NIRSPEC_FILTERS = ['CLEAR', 'F070LP', 'F100LP', 'F170LP', 'F290LP'] as const;

/** The filter each grating usually pairs with: the label names the filter only when it differs. */
const USUAL_FILTER: Record<string, string> = {
  PRISM: 'CLEAR', G140M: 'F100LP', G140H: 'F100LP',
  G235M: 'F170LP', G235H: 'F170LP', G395M: 'F290LP', G395H: 'F290LP',
};

/** A spectrum's disperser setup as shown: `G140M`, or `G140M/F070LP` for the less usual filter. */
export function disperserLabel(grating: string, filter?: string | null): string {
  if (!filter || USUAL_FILTER[grating] === filter) return grating;
  return `${grating}/${filter}`;
}

// D3 category10 palette for coloring member targets in object detail views
export const MEMBER_COLORS = [
  '#1f77b4', '#ff7f0e', '#2ca02c', '#d62728', '#9467bd',
  '#8c564b', '#e377c2', '#7f7f7f', '#bcbd22', '#17becf',
];
export type Grating = typeof GRATINGS[number];

// Helper to get flag definition by category and value
export function getFlagDefinition(category: string, value: number): FlagDefinition | undefined {
  if (category === 'redshift_quality') {
    return QUALITY_LABELS.find(f => f.value === value);
  }
  return undefined;
}

// Helper to decode bitmask flags
export function decodeBitmaskFlags(bitmask: number, category: string, allFlags: FlagDefinition[]): FlagDefinition[] {
  return allFlags.filter(
    flag => flag.category === category && flag.bit_position !== null && (bitmask & flag.value) > 0
  );
}

// ============================================
// Activity Feed Types
// ============================================

export type ActivityType = 'comment' | 'inspection';

export interface BaseActivity {
  id: string;                    // "comment-{id}" or "audit-{id}"
  type: ActivityType;
  target_db_id: number;
  target_display_id: string;     // e.g., "ember_uds_p4_123456"
  // Which kind of subject target_display_id names — decides the link route:
  // 'object' → /nirspec/objects/<id>, 'target' → /nirspec/targets/<id> (the
  // redirect shim), 'spectrum' ("target/GRATING") has no resolving route.
  subject_kind: 'target' | 'object' | 'spectrum' | null;
  user_id: string;
  timestamp: string;
  user_profile?: UserProfile;
}

export interface CommentActivity extends BaseActivity {
  type: 'comment';
  content: string;
  edited_at: string | null;
}

export interface InspectionActivity extends BaseActivity {
  type: 'inspection';
  field_name: string;
  old_value: number | null;
  new_value: number | null;
}

export type Activity = CommentActivity | InspectionActivity;

export interface ActivityUser {
  user_id: string;
  full_name: string;
}

export interface ActivityFeedResponse {
  activities: Activity[];
  total_count: number;
  page: number;
  page_size: number;
  has_next_page: boolean;
  available_users: ActivityUser[];
}

// Helper functions for activity formatting
export function formatActivityField(fieldName: string, value: number | null): string {
  if (value === null) return 'none';

  switch (fieldName) {
    case 'redshift_quality':
      const quality = QUALITY_LABELS.find(q => q.value === value);
      return quality ? `${quality.icon} ${quality.label}` : `${value}`;

    case 'redshift_inspected':
      return value.toFixed(4);

    case 'do_not_use':
      return value ? 'marked' : 'not marked';

    default:
      return `${value}`;
  }
}

export function formatFieldName(fieldName: string): string {
  const names: Record<string, string> = {
    'redshift_quality': 'Redshift Quality',
    'redshift_inspected': 'Redshift (Manual)',
    'do_not_use': 'Do Not Use',
    // history from before the do-not-use mark
    'dq_flags': 'Data Quality',
  };
  return names[fieldName] || fieldName;
}
