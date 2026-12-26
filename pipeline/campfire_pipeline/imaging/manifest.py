"""Progeny tracking for NIRCam mosaic tiles.

Each mosaic tile gets a JSON manifest recording the input files, their hashes,
and processing parameters used.  This enables change detection so that only
stale tiles need to be re-mosaicked when new data arrives.

Schema 2 (``"schema": 2``) adds what is needed to describe how the mosaic was
made: the instrument; per input the canonical exposure identity, program and
calibration versions; the excluded exposures; the one resolved config of the
instrument (true for every input because combine checks the exposures' config
hashes); the tile definition; software versions; the alignment catalog; the
output files; and an identity hash. The same shape for every imaging
instrument: per input, ``program`` is the program ID as the archive names it,
``cal_ver`` the version of the calibration software that made the exposure
and ``crds_ctx`` the reference-file context it was calibrated under, each
absent when the exposure's header does not say (an instrument whose
calibration records no context has none). Every schema-1 key keeps its name and meaning, so readers
and the staleness checks are unaffected, and a manifest without ``schema``
is a schema-1 manifest.
"""

import hashlib
import json
import os
import re
import warnings
from datetime import datetime, timezone

from astropy.io import fits

from campfire_pipeline import __version__ as pipeline_version
from campfire_pipeline.common.io import log

MANIFEST_SCHEMA = 2


# ---------------------------------------------------------------------------
# File hashing
# ---------------------------------------------------------------------------

def compute_file_hash(filepath):
    """Compute a SHA-256 hash of the SCI and DQ extensions of a FITS file.

    Only hashing the science data (not padding or auxiliary HDUs) keeps this
    fast and deterministic across different astropy write orderings.

    This is the *pixel* half of an input's identity. It says nothing about
    where those pixels sit on the sky — see :func:`compute_wcs_hash`, which
    :func:`file_unchanged` compares alongside it.

    Parameters
    ----------
    filepath : str
        Path to a FITS file with SCI and DQ extensions.

    Returns
    -------
    str
        Hex digest prefixed with ``sha256:``.
    """
    # One read per file per process: the outlier pass writes a manifest per
    # visit, each listing every input of the program's pass, and the tiles of
    # a mosaic share inputs; hashing each time read every exposure once per
    # manifest (20 times over on 25 Roman exposures). A rewritten file has a
    # new size or modification time (every save replaces the file).
    key = _hash_key(filepath)
    if key is not None and key in _HASH_MEMO:
        return _HASH_MEMO[key]
    digest = saved_digests(filepath).get('file_hash')
    if digest is None:
        digest = _compute_file_hash(filepath)
        save_digests(filepath, file_hash=digest)
    if key is not None:
        _HASH_MEMO[key] = digest
    return digest


_HASH_MEMO = {}

# Digests kept between runs. A Roman block job is a process of its own and
# compares thousands of exposures, most of them also compared by the blocks
# around it: without this each job read every one of them in full (57 min for
# a 4,630-exposure block) before it did anything. One small JSON file per
# exposure, ``<name>.json``, holding the digests and the size and
# modification time they were made at; a rewritten exposure has others.
_DIGEST_DIR = None


def use_digest_cache(directory):
    """Keep exposure digests in *directory* from here on (``None``: nowhere,
    the default). Jobs running at once may share one."""
    global _DIGEST_DIR
    if directory is not None:
        os.makedirs(directory, exist_ok=True)
    _DIGEST_DIR = directory
    return directory


def _digest_file(filepath):
    return os.path.join(_DIGEST_DIR, os.path.basename(filepath) + '.json')


def saved_digests(filepath):
    """``{name: digest}`` kept for *filepath* as it is now on disk; empty
    without a cache, or when the file has changed since."""
    if _DIGEST_DIR is None:
        return {}
    try:
        size, mtime_ns = file_stat(filepath)
        with open(_digest_file(filepath)) as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return {}
    if saved.get('size') != size or saved.get('mtime_ns') != mtime_ns:
        return {}
    return saved.get('digests', {})


def save_digests(filepath, **digests):
    """Add *digests* to those kept for *filepath* (a no-op without a
    cache). Written whole and renamed, so a reader never sees half a file."""
    if _DIGEST_DIR is None:
        return
    try:
        size, mtime_ns = file_stat(filepath)
        merged = dict(saved_digests(filepath), **digests)
        path = _digest_file(filepath)
        tmp = f'{path}.{os.getpid()}.tmp'
        with open(tmp, 'w') as f:
            json.dump({'size': size, 'mtime_ns': mtime_ns,
                       'digests': merged}, f)
        os.replace(tmp, path)
    except OSError:
        pass                    # a cache: the digest is still returned


