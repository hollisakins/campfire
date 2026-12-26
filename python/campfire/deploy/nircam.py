"""
Imaging field deployment — push canonical exposure state to OSN + Supabase.

One code path for every imaging instrument (the module and ``deploy_nircam``
keep their historical names): what differs between instruments at deploy time
is an :class:`ImagingProfile`, and one deploy is one instrument's products of
one field. The text below describes it with NIRCam's names.

Scans the per-filter flat directories (the canonical layout where each exposure
is a single ``{rootname}.fits`` mutated in place through the ``CFP_*`` provenance
keys), derives a ``stage`` value from the highest completed CFP key, and:

* uploads the **canonical exposure FITS** (and any field ``expmap`` coverage
  files) to **OSN** under ``campfire-layout`` canonical keys, content-hash-
  deduped so an unchanged exposure is not re-uploaded (epic #261, N1 / D1);
* records a **field-scoped deployment** (provenance + lifecycle anchor) and
  registers those objects in ``storage_objects`` (``nircam_exposure`` /
  ``nircam_expmap``) tagged with its ``deployment_id`` — visibility rides
  ``deployment.status`` via the storage gate: ``published`` is public to everyone
  (NIRCam fields span multiple programs, so there is no per-program scope),
  ``draft`` is admin-only for review;
* uploads ``*_preview.png`` (grid thumbnail) / ``*_full.png`` (native-res mask
  surface) to **OSN** under canonical keys and registers them too (epic #261,
  N5) — the admin UI serves both via short-lived presigned OSN GET URLs;
* upserts ``exposures`` (the instrument's rows) while preserving web-triage fields
  (``review_status``, ``correction``, ``notes``).

A normal deploy publishes immediately; ``--draft`` holds the field admin-only for
portal inspection, then ``campfire deploy publish --field`` makes it public.

Reviewer masks and triage status (``mask_regions``, ``review_status``) round-trip
with the reduction workspace through the config plane (``nircam_review``;
``campfire config push / pull --masks``): ``reference/<instrument>/<field>/masks/`` and
``exposures.json``, whose exclusions ``combine`` reads to drop those rootnames.
The deploy pushes local additions and edits of both.
"""

import hashlib
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from astropy.io import fits

from campfire_layout import KeyScheme, Scope, is_compressed_key, storage_key
from campfire.deploy.deploy_plan import (
    FileGroup, NircamDeployPlan, format_bytes, path_size, render_nircam_plan,
)
from campfire.deploy import mosaic_inputs
from campfire.deploy.r2 import UploadTask, upload_files_parallel
from campfire.exposure_wcs import read_wcs
from campfire.modality import IMAGING
from campfire.storage.hashing import _wcs_digest_from_hdul
from campfire.deploy.supabase import (
    ScopeLease, deploy_event_metadata,
    get_supabase_client, get_user_id_from_token, insert_deployment, log_deploy_event,
    mark_deployment_completed, normalize_changelog,
)

# The OSN data backend NIRCam canonical intermediates are homed on (epic #210/#216,
# same as NIRSpec canonical spectrum-exposures). As of N5 the preview/full PNGs
# also land here under canonical keys (served via presigned OSN GET URLs).
_CANONICAL_BACKEND = 'osn'
_FITS_CONTENT_TYPE = 'application/fits'
_GZIP_CONTENT_TYPE = 'application/gzip'  # compressed mosaic FITS (stored as .fits.gz)
_PNG_CONTENT_TYPE = 'image/png'


# ---------------------------------------------------------------------------
# CFP key → stage name mapping
# ---------------------------------------------------------------------------
# Ordered from earliest to latest, matching campfire_pipeline.common.cfp.CFP_KEYS
# (kept duplicated here so the deploy package doesn't depend on the pipeline).
# Each entry: (CFP_* keyword, stage value to report).
_CFP_TO_STAGE = [
    ('CFP_DET1', 'detector1'),
    ('CFP_JACK', 'jackknife'),
    ('CFP_PERS', 'persistence'),
    ('CFP_WISP', 'wisp'),
    ('CFP_IMG2', 'image2'),
    ('CFP_EDGE', 'edge'),
    ('CFP_BKG',  'bkg'),  # unified striping + sky + variance
    ('CFP_DIAG', 'diag_striping'),
    ('CFP_SHFT', 'wcs_shift'),
    ('CFP_PREV', 'preview'),
    ('CFP_JHAT', 'jhat'),
    ('CFP_MASK', 'apply_mask'),
    ('CFP_BPIX', 'bad_pixel'),
    ('CFP_OUT',  'outlier'),
]

# MIRI's chain (campfire_pipeline.common.cfp.MIRI). A step it shares with
# NIRCam reports NIRCam's stage name.
_MIRI_CFP_TO_STAGE = [
    ('CFP_DET1', 'detector1'),
    ('CFP_IMG2', 'image2'),
    ('CFP_EDGE', 'edge'),
    ('CFP_SBKG', 'superbg'),
    ('CFP_BKG',  'bkg'),
    ('CFP_PREV', 'preview'),
    ('CFP_ALGN', 'align'),
    ('CFP_MASK', 'apply_mask'),
    ('CFP_BPIX', 'bad_pixel'),
    ('CFP_OUT',  'outlier'),
]


# The HST chain (campfire_pipeline.common.cfp.HST), ACS/WFC's and WFC3/IR's
# (only WFC3/IR has the persistence step).
_HST_CFP_TO_STAGE = [
    ('CFP_CAL',  'calibrate'),
    ('CFP_CR',   'crreject'),
    ('CFP_PERS', 'persistence'),
    ('CFP_BKG',  'bkg'),
    ('CFP_TRL',  'trails'),
    ('CFP_PREV', 'preview'),
    ('CFP_ALGN', 'align'),
    ('CFP_MASK', 'apply_mask'),
    ('CFP_BPIX', 'bad_pixel'),
    ('CFP_OUT',  'outlier'),
]


def _hst_name_parts(stem):
    """``(visit, detector)`` from an HST exposure name, ``{rootname}_{detector}``:
    the visit is the first six characters of the rootname."""
    rootname, _, detector = stem.partition('_')
    return rootname[:6] or None, detector or None


def _jwst_name_parts(stem):
    """``(visit, detector)`` from a JWST exposure name:
    ``{visit}_{activity}_{exposure}_{detector}``."""
    parts = stem.split('_')
    return (parts[0] if parts else None), (parts[3] if len(parts) >= 4 else None)


@dataclass(frozen=True)
class ImagingProfile:
    """What differs between the imaging instruments at deploy time.

    Everything else (the field deployment, the lease, the push plan and its
    dedup, the registry rows, the ``exposures`` review table and the reviewer's
    columns, the ``mosaics`` index, the exposure maps and layout plot, the
    map-dataset staleness hint) is one code path. An instrument is added by
    registering its profile in :data:`IMAGING_PROFILES` and its product
    vocabulary in :data:`campfire.modality.IMAGING`; its layout product kinds
    are ``<instrument>_<product>`` (``campfire_layout``), its files live under
    ``products/<instrument>/<field>/`` and ``reference/<instrument>/<field>/``,
    and its pipeline commands are ``cfpipe <instrument> ...``.
    """

    #: The token in ``exposures.instrument`` / ``mosaics.instrument`` /
    #: ``deployments.instrument``, in directory names and in layout kinds.
    instrument: str
    #: The name printed to people.
    label: str
    #: The canonical exposures of a filter directory. Mosaics (``mosaic_*``),
    #: transient files and the triage PNGs are excluded by the caller.
    exposure_glob: str
    #: ``(CFP_* keyword, stage)`` from earliest to latest step.
    cfp_to_stage: tuple
    #: A canonical file exists, so at least this step ran.
    first_stage: str
    #: Combine-phase stamps a canonical exposure must not carry: combine works
    #: on copies, and a canonical with one was mutated in place.
    combine_stamps: tuple = ()
    #: ``stem -> (visit, detector)`` from the exposure's file name.
    name_parts: object = _jwst_name_parts
    #: Primary-header keyword naming the detector (overrides the file name's);
    #: None when the header has none.
    detector_keyword: object = 'DETECTOR'
    #: The fields.toml table holding this instrument's settings of a field
    #: (``[<field>.<config_table>]``); None for the instrument's name.
    config_table: object = None
    #: Nanometers per unit of the number in a filter name (F150W = 150 x 10 nm):
    #: orders the bands of a map dataset across instruments.
    filter_unit_nm: int = 10
    #: The instrument whose ``reference/<instrument>/<field>/astrom_cats`` holds
    #: the catalogs this one aligns to; None for its own.
    catalog_instrument: object = None

    def kind(self, product):
        """Layout product kind: ``kind('exposure_preview')`` -> ``nircam_exposure_preview``."""
        return f'{self.instrument}_{product}'

    def png_glob(self, kind):
        """The triage PNGs sit beside the exposure, named after it."""
        return self.exposure_glob.removesuffix('.fits') + f'_{kind}.png'

    def stage_from_header(self, header):
        """The highest-completed step, from the CFP_* keys in ``header``."""
        stage = self.first_stage
        for key, name in self.cfp_to_stage:
            if key in header:
                stage = name
        return stage

    def field_config(self, section):
        """This instrument's settings within a field's fields.toml section."""
        table = (section or {}).get(self.config_table or self.instrument)
        return table if isinstance(table, dict) else {}


# Every imaging instrument this client deploys, in display order. Each other
# instrument registers its own profile here (and its vocabulary in
# campfire.modality.IMAGING; tests/test_exposures_instrument.py holds the two
# in step).
IMAGING_PROFILES = {
    'nircam': ImagingProfile(
        instrument='nircam', label='NIRCam', exposure_glob='jw*.fits',
        cfp_to_stage=tuple(_CFP_TO_STAGE), first_stage='detector1',
        combine_stamps=('CFP_BPIX', 'CFP_OUT')),
    # MIRI aligns to the field's NIRCam catalogs.
    'miri': ImagingProfile(
        instrument='miri', label='MIRI', exposure_glob='jw*_mirimage.fits',
        cfp_to_stage=tuple(_MIRI_CFP_TO_STAGE), first_stage='detector1',
        combine_stamps=('CFP_BPIX', 'CFP_OUT'), config_table='miri',
        catalog_instrument='nircam'),
    # HST: one file per detector, named for it (the header's DETECTOR is the
    # camera), aligned to the field's NIRCam catalogs. An ACS filter name
    # counts nanometers (F814W), a WFC3/IR one 10 nm (F160W).
    'acswfc': ImagingProfile(
        instrument='acswfc', label='ACS/WFC', exposure_glob='j*_wfc[12].fits',
        cfp_to_stage=tuple(_HST_CFP_TO_STAGE), first_stage='calibrate',
        combine_stamps=('CFP_BPIX', 'CFP_OUT'), name_parts=_hst_name_parts,
        detector_keyword=None, config_table='acswfc', filter_unit_nm=1,
        catalog_instrument='nircam'),
    'wfc3ir': ImagingProfile(
        instrument='wfc3ir', label='WFC3/IR', exposure_glob='i*_ir.fits',
        cfp_to_stage=tuple(_HST_CFP_TO_STAGE), first_stage='calibrate',
        combine_stamps=('CFP_BPIX', 'CFP_OUT'), name_parts=_hst_name_parts,
        detector_keyword=None, config_table='wfc3ir',
        catalog_instrument='nircam'),
}


def imaging_instruments():
    """The registered imaging instruments, in display order."""
    return tuple(IMAGING_PROFILES)


#: The instruments registered when this module was imported; code that must
#: see a profile registered later calls :func:`imaging_instruments`.
IMAGING_INSTRUMENTS = imaging_instruments()


def imaging_profile(instrument):
    """The profile of ``instrument`` (None: NIRCam's, the historical default)."""
    try:
        return IMAGING_PROFILES[instrument or 'nircam']
    except KeyError:
        raise ValueError(f"unknown imaging instrument {instrument!r} "
                         f"(expected one of {', '.join(IMAGING_PROFILES)})") from None


def _stage_from_header(header):
    """NIRCam's :meth:`ImagingProfile.stage_from_header`.

    Falls back to ``'detector1'`` if a canonical file exists but no CFP key is
    set — that's unusual but the file's mere existence implies detector1 ran.
    """
    return IMAGING_PROFILES['nircam'].stage_from_header(header)


# The science-only change-detection digest (SCI+DQ+CFMASK+CFSPIKE; epic #261, D1) lives
# in the shared storage core — it is the push-dedup identity for NIRCam
# exposures on every access point. Re-exported under the established name.
from campfire.storage.hashing import sci_dq_hash as _sci_dq_hash  # noqa: E402


def _compute_sci_dq_hashes(fits_tasks, *, max_workers=None):
    """Return ``{r2_key: sci_dq_hash}`` for *fits_tasks*, hashed in parallel.

    Computing the SCI+DQ+CFMASK+CFSPIKE digest for candidate exposures is the dominant
    local cost before any upload starts; the shared parallel hasher overlaps
    the I/O-bound reads. A per-file read failure records ``None`` (never dedup
    on it).
    """
    from campfire.storage.hashing import sci_dq_hashes_parallel

    if not fits_tasks:
        return {}
    by_path = sci_dq_hashes_parallel(
        [t.local_path for t in fits_tasks], max_workers=max_workers,
        progress_desc='Hashing exposures',
    )
    return {t.r2_key: by_path.get(Path(t.local_path)) for t in fits_tasks}


# Parallel upload streams (CAMPFIRE_DEPLOY_UPLOAD_WORKERS-tunable) — the shared
# push-side default; kept under the established local name.
from campfire.deploy.push import default_upload_workers as _upload_workers  # noqa: E402


# ---------------------------------------------------------------------------
# Path resolution
# ---------------------------------------------------------------------------

def _resolve_campfire_root():
    root = os.environ.get('CAMPFIRE_ROOT')
    if not root:
        print("Error: $CAMPFIRE_ROOT is not set.")
        print("  export CAMPFIRE_ROOT=/path/to/campfire/data")
        sys.exit(1)
    return Path(root)


def _resolve_imaging_dirs(instrument, field):
    """Directory paths of one imaging instrument's field.

    Every imaging instrument has the same shape on disk:
    ``products/<instrument>/<field>/<filter>/`` for the exposures, previews and
    mosaics, ``reference/<instrument>/<field>/`` for what review sends back
    (``masks/<filter>/<name>.reg``, ``exposures.json``).
    """
    instrument = imaging_profile(instrument).instrument
    root = _resolve_campfire_root()
    products = root / 'products' / instrument / field
    return {
        'root': root,
        'products': products,
        'reference': root / 'reference' / instrument / field,
        'masks': root / 'reference' / instrument / field / 'masks',
    }


def _resolve_nircam_dirs(field):
    """Return a dict of NIRCam directory paths for a field."""
    return _resolve_imaging_dirs('nircam', field)


def instruments_on_disk(field):
    """The imaging instruments with a products directory for ``field`` here, in
    display order: what a field deploy or push with no ``--instrument`` covers.

    Empty when ``$CAMPFIRE_ROOT`` is not set: the caller then proceeds with the
    default instrument, whose deploy reports the missing root, and a usage error
    in the same command line is still reported first."""
    if not os.environ.get('CAMPFIRE_ROOT'):
        return []
    return [instrument for instrument in imaging_instruments()
            if _resolve_imaging_dirs(instrument, field)['products'].is_dir()]


def _discover_filters(dirs):
    """List available filters by scanning the products directory.

    Each real filter is a subdirectory (``<field>/<filter>/``). A stray legacy
    ``expmaps/`` dir (expmaps now live per-filter) is skipped so it is never
    treated as a filter.
    """
    products = dirs['products']
    if not products.exists():
        return []
    return sorted(
        d.name for d in products.iterdir()
        if d.is_dir() and not d.name.startswith('.') and d.name != 'expmaps'
    )


# ---------------------------------------------------------------------------
# Exposure discovery
# ---------------------------------------------------------------------------

def discover_exposures(dirs, filters, profile=None):
    """Discover canonical exposures and derive metadata from their headers.

    Scans ``products/<instrument>/{field}/{filter}/`` for the instrument's
    exposure files (``profile.exposure_glob``: ``jw*.fits`` for NIRCam, the
    profile when omitted), excluding mosaics (``mosaic_*.fits``) and transient
    files, and reads the primary header for CFP_* keys and basic metadata.

    Returns
    -------
    dict
        ``{(filter, basename): info}`` where info has keys ``basename``,
        ``filter``, ``path`` (the canonical FITS Path), ``stage``, ``visit``,
        ``detector``, ``date_obs``, ``ra_center``, ``dec_center``.
    """
    profile = profile or imaging_profile(None)
    exposures = {}
    for filtname in filters:
        filter_dir = dirs['products'] / filtname
        if not filter_dir.exists():
            continue
        for path in sorted(filter_dir.glob(profile.exposure_glob)):
            name = path.name
            if (name.endswith('.tmp.fits') or name.endswith('_jump.fits')
                    or name.startswith('mosaic_')):
                continue
            basename = name.removesuffix('.fits')
            info = _read_exposure_metadata(path, profile)
            info['basename'] = basename
            info['filter'] = filtname
            info['path'] = path
            exposures[(filtname, basename)] = info
    return exposures


def _exposure_time(primary, sci):
    """Effective exposure time in seconds: JWST's ``EFFEXPTM``, HST's ``EXPTIME``."""
    for header, key in ((primary, 'EFFEXPTM'), (primary, 'EXPTIME'), (sci, 'EXPTIME')):
        value = header.get(key)
        if isinstance(value, (int, float)):
            return float(value)
    return None


def _read_exposure_metadata(path, profile=None):
    """Read header → stage + metadata in a single open."""
    profile = profile or imaging_profile(None)
    info = {
        'stage': profile.first_stage,
        'visit': None,
        'detector': None,
        'date_obs': None,
        'ra_center': None,
        'dec_center': None,
        'exposure_time': None,
        'wcs': None,
        'wcs_error': None,
        'combine_stamped': False,
        'cfp_algn': None,
    }
    info['visit'], info['detector'] = profile.name_parts(path.stem)

    try:
        with fits.open(path, memmap=True) as hdul:
            hdr0 = hdul[0].header
            info['stage'] = profile.stage_from_header(hdr0)
            # A canonical exposure must be the frozen process output; a
            # combine-phase stamp means it was mutated in place (old pipeline).
            info['combine_stamped'] = any(k in hdr0 for k in profile.combine_stamps)
            algn = hdr0.get('CFP_ALGN')
            info['cfp_algn'] = None if algn is None else str(algn)
            info['date_obs'] = hdr0.get('DATE-OBS')
            if profile.detector_keyword:
                info['detector'] = hdr0.get(profile.detector_keyword, info['detector'])
            # Index HDU 1 directly rather than testing len(hdul): len() forces
            # astropy to enumerate *every* HDU, parsing the full structure of a
            # ~120 MB exposure just to learn whether a second one exists. That
            # dominated discover_exposures — 9-14x slower than this form on
            # COSMOS LW, measured cold-vs-cold on disjoint file slices. The
            # cost is header parsing, not I/O (a warm page cache barely helps),
            # so parallelising the scan would have masked it rather than fixed
            # it. Lazy loading stops at HDU 1.
            try:
                sci_hdr = hdul[1].header
            except IndexError:
                sci_hdr = None
            if sci_hdr is not None:
                ra = sci_hdr.get('CRVAL1')
                dec = sci_hdr.get('CRVAL2')
                if ra is not None and dec is not None:
                    info['ra_center'] = float(ra)
                    info['dec_center'] = float(dec)
                info['exposure_time'] = _exposure_time(hdr0, sci_hdr)
                try:
                    wcs = read_wcs(hdul)
                    info['wcs'] = (_wcs_digest_from_hdul(hdul), wcs)
                except Exception as e:  # noqa: BLE001 - the exposure deploys without a WCS row
                    info['wcs_error'] = f'{type(e).__name__}: {e}'
    except Exception:
        pass
    return info


# ---------------------------------------------------------------------------
# Preview PNG discovery
# ---------------------------------------------------------------------------

def build_upload_tasks(dirs, field, filters, profile=None):
    """Build OSN upload tasks for per-exposure preview PNGs.

    The ``preview`` pipeline step writes two PNGs per exposure:
    ``{rootname}_preview.png`` (downsampled thumbnail) and
    ``{rootname}_full.png`` (native resolution, used by the in-browser mask
    editor). Both are uploaded so the table view stays fast while the
    editor renders at exposure-pixel resolution.

    Keyed under the ``campfire-layout`` CANONICAL scheme (OSN,
    ``data/products/<instrument>/<field>/<filter>/<rootname>_{preview,full}.png``) —
    the same tier as the canonical FITS. The admin UI serves them via
    short-lived presigned OSN GET URLs (epic #261, N5).

    Returns list of (UploadTask, basename, filter, kind) tuples where
    ``kind`` is ``'thumb'`` or ``'full'``.
    """
    profile = profile or imaging_profile(None)
    tasks = []
    for filtname in filters:
        png_dir = dirs['products'] / filtname
        if not png_dir.exists():
            continue
        for png_path in sorted(png_dir.glob(profile.png_glob('preview'))):
            basename = png_path.name.removesuffix('_preview.png')
            key = storage_key(profile.kind('exposure_preview'),
                              Scope(field=field, filt=filtname),
                              png_path.name, scheme=KeyScheme.CANONICAL)
            tasks.append((
                UploadTask(local_path=png_path, r2_key=key,
                           content_type='image/png'),
                basename, filtname, 'thumb',
            ))
        for png_path in sorted(png_dir.glob(profile.png_glob('full'))):
            basename = png_path.name.removesuffix('_full.png')
            key = storage_key(profile.kind('exposure_full'),
                              Scope(field=field, filt=filtname),
                              png_path.name, scheme=KeyScheme.CANONICAL)
            tasks.append((
                UploadTask(local_path=png_path, r2_key=key,
                           content_type='image/png'),
                basename, filtname, 'full',
            ))
    return tasks