def _hash_key(filepath):
    try:
        st = os.stat(filepath)
    except OSError:
        return None
    return (os.path.realpath(filepath), st.st_size, st.st_mtime_ns)


def _compute_file_hash(filepath):
    h = hashlib.sha256()
    # do_not_scale_image_data: hash the raw stored bytes regardless of
    # BZERO/BSCALE/BLANK. memmap=False: the arrays are read in full anyway,
    # and one sequential read beats memmap's page-faulted small reads on NFS.
    with fits.open(filepath, memmap=False, do_not_scale_image_data=True) as hdul:
        for extname in ('SCI', 'DQ'):
            try:
                data = hdul[extname].data
                if data is not None:
                    h.update(data.tobytes())
            except KeyError:
                pass
    return f'sha256:{h.hexdigest()}'


# The header cards that define an input's sky mapping. A whitelist rather than
# a denylist: the digest must move when the astrometry moves and never on a
# plain re-save (a re-save that looks "modified" costs a needless re-drizzle of
# every tile the file touches). Mirrored client-side in
# ``campfire.storage.hashing`` — the client cannot import the pipeline, so the
# recipe is written out in both places and the two must stay in step.
_WCS_KEY_RE = re.compile(
    r'^(?:'
    r'WCSAXES|RADESYS|EQUINOX|LONPOLE|LATPOLE'
    r'|C(?:TYPE|UNIT|RPIX|RVAL|DELT|ROTA)\d+'
    r'|CD\d+_\d+|PC\d+_\d+'
    r'|[AB]P?_ORDER|[AB]P?_DMAX|[AB]P?_\d+_\d+'
    r'|V[23]_REF|VPARITY|VA_SCALE|ROLL_REF|RA_REF|DEC_REF'
    r'|S_REGION'
    r')$'
)

_WCS_DIGEST_VERSION = b'campfire-wcs-1\n'
_WCS_HEADER_EXTS = (0, 'SCI')


# A WCS can also name lookup tables in other extensions (HST ACS); two exposures
# can then differ in the tables alone. Their content joins the digest only where
# the SCI header names them, so every other file keeps the digest it had.
_WCS_TABLE_CARDS = ('CPDIS1', 'CPDIS2', 'D2IMDIS1', 'D2IMDIS2')
_WCS_TABLE_EXTS = ('D2IMARR', 'WCSDVARR')


def _update_with_wcs_tables(h, hdul):
    """Add the lookup tables of an open file's WCS, if it names any, to *h*."""
    if 'SCI' not in hdul or not any(k in hdul['SCI'].header for k in _WCS_TABLE_CARDS):
        return
    for hdu in sorted((u for u in hdul if u.name in _WCS_TABLE_EXTS), key=lambda u: (u.name, u.ver)):
        h.update(f'{hdu.name}|{hdu.ver}|{hdu.data.shape}\n'.encode())
        for key in ('CRPIX1', 'CRPIX2', 'CRVAL1', 'CRVAL2', 'CDELT1', 'CDELT2'):
            h.update(f'{key}={hdu.header.get(key)!r}\n'.encode())
        h.update(hdu.data.astype('<f4').tobytes())


def compute_wcs_hash(filepath):
    """SHA-256 over a FITS file's WCS-defining header cards, or ``None``.

    The astrometric half of an input's identity. ``align`` and ``wcs_shift``
    rewrite an exposure's WCS *without touching a science pixel*, so
    :func:`compute_file_hash` cannot see a re-alignment — a CRF regenerated with
    corrected astrometry but identical SCI/DQ hashes the same as before, and the
    tile that consumed it is judged up to date while its inputs have moved on
    the sky.

    ``None`` means the file carries no WCS cards at all (or could not be read);
    :func:`file_unchanged` treats that as "no astrometric component", never as
    a match.

    Digests the FITS (SIP-approximated) WCS that ``update_fits_wcsinfo`` writes
    from the authoritative gwcs on every solve, not the gwcs in the embedded
    ASDF extension — those bytes carry a save timestamp and would churn on every
    re-save, defeating the point of a partial digest. ``align`` refuses a
    solution whose FITS WCS it cannot refresh, so the two agree. For an HST file
    whose WCS names lookup tables, their content is part of the digest.
    """
    h = hashlib.sha256()
    h.update(_WCS_DIGEST_VERSION)
    found = False
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            with fits.open(filepath, memmap=False, lazy_load_hdus=True) as hdul:
                for ext in _WCS_HEADER_EXTS:
                    try:
                        header = hdul[ext].header
                    except (KeyError, IndexError):
                        continue
                    # Sorted, so card order in the file cannot move the digest;
                    # repr() round-trips a float's full precision exactly, so a
                    # re-save writing the same numbers hashes the same.
                    for key in sorted(k for k in header if _WCS_KEY_RE.match(k)):
                        h.update(
                            f'{ext}|{key}={header[key]!r}\n'.encode('utf-8', 'replace'))
                        found = True
                if found:
                    _update_with_wcs_tables(h, hdul)
    except Exception:
        return None
    return f'sha256:{h.hexdigest()}' if found else None