def _read_full_png_dimensions(png_path):
    """Return (width, height) of a PNG without decoding pixel data."""
    # PNG IHDR: 8-byte signature, 4-byte length, 4-byte 'IHDR',
    # then width (4 BE) and height (4 BE).
    import struct
    with open(png_path, 'rb') as f:
        f.seek(16)
        width, height = struct.unpack('>II', f.read(8))
    return width, height


# ---------------------------------------------------------------------------
# Canonical FITS + expmap discovery (epic #261, N1)
# ---------------------------------------------------------------------------

_NOT_ALIGNED = 'NOT_ALIGNED'


def _refcat_hash(path):
    """First 8 hex of the catalog file's SHA-256: the ``rc=`` token the
    pipeline's align phase stamps into ``CFP_ALGN``
    (``campfire_pipeline.nircam.orchestrate._refcat_hash``; deploy must not
    import the pipeline, so it is reproduced here)."""
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()[:8]


def check_alignment(field, exposures, profile=None):
    """Alignment guard: a deployed exposure of an align-enabled field is
    aligned to the catalog the field's config names.

    The config is the instrument's (``profile``, NIRCam when omitted): the
    ``align`` table of its settings of the field (``profile.field_config``), the
    catalog in ``reference/<instrument>/<field>/astrom_cats`` (the instrument's
    own, or ``profile.catalog_instrument``'s), the exclusions in its
    ``exposures.json``. An instrument with no ``align`` table is not checked.

    A filter named in ``[...align.reference_by_filter]`` is checked against its
    own catalog. An exposure whose solution was borrowed from another filter
    (``CFP_ALGN = borrowed=<filter> ...``) is let through: it was aligned, and
    the catalog is the lending filter's.

    For such a field (``[<field>.<instrument>.align].enabled = true`` in fields.toml) the
    pipeline's process phase no longer aligns; the align phase does, after it.
    An exposure that has been processed but not aligned, or that was aligned
    to a catalog the config no longer names (the catalog was replaced and
    ``cfpipe nircam align`` has not been run since), must not be uploaded:
    anyone drizzling the deployed exposures would get the wrong astrometry
    without knowing. Refuse loudly; the fix is ``cfpipe nircam align``.

    The catalog is ``[<field>.<instrument>.align].reference`` when named, else ``absolute``
    (older name ``refcat``), in the field's ``astrom_cats`` directory; an
    exposure's ``CFP_ALGN`` carries its hash as ``rc=``. Exposures the align
    phase rejected (``CFP_ALGN = NOT_ALIGNED``) are let through: align did
    handle them, the combine keeps them out of the mosaics, and a reviewer has
    to be able to see them. So are exposures a reviewer excluded
    (``exposures.json``): the pipeline drops those from every step, align
    included, so one excluded after it was processed keeps whatever stamp it
    had, and no ``cfpipe nircam align`` run would change that.
    """
    profile = profile or imaging_profile(None)
    try:
        from campfire.deploy.fields import load_fields_toml
        section = profile.field_config(load_fields_toml().get(field))
    except RuntimeError:                      # no $CAMPFIRE_ROOT: nothing to check
        return
    align = section.get('align') or {}
    if not isinstance(align, dict) or not align.get('enabled'):
        return
    reference = align.get('reference')
    name = (reference if isinstance(reference, str) and reference
            else align.get('absolute') or align.get('refcat'))
    if not name:
        raise RuntimeError(
            f"Refusing to deploy exposures of '{field}': align is enabled but "
            f"[{field}.align] names no catalog (absolute / reference).")
    reference_dir = _resolve_imaging_dirs(profile.instrument, field)['reference']
    catalog_dir = _resolve_imaging_dirs(
        profile.catalog_instrument or profile.instrument, field)['reference'] / 'astrom_cats'
    by_filter = {str(k).lower(): v for k, v in
                 (align.get('reference_by_filter') or {}).items()}
    hashes = {}

    def want_of(filtname):
        catalog_name = by_filter.get(str(filtname).lower(), name)
        if catalog_name not in hashes:
            catalog = catalog_dir / catalog_name
            if not catalog.exists():
                raise RuntimeError(
                    f"Refusing to deploy exposures of '{field}': the catalog "
                    f"[{field}.align] names does not exist: {catalog}")
            hashes[catalog_name] = _refcat_hash(catalog)
        return hashes[catalog_name]

    want_of(None)             # the field's catalog exists, whatever is deployed
    from campfire.deploy.nircam_review import read_exposures_json
    review = read_exposures_json(reference_dir / 'exposures.json') or {}
    excluded = {key for key, status in review.items() if status == 'excluded'}

    def rc_of(value):
        for tok in str(value).split():
            if tok.startswith('rc='):
                return tok[3:]
        return None

    unaligned, stale = [], []
    for (filtname, basename), info in sorted(exposures.items()):
        value = info.get('cfp_algn')
        if (filtname, basename) in excluded:
            continue
        if value is None:
            unaligned.append(f'{filtname}/{basename}')
        elif value == _NOT_ALIGNED or str(value).startswith('borrowed='):
            continue
        elif rc_of(value) != want_of(filtname):
            stale.append(f'{filtname}/{basename}')
    if not unaligned and not stale:
        return

    def listing(names):
        more = f"\n  ... and {len(names) - 10} more" if len(names) > 10 else ''
        return "\n  " + "\n  ".join(names[:10]) + more

    parts = [f"Refusing to deploy exposures of '{field}' that are not aligned "
             f"to the catalog its config names ({', '.join(sorted(hashes)) or name}). Run `cfpipe "
             f"{profile.instrument} align --field {field}`, then redeploy."]
    if unaligned:
        parts.append(f"{len(unaligned)} not aligned (no CFP_ALGN):"
                     + listing(unaligned))
    if stale:
        parts.append(f"{len(stale)} aligned to a different catalog:"
                     + listing(stale))
    raise RuntimeError("\n".join(parts))


def build_fits_upload_tasks(field, exposures, profile=None):
    """Build canonical-key OSN upload tasks for the exposure FITS.

    One ``<instrument>_exposure`` task per discovered exposure, keyed under the
    ``campfire-layout`` CANONICAL scheme (``data/products/<instrument>/<field>/<filter>/
    <rootname>.fits``). Returns a list of ``UploadTask``; content-hash dedup is
    applied by the caller (unchanged exposures are dropped before upload).

    Freeze guard (epic #261, N7): the canonical ``nircam_exposure`` must be the
    frozen process-phase output. An exposure carrying a combine-phase CFP stamp
    (``CFP_BPIX`` / ``CFP_OUT``) was mutated in place by an old-pipeline combine;
    uploading it would overwrite the pristine canonical in OSN with
    outlier-rejected bytes and poison a later restore. Refuse loudly rather than
    silently clobber — the fix is to regenerate the canonical with
    ``cfpipe nircam process``. ``CFP_MASK`` is allowed: apply_mask legitimately
    records the manual mask on the canonical.

    Alignment guard: see :func:`check_alignment`.
    """
    profile = profile or imaging_profile(None)
    stamped = sorted(
        f'{filtname}/{basename}'
        for (filtname, basename), info in exposures.items()
        if info.get('combine_stamped')
    )
    if stamped:
        raise RuntimeError(
            "Refusing to deploy combine-mutated canonical exposures — these carry "
            f"{'/'.join(profile.combine_stamps)} (combine-phase flags baked into the "
            "canonical by a combine that changed it in place). Re-run "
            f"`cfpipe {profile.instrument} process` to regenerate "
            "the frozen canonical, then redeploy:\n  " + "\n  ".join(stamped)
        )
    check_alignment(field, exposures, profile)

    tasks = []
    for (filtname, basename), info in sorted(exposures.items()):
        path = info['path']
        key = storage_key(profile.kind('exposure'), Scope(field=field, filt=filtname),
                          path.name, scheme=KeyScheme.CANONICAL)
        tasks.append(UploadTask(local_path=path, r2_key=key,
                                content_type=_FITS_CONTENT_TYPE))
    return tasks


# Stage-decorated expmap variants that are NOT deployed. The fiducial coverage map
# is the undecorated ``expmap_<field>_<filter>.fits``; ``_uncal`` is a reducer-only
# raw quick-look, and ``_canonical`` is the pre-rename legacy name for what is now
# the undecorated fiducial (a stale copy may still sit on a reducer's disk). Deploy
# ships only the fiducial map so users download a single, unqualified exposure map.
# Reducer-only quick-look / pre-rename leftovers, keyed on the filename *stem*
# so the check covers both the .fits map and its .png plot.
_EXPMAP_NONFIDUCIAL_STEMS = ('_uncal', '_canonical')

# The per-filter expmap products deployed together: the coverage FITS and the
# depth image for the web, a PNG (the map itself, drawn by the portal). product_type is key-derived at
# registration, so each just needs its canonical key + content type. The kind
# is the instrument's (``<instrument>_expmap``, ``<instrument>_expmap_plot``).
_EXPMAP_DEPLOY = (
    ('expmap_*.fits', 'expmap', _FITS_CONTENT_TYPE),
    ('expmap_*.png', 'expmap_plot', _PNG_CONTENT_TYPE),
)


def discover_expmap_tasks(dirs, field, filters, profile=None):
    """Build canonical-key OSN upload tasks for the per-filter fiducial expmaps.

    ``profile`` is the instrument's :class:`ImagingProfile` (NIRCam when
    omitted); ``dirs`` are that instrument's.

    Expmaps are per-``(field, filter)`` coverage maps written into the canonical
    filter directory (``products/<instrument>/<field>/<filter>/expmap_*``), alongside the
    mosaics/exposures. Deploys both the coverage **FITS** and its depth image for the web (**PNG**)
    plot; only the **fiducial** map (``expmap_<field>_<filter>.{fits,png}``, no stage
    suffix) is shipped — the reducer-only ``_uncal`` quick-look (and any pre-rename
    ``_canonical`` leftover) is skipped so a user gets a single, unqualified map. The
    light-mode ``.pdf`` diagnostic stays local. Produced at combine time, so a
    process-only field may have none yet — deploy is idempotent and picks them up on
    a later run. Returns a list of ``UploadTask`` (empty if none found).
    """
    profile = profile or imaging_profile(None)
    products = dirs['products']
    tasks = []
    for filtname in filters:
        filter_dir = products / filtname
        if not filter_dir.exists():
            continue
        for pattern, product, content_type in _EXPMAP_DEPLOY:
            for path in sorted(filter_dir.glob(pattern)):
                if path.stem.endswith(_EXPMAP_NONFIDUCIAL_STEMS):
                    continue
                key = storage_key(profile.kind(product),
                                  Scope(field=field, filt=filtname),
                                  path.name, scheme=KeyScheme.CANONICAL)
                tasks.append(UploadTask(local_path=path, r2_key=key,
                                        content_type=content_type))
    return tasks


def discover_layout_tasks(dirs, field, profile=None):
    """Canonical-key OSN upload task for the field layout plot, if present.

    ``<field>_layout.png`` (stacked-filter coverage + tile outlines) lives at the
    instrument's per-field products root and is the landing-page card preview. Only the fiducial
    (undecorated) plot is deployed; the ``_uncal`` quick-look and the ``.json``
    coverage sidecar (read locally by the field-registry upsert) stay off OSN.
    """
    profile = profile or imaging_profile(None)
    path = dirs['products'] / f'{field}_layout.png'
    if not path.exists():
        return []
    key = storage_key(profile.kind('layout'), Scope(field=field), path.name,
                      scheme=KeyScheme.CANONICAL)
    return [UploadTask(local_path=path, r2_key=key,
                       content_type=_PNG_CONTENT_TYPE)]


# ---------------------------------------------------------------------------
# Deploy (push)
# ---------------------------------------------------------------------------

def _provenance_from_header(path):
    """``(CMPFRVER, CAL_VER, CRDS_CTX)`` from a FITS primary header, or a None
    triple on any read failure."""
    try:
        with fits.open(path, memmap=False) as hdul:
            hdr = hdul[0].header
            return hdr.get('CMPFRVER'), hdr.get('CAL_VER'), hdr.get('CRDS_CTX')
    except Exception:
        return None, None, None


def _read_field_provenance(dirs, field, filters, *, prefer_mosaic=True, profile=None):
    """Best-effort ``(cfpipe_version, cal_version, crds_context)`` for a field.

    Prefer the local ``i2d`` mosaic header (the combined science product) — the
    i2d is no longer uploaded to the cloud, but ``discover_mosaics`` still
    surfaces it locally, and it is the only mosaic product that carries the
    provenance cards (the split ``_sci/_err/_wht`` extensions inherit the SCI
    *extension* header and carry none). Fall back to any canonical exposure
    header. Both carry the CAMPFIRE ``CMPFRVER`` — the mosaic from
    ``resample.py``, the exposure from ``detector1`` at creation — plus the
    jwst-native ``CAL_VER`` / ``CRDS_CTX``. So a mid-reduction ``--draft``
    exposure deploy (no mosaic yet) now records real provenance instead of NULL
    (audit B2). Returns ``(None, None, None)`` only when the field has neither a
    readable i2d nor a readable exposure.

    ``prefer_mosaic=False`` skips the mosaic entirely and reads the exposures.
    Set it when the mosaics are not part of this deployment (``--no-mosaics``):
    an on-disk i2d left over from an earlier reduction would otherwise stamp the
    deployment with the provenance of a product it is not shipping, and the
    whole point of that mode is that the exposures have moved on from it.
    """
    try:
        mosaics = (discover_mosaics(dirs, field, filters, profile)
                   if prefer_mosaic else [])
    except Exception:
        mosaics = []
    if mosaics:
        chosen = next((m for m in mosaics if m.get('extension') == 'i2d'), mosaics[0])
        prov = _provenance_from_header(chosen['path'])
        if any(prov):
            return prov

    # No mosaic (or an unstamped one): read a representative exposure header.
    try:
        exposures = discover_exposures(dirs, filters, profile)
    except Exception:
        return None, None, None
    for info in exposures.values():
        prov = _provenance_from_header(info['path'])
        if any(prov):
            return prov
    return None, None, None


def deploy_nircam(field, config, filters=None, dry_run=False, draft=False,
                  products=None, tiles=None, steal_lease=False, auto_approve=False,
                  explicit_products=False, changelog=None, no_changelog=False,
                  changelog_if_changed=False, instrument='nircam'):
    """Deploy one imaging instrument's products of a field: plan, confirm,
    execute (epic #261, N1/N2). The name is historical: *instrument* picks the
    :class:`ImagingProfile`, NIRCam by default.

    Records a **field-scoped deployment** (provenance + the draft->published
    lifecycle), uploads the canonical exposure FITS, field expmaps, preview and
    layout PNGs and the field's mosaics (+ their thumbnails) to OSN under
    ``campfire-layout`` canonical keys (exposures content-hash deduped on
    ``sha256(SCI+DQ+CFMASK+CFSPIKE)`` and their WCS digest, everything else on
    the whole file), upserts the instrument's ``exposures`` rows and its
    ``mosaics`` index rows, and registers every landed object in
    ``storage_objects`` tagged with that ``deployment_id``. The deployment row
    records the instrument (``deployments.instrument``).

    The plan (:class:`~campfire.deploy.deploy_plan.NircamDeployPlan`) is built
    first, from the products on disk plus a read-only check against the
    database and the storage registry, and printed. ``dry_run`` stops there;
    otherwise one confirmation (skipped by *auto_approve*) and the plan is
    executed as printed.

    Visibility rides the deployment (not a bespoke admin-only special case): a
    ``published`` field deployment is public to everyone (NIRCam fields span
    multiple programs, so there is no per-program scope); ``--draft`` keeps it
    admin-only for portal inspection until ``campfire deploy publish --field``.

    Parameters
    ----------
    field : str
        Field name.
    config : dict
        Deploy config (Supabase + object-store credentials).
    filters : list of str, optional
        Filters to deploy. If None, discovers every directory under
        ``products/<instrument>/{field}/``.
    dry_run : bool
        If True, print the plan without making changes.
    draft : bool
        If True, record the deployment as ``draft`` (admin-only) for review;
        otherwise ``published`` (public) immediately.
    products : list of str, optional
        What to deploy, in the ``campfire push im`` vocabulary
        (:data:`campfire.modality.IMAGING`): ``exposures`` (the exposure FITS,
        their preview PNGs and the ``exposures`` rows), ``expmaps`` (the
        coverage maps and the field layout plot) and ``mosaics`` (the mosaic
        FITS, their thumbnails and the ``mosaics`` index). ``None`` deploys
        every product of the instrument. A product left out is not discovered at all: e.g. without
        ``mosaics`` (``--no-mosaics``, the inspect-then-rebuild loop, where the
        mosaics built before the masks exist are superseded by the post-mask
        re-combine) a stray on-disk tile cannot abort the deploy.
    tiles : list of str, optional
        Narrow the mosaics to these fields.toml tiles.
    explicit_products : bool
        *products* was named by the user (``--products``): a named product with
        nothing on disk is then an error, as for push and pull.
    auto_approve : bool
        Skip the confirmation prompt.
    changelog : str, optional
        What changed in this deploy, recorded on the deployment (one
        instrument's) and shown on the field page until the field's next
        release. Without it (and without ``no_changelog``) a deploy on a
        terminal whose plan changes mosaic files asks for one after the
        confirmation; Enter skips. Never asked under ``auto_approve`` (a note
        says how to record one).
    no_changelog : bool
        Never ask for a changelog.
    changelog_if_changed : bool
        Record *changelog* only when this instrument's plan sends a file. Set
        when one ``--changelog`` covers a field deploy of several instruments,
        so the text is not put on an instrument the run did not change.
    instrument : str
        The imaging instrument (a key of :data:`IMAGING_PROFILES`). One deploy
        is one instrument's products of the field.
    """
    changelog = normalize_changelog(changelog)
    plan = _build_nircam_plan(field, filters, draft=draft, products=products, tiles=tiles,
                              explicit_products=explicit_products, instrument=instrument)
    if plan is None:
        return

    from campfire.deploy.push import open_reducer_store
    client = get_supabase_client(config)
    store = open_reducer_store(config)
    _check_nircam_plan_remote(client, plan, store)

    print()
    print(render_nircam_plan(plan, dry_run=dry_run))
    print()
    if dry_run:
        return
    # The one interactive gate, before the lease, the deployment row or any byte.
    if not auto_approve:
        resp = input("Proceed? [y/N]: ")
        if resp.strip().lower() != 'y':
            print("Aborted.")
            return
    # The plan is what knows whether mosaics change, which is when a changelog
    # is worth asking for; asked once the deploy is confirmed.
    if changelog is None and not no_changelog and plan.push is not None:
        n_changing = sum(1 for t in plan.push.to_upload if t.r2_key in plan.mosaic_keys)
        changelog = _ask_changelog(field, n_changing,
                                   interactive=False if auto_approve else None,
                                   instrument=imaging_profile(instrument).label)
    elif (changelog is not None and changelog_if_changed and plan.push is not None
          and not plan.push.to_upload and not plan.manifests_to_send):
        changelog = None
    _execute_nircam_plan(plan, client, store, config, steal_lease=steal_lease,
                         changelog=changelog)