# (path, size, mtime_ns) -> digest. An exposure overlapping several tiles is an
# input of each tile's manifest; hash its canonical once per run.
_EXPOSURE_IDENTITY_MEMO = {}


def compute_exposure_identity(filepath):
    """SHA-256 over a canonical exposure's SCI, DQ, CFMASK and CFSPIKE arrays.

    The pixel half of the identity the deploy uses for an exposure
    (``campfire.storage.hashing.sci_dq_hash``; the client cannot import the
    pipeline, so the recipe is written out in both places and
    ``python/tests/test_nircam_deploy.py`` holds them together). Unlike
    :func:`compute_file_hash` (SCI and DQ only), it covers the applied manual
    and spike masks.

    Returns ``None`` for an unreadable file or one with none of the arrays.
    """
    try:
        memo_key = (filepath, *file_stat(filepath))
    except OSError:
        return None
    if memo_key in _EXPOSURE_IDENTITY_MEMO:
        return _EXPOSURE_IDENTITY_MEMO[memo_key]
    h = hashlib.sha256()
    hashed_any = False
    try:
        with fits.open(filepath, memmap=False,
                       do_not_scale_image_data=True) as hdul:
            for extname in ('SCI', 'DQ', 'CFMASK', 'CFSPIKE'):
                if extname not in hdul:
                    continue
                data = hdul[extname].data
                if data is not None:
                    h.update(data.tobytes())
                    hashed_any = True
    except Exception:
        return None
    digest = f'sha256:{h.hexdigest()}' if hashed_any else None
    _EXPOSURE_IDENTITY_MEMO[memo_key] = digest
    return digest


def file_stat(filepath):
    """Return ``(size, mtime_ns)`` for fast change detection."""
    st = os.stat(filepath)
    return st.st_size, st.st_mtime_ns


def file_unchanged(filepath, old_entry, flags_dir=None):
    """True if *filepath* still matches the recorded *old_entry*.

    Fast path: when the manifest carries ``size`` and ``mtime_ns`` AND they
    match the current stat, the file hasn't been rewritten — skip the
    SHA-256 read entirely. Otherwise fall back to recomputing the content
    hash and comparing.

    The astrometric digest is compared **only when the old entry carries one**.
    Manifests written before ``wcs_hash`` existed therefore keep their current
    verdicts instead of declaring every input modified — a recipe change that
    invalidated every manifest at once would re-drizzle every field's every tile
    on the next run. Those entries pick up the digest the next time the manifest
    is rewritten, and ``--overwrite`` forces the rebuild in the meantime.

    With ``flags_dir`` the input is the exposure *as the combine reads it*:
    the file plus its combine flag file (``nircam/flags.py``). The flag file's
    token must then match the recorded one, so a mosaic is rebuilt when an
    input's bad-pixel or outlier flags change though the file itself has not.
    """
    if flags_dir is not None:
        from campfire_pipeline.imaging import flags
        if old_entry.get('flags_id') != flags.identity(flags_dir, filepath):
            return False
    size = old_entry.get('size')
    mtime_ns = old_entry.get('mtime_ns')
    if size is not None and mtime_ns is not None:
        cur_size, cur_mtime = file_stat(filepath)
        if cur_size == size and cur_mtime == mtime_ns:
            return True
    if compute_file_hash(filepath) != old_entry.get('file_hash'):
        return False
    old_wcs = old_entry.get('wcs_hash')
    if old_wcs and compute_wcs_hash(filepath) != old_wcs:
        return False
    return True


def input_entry(filepath, extra=None, flags_dir=None):
    """Build a manifest input record with hash + fast-path stat fields.

    ``flags_dir`` adds the token of the input's combine flag file (see
    :func:`file_unchanged`)."""
    size, mtime_ns = file_stat(filepath)
    entry = {
        'filename': os.path.basename(filepath),
        'file_hash': compute_file_hash(filepath),
        # Astrometric digest: without it a re-aligned input (same pixels, new
        # WCS) reads as unchanged and its tiles are never rebuilt.
        'wcs_hash': compute_wcs_hash(filepath),
        'size': size,
        'mtime_ns': mtime_ns,
    }
    if flags_dir is not None:
        from campfire_pipeline.imaging import flags
        entry['flags_id'] = flags.identity(flags_dir, filepath)
    if extra:
        entry.update(extra)
    return entry


# ---------------------------------------------------------------------------
# Mosaic naming (epic #261, N2 / D3 — the version axis is retired)
# ---------------------------------------------------------------------------

# One logical mosaic per (field, filter, tile, pixel_scale, extension); no
# version segment. The single builder below is the sole authority for the
# basename, shared by the resample step and the staleness check so the two can
# never disagree.
DEFAULT_MOSAIC_NAME = 'mosaic_nircam_[filter]_[field_name]_[pixel_scale]_[tile]'


def build_mosaic_name(filtname, field_name, pixel_scale, tile, epoch=None,
                      template=None):
    """Version-free mosaic basename (without ``_i2d.fits``).

    Expands the ``[filter]`` / ``[field_name]`` / ``[pixel_scale]`` / ``[tile]``
    placeholders. A ``template`` override (from ``resample.mosaic_name`` config)
    may omit some placeholders but must NOT reintroduce ``[version]`` — that axis
    is retired (D3).

    ``epoch`` (optional) appends a trailing ``_<epoch>`` segment, marking a
    mosaic built from an exposure subset (fields.toml ``[<field>.<instrument>.epochs.<name>]``).
    An empty/None epoch yields today's version-free full-field name unchanged, so
    normal mosaics and their deploy identity stay byte-for-byte compatible.
    """
    tmpl = template or DEFAULT_MOSAIC_NAME
    name = (tmpl
            .replace('[filter]', filtname)
            .replace('[field_name]', field_name)
            .replace('[pixel_scale]', pixel_scale)
            .replace('[tile]', tile))
    if epoch:
        name = f'{name}_{epoch}'
    return name


# Bump whenever the mosaic bkgsub *algorithm* changes results at identical
# settings, so existing manifests hash stale and get_stale_tiles / the
# resample-step skip logic rebuild their tiles. v2 = negativity guard
# rollout + tier-0 pre-tier removal (both change pixels at the default
# config, so the bump — not any key below — is what marks pre-guard tiles
# stale).
_BKGSUB_ALGORITHM_VERSION = 2

# Every SubtractBackground setting that changes mosaic pixels, with the
# defaults resample_step applies. Single source of truth: the config hash
# below and the SubtractBackground construction in steps/resample.py both
# iterate this dict, so a new tunable (or a default change) can never be
# applied without also invalidating the tiles it affects. ``wht_aware`` is
# deliberately absent — it is hashed separately (non-default-only, for
# historical-hash compatibility) and passed explicitly by resample_step.
BKGSUB_PIXEL_DEFAULTS = {
    'ring_radius_in': 80,
    'ring_width': 4,
    'ring_downsample': 4,
    'ring_clip_max_sigma': 5.0,
    'ring_clip_box_size': 100,
    'ring_clip_filter_size': 3,
    'tier_kernel_size': [25, 15, 5, 2],
    'tier_npixels': [15, 10, 3, 1],
    'tier_nsigma': [1.5, 1.5, 1.5, 1.5],
    'tier_dilate_size': [33, 25, 21, 19],
    'bg_box_size': 10,
    'bg_filter_size': 5,
    'bg_exclude_percentile': 90,
    'bg_sigma': 3,
    'bg_interpolator': 'zoom',
    'bg_reject': False,
    'bg_reject_sigma_hi': 4.0,
    'bg_reject_sigma_lo': 3.0,
    'bg_reject_percentile': 60.0,
    'bg_reject_dilate': 40.0,
    'bg_guard': True,
    'guard_ceiling_boxes': [32, 64, 128],
    'guard_ceiling_k': 2.0,
    'guard_ceiling_sigma_upper': 1.0,
    'guard_trough_sigmas': [5.0, 15.0],
    'guard_trough_t': 2.0,
    'guard_trough_npix': 8.0,
    'guard_trough_max_iter': 12,
}


# Primary-header keyword stamped on a mosaic i2d once its on-disk pixels have
# been background-subtracted (issue #427). This stamp — not the existence of
# the ``_i2d_before_bkgsub.fits`` snapshot — is the authoritative bkgsub-done
# record, so the snapshot is a pure rollback convenience that can be deleted
# to reclaim space. Not part of the ``cfp`` exposure keysets: those track the
# per-exposure canonical chain, while this lives on the per-tile mosaic.
MOSAIC_BKGSUB_KEY = 'CFP_BKGS'


def bkgsub_stamp_value(resample_cfg):
    """Value for the :data:`MOSAIC_BKGSUB_KEY` mosaic stamp.

    Records *what* ran, not just that it ran: the bkgsub algorithm version
    plus a short hash of every pixel-affecting SubtractBackground setting
    (:data:`BKGSUB_PIXEL_DEFAULTS`, and ``wht_aware`` when non-default —
    the same fields :func:`_resample_config_hash` folds in). Readers decide
    skip-vs-rerun from the stamp's *presence*; the value is provenance for
    after-the-fact debugging.
    """
    params = {k: resample_cfg.get(k, d)
              for k, d in BKGSUB_PIXEL_DEFAULTS.items()}
    if not resample_cfg.get('wht_aware', True):
        params['wht_aware'] = False
    digest = hashlib.sha256(
        json.dumps(params, sort_keys=True).encode()).hexdigest()[:12]
    return f'v{_BKGSUB_ALGORITHM_VERSION} cfg={digest}'