def _build_nircam_plan(field, filters, *, draft, products=None, tiles=None,
                       explicit_products=False, instrument='nircam'):
    """The local half of a field's deploy plan for one instrument, or None when
    there is nothing to deploy (the reason is printed). Reads headers and PNG
    sizes; touches no network. *products* / *tiles* / *instrument* as for
    :func:`deploy_nircam`."""
    profile = imaging_profile(instrument)
    offered = IMAGING.product_names([profile.instrument])
    # A name another instrument offers and this one does not is simply not
    # part of this instrument's deploy.
    products = [p for p in products if p in offered] if products else list(offered)
    want = set(products)
    dirs = _resolve_imaging_dirs(profile.instrument, field)
    if not dirs['products'].exists():
        print(f"Error: Products directory not found: {dirs['products']}")
        sys.exit(1)

    warnings = []
    available = _discover_filters(dirs)
    if filters:
        missing = [f for f in filters if f not in available]
        if missing:
            warnings.append(f"No products for filter(s): {', '.join(missing)}")
        filters = [f for f in filters if f in available]
    else:
        filters = available
    if not filters:
        print("No filters found to deploy.")
        return None

    # A product left out of the selection is not discovered at all.
    exposures = discover_exposures(dirs, filters, profile) if 'exposures' in want else {}
    expmap_tasks, layout_tasks = [], []
    if 'expmaps' in want:
        expmap_tasks = discover_expmap_tasks(dirs, field, filters, profile)
        layout_tasks = discover_layout_tasks(dirs, field, profile)
    # Scope mosaic discovery to what the current fields.toml declares: a stray
    # on-disk tile/epoch from a former config must not ride into the cloud.
    # Without mosaics in the selection skip discovery too, not just the upload:
    # the fields.toml scope check would otherwise abort a good exposure deploy
    # over a mosaic we were never going to send.
    mosaics = []
    if 'mosaics' in want:
        try:
            mosaics = scope_mosaics_to_fields_toml(
                deployable_mosaics(discover_mosaics(dirs, field, filters, profile)), field,
                profile.instrument)
        except ValueError as e:
            print(f"Error: {e}")
            sys.exit(1)
        if tiles:
            mosaics = [m for m in mosaics if m.get('tile') in set(tiles)]

    # A product the user named that matches nothing is an invalid selection
    # (the modality rule push and pull follow), never a silent no-op.
    if explicit_products:
        found = {'exposures': bool(exposures),
                 'expmaps': bool(expmap_tasks or layout_tasks),
                 'mosaics': bool(mosaics)}
        empty = [p for p in products if not found.get(p)]
        if empty:
            print(f"Error: nothing on disk for --products {', '.join(empty)} in field "
                  f"{field} ({profile.label}; filters: {', '.join(filters)}"
                  + (f"; tiles: {', '.join(tiles)}" if tiles else '') + ").")
            sys.exit(1)
    # Deploy whatever the field has: mosaics/expmaps are independent of the
    # per-exposure FITS (a field can keep its science mosaics after the large cal
    # exposures are pruned). Only bail if there is genuinely nothing to ship.
    if not exposures and not expmap_tasks and not mosaics and not layout_tasks:
        print(f"Nothing to deploy for field {field} ({profile.label}).")
        return None

    png_tasks = (build_upload_tasks(dirs, field, filters, profile)
                 if 'exposures' in want else [])
    thumb_r2_keys = {(f, b): t.r2_key for t, b, f, kind in png_tasks if kind == 'thumb'}
    full_r2_keys = {(f, b): t.r2_key for t, b, f, kind in png_tasks if kind == 'full'}
    # Image dimensions come from the full-res PNG (= native exposure shape), so
    # the web canvas can place mask polygons in DS9 image coords without ever
    # needing the FITS file.
    full_dims = {(f, b): _read_full_png_dimensions(t.local_path)
                 for t, b, f, kind in png_tasks if kind == 'full'}

    fits_tasks = build_fits_upload_tasks(field, exposures, profile)
    no_wcs = [(k, i.get('wcs_error')) for k, i in sorted(exposures.items()) if not i.get('wcs')]
    if no_wcs:
        (filtname, basename), reason = no_wcs[0]
        warnings.append(f"{len(no_wcs)} exposure(s) without a WCS that can be recorded "
                        f"(e.g. {filtname}/{basename}: {reason or 'unreadable'})")
    records = []
    for (filtname, basename), info in sorted(exposures.items()):
        dims = full_dims.get((filtname, basename))
        records.append({
            'instrument': profile.instrument,
            'field': field,
            'filter': filtname,
            'detector': info['detector'] or 'unknown',
            'filename': basename,
            'visit': info['visit'],
            'date_obs': info['date_obs'],
            'ra_center': info['ra_center'],
            'dec_center': info['dec_center'],
            'exposure_time': info.get('exposure_time'),
            'stage': info['stage'],
            'png_path': thumb_r2_keys.get((filtname, basename)),
            'full_png_path': full_r2_keys.get((filtname, basename)),
            'image_width': dims[0] if dims else None,
            'image_height': dims[1] if dims else None,
        })

    mosaic_tasks = mosaic_upload_tasks(mosaics)
    # Per-mosaic science thumbnails ride the same plan/registration: they get a
    # <instrument>_mosaic_thumbnail storage_objects row (key-derived product_type)
    # but NO mosaics row; the web shows them on the sci extension row.
    mosaic_thumb_tasks = discover_mosaic_thumbnail_tasks(mosaics, field)
    # The alignment catalog copies the manifests name ride the same plan (their
    # bytes are stable, so the whole-file hash decides like any other file).
    catalog_tasks = discover_align_catalog_tasks(dirs, mosaics, field, profile)
    # Manifests are planned apart: one is sent only when the cloud's mosaic
    # moved past it (see _manifests_to_send), since its timestamp makes its
    # hash change on every rebuild.
    manifest_pairs = discover_mosaic_manifest_tasks(mosaics, field, profile)

    # Batch-level provenance (audit B2). Without mosaics in the selection they
    # are not part of this deployment, so a stale on-disk i2d must not supply
    # it: read the exposures instead.
    cfpipe_version, cal_version, crds_context = _read_field_provenance(
        dirs, field, filters, prefer_mosaic='mosaics' in want, profile=profile)

    from campfire.deploy.fields import load_fields_toml
    try:
        in_fields_toml = field in load_fields_toml()
    except Exception:  # noqa: BLE001 - the registry upsert is best-effort too
        in_fields_toml = False

    return NircamDeployPlan(
        field=field,
        instrument=profile.instrument,
        label=profile.label,
        offered=list(offered),
        filters=filters,
        file_groups=[
            FileGroup('Exposures (FITS)', fits_tasks),
            FileGroup('Exposure previews (PNG)', [t[0] for t in png_tasks]),
            FileGroup('Exposure maps (FITS)', expmap_tasks),
            FileGroup('Layout plots', layout_tasks),
            FileGroup('Mosaics (FITS)', mosaic_tasks),
            FileGroup('Mosaic thumbnails (PNG)', mosaic_thumb_tasks),
            FileGroup('Alignment catalogs', catalog_tasks),
        ],
        manifest_pairs=manifest_pairs,
        records=records,
        wcs_records=[wcs_record(profile.instrument, field, *key, *info['wcs'])
                     for key, info in sorted(exposures.items()) if info.get('wcs')],
        mosaics=mosaics,
        cfpipe_version=cfpipe_version,
        cal_version=cal_version,
        crds_context=crds_context,
        in_fields_toml=in_fields_toml,
        draft=draft,
        products=products,
        tiles=list(tiles) if tiles else [],
        whole_field=('mosaics' in want and not tiles
                     and set(filters) == set(available)),
        warnings=warnings,
        fits_keys={t.r2_key for t in fits_tasks},
    )


def _check_nircam_plan_remote(client, plan, store, *, progress=True):
    """The remote half of the plan, read-only: which exposure rows exist and
    which files the cloud registry already holds (no digest backfill, so a
    dry run writes nothing to the server)."""
    from campfire.deploy.push import plan_remote_push
    plan.existing_exposures = len(_existing_exposure_keys(client, plan.records))
    plan.push, server_rows = plan_remote_push(client, store, plan.upload_tasks,
                                              backend=_CANONICAL_BACKEND, progress=progress)
    if plan.manifest_pairs:
        manifest_push, manifest_rows = plan_remote_push(
            client, store, [t for t, _ in plan.manifest_pairs],
            backend=_CANONICAL_BACKEND, progress=False)
        plan.manifests_to_send = len(_manifests_to_send(
            plan.manifest_pairs, {t.r2_key for t in manifest_push.to_upload}, manifest_rows,
            server_rows, {t.r2_key for t in plan.push.to_upload} & plan.mosaic_keys))


def _execute_nircam_plan(plan, client, store, config, *, steal_lease=False, changelog=None):
    """Carry out a confirmed field plan: deployment, one upload, catalog, summary.
    *changelog* is recorded on the deployment row."""
    from campfire.deploy.push import plan_remote_push, registration_flusher
    from campfire.deploy.registry import (
        cloud_mosaic_keys, set_active_deployment, supersede_unused_align_catalogs)

    field, draft, instrument = plan.field, plan.draft, plan.instrument
    user_id = get_user_id_from_token(config)

    # Deploy lease (data releases P1) + the B4 / D12 optimistic-concurrency
    # version: the lease makes this deploy visible while it runs (refusing —
    # DeployScopeBusy, surfaced by the CLI with --steal-lease — if another
    # deploy of this field is live; a lease with no heartbeat for 30 minutes is
    # taken over as stale), and the version is compare-and-set at finalize so a
    # concurrent same-field deploy is detected. The scope is the field, not the
    # instrument: a field's instruments deploy one after another, and publish /
    # revoke and the data-release freeze fence on the field as a whole.
    lease = ScopeLease(client, 'field', field, actor=user_id, steal=steal_lease)
    lease.begin()

    # Re-check the upload set under the lease (the plan's check ran before the
    # prompt): cheap, since files the first pass confirmed take the stat fast
    # path. This pass writes the legacy exposure digest backfill a dry run
    # must not.
    push_plan, server_rows = plan_remote_push(client, store, plan.upload_tasks,
                                              backend=_CANONICAL_BACKEND, progress=False,
                                              apply_backfill=True)
    if plan.push is not None and (
            len(push_plan.to_upload), len(push_plan.unchanged)) != (
            len(plan.push.to_upload), len(plan.push.unchanged)):
        print(f"Note: the cloud registry changed since the plan was made; "
              f"now {push_plan.summary()}")

    # The field-scoped deployment is opened before any upload: it is the
    # provenance anchor and the draft/published visibility gate every
    # registered object hangs off, and each upload batch registers against it
    # as it lands (so an interrupted deploy resumes with its uploads attached).
    deployment_id = insert_deployment(
        client, field=field, instrument=instrument, deployed_by=user_id,
        status='draft' if draft else 'published', n_targets=len(plan.records),
        cfpipe_version=plan.cfpipe_version, cal_version=plan.cal_version,
        crds_context=plan.crds_context, changelog=changelog)
    status_word = 'draft, admin-only' if draft else 'published, public'
    print(f"Deployment #{deployment_id} opened ({status_word})")

    # ---- Upload: one pass, one byte bar ------------------------------------
    # Mosaic rows register with their stored (gzipped) size and no cfpipe
    # stamp; everything else with the field's cfpipe version — two flushers fed
    # from the one upload, routed by key.
    upload_workers = _upload_workers(_CANONICAL_BACKEND)
    mosaic_keys = plan.mosaic_keys
    stored_sizes: dict[str, int] = {}
    tree_flusher = registration_flusher(
        client, store, push_plan, backend=_CANONICAL_BACKEND,
        deployment_id=deployment_id, uploaded_by=user_id,
        cfpipe_version=plan.cfpipe_version, heartbeat=lease.heartbeat)
    mosaic_flusher = registration_flusher(
        client, store, push_plan, backend=_CANONICAL_BACKEND,
        deployment_id=deployment_id, uploaded_by=user_id,
        stored_sizes=stored_sizes, heartbeat=lease.heartbeat)

    def _register(task):
        (mosaic_flusher if task.r2_key in mosaic_keys else tree_flusher).add(task)

    uploaded: set[str] = set()
    n_failed = 0
    up_bytes = 0
    if push_plan.to_upload:
        up_bytes = sum(path_size(t.local_path) for t in push_plan.to_upload)
        print(f"\nUploading {len(push_plan.to_upload):,} file(s), "
              f"{format_bytes(up_bytes)} → OSN")
        _success, n_failed, failures = upload_files_parallel(
            config, push_plan.to_upload, desc='OSN upload', max_workers=upload_workers,
            succeeded_out=uploaded, backend=_CANONICAL_BACKEND,
            on_success=_register, stored_sizes_out=stored_sizes, guard=push_plan.sending)
        tree_flusher.flush()
        mosaic_flusher.flush()
        if failures:
            print(f"  {n_failed} upload(s) failed:")
            for msg in failures[:10]:
                print(f"    - {msg}")
            if len(failures) > 10:
                print(f"    ... and {len(failures) - 10} more")
    else:
        print("\nNothing to upload: the cloud already holds every file")

    # ---- Mosaic manifests ----------------------------------------------------
    # After their mosaics, under the same deployment, and decided on what
    # actually landed: a mosaic whose upload failed keeps its previous manifest.
    planned_mosaics = {t.r2_key for t in push_plan.to_upload} & mosaic_keys
    failed_mosaics = planned_mosaics - uploaded
    manifests_uploaded: set[str] = set()
    manifests_to_send: list = []
    manifest_rows: dict = {}
    if plan.manifest_pairs:
        manifest_plan, manifest_rows = plan_remote_push(
            client, store, [t for t, _ in plan.manifest_pairs],
            backend=_CANONICAL_BACKEND, progress=False)
        manifests_to_send = _manifests_to_send(
            plan.manifest_pairs, {t.r2_key for t in manifest_plan.to_upload}, manifest_rows,
            server_rows, planned_mosaics & uploaded, failed_mosaics)
        if manifests_to_send:
            manifest_flusher = registration_flusher(
                client, store, manifest_plan, backend=_CANONICAL_BACKEND,
                deployment_id=deployment_id, uploaded_by=user_id,
                heartbeat=lease.heartbeat)
            _ok, m_failed, m_failures = upload_files_parallel(
                config, manifests_to_send, desc='OSN manifest upload',
                max_workers=upload_workers, succeeded_out=manifests_uploaded,
                backend=_CANONICAL_BACKEND, on_success=manifest_flusher.add,
                guard=manifest_plan.sending)
            manifest_flusher.flush()
            n_failed += m_failed
            print(f"  {len(manifests_uploaded):,} mosaic manifest(s) uploaded"
                  + (f", {m_failed} failed" if m_failed else ''))
            for msg in m_failures[:10]:
                print(f"    - {msg}")

    # ---- Catalog ------------------------------------------------------------
    print("\nWriting catalog...")
    insert_exposure_wcs(client, plan.wcs_records)
    n_new = _upsert_exposures(client, plan.records, instrument=instrument)
    print(f"  {len(plan.records):,} exposures ({n_new:,} new)")

    if plan.manifest_pairs:
        manifests = mosaic_inputs.record_deployed(client, [t for t, _ in plan.manifest_pairs])
        print(f"  {sum(len(inputs) for _, inputs in manifests):,} inputs of {len(manifests):,} mosaics")
        lost = mosaic_inputs.without_wcs(client, manifests)
        if lost:
            print(f"  Warning: {len(lost):,} exposure(s) changed after their mosaic was built, so the WCS they were "
                  f"drizzled with is not recorded (e.g. {lost[0]})")

    # The masks and triage status this reduction used go to the cloud with the
    # deploy, under the config plane's three-way rule (nircam_review): additions
    # and edits are sent; an entry the cloud changed, and any removal, is left
    # for an explicit `campfire config push / pull --masks`.
    try:
        from campfire.deploy import nircam_review
        if nircam_review.can_sync(config, client):
            review = nircam_review.push_on_deploy(client, field, config,
                                                  instrument=instrument)
            if review['pushed']:
                print(f"  {review['pushed']:,} mask / triage-status "
                      f"entr{'y' if review['pushed'] == 1 else 'ies'} pushed")
            if review['lines']:
                print("  masks / triage status differ from the cloud:")
                for line in review['lines']:
                    print(line)
    except Exception as e:   # never fail a deploy over the review state
        print(f"  ! masks / triage status not synced: {e}\n"
              f"    run `campfire config push --masks --field {field}`")

    unchanged_keys = {t.r2_key for t in push_plan.unchanged}
    n_img = 0
    if plan.mosaics:
        # Local size for mosaics.file_size: the plan stat()s every file.
        for m in plan.mosaics:
            m['size'] = push_plan.stats.get(m['storage_key'], (None, None))[1]
        # A failed upload must NOT get a mosaics row (it would advertise a
        # file_path with no object and no registry row; the slot 404s). A re-run
        # heals. PUBLISHED: (re-)index every present mosaic under this
        # deployment. DRAFT is staging: index only the new/changed (uploaded)
        # mosaics, and leave unchanged, already-published ones on their live
        # deployment so the field doesn't go dark.
        present = uploaded | unchanged_keys
        img_status = 'draft' if draft else 'published'
        indexable = uploaded if draft else present
        img_rows = [{
            'instrument': instrument,
            'field': field, 'tile': m['tile'], 'filter': m['filter'],
            'pixel_scale': m['pixel_scale'], 'extension': m['extension'],
            'epoch': m.get('epoch', ''),
            'file_path': m['storage_key'], 'file_size': m['size'],
            'deploy_status': img_status, 'deployment_id': deployment_id,
        } for m in plan.mosaics if m['storage_key'] in indexable]
        n_img = _upsert_mosaics(client, img_rows)
        note = ''
        n_unindexed = len(plan.mosaics) - n_img if not draft else 0
        if n_unindexed:
            note = f"; {n_unindexed:,} not indexed (upload failed, re-run to retry)"
        print(f"  {n_img:,} mosaic index rows ({img_status}){note}")

    # Re-point dedup-skipped objects (unchanged bytes, not re-registered) to
    # this deployment so a PUBLISHED re-deploy flips the whole field
    # consistently. NOT on a --draft re-deploy: draft is staging, so
    # already-published unchanged objects stay on their published deployment
    # (only the new/changed ones stage as draft), else the live field goes dark.
    if deployment_id and not draft:
        # A manifest that was not sent (unchanged, or held back) follows its
        # mosaic to the new deployment, so it stays visible and is frozen with
        # it. Not past a mosaic whose upload failed: that one stays where it is.
        # Nor one whose own upload failed: the cloud copy describes the mosaic
        # this deploy replaced, so it stays behind until a re-run sends it.
        kept_manifests = {t.r2_key for t, keys in plan.manifest_pairs
                          if t.r2_key in manifest_rows and not (keys & failed_mosaics)
                          } - {t.r2_key for t in manifests_to_send}
        repoint = sorted((unchanged_keys - uploaded) | kept_manifests)
        if repoint:
            set_active_deployment(client, repoint, deployment_id)

        # Alignment catalog copies no manifest of the field names any more (the
        # field was re-aligned to another catalog) leave the live registry, so
        # a later release does not list a catalog none of its mosaics used.
        # Only when this deploy carried every mosaic and all of it landed:
        # otherwise a mosaic it did not send may still name the old copy.
        catalog_keys = {t.r2_key for g in plan.file_groups
                        if g.label == 'Alignment catalogs' for t in g.tasks}
        # "Every mosaic" is the field's in the cloud, not this machine's: a
        # checkout holding some of the filters, tiles or epochs must not
        # retire the catalog the other mosaics name.
        local_mosaics = {m['storage_key'] for m in plan.mosaics}
        if (plan.whole_field and catalog_keys and not n_failed
                and cloud_mosaic_keys(client, field, instrument) <= local_mosaics):
            n_dropped = supersede_unused_align_catalogs(
                client, field, catalog_keys,
                product_type=imaging_profile(instrument).kind('align_catalog'))
            if n_dropped:
                print(f"  {n_dropped:,} alignment catalog cop{'y' if n_dropped == 1 else 'ies'} "
                      f"no longer used by any mosaic: marked superseded")

    # Field registry: the fields.toml config + this instrument's deploy-computed
    # survey area (issue #303), recorded per instrument so no instrument's deploy
    # overwrites another's (NIRCam's in the typed columns with
    # latest_deployment_id, any other under its own key). Best-effort: a missing
    # fields.toml section or layout.json never fails the deploy.
    try:
        from campfire.deploy.fields import upsert_field_on_deploy
        upsert_field_on_deploy(
            client, _resolve_imaging_dirs(instrument, field)['products'], field,
            deployment_id, instrument=instrument)
    except Exception as e:  # noqa: BLE001 - registry upsert must never sink a deploy
        print(f"  fields: registry upsert skipped ({e})")

    # Completion marker, the last write of the field deploy (exposures, mosaic
    # index, re-points, field registry). The row was recorded up front, so a
    # deploy that died before here keeps completed_at NULL; so does one with a
    # failed upload (it asked for a re-run). Exposures and mosaics share one
    # upload pass, so n_failed covers both.
    if not n_failed:
        mark_deployment_completed(client, deployment_id)

    # ---- Finalize -----------------------------------------------------------
    claim = lease.claim()
    if claim.get('conflict'):
        print(f"⚠  CONCURRENT DEPLOY DETECTED for field '{field}': another reducer "
              f"advanced this field while this deploy was running. Re-run to reconcile.")
    # Audit counts keep their historical meaning: files outside the mosaic
    # stage (exposure FITS, expmaps, PNGs, layout); `skipped` the exposure FITS
    # the dedup left alone.
    n_tree_uploaded = len(uploaded - mosaic_keys)
    n_skipped = sum(1 for k in unchanged_keys if k in plan.fits_keys)
    log_deploy_event(
        client, action='upload', actor=user_id, deployment_id=deployment_id,
        observation=None, field=field, affected_count=n_tree_uploaded,
        metadata=deploy_event_metadata(
            instrument, field=field, filters=plan.filters, planned=len(plan.records),
            succeeded=n_tree_uploaded, failed=n_failed, skipped=n_skipped,
            items=len(plan.records), draft=draft,
            fits_uploaded=n_tree_uploaded, fits_skipped=n_skipped))

    # If the field's FitsGL map pyramid is missing or its mosaics changed, print a
    # suggested `campfire fitsgl build/deploy` — a hint only, never an auto-build
    # (pyramid builds are expensive; epic #337, Phase 3). Best-effort + fully guarded
    # so a missing fitsgl extra / dataset table never touches the deploy result.
    # The dataset holds every instrument's mosaics of the field's tiles, so any
    # instrument's mosaic deploy can leave it stale.
    try:
        from campfire.fitsgl.deploy import suggest_fitsgl_rebuild
        suggest_fitsgl_rebuild(client, field)
    except Exception:
        pass

    # Closing summary: one block stating what happened, after the stage output.
    print()
    print(f"Deploy complete: field {field} ({plan.label}) → deployment #{deployment_id} "
          f"({'draft, admin-only' if draft else 'published'})")
    print(f"  files:    {len(uploaded):,} uploaded ({format_bytes(up_bytes)}), "
          f"{len(unchanged_keys):,} already in the cloud"
          + (f", {n_failed:,} FAILED (re-run to retry)" if n_failed else ''))
    catalog = [f"{len(plan.records):,} exposures ({n_new:,} new)"]
    if plan.mosaics:
        catalog.append(f"{n_img:,} mosaic index rows")
    print(f"  catalog:  {', '.join(catalog)}")