# Drizzle settings the resample step reads that change mosaic pixels and are
# hashed only when set away from these defaults (so existing hashes hold).
RESAMPLE_DRIZZLE_DEFAULTS = {
    'weight_type': 'ivm',
    'good_bits': '~DO_NOT_USE',
}

# Keys of a resample section that do not change a mosaic's pixels, each with
# the reason. Everything else in the section is hashed.
RESAMPLE_NON_PIXEL_KEYS = {
    'mode': "only 'tile' is supported; anything else is an error",
    'mosaic_name': 'the file name',
    'compress_context': 'how the CON extension is stored',
    'write_context': 'whether the CON extension is written',
    'block_cells': 'how many sky cells are drizzled at once; a cell is the '
                   'same from any block (imaging/blocks.py)',
    'blendheaders': 'header keywords only',
    'keep_pre_bkgsub': 'keeps a rollback copy',
    'keep_i2d': 'which files are kept',
    'crop_to_coverage': 'same pixels as the full-image path',
    'split_extensions': 'which files are written',
    'min_sky_boxes': 'whether a sky cell gets files at all; recorded on the '
                     'manifest of one that does not',
    'plot': 'plots', 'plot_downsample': 'plots',
    'thumbnail_max_dim': 'preview images', 'quicklook_max_dim': 'preview images',
    # scales the background settings of BKGSUB_PIXEL_DEFAULTS per filter
    # before the hash is taken, so its effect is in the hash through them
    'bkgsub_psf_scaling': 'resolved into the hashed background settings',
}


def _resample_config_hash(resample_cfg, pixel_scale):
    """Hash the resample config fields that affect mosaic pixels.

    Single source of truth for :func:`create_manifest` and
    :func:`check_config_changed` so the two can never drift. When
    background subtraction is enabled, the hash folds in every bkgsub
    setting that changes pixels (:data:`BKGSUB_PIXEL_DEFAULTS`) plus the
    bkgsub algorithm version, so both tuning changes and behavior changes
    at identical settings mark tiles stale — resample_step skips bkgsub
    entirely for a tile whose manifest is current and whose i2d carries the
    :data:`MOSAIC_BKGSUB_KEY` stamp (legacy fallback: an existing
    ``_i2d_before_bkgsub.fits``), so a stale hash is the *only* thing that
    reruns it.
    ``wht_aware`` is folded in only when *disabled* (non-default), keeping
    historical hashes for the common case; so are the drizzle's
    ``weight_type`` and ``good_bits`` (:data:`RESAMPLE_DRIZZLE_DEFAULTS`).

    Every key of a ``[<instrument>.resample]`` section is either folded in
    here or listed in :data:`RESAMPLE_NON_PIXEL_KEYS`;
    ``tests/test_nircam_manifest_hash.py`` pins the classification.
    """
    cfg = {
        'pixfrac': resample_cfg.get('pixfrac', 1),
        'kernel': resample_cfg.get('kernel', 'square'),
        'pixel_scale': pixel_scale,
        'background_subtract': resample_cfg.get('background_subtract', True),
    }
    if not resample_cfg.get('wht_aware', True):
        cfg['wht_aware'] = False
    # The drizzle's weighting and the DQ bits it keeps, when set away from
    # their defaults (the packaged config does not carry them).
    for key, default in RESAMPLE_DRIZZLE_DEFAULTS.items():
        if resample_cfg.get(key, default) != default:
            cfg[key] = resample_cfg[key]
    if cfg['background_subtract']:
        cfg['bkgsub_algorithm'] = _BKGSUB_ALGORITHM_VERSION
        for key, default in BKGSUB_PIXEL_DEFAULTS.items():
            cfg[key] = resample_cfg.get(key, default)
    config_str = json.dumps(cfg, sort_keys=True)
    return f'sha256:{hashlib.sha256(config_str.encode()).hexdigest()}'


# ---------------------------------------------------------------------------
# Manifest creation / I/O
# ---------------------------------------------------------------------------

def _json_safe(value):
    """*value* as plain JSON types (tuples, numpy scalars, dates -> JSON)."""
    return json.loads(json.dumps(value, default=str))