def _ask_changelog(field, n_changing, *, ask=input, interactive=None, instrument=None):
    """Ask what changed when a deploy is about to change mosaics. The entry is
    one instrument's (*instrument*, its display name, says which).

    Returns the entry, or None: nothing changes, the terminal is not
    interactive (a note says how to record one), or the answer is empty.
    """
    if n_changing == 0:
        return None
    if interactive is None:
        interactive = sys.stdin.isatty()
    which = f"{instrument} " if instrument else ''
    if not interactive:
        print(f"  No changelog for {n_changing} changed {which}mosaic file(s): pass "
              f"--changelog \"...\" to record what changed, or --no-changelog.")
        return None
    print(f"  {n_changing} {which}mosaic file(s) of {field} change in this deploy.")
    while True:
        try:
            answer = ask("  What changed? (shown on the field page; Enter to skip): ")
        except EOFError:
            return None
        try:
            return normalize_changelog(answer)
        except ValueError as e:
            print(f"  {e}")


def _existing_exposure_keys(client, records, batch_size=500, instrument=None):
    """``{(field, filter, filename)}`` of *records* already in ``exposures``,
    among one instrument's rows (the records' own when *instrument* is None)."""
    if instrument is None:
        instrument = records[0].get('instrument', 'nircam') if records else 'nircam'
    filenames = [r['filename'] for r in records]
    existing = set()
    for i in range(0, len(filenames), batch_size):
        batch = filenames[i:i + batch_size]
        resp = (client.table('exposures')
                .select('filename, field, filter')
                .eq('instrument', instrument)
                .in_('filename', batch)
                .execute())
        for row in resp.data:
            existing.add((row['field'], row['filter'], row['filename']))
    return existing


def wcs_record(instrument, field, filtname, basename, wcs_hash, wcs):
    """``(exposure_wcs row, {table_id: wcs_lookup_tables row})`` of one exposure."""
    return ({'instrument': instrument, 'field': field, 'filter': filtname, 'filename': basename,
             'wcs_hash': wcs_hash, **wcs.row}, wcs.tables)


def insert_exposure_wcs(client, wcs_records, batch_size=500):
    """Record the WCS of exposures (:func:`wcs_record`), before anything shows it.

    A solution is stored once under its hash and never changed, so one already
    there is skipped. Rows go in for every exposure on disk, uploaded by this
    deploy or not: ``campfire push`` sends files without writing the catalog."""
    tables = {}
    for _, named in wcs_records:
        tables.update(named)
    for table, rows, key, size in (
            ('wcs_lookup_tables', list(tables.values()), 'table_id', 20),
            ('exposure_wcs', [row for row, _ in wcs_records],
             'instrument,field,filter,filename,wcs_hash', batch_size)):
        for i in range(0, len(rows), size):
            client.table(table).upsert(rows[i:i + size], on_conflict=key, ignore_duplicates=True).execute()


def _upsert_exposures(client, records, batch_size=500, instrument='nircam'):
    """Upsert exposure records, preserving web-triage fields for existing rows.

    One imaging instrument's rows of the ``exposures`` table: every record is
    written with that ``instrument``, which is part of a row's identity, and
    only that instrument's rows are read (the same file name under another
    instrument is another row).

    New rows get default ``review_status='pending'``, ``correction='none'``.
    Existing rows: update pipeline-derived columns only (``stage``,
    ``png_path``, metadata). Preserve web-owned ``review_status``,
    ``correction``, ``mask_regions``, ``notes``. Returns the number of new rows.
    """
    if not records:
        return 0

    existing = _existing_exposure_keys(client, records, batch_size, instrument)

    new_records = []
    update_records = []
    now = datetime.now(timezone.utc).isoformat()

    for r in records:
        r = {**r, 'instrument': instrument}
        key = (r['field'], r['filter'], r['filename'])
        if key in existing:
            update = {
                'instrument': instrument,
                'field': r['field'],
                'filter': r['filter'],
                'filename': r['filename'],
                'stage': r['stage'],
                'detector': r['detector'],
                'updated_at': now,
            }
            if r.get('png_path'):
                update['png_path'] = r['png_path']
            if r.get('full_png_path'):
                update['full_png_path'] = r['full_png_path']
            if r.get('image_width') is not None:
                update['image_width'] = r['image_width']
            if r.get('image_height') is not None:
                update['image_height'] = r['image_height']
            if r.get('visit'):
                update['visit'] = r['visit']
            if r.get('date_obs'):
                update['date_obs'] = r['date_obs']
            if r.get('ra_center') is not None:
                update['ra_center'] = r['ra_center']
            if r.get('dec_center') is not None:
                update['dec_center'] = r['dec_center']
            if r.get('exposure_time') is not None:
                update['exposure_time'] = r['exposure_time']
            update_records.append(update)
        else:
            new = {
                **r,
                'review_status': 'pending',
                'correction': 'none',
                'created_at': now,
                'updated_at': now,
            }
            new_records.append(new)

    for i in range(0, len(new_records), batch_size):
        batch = new_records[i:i + batch_size]
        client.table('exposures').insert(batch).execute()

    for i in range(0, len(update_records), batch_size):
        batch = update_records[i:i + batch_size]
        client.table('exposures').upsert(
            batch,
            on_conflict='instrument,field,filter,filename',
        ).execute()
    return len(new_records)


# ---------------------------------------------------------------------------
# Mosaic deploy (epic #261, N2) — combined mosaics → OSN + mosaics index
# ---------------------------------------------------------------------------

# Split-extension products the resample step emits, mapped to the mosaics
# `extension` value. A slot deploys only the files that exist on disk.
_MOSAIC_EXTENSIONS = (
    ('_i2d.fits', 'i2d'),
    ('_sci.fits', 'sci'),
    ('_err.fits', 'err'),
    ('_wht.fits', 'wht'),
    ('_srcmask.fits', 'srcmask'),
    # Per-tile exposure map (EXPTIME + NEXP): the mosaic-scale member of the 'exp'
    # family whose field-wide, coarse member is the <instrument>_expmap product.
    ('_exp.fits', 'exp'),
)

# The i2d cube is the multi-extension science product the split _sci/_err/_wht
# extensions are carved from — heavy, and redundant for users, who download the
# split extensions. It stays *discovered* (discover_mosaics still returns it)
# because local consumers depend on it: the deployment provenance stamp reads its
# primary-header CMPFRVER/CAL_VER/CRDS_CTX cards (the split extensions inherit
# only the SCI *extension* header and carry none of them — see resample.py), and
# the FitsGL map pyramid falls back to it when a tile has no split sci. It is
# simply never uploaded to the cloud or indexed in mosaics. Every
# cloud-bound path runs discovered mosaics through `deployable_mosaics` first.
_UNDEPLOYED_MOSAIC_EXTENSIONS = frozenset({'i2d'})


def deployable_mosaics(mosaics):
    """Discovered mosaics minus the extensions we don't ship to the cloud (i2d).

    ``discover_mosaics`` intentionally returns every extension on disk because
    local consumers need i2d (provenance stamping, the FitsGL pyramid fallback);
    the deploy and ``campfire deploy push`` paths run its output through this
    filter so i2d bytes never leave the reducer and no ``mosaics`` i2d row
    is written.
    """
    return [m for m in mosaics
            if m['extension'] not in _UNDEPLOYED_MOSAIC_EXTENSIONS]


def discover_mosaics(dirs, field, filters, profile=None):
    """Discover mosaic products via their manifests.

    ``profile`` is the instrument's :class:`ImagingProfile` (NIRCam when
    omitted). Every instrument's combine writes the same family of files under
    ``mosaic_<instrument>_<filter>_<field>_<scale>_<tile>``; the instrument
    decides the expected name and the layout kind of the storage key, and each
    returned dict carries it as ``instrument``.

    Returns every extension present on disk, including the ``i2d`` cube — local
    consumers (deployment provenance, the FitsGL pyramid) read it. The cloud
    upload/index paths drop i2d via :func:`deployable_mosaics`; discovery itself
    stays complete.

    Each ``mosaic_*_manifest.json`` (written by the resample step) carries the
    authoritative ``(mosaic_name, filter, tile, pixel_scale, epoch)`` — read from
    the manifest rather than parsed from the filename, so a multi-underscore
    field name can't break a positional split. Returns one dict per existing
    mosaic file:
    ``{path, filter, tile, pixel_scale, epoch, extension, storage_key, instrument}`` under
    the version-free canonical key (epic #261, N2 / D3). ``epoch`` is ``''`` for
    a full-field mosaic and the epoch name for a subset mosaic; it rides in the
    filename so the storage key is unique without any layout change.
    """
    import json
    profile = profile or imaging_profile(None)
    instrument = profile.instrument
    mosaic_kind = profile.kind('mosaic')
    products = dirs['products']
    out = []
    for filtname in filters:
        filter_dir = products / filtname
        if not filter_dir.exists():
            continue
        for manifest_path in sorted(filter_dir.glob('mosaic_*_manifest.json')):
            try:
                m = json.loads(manifest_path.read_text())
            except Exception:
                continue
            base = m.get('mosaic_name')
            tile = m.get('tile')
            pixel_scale = m.get('pixel_scale')
            mfilter = m.get('filter') or filtname
            mfield = m.get('field') or field
            epoch = m.get('epoch') or ''
            if not (base and tile and pixel_scale):
                continue
            # Skip stale pre-N2 versioned / `_latest_` manifests: only the
            # canonical version-free name is deployable (epic #261, D3). A field
            # reduced before N2 keeps its old `..._v0_1_..._manifest.json` on
            # disk after re-combine; without this guard that stale slot would
            # both re-upload a version-bearing key to OSN AND collide with the
            # version-free row on the mosaics (instrument,field,tile,filter,scale,
            # extension,epoch) conflict key, crashing the batch upsert. Reconstruct
            # the expected name deploy-side (deploy must not import the pipeline) —
            # the same version-free contract rgb._find_mosaic enforces. An epoch
            # mosaic appends a trailing ``_<epoch>`` segment (see
            # manifest.build_mosaic_name), so fold it into the expected name.
            expected = f'mosaic_{instrument}_{mfilter}_{mfield}_{pixel_scale}_{tile}'
            if epoch:
                expected += f'_{epoch}'
            if base != expected:
                continue
            # An epoch alias (the pipeline's resample step) is an epoch whose
            # inputs are exactly the full-field mosaic's: its files are
            # symlinks to that mosaic's, and it is keyed under the target's
            # name, so the epoch gets its own mosaics row pointing at the
            # one stored object instead of a second upload.
            alias_of = m.get('alias_of') or None
            for suffix, ext in _MOSAIC_EXTENSIONS:
                fpath = filter_dir / f'{base}{suffix}'
                if not fpath.exists():
                    continue
                stored_name = f'{alias_of}{suffix}' if alias_of else fpath.name
                key = storage_key(mosaic_kind, Scope(field=field, filt=filtname),
                                  stored_name, scheme=KeyScheme.CANONICAL)
                out.append({
                    'path': fpath, 'filter': mfilter, 'tile': tile,
                    'pixel_scale': pixel_scale, 'epoch': epoch,
                    'extension': ext, 'storage_key': key,
                    'content_type': (_GZIP_CONTENT_TYPE if is_compressed_key(key)
                                     else _FITS_CONTENT_TYPE),
                    'mosaic_name': base, 'manifest_path': manifest_path,
                    'alias_of': alias_of, 'instrument': instrument,
                })
    return out


def mosaic_upload_tasks(mosaics):
    """One upload task per stored mosaic object.

    An epoch alias shares its storage key with the full-field mosaic it links
    to, so several mosaic rows can name one object; it is uploaded once.
    """
    tasks = {}
    for m in mosaics:
        tasks.setdefault(m['storage_key'], UploadTask(
            local_path=m['path'], r2_key=m['storage_key'],
            content_type=m['content_type']))
    return list(tasks.values())


def scope_mosaics_to_fields_toml(mosaics, field, instrument='nircam'):
    """Drop discovered mosaics whose ``(tile, epoch)`` the current fields.toml
    does not declare for ``field``.

    ``discover_mosaics`` walks the products tree and returns whatever mosaic
    manifests are physically present — including stray products left over from a
    former config (a commented-out tile, a renamed or removed epoch). fields.toml
    is the source of truth for what the *current* config asks the pipeline to
    build, so the cloud-bound paths (``campfire deploy --field`` / ``campfire
    push``) run discovery through this filter: a mosaic whose tile isn't a declared
    tile — or whose epoch isn't a declared epoch of ``instrument`` — is skipped
    (logged, not silently dropped) and never uploaded to OSN or indexed in
    ``mosaics``.

    Raises ``ValueError`` if the field has mosaics on disk but no ``[<field>]``
    section in fields.toml: we can't tell declared from stray, so refuse to deploy
    unscoped rather than blindly ship the tree (that is exactly the footgun this
    guards against).
    """
    if not mosaics:
        return mosaics
    from campfire.deploy.fields import (
        declared_tiles_and_epochs, load_fields_toml, tile_is_declared)
    section = load_fields_toml().get(field)
    if section is None:
        raise ValueError(
            f"field '{field}' has {len(mosaics)} mosaic product(s) on disk but no "
            f"[{field}] section in fields.toml — refusing to deploy unscoped. Add "
            f"the [{field}] section, or remove the stray products from the tree.")
    _, epochs = declared_tiles_and_epochs(section, instrument)
    # a tile a grid declares, or any tile of a grid by rule
    tiles = {m['tile'] for m in mosaics if tile_is_declared(section, m['tile'])}
    kept, dropped = [], []
    for m in mosaics:
        tile_ok = m['tile'] in tiles
        epoch_ok = (not m.get('epoch')) or m['epoch'] in epochs
        (kept if tile_ok and epoch_ok else dropped).append(m)
    for tile, epoch in sorted({(m['tile'], m.get('epoch') or '') for m in dropped}):
        why = ("tile not declared" if tile not in tiles
               else f"epoch '{epoch}' not declared")
        label = f"tile '{tile}'" + (f" epoch '{epoch}'" if epoch else "")
        print(f"  mosaics: skipping {label} — {why} in fields.toml "
              f"(stray on-disk product, not deployed)")
    return kept


# The thumbnail pair the pipeline writes per mosaic base (derived from the
# i2d): a small table rendition + a large quick-look for the web popup. The
# layout kind is ``<instrument>_<product>``.
_MOSAIC_PNG_RENDITIONS = (
    ('_thumb.png', 'mosaic_thumbnail'),
    ('_quicklook.png', 'mosaic_quicklook'),
)


_JSON_CONTENT_TYPE = 'application/json'


def discover_mosaic_manifest_tasks(mosaics, field, profile=None):
    """One ``(task, mosaic_keys)`` pair per mosaic base: the upload task of its
    ``<base>_manifest.json`` (layout kind ``<instrument>_mosaic_manifest``) and
    the storage keys of that mosaic's files being deployed.

    The manifest says what the mosaic was built from (inputs, resolved config,
    software, alignment). It carries a timestamp, so its bytes change on every
    rebuild even when the mosaic's do not: the caller uploads it only together
    with its mosaic (see :func:`_manifests_to_send`), never on its own hash.

    An epoch alias has a manifest of its own, under the epoch's name, and no
    stored files of its own: its keys are the full-field mosaic's it links to,
    so its manifest travels when that mosaic does.
    """
    profile = profile or imaging_profile(None)
    by_base = {}
    for m in mosaics:
        path = m.get('manifest_path')
        if path is None or not path.exists():
            continue
        filt = m['path'].parent.name
        entry = by_base.setdefault((filt, m['mosaic_name']), {'path': path, 'keys': set()})
        entry['keys'].add(m['storage_key'])
    pairs = []
    for (filt, _base), entry in sorted(by_base.items()):
        key = storage_key(profile.kind('mosaic_manifest'), Scope(field=field, filt=filt),
                          entry['path'].name, scheme=KeyScheme.CANONICAL)
        pairs.append((UploadTask(local_path=entry['path'], r2_key=key,
                                 content_type=_JSON_CONTENT_TYPE), entry['keys']))
    return pairs


def _registered_at(row):
    """When a registry row's bytes were last registered (``updated_at`` is
    written with them and not moved by a re-point), or None."""
    from datetime import datetime
    try:
        return datetime.fromisoformat(str((row or {})['updated_at']).replace('Z', '+00:00'))
    except (KeyError, ValueError):
        return None


def _manifests_to_send(pairs, changed_manifest_keys, manifest_rows, mosaic_rows,
                       uploaded_mosaic_keys, failed_mosaic_keys=frozenset()):
    """Which manifests to upload, of those whose bytes differ from the cloud
    copy. A manifest carries a timestamp, so one that only differs by a rebuild
    stays as it is in the cloud, describing the mosaic that is there. It is
    sent when the cloud's mosaic is no longer the one its cloud manifest
    describes:

    - it was never uploaded (a mosaic deployed before manifests were);
    - a file of its mosaic is uploaded in this deploy;
    - a file of its mosaic was registered after it. That is a mosaic uploaded
      by ``campfire push im`` before this deploy, or an earlier deploy whose
      manifest upload failed after its mosaic's succeeded.

    Never while a file of its mosaic failed to upload in this deploy
    (*failed_mosaic_keys*): the cloud still holds the previous mosaic, and
    the manifest must not get ahead of it.
    """
    send = []
    for task, mosaic_keys in pairs:
        if task.r2_key not in changed_manifest_keys or (mosaic_keys & failed_mosaic_keys):
            continue
        row = manifest_rows.get(task.r2_key)
        if row is None or (mosaic_keys & uploaded_mosaic_keys):
            send.append(task)
            continue
        at = _registered_at(row)
        newer = [_registered_at(mosaic_rows.get(k)) for k in mosaic_keys]
        if at is not None and any(t is not None and t > at for t in newer):
            send.append(task)
    return send


def discover_align_catalog_tasks(dirs, mosaics, field, profile=None):
    """Upload tasks for the alignment catalog copies the deployed mosaics name
    (layout kind ``<instrument>_align_catalog``: each instrument's products
    root holds the copies its own mosaics used).

    The pipeline copies the astrometric reference catalog it used into the
    field's products root (``astrom_cat_<name>``) and records the copy in each
    mosaic manifest (``alignment.catalogs[].copy``). Only copies a deployed
    mosaic's manifest names are sent, so a leftover from an earlier reduction
    does not ride into the cloud. Manifests that predate the copy name none.
    """
    import json
    from campfire_layout import ALIGN_CATALOG_PREFIX
    profile = profile or imaging_profile(None)
    names = set()
    for path in {m['manifest_path'] for m in mosaics if m.get('manifest_path') is not None}:
        try:
            alignment = json.loads(path.read_text()).get('alignment') or {}
        except Exception:
            continue
        for cat in alignment.get('catalogs') or []:
            copy = (cat or {}).get('copy')
            if isinstance(copy, str) and copy.startswith(ALIGN_CATALOG_PREFIX) and '/' not in copy:
                names.add(copy)
    tasks = []
    for name in sorted(names):
        path = dirs['products'] / name
        if not path.exists():
            print(f"  Warning: alignment catalog copy {name} is named by a manifest "
                  f"but is not in {dirs['products']}")
            continue
        tasks.append(UploadTask(
            local_path=path,
            r2_key=storage_key(profile.kind('align_catalog'), Scope(field=field), name,
                               scheme=KeyScheme.CANONICAL),
            content_type=(_FITS_CONTENT_TYPE if name.endswith('.fits')
                          else 'application/octet-stream')))
    return tasks


def discover_mosaic_thumbnail_tasks(mosaics, field):
    """Upload tasks for each mosaic base's PNG renditions (thumbnail pair).

    The pipeline writes ``<base>_thumb.png`` (small, table) and
    ``<base>_quicklook.png`` (large, popup) per mosaic, so this dedups the
    per-extension ``mosaics`` list to one pass per base and emits a task per
    rendition that exists on disk. The scope filter is the mosaic's own
    directory name, so the keys sit beside their mosaic FITS. Fields reduced
    before a rendition existed simply skip it.
    """
    tasks = []
    seen = set()
    for m in mosaics:
        if m.get('alias_of'):  # the web shows the linked mosaic's thumbnails
            continue
        filt = m['path'].parent.name
        key_id = (filt, m['mosaic_name'])
        if key_id in seen:
            continue
        seen.add(key_id)
        profile = imaging_profile(m.get('instrument'))
        for suffix, product in _MOSAIC_PNG_RENDITIONS:
            png_path = m['path'].parent / f"{m['mosaic_name']}{suffix}"
            if png_path.exists():
                tasks.append(UploadTask(
                    local_path=png_path,
                    r2_key=storage_key(profile.kind(product),
                                       Scope(field=field, filt=filt),
                                       png_path.name, scheme=KeyScheme.CANONICAL),
                    content_type=_PNG_CONTENT_TYPE))
    return tasks


def _upsert_mosaics(client, rows, batch_size=500):
    """Upsert mosaics rows keyed on
    (instrument, field, tile, filter, pixel_scale, extension, epoch).

    Every row carries its ``instrument``: the table default would make a row
    written without one NIRCam's, and the conflict key would then never match
    another instrument's row."""
    if not rows:
        return 0
    for r in rows:
        if not r.get('instrument'):
            raise ValueError("a mosaics row needs its instrument")
    for i in range(0, len(rows), batch_size):
        batch = rows[i:i + batch_size]
        client.table('mosaics').upsert(
            batch,
            on_conflict='instrument,field,tile,filter,pixel_scale,extension,epoch',
        ).execute()
    return len(rows)