def software_versions(reduction_version=None):
    """Versions of the pipeline and the packages that shape a mosaic.

    Recorded for the reader; nothing in the pipeline decides anything from
    them.
    """
    from importlib import metadata

    packages = {}
    for name in ('jwst', 'stcal', 'stdatamodels', 'drizzle', 'crds', 'numpy',
                 'scipy', 'astropy', 'photutils', 'tweakwcs', 'snowblind',
                 'nmfwisp', 'jhat', 'sep'):
        try:
            packages[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            continue
    return {
        'campfire_pipeline': reduction_version or pipeline_version,
        'crds_context': os.environ.get('CRDS_CONTEXT'),
        'packages': packages,
    }


def manifest_identity(manifest):
    """Hash of what defines the mosaic: its inputs (canonical exposure identity
    and WCS), the step config hashes, the resample config hash and the tile
    WCS. Timestamps, versions and outputs are not part of it. Recorded so two
    manifests can be compared at a glance; nothing acts on it."""
    payload = {
        'inputs': sorted(
            (i['filename'], i.get('canonical_hash') or i.get('file_hash'),
             i.get('wcs_hash'))
            for i in manifest['inputs']),
        'config_hashes': manifest.get('config_hashes'),
        'resample': manifest.get('config_hash'),
        'tile': (manifest.get('tile_def') or {}).get('wcs'),
        'excluded': manifest.get('excluded'),
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(',', ':'),
                   default=str).encode()).hexdigest()
    return f'sha256:{digest}'


def create_manifest(mosaic_name, field, filtname, tile, pixel_scale,
                    input_files, stage_config, epoch=None, flags_dir=None, *,
                    reduction_version=None, tile_wcs=None, provenance=None):
    """Build a manifest dict for a completed mosaic tile.

    Parameters
    ----------
    mosaic_name : str
        Output mosaic product name (without ``_i2d.fits``).
    field : Field
        NIRCam field dataclass.
    filtname : str
        Filter name.
    tile : str
        Tile name.
    pixel_scale : str
        Pixel scale string (e.g. ``'60mas'``).
    input_files : list of str
        Paths to the CRF files that were drizzled into this tile.
    stage_config : dict
        Stage-3 configuration dict.
    epoch : str, optional
        Epoch name for a subset mosaic, or ``None``/``''`` for the full field.
        Recorded verbatim (empty string when absent) so deploy can key on it.
    reduction_version : str, optional
        The resolved reduction version (``get_reduction_version(config)``, the
        same string stamped as ``CMPFRVER``). Defaults to the package version.
    tile_wcs : tuple, optional
        ``(crpix, crval, shape, rotation)`` the tile was drizzled onto.
    provenance : dict, optional
        Run-level facts the orchestrator resolved: ``config`` (the resolved
        config of the field's instrument), ``config_hashes``, ``alignment``, ``excluded`` and the
        combine ``flags``. Recorded as given.

    Returns
    -------
    dict
        Manifest dictionary ready to be written to JSON.
    """
    resample_cfg = stage_config.get('resample', {})

    inputs = []
    for f in sorted(input_files):
        # ``<visit>_..._<detector>.fits``: the first and the last part of the
        # name, for every instrument (a Roman exposure name has fewer parts
        # than a JWST one). The header's DETECTOR wins when it is there.
        # An HST file is ``<rootname>_<detector>.fits``: its visit is the
        # first six characters of the rootname, its DETECTOR card names the
        # camera (``WFC``) and not the chip, and its program is ``PROPOSID``.
        parts = os.path.basename(f).removesuffix('.fits').split('_')
        extra = {
            'visit': parts[0] if len(parts) > 1 else '',
            'detector': parts[-1].lower() if len(parts) > 1 else '',
        }
        try:
            with fits.open(f, memmap=False) as hdul:
                hdr = hdul[0].header
                hst = str(hdr.get('TELESCOP', '')).strip().upper() == 'HST'
                if hst:
                    extra['visit'] = parts[0][:6]
                elif hdr.get('DETECTOR'):
                    extra['detector'] = str(hdr['DETECTOR']).lower()
                for card, name in (('DATE-OBS', 'date_obs'),
                                   ('PROPOSID', 'program'),
                                   ('PROGRAM', 'program'),
                                   ('CAL_VER', 'cal_ver'),
                                   ('CRDS_CTX', 'crds_ctx')):
                    if hdr.get(card):
                        extra[name] = str(hdr[card])
        except Exception:
            pass
        # ``f`` is the canonical exposure, the file that gets deployed. Record
        # the identity the deploy uses for it (which covers applied masks).
        if os.path.exists(f):
            extra['canonical_hash'] = compute_exposure_identity(f)
        inputs.append(input_entry(f, extra=extra, flags_dir=flags_dir))

    # Hash the relevant processing config so we can detect config changes too
    config_hash = _resample_config_hash(resample_cfg, pixel_scale)

    provenance = provenance or {}
    tile_def = {'pixel_scale': pixel_scale}
    raw_tile = getattr(field, 'tiles', {}).get(tile)
    if raw_tile is not None:
        tile_def['definition'] = _json_safe(raw_tile)
    if tile_wcs is not None:
        crpix, crval, shape, rotation = tile_wcs
        tile_def['wcs'] = _json_safe({
            'crpix': list(crpix), 'crval': list(crval),
            'shape': list(shape), 'rotation': rotation,
        })
    if epoch:
        tile_def['epoch'] = _json_safe(getattr(field, 'epochs', {}).get(epoch))

    manifest = {
        'schema': MANIFEST_SCHEMA,
        'mosaic_name': mosaic_name,
        'instrument': getattr(field, 'instrument', 'nircam'),
        'field': field.name,
        'filter': filtname,
        'tile': tile,
        'pixel_scale': pixel_scale,
        'epoch': epoch or '',
        'created_at': datetime.now(timezone.utc).isoformat(),
        'pipeline_version': reduction_version or pipeline_version,
        'config_hash': config_hash,
        'inputs': inputs,
        'processing': {
            'outlier_detection': True,
            'background_subtracted': resample_cfg.get('background_subtract', True),
            'pixfrac': resample_cfg.get('pixfrac', 1),
            'kernel': resample_cfg.get('kernel', 'square'),
        },
        'excluded': _json_safe(provenance.get('excluded')),
        'flags': _json_safe(provenance.get('flags')),
        'config_hashes': _json_safe(provenance.get('config_hashes')),
        'config': _json_safe(provenance.get('config')),
        'tile_def': tile_def,
        'alignment': _json_safe(provenance.get('alignment')),
        # set by a field that plans its tiles (roman/plan.py): what the
        # planner tells a current tile by
        'plan_token': _json_safe(provenance.get('plan_token')),
        'software': software_versions(reduction_version),
        'outputs': [],
    }
    manifest['identity'] = manifest_identity(manifest)
    return manifest


def record_outputs(manifest_path, output_paths):
    """Record the files a mosaic's resample wrote (name and size) on its
    manifest. A no-op for a missing manifest or one older than schema 2."""
    manifest = load_manifest(manifest_path)
    if manifest is None or manifest.get('schema', 1) < 2:
        return
    outputs = [{'filename': os.path.basename(p), 'size': os.path.getsize(p)}
               for p in sorted(output_paths) if os.path.exists(p)]
    if outputs == manifest.get('outputs'):
        return
    manifest['outputs'] = outputs
    write_manifest(manifest, manifest_path)


def record_empty(manifest_path, info):
    """Record on a sky cell's manifest that it was left without files: too
    little usable sky to fit its background (*info*: what was counted and
    the floor). Its ``outputs`` stay empty; ``empty`` tells it from a build
    that did not finish."""
    manifest = load_manifest(manifest_path)
    if manifest is None:
        return
    manifest['empty'] = _json_safe(info)
    manifest['outputs'] = []
    write_manifest(manifest, manifest_path)


def write_manifest(manifest, manifest_dir_or_path):
    """Write a manifest dict to JSON.

    Parameters
    ----------
    manifest : dict
        Manifest dictionary.
    manifest_dir_or_path : str
        If this ends with ``.json``, treated as the full output path.
        Otherwise treated as a directory and the filename is derived from
        ``manifest["mosaic_name"]``.
    """
    if manifest_dir_or_path.endswith('.json'):
        path = manifest_dir_or_path
        os.makedirs(os.path.dirname(path), exist_ok=True)
    else:
        os.makedirs(manifest_dir_or_path, exist_ok=True)
        path = os.path.join(manifest_dir_or_path, f'{manifest["mosaic_name"]}_manifest.json')
    # Atomic: a crash mid-write must not leave a truncated manifest for the
    # staleness checks and the deploy to trip over. The temporary name is
    # hidden so that a leftover one is not read as a mosaic product.
    tmp = os.path.join(os.path.dirname(path), f'.{os.path.basename(path)}.tmp')
    with open(tmp, 'w') as fp:
        json.dump(manifest, fp, indent=2)
    os.replace(tmp, path)
    log(f'Wrote manifest: {os.path.basename(path)}')
    return path


def load_manifest(manifest_path):
    """Load a manifest from disk.

    Returns
    -------
    dict or None
        Manifest dict, or None if the file does not exist.
    """
    if not os.path.exists(manifest_path):
        return None
    with open(manifest_path) as fp:
        return json.load(fp)


# ---------------------------------------------------------------------------
# Change detection
# ---------------------------------------------------------------------------

def check_inputs_changed(manifest_path, current_input_files, flags_dir=None):
    """Compare current input files against a stored manifest.

    Parameters
    ----------
    manifest_path : str
        Path to the manifest JSON file.
    current_input_files : list of str
        Paths to the CRF files that *would* go into this tile now.

    Returns
    -------
    changed : bool
        True if the inputs have changed (new, removed, or modified files).
    reasons : list of str
        Human-readable reasons describing what changed.
    """
    manifest = load_manifest(manifest_path)
    if manifest is None:
        return True, ['no existing manifest']

    old_by_name = {inp['filename']: inp for inp in manifest['inputs']}
    new_names = {os.path.basename(f) for f in current_input_files}
    old_names = set(old_by_name.keys())

    reasons = []

    added = new_names - old_names
    if added:
        reasons.append(f'{len(added)} new file(s): {", ".join(sorted(added))}')

    removed = old_names - new_names
    if removed:
        reasons.append(f'{len(removed)} removed file(s): {", ".join(sorted(removed))}')

    for f in sorted(current_input_files):
        basename = os.path.basename(f)
        if basename in old_by_name and not file_unchanged(
                f, old_by_name[basename], flags_dir=flags_dir):
            reasons.append(f'modified: {basename}')

    changed = len(reasons) > 0
    return changed, reasons


def check_config_changed(manifest_path, stage_config, pixel_scale):
    """Check whether processing config has changed since the manifest was written.

    Parameters
    ----------
    manifest_path : str
        Path to the manifest JSON file.
    stage_config : dict
        Current stage-3 configuration dict.
    pixel_scale : str
        Current pixel scale string.

    Returns
    -------
    changed : bool
    """
    manifest = load_manifest(manifest_path)
    if manifest is None:
        return True

    resample_cfg = stage_config.get('resample', {})
    current_hash = _resample_config_hash(resample_cfg, pixel_scale)

    return current_hash != manifest.get('config_hash')


def get_stale_tiles(field, filtname, stage_config, tiles=None, epoch=None):
    """Identify tiles that need re-mosaicking.

    Parameters
    ----------
    field : Field
        NIRCam field dataclass (workspace must be set up).
    filtname : str
        Filter name.
    stage_config : dict
        Stage-3 configuration dict.
    tiles : str, list of str, or None
        Tile name(s) to probe. ``None`` (the default) checks the tiles of
        the field's default grid (``tilingrecord.grid_tiles``).
    epoch : str, optional
        Probe the named epoch's mosaics (subset inputs + epoch-labelled
        manifest name), matching what ``resample --epoch`` builds. ``None``
        (the default) checks the full-field mosaics.

    Returns
    -------
    list of dict
        One entry per tile with keys: ``tile``, ``stale`` (bool),
        ``reasons`` (list of str), ``manifest_path``.
    """
    from shapely.geometry import Polygon

    from campfire_pipeline.imaging.geometry import select_overlapping_files

    resample_cfg = stage_config.get('resample', {})
    pixel_scale = resample_cfg.get('pixel_scale', '60mas')
    if isinstance(pixel_scale, (float, int)):
        if pixel_scale > 1:
            pixel_scale = f'{int(pixel_scale)}mas'
        else:
            pixel_scale = f'{int(pixel_scale * 1000)}mas'

    if tiles is None:
        from campfire_pipeline.imaging import tilingrecord
        tiles = tilingrecord.grid_tiles(field)
    elif isinstance(tiles, str):
        tiles = [tiles]

    files_to_skip = stage_config.get('files_to_skip', [])
    # Resample's input source: the exposures admitted to the combine whose
    # outlier detection has finished. CFP_OUT lives in their flag files, never
    # on the frozen canonical, so this must match the set resample_step
    # actually drizzles (work=True).
    candidate_files = field.get_exposure_files(
        filtname,
        skip=files_to_skip if files_to_skip else None,
        with_step='CFP_OUT',
        work=True,
        epoch=epoch,
    )

    results = []
    for tile in tiles:
        mosaic_name = build_mosaic_name(
            filtname, field.name, pixel_scale, tile, epoch=epoch,
            template=resample_cfg.get('mosaic_name'),
        )

        manifest_path = os.path.join(
            field.filter_dir(filtname), f'{mosaic_name}_manifest.json',
        )

        # Find which canonical exposures overlap this tile
        tile_polygon = Polygon(field.get_tile_corners(tile))
        selected = select_overlapping_files(candidate_files, tile_polygon)

        from campfire_pipeline.imaging import flags as _flags
        changed, reasons = check_inputs_changed(
            manifest_path, selected,
            flags_dir=_flags.for_epoch(
                field.filter_dir(filtname, work=True), epoch))

        if not changed:
            if check_config_changed(manifest_path, stage_config, pixel_scale):
                changed = True
                reasons = ['processing config changed']

        results.append({
            'tile': tile,
            'stale': changed,
            'reasons': reasons,
            'manifest_path': manifest_path,
            'n_inputs': len(selected),
        })

    return results


