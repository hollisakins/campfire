"""
Field dataclass: an imaging field's configuration and workspace.

Analogous to nirspec/observation.py but organized around sky fields
(file globs + filters) rather than MSA observations.

:class:`Field` is the base every imaging instrument's field class extends
(``nircam.field.Field``, ``miri.field.MiriField``, ``roman.field.RomanField``).
A subclass names its instrument and steps and sets up its reference
directories (:meth:`Field._setup_reference_dirs`). ``fields.toml`` is read by
``imaging/fieldsfile.py``: a field's ``tiling`` is shared by its instruments,
and each instrument has its own table (``[<field>.<instrument>]``). The paths
in this docstring are NIRCam's; another instrument's differ by the instrument name.

Raw uncal layout is PID-organized: ``$CAMPFIRE_ROOT/raw/nircam/{PID}/{filter}/``.
PIDs are derived from the leading ``jwNNNNN`` of each ``files`` glob, so a field
that spans multiple programs naturally pulls from multiple PID directories.
"""

import json
import os
import re
from glob import glob
from datetime import date
from dataclasses import dataclass, field
from fnmatch import fnmatch
from typing import ClassVar, Dict, List, Optional

import numpy as np
from astropy.io import fits

from campfire_layout import (
    Scope,
    dir_for,
    imaging_work_dir as layout_imaging_work_dir,
    raw_dir as layout_raw_dir,
    reference_dir as layout_reference_dir,
    roots,
)
from campfire_pipeline.common.io import log


_PID_RE = re.compile(r'jw(\d{5})')
_PIXEL_SCALE_RE = re.compile(r'^(\d+)mas$')
_BRACE_RE = re.compile(r'\{([^{}]*)\}')


def _extract_pid(pattern, pid_re=None):
    """Pull the PID out of a JWST file glob (e.g. 'jw01727*' → '1727').

    JWST filenames carry the PID zero-padded to 5 digits, but the on-disk raw
    layout under ``$CAMPFIRE_ROOT/raw/nircam/`` uses the unpadded integer form,
    so leading zeros are stripped. ``pid_re`` is another observatory's file
    prefix (``Field.pid_re``); the default is JWST's.
    """
    m = (pid_re or _PID_RE).match(pattern)
    if not m:
        return None
    # a program that is a code, not a number (HST), names its directory as is
    code = m.groupdict().get('code')
    return code if code is not None else str(int(m.group(1)))


def _expand_braces(pattern):
    """Expand bash-style brace lists in a glob pattern.

    ``'jw01234{001,002,003}*'`` → ``['jw01234001*', 'jw01234002*', 'jw01234003*']``.
    Multiple/nested braces produce the cartesian product:
    ``'a{1,2}{x,y}'`` → ``['a1x', 'a1y', 'a2x', 'a2y']``. Patterns without
    braces pass through unchanged (as a single-element list). Python's stdlib
    ``glob`` doesn't understand braces, so we expand them up-front into the
    list of patterns the rest of the pipeline already handles.
    """
    m = _BRACE_RE.search(pattern)
    if m is None:
        return [pattern]
    prefix = pattern[:m.start()]
    suffix = pattern[m.end():]
    options = m.group(1).split(',')
    result = []
    for opt in options:
        result.extend(_expand_braces(prefix + opt + suffix))
    return result


# Cache of path → observation date (or None) so a date-range epoch doesn't
# reopen the same FITS header on every combine step. Mirrors the S_REGION cache
# in geometry.py; a miss (unreadable / missing keyword) is cached as None so a
# later readable pass can still resolve it — matching the S_REGION fail-open.
_DATE_OBS_CACHE = {}


def _read_date_obs(path):
    """Observation date of an exposure as a ``datetime.date``, or ``None``.

    Reads ``DATE-OBS`` (``YYYY-MM-DD``) from the primary header, falling back to
    the date part of ``DATE-BEG`` (``YYYY-MM-DDThh:mm:ss``). Returns ``None`` for
    an unreadable file or a missing/malformed keyword; callers fail open (keep
    the file) so a bad header never silently drops an exposure.
    """
    if path in _DATE_OBS_CACHE:
        return _DATE_OBS_CACHE[path]
    d = None
    try:
        with fits.open(path, memmap=False) as hdul:
            hdr = hdul[0].header
            raw = hdr.get('DATE-OBS') or hdr.get('DATE-BEG')
        if raw:
            try:
                d = date.fromisoformat(str(raw)[:10])
            except ValueError:
                d = None
    except (OSError, KeyError):
        # Unreadable / transient — fail open (kept by callers) but do NOT cache,
        # so a later readable pass on the same path can still resolve it.
        return None
    _DATE_OBS_CACHE[path] = d
    return d


def _is_pixel_scale_section(value):
    """True for a dict like ``{'crpix': [...], 'naxis': [...]}``."""
    return isinstance(value, dict) and 'crpix' in value and 'naxis' in value


def _tile_has_wcs_subsection(value):
    """True if ``value`` defines at least one pixel-scale WCS subsection."""
    if not isinstance(value, dict):
        return False
    return any(
        _PIXEL_SCALE_RE.match(k) and _is_pixel_scale_section(v)
        for k, v in value.items()
    )


_WCS_SHIFT_REQUIRED = {'files', 'delta_ra', 'delta_dec'}
_WCS_SHIFT_ALLOWED = (
    _WCS_SHIFT_REQUIRED | {'filters', 'delta_roll', 'scale'}
)


def _parse_wcs_shift_rules(field_name, raw, field_filters):
    """Normalize a list of [[<field>.nircam.wcs_shift]] entries.

    Each entry must declare ``files`` (string or list of rootname globs) and
    ``delta_ra``/``delta_dec`` (degrees). Optional: ``filters`` (defaults to
    every field filter), ``delta_roll`` (default 0.0), ``scale`` (default 1.0).
    Brace-style globs in ``files`` are expanded up-front.

    Returns
    -------
    list of dict
        Empty list when ``raw`` is None or empty.
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(
            f"Field '{field_name}': [<field>.nircam.wcs_shift] must be an array of "
            f"tables ([[ ]]), got {type(raw).__name__}"
        )

    rules = []
    for i, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise ValueError(
                f"Field '{field_name}': wcs_shift entry #{i} must be a table"
            )
        unknown = set(entry) - _WCS_SHIFT_ALLOWED
        if unknown:
            raise ValueError(
                f"Field '{field_name}': wcs_shift entry #{i} has unknown "
                f"keys {sorted(unknown)}. Allowed: {sorted(_WCS_SHIFT_ALLOWED)}"
            )
        missing = _WCS_SHIFT_REQUIRED - set(entry)
        if missing:
            raise ValueError(
                f"Field '{field_name}': wcs_shift entry #{i} missing required "
                f"keys {sorted(missing)}"
            )

        files = entry['files']
        if isinstance(files, str):
            files = [files]
        files = [p for raw_p in files for p in _expand_braces(raw_p)]
        files = list(np.unique(files))
        bad = [p for p in files if _extract_pid(p) is None]
        if bad:
            raise ValueError(
                f"Field '{field_name}': wcs_shift entry #{i} `files` patterns "
                f"must start with 'jwNNNNN' (5-digit PID). Offending: {bad}"
            )

        filters = entry.get('filters')
        if filters is None:
            filters_norm = list(field_filters)
        else:
            if isinstance(filters, str):
                filters = [filters]
            unknown_f = [f for f in filters if f not in field_filters]
            if unknown_f:
                raise ValueError(
                    f"Field '{field_name}': wcs_shift entry #{i} `filters` "
                    f"contains values not in field.filters: {unknown_f}"
                )
            filters_norm = list(filters)

        rules.append({
            'files': files,
            'filters': filters_norm,
            'delta_ra': float(entry['delta_ra']),
            'delta_dec': float(entry['delta_dec']),
            'delta_roll': float(entry.get('delta_roll', 0.0)),
            'scale': float(entry.get('scale', 1.0)),
        })
    return rules


_EPOCH_ALLOWED = {'files', 'date_range'}


def _parse_epochs(field_name, raw, pid_re=None, pid_hint="'jwNNNNN' (5-digit PID)"):
    """Normalize the ``[<field>.<instrument>.epochs.<name>]`` tables into a dict.

    Each epoch names a *subset* of the field's exposures, defined by an optional
    ``files`` glob list (same ``jwNNNNN`` validation + brace expansion as the
    field's ``files``/``skip``) and/or an optional ``date_range = [start, end]``
    (inclusive ISO dates matched against each exposure's ``DATE-OBS``). At least
    one of the two must be present. The epoch name becomes an extra segment on
    the mosaic filename (see :func:`manifest.build_mosaic_name`).

    Returns
    -------
    dict
        ``{name: {'files': [globs] | None, 'date_range': (start, end) | None}}``.
        Empty dict when ``raw`` is None or empty.
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(
            f"Field '{field_name}': [{field_name}.<instrument>.epochs] must be a table of "
            f"named epochs, got {type(raw).__name__}"
        )

    epochs = {}
    for name, entry in raw.items():
        if not isinstance(entry, dict):
            raise ValueError(
                f"Field '{field_name}': epoch '{name}' must be a table"
            )
        unknown = set(entry) - _EPOCH_ALLOWED
        if unknown:
            raise ValueError(
                f"Field '{field_name}': epoch '{name}' has unknown keys "
                f"{sorted(unknown)}. Allowed: {sorted(_EPOCH_ALLOWED)}"
            )

        files = entry.get('files')
        if files is not None:
            if isinstance(files, str):
                files = [files]
            files = [p for raw_p in files for p in _expand_braces(raw_p)]
            files = list(np.unique(files))
            bad = [p for p in files if _extract_pid(p, pid_re) is None]
            if bad:
                raise ValueError(
                    f"Field '{field_name}': epoch '{name}' `files` patterns "
                    f"must start with {pid_hint}. Offending: {bad}"
                )

        date_range = entry.get('date_range')
        if date_range is not None:
            if (not isinstance(date_range, (list, tuple))
                    or len(date_range) != 2):
                raise ValueError(
                    f"Field '{field_name}': epoch '{name}' `date_range` must be "
                    f"a two-element [start, end] list of ISO dates"
                )
            try:
                start = date.fromisoformat(str(date_range[0]))
                end = date.fromisoformat(str(date_range[1]))
            except ValueError as e:
                raise ValueError(
                    f"Field '{field_name}': epoch '{name}' `date_range` values "
                    f"must be ISO dates (YYYY-MM-DD): {e}"
                )
            if start > end:
                raise ValueError(
                    f"Field '{field_name}': epoch '{name}' `date_range` start "
                    f"{start} is after end {end}"
                )
            date_range = (start, end)

        if files is None and date_range is None:
            raise ValueError(
                f"Field '{field_name}': epoch '{name}' must define at least one "
                f"of `files` or `date_range`"
            )

        epochs[name] = {'files': files, 'date_range': date_range}
    return epochs


# NIRCam's per-step tables, recognized as step overrides in [<field>.nircam]
# (``nircam/field.py``; MIRI's and Roman's are with their field classes).
KNOWN_STEPS = frozenset({
    'detector1', 'jackknife', 'persistence', 'wisp', 'image2',
    'edge', 'bkg', 'diag_striping',
    'wcs_shift', 'jhat', 'align',
    'apply_mask', 'spike_mask', 'bad_pixel', 'outlier', 'resample',
})

# What a field table holds besides its instruments' tables.
INSTRUMENT_TABLES = frozenset({'nircam', 'miri', 'romanwfi', 'acswfc',
                               'wfc3ir'})
FIELD_KEYS = frozenset({'tiling', 'display_name', 'regions'}) | INSTRUMENT_TABLES

# Keys of an instrument's table that are not step overrides
# (`shutter_catalog` is read by `campfire deploy`, for NIRSpec shutters).
RESERVED_KEYS = frozenset({
    'filters', 'files', 'skip', 'rgb', 'epochs', 'shutter_catalog',
}) | KNOWN_STEPS



class FlagsNotReady(RuntimeError):
    """A read-only ``Field.prepare_flags`` found exposures (``.exposures``)
    whose flag file is missing or not current."""

    def __init__(self, exposures):
        self.exposures = list(exposures)
        super().__init__(f"{len(self.exposures)} exposure(s) have no current "
                         f"flag file")


@dataclass
class Field:
    # The instrument this class reduces: names its config tree
    # (``[<instrument>.<step>]``), its table of a field and its directories.
    # Subclasses override it together with ``known_steps``.
    instrument: ClassVar[str] = None
    known_steps: ClassVar[frozenset] = frozenset()
    # How a file glob names its program: the prefix every ``files`` / ``skip``
    # entry must start with (the raw tree is organized by program), and how
    # an error message describes it. JWST's here; Roman's in ``RomanField``.
    pid_re: ClassVar = _PID_RE
    pid_hint: ClassVar[str] = "'jwNNNNN' (5-digit PID)"
    file_prefix: ClassVar[str] = 'jw'
    # What the process phase starts from, under ``raw/<instrument>/<pid>/``.
    raw_suffix: ClassVar[str] = '_uncal.fits'

    name: str
    filters: List[str]
    files: List[str]           # glob patterns, e.g. ['jw01727*', 'jw05893*']
    tangent_point: tuple       # (RA, Dec)
    tiles: dict                # tile WCS definitions
    step_overrides: dict = field(default_factory=dict)
    skip: List[str] = field(default_factory=list)  # field-wide exclude globs
    rgb: Optional[dict] = None  # optional [field.nircam.rgb] block, consumed by `cfpipe nircam rgb`
    # Parsed [[<field>.nircam.wcs_shift]] array-of-tables (pre-JHAT shift rules).
    # Each entry: {files: [globs], filters: [filtnames] | None,
    #              delta_ra, delta_dec, delta_roll, scale}.
    wcs_shift_rules: List[dict] = field(default_factory=list)
    # Parsed [<field>.<instrument>.epochs.<name>] tables (combine-time exposure subsets).
    # {name: {files: [globs] | None, date_range: (start, end) | None}}.
    epochs: dict = field(default_factory=dict)
    # The field's grids (``fieldsfile.Tiling.grids``) and the default grid's
    # name. Empty for a field built without a fields file.
    grids: Dict[str, dict] = field(default_factory=dict)
    default_grid: Optional[str] = None
    # A projection region of the Roman sky map (``261p72``): the field's
    # ``region`` key, or its own name when that is a region. Tile arguments
    # then name its sky cells relatively (``x68y60``; :meth:`resolve_tiles`),
    # and the tangent point defaults to the region's.
    region: Optional[str] = None

    # Populated by setup_workspace()
    campfire_root: Optional[str] = None
    # Set only on a scratch view (:meth:`scratch_view`): the directory that
    # replaces this field's per-filter product and working-copy trees.
    scratch_dir: Optional[str] = None
    raw_root: Optional[str] = None  # $CAMPFIRE_ROOT/raw/nircam (parent of PID dirs)
    products_dir: Optional[str] = None
    reference_dir: Optional[str] = None
    # Reviewer-flagged exclusions from reference/<field>/exposures.json (epic
    # #261, N6). {filter: [rootname]} — materialized by `campfire deploy nircam
    # pull`; folded into the skip list so they drop from combine + outlier.
    excluded_exposures: dict = field(default_factory=dict)

    # Reference subdirectories
    bad_pixel_dir: Optional[str] = None
    refcat_dir: Optional[str] = None
    wisp_dir: Optional[str] = None
    mask_dir: Optional[str] = None
    flats_dir: Optional[str] = None

    @classmethod
    def load(cls, name, fields_file=None):
        """Load a field definition from fields.toml.

        Parameters
        ----------
        name : str
            Field name (top-level key in fields.toml).
        fields_file : str, optional
            Explicit path to fields.toml. If None, uses
            resolve_fields_file() search order.

        Returns
        -------
        Field
        """
        from campfire_pipeline.config import resolve_fields_file
        from campfire_pipeline.imaging import fieldsfile

        fields_file = resolve_fields_file(fields_file)
        fields_config = fieldsfile.read(fields_file)

        if name not in fields_config:
            available = [k for k in fields_config.keys()]
            raise ValueError(
                f"Field '{name}' not found in {fields_file}. "
                f"Available: {available}"
            )

        fc = fields_config[name]
        unknown = sorted(set(fc) - FIELD_KEYS)
        if unknown:
            raise ValueError(
                f"Field '{name}': unknown key(s) {unknown} in [{name}]. A "
                f"field table holds `tiling`, `display_name`, `regions` and one table "
                f"per instrument ({', '.join(sorted(INSTRUMENT_TABLES))}); "
                f"filters, files, epochs, rgb and step overrides go in the "
                f"instrument's table, tiles in a grid of [{name}.tiling].")
        # `fc` is the field's table: it owns the tiling, which every
        # instrument shares. `ic` is this instrument's table.
        ic = cls._instrument_table(name, fc)
        tiling = fieldsfile.tiling(name, fc)
        fieldsfile.regions(name, fc)    # checked here; the portal draws them

        filters = ic['filters']
        if isinstance(filters, str):
            filters = [filters]

        file_patterns = ic['files']
        if isinstance(file_patterns, str):
            file_patterns = [file_patterns]
        # Expand bash-style brace lists, e.g. 'jw01234{001,002}*' → two patterns.
        file_patterns = [p for raw in file_patterns for p in _expand_braces(raw)]
        file_patterns = list(np.unique(file_patterns))

        region = tiling.region

        cls._check_globs(name, 'files', file_patterns, region)

        # Field-level skip list: applied to every step that resolves files via
        # get_uncal_files / get_exposure_files. Stacks with caller-passed skip.
        skip_patterns = ic.get('skip', [])
        if isinstance(skip_patterns, str):
            skip_patterns = [skip_patterns]
        skip_patterns = [p for raw in skip_patterns for p in _expand_braces(raw)]
        skip_patterns = list(np.unique(skip_patterns))
        cls._check_globs(name, 'skip', skip_patterns, region)

        tangent_point = tiling.tangent_point
        known_steps = cls.known_steps
        tiles = tiling.tiles

        # Optional [<field>.nircam.rgb] block, consumed only by `cfpipe nircam rgb`.
        # Validation of channel filters against `filters` happens at use-site
        # so a stale RGB block doesn't block other commands.
        rgb_cfg = ic.get('rgb')
        if rgb_cfg is not None and not isinstance(rgb_cfg, dict):
            raise ValueError(
                f"Field '{name}': [{name}.nircam.rgb] must be a table, got {type(rgb_cfg).__name__}"
            )

        # Capture per-field step config overrides (flat layout)
        step_overrides = {}
        for key in known_steps:
            if key in ic and isinstance(ic[key], dict):
                step_overrides[key] = ic[key]

        # Parse [[<field>.nircam.wcs_shift]] array-of-tables (TOML parses these as
        # a list under fc['wcs_shift']) into a normalized rule list.
        wcs_shift_rules = _parse_wcs_shift_rules(name, ic.get('wcs_shift'),
                                                 filters)

        # Parse [<field>.<instrument>.epochs.<name>] tables (combine-time exposure subsets).
        epochs = _parse_epochs(name, ic.get('epochs'), cls.pid_re,
                               cls.pid_hint)

        return cls(
            name=name,
            filters=filters,
            files=file_patterns,
            tangent_point=tangent_point,
            tiles=tiles,
            step_overrides=step_overrides,
            skip=skip_patterns,
            rgb=rgb_cfg,
            wcs_shift_rules=wcs_shift_rules,
            epochs=epochs,
            region=region,
            grids=tiling.grids,
            default_grid=tiling.default,
        )

    @classmethod
    def _check_globs(cls, name, key, patterns, region):
        """Refuse a `files` / `skip` glob that doesn't start with a program
        (``jwNNNNN``): the raw tree is searched by program directory."""
        bad = [p for p in patterns if _extract_pid(p, cls.pid_re) is None]
        if bad:
            raise ValueError(
                f"Field '{name}': every entry in `{key}` must start with "
                f"{cls.pid_hint}. Offending patterns: {bad}")

    @classmethod
    def _instrument_table(cls, name, fc):
        """This instrument's table of field *name* (``[<field>.<instrument>]``:
        ``filters``, ``files``, ``skip``, ``epochs`` and step overrides),
        given the field table *fc*."""
        table = fc.get(cls.instrument)
        if not isinstance(table, dict):
            raise ValueError(
                f"Field '{name}' has no [{name}.{cls.instrument}] table in "
                f"fields.toml (it needs `filters` and `files`).")
        for key in ('filters', 'files'):
            if key not in table:
                raise ValueError(
                    f"Field '{name}': [{name}.{cls.instrument}] is missing "
                    f"`{key}`.")
        return table

    @property
    def pids(self):
        """Unique JWST program IDs referenced by this field's `files` patterns."""
        return sorted({_extract_pid(p, self.pid_re) for p in self.files
                       if _extract_pid(p, self.pid_re)})

    def setup_workspace(self, campfire_root=None):
        """Create the directory tree for this field.

        Parameters
        ----------
        campfire_root : str, optional
            Override $CAMPFIRE_ROOT. If None, reads from environment.
        """
        if campfire_root is None:
            from campfire_pipeline.config import _get_campfire_root
            campfire_root = _get_campfire_root()

        # Issue #213 (PR-2): resolve the workspace tree through the shared layout
        # contract (campfire_layout), the single authority shared with deploy.
        self.campfire_root = campfire_root
        scope = Scope(field=self.name)
        self.raw_root = str(layout_raw_dir(self.instrument, root=campfire_root))
        self.products_dir = str(roots(campfire_root).products / self.instrument / self.name)
        self.reference_dir = str(layout_reference_dir(self.instrument, scope, root=campfire_root))
        self.excluded_exposures = self._load_excluded_exposures()
        self._setup_reference_dirs(scope, campfire_root)

        # One flat directory per filter holds everything for that filter:
        # canonical exposures, drizzled mosaic tiles, split extensions,
        # diagnostics PDFs, and outlier/mosaic manifests.
        for filt in self.filters:
            os.makedirs(os.path.join(self.products_dir, filt), exist_ok=True)

        log(f"Workspace ready for field '{self.name}' at {self.products_dir}")

    def _setup_reference_dirs(self, scope, campfire_root):
        """Resolve and create this instrument's reference directories
        (``mask_dir``, ``refcat_dir`` and whatever else its steps read)."""
        raise NotImplementedError

    def filter_dir(self, filter_name, work=False):
        """Return the flat per-filter products directory for this field.

        ``$CAMPFIRE_ROOT/products/nircam/<field>/<filter>/`` holds every
        output for the (field, filter) pair: per-exposure FITS files,
        drizzled mosaic tiles, split extension files, diagnostic PDFs,
        and outlier/mosaic manifest JSON.

        With ``work=True`` return the combine *work* directory
        ``products/nircam_work/<field>/<filter>/`` instead — the disposable,
        never-deployed tree where the combine phase (bad_pixel / outlier)
        keeps one small flag file per exposure, so the canonical per-exposure
        FITS stay frozen as the process-phase output. See
        :meth:`prepare_flags` and ``nircam/flags.py``.
        """
        if self.products_dir is None:
            raise RuntimeError("setup_workspace() must be called first")
        if self.scratch_dir:
            return os.path.join(self.scratch_dir,
                                'work' if work else 'exposures', filter_name)
        scope = Scope(field=self.name, filt=filter_name)
        if work:
            return str(layout_imaging_work_dir(self.instrument, scope,
                                               root=self.campfire_root))
        return str(dir_for(f'{self.instrument}_exposure', scope,
                           root=self.campfire_root))

    def scratch_view(self, scratch_dir, filters):
        """A copy of this field whose per-filter trees live under *scratch_dir*,
        for a combine that must leave the field's own files alone (the align
        step's internal combine of the reference filters).

        ``<scratch_dir>/exposures/<filter>/`` holds a symbolic link to each
        canonical exposure of *filters* (skip list and reviewer exclusions
        applied), ``<scratch_dir>/work/<filter>/`` the view's own combine flag
        files and ``<scratch_dir>/bad_pixel/`` its bad-pixel reference
        products. Nothing run on the view writes an exposure: the combine
        steps that use it (bad_pixel, outlier, resample) read the exposure and
        write flag files, mosaics and manifests, which land in the view.
        Catalogs and calibration references are read from the field's own
        directories.

        Links are refreshed on every call (stale ones removed, missing ones
        added) and everything else under *scratch_dir* is kept, so an
        interrupted combine resumes.
        """
        import copy

        view = copy.copy(self)
        view.scratch_dir = str(scratch_dir)
        view.bad_pixel_dir = os.path.join(view.scratch_dir, 'bad_pixel')
        os.makedirs(view.bad_pixel_dir, exist_ok=True)
        for filt in filters:
            link_dir = view.filter_dir(filt)
            os.makedirs(link_dir, exist_ok=True)
            os.makedirs(view.filter_dir(filt, work=True), exist_ok=True)
            wanted = {os.path.basename(p): p
                      for p in self.get_exposure_files(filt)}
            for name in os.listdir(link_dir):
                path = os.path.join(link_dir, name)
                if (name.startswith(self.file_prefix) and name.endswith('.fits')
                        and name not in wanted):
                    os.remove(path)      # excluded or gone since the last call
            for name, src in wanted.items():
                dst = os.path.join(link_dir, name)
                if os.path.islink(dst) and os.readlink(dst) != src:
                    os.remove(dst)
                if not os.path.lexists(dst):
                    os.symlink(src, dst)
        return view

    def _load_excluded_exposures(self):
        """Load reviewer exclusions from ``reference/<field>/exposures.json``.

        Synced with the portal's ``review_status='excluded'`` flags by
        ``campfire config pull / push --masks``. Returns
        ``{filter: [rootname]}``; a missing/blank file → ``{}`` (today's
        behavior); a malformed file → ``{}`` + a warning (never hard-fail a
        reduction over an advisory list).
        """
        if self.reference_dir is None:
            return {}
        path = os.path.join(self.reference_dir, 'exposures.json')
        if not os.path.exists(path):
            return {}
        try:
            with open(path) as f:
                doc = json.load(f)
            out = {filt: list(names or [])
                   for filt, names in (doc.get('excluded') or {}).items()}
            n = sum(len(v) for v in out.values())
            if n:
                log(f"Excluding {n} reviewer-flagged exposure(s) per {path}")
            return out
        except (ValueError, OSError) as e:
            log(f"Warning: could not read {path}: {e}; ignoring exclusions.")
            return {}

    def filter_files_to_epoch(self, files, epoch):
        """Restrict *files* to the named epoch's exposure subset.

        A no-op when *epoch* is falsy. An epoch is defined in fields.toml by an
        optional ``files`` glob list and/or an optional ``date_range`` — both are
        applied as an AND. File globs are matched against each path's basename
        (so this works on both the canonical and combine working-copy trees);
        the date range is matched against ``DATE-OBS`` (fail-open: a file whose
        date can't be read is kept). Raises ``ValueError`` for an unknown epoch.
        """
        if not epoch:
            return files
        if epoch not in self.epochs:
            raise ValueError(
                f"Field '{self.name}': unknown epoch '{epoch}'. "
                f"Available: {sorted(self.epochs)}"
            )
        edef = self.epochs[epoch]
        result = list(files)

        globs = edef.get('files')
        if globs:
            result = [f for f in result
                      if any(fnmatch(os.path.basename(f), pat + '*')
                             for pat in globs)]

        date_range = edef.get('date_range')
        if date_range:
            start, end = date_range
            kept = []
            for f in result:
                d = _read_date_obs(f)
                if d is None or start <= d <= end:  # fail open on unknown date
                    kept.append(f)
            result = kept

        return result

    def archive_search(self, area):
        """The exposures the archive lists that touch *area*
        (``imaging/discover.py``): the JWST catalog. Another archive
        overrides this."""
        from campfire_pipeline.imaging import discover
        return discover.caom_search(self, area)

    def inventory_rows(self):
        """This instrument's inventory rows (``imaging/inventory.py``): from
        the download manifests, for an instrument whose raw files are kept
        by program and filter. Another layout overrides this."""
        from campfire_pipeline.imaging import inventory
        return inventory.jwst_rows(self)

    def canonical_path(self, exposure):
        """Where the processed (canonical) exposure of an inventory row
        is, or would be."""
        return self.get_exposure_path(exposure.name, exposure.filter)

    def inventory(self, refresh=False):
        """The field's :class:`~campfire_pipeline.imaging.inventory.Inventory`,
        built once per field object (*refresh* rebuilds it)."""
        from campfire_pipeline.imaging.inventory import Inventory
        if refresh or self.__dict__.get('_inventory') is None:
            self.__dict__['_inventory'] = Inventory(self, self.inventory_rows())
        return self.__dict__['_inventory']

    def get_uncal_files(self, filter_name, skip=None, tiles=None, epoch=None):
        """Get uncal files from PID-organized raw directories.

        Globs across ``$CAMPFIRE_ROOT/raw/nircam/{PID}/{filter}/`` for every PID
        derived from this field's ``files`` patterns. The field-wide ``skip``
        list (from fields.toml) is always applied; caller-passed ``skip`` adds
        to it.

        ``tiles`` (optional) restricts the result to exposures overlapping the
        named tile(s), gated on each uncal's ``S_REGION`` footprint (raw uncals
        carry it before any WCS is assigned). This is what lets ``--tiles`` skip
        ``detector1`` on off-tile exposures. See
        :func:`geometry.filter_exposures_to_tiles`.
        """
        if self.raw_root is None:
            raise RuntimeError("setup_workspace() must be called first")
        result = []
        for pattern in self.files:
            pid = _extract_pid(pattern, self.pid_re)
            stage_dir = os.path.join(self.raw_root, pid)
            full_pattern = os.path.join(stage_dir, filter_name,
                                        pattern + '*' + self.raw_suffix)
            result.extend(glob(full_pattern))

        effective_skip = (list(self.skip)
                          + list(self.excluded_exposures.get(filter_name, []))
                          + list(skip or []))
        # Brace-expand any caller-passed skip patterns (field-level skip is
        # already expanded at load time).
        effective_skip = [p for raw in effective_skip for p in _expand_braces(raw)]
        if effective_skip:
            excluded = set()
            for exc_pattern in effective_skip:
                pid = _extract_pid(exc_pattern, self.pid_re)
                if pid is None:
                    continue
                stage_dir = os.path.join(self.raw_root, pid)
                full_exc = os.path.join(stage_dir, filter_name,
                                        exc_pattern + '*' + self.raw_suffix)
                excluded.update(glob(full_exc))
            result = [f for f in result if f not in excluded]

        result = sorted(result)
        if tiles:
            from campfire_pipeline.imaging.geometry import filter_exposures_to_tiles
            result = filter_exposures_to_tiles(self, result, tiles)
        if epoch:
            result = self.filter_files_to_epoch(result, epoch)
        return result

    def native_pixel_scale(self, filter_name):
        """The detector's pixel scale in *filter_name*, in arcsec."""
        raise NotImplementedError(
            f"{type(self).__name__} gives no native pixel scale")

    def outlier_grid(self, filter_name):
        """The grid the outlier pass stacks *filter_name* on in blocks
        (``imaging/steps/outlier.py``): north-up at the detector's scale, on
        the field's tangent point. It has no extent; the pass takes windows
        of it. ``None`` where the pass uses the grids of the Roman sky map's
        projection regions."""
        from campfire_pipeline.imaging.grid import TileGrid
        ra, dec = self.tangent_point
        return TileGrid(crval=(float(ra), float(dec)), crpix=(0.0, 0.0),
                        shape=(1, 1), rotation=0.0,
                        pixel_scale=float(self.native_pixel_scale(filter_name)))

    def flags_dir(self, filter_name, epoch=None):
        """The directory of *filter_name*'s combine flag files, as a run on
        *epoch* reads it (``imaging/flags.py:for_epoch``)."""
        from campfire_pipeline.imaging import flags as _flags
        return _flags.for_epoch(self.filter_dir(filter_name, work=True), epoch)

    def align_catalog(self, align_cfg):
        """Path of the catalog the field is aligned to, from its align
        config (``align/run.py:_resolve_align_refcat``). Raises when the
        config names none, or one that is not on disk."""
        from campfire_pipeline.imaging.align.run import _resolve_align_refcat
        return _resolve_align_refcat(align_cfg, self.refcat_dir)

    def get_exposure_files(self, filter_name, skip=None, with_step=None,
                           status=None, work=False, tiles=None, epoch=None):
        """Get canonical per-exposure files from the filter's flat dir.

        These are the files that the process phase writes — one FITS file per
        exposure, named simply ``<rootname>.fits`` (no ``_rate`` / ``_cal`` /
        ``_jhat`` / ``_crf`` suffix).

        With ``work=True`` return only the exposures admitted to the combine:
        the canonical exposures that have a combine flag file under
        ``products/nircam_work/…`` (see :meth:`prepare_flags`). The paths are
        still the canonical ones; ``with_step`` then reads the combine stamps
        (``CFP_BPIX`` / ``CFP_OUT``) from the flag files.

        Mosaic outputs share the same directory but are named ``mosaic_*``,
        which the ``jw*`` field globs naturally exclude.

        Parameters
        ----------
        filter_name : str
            Filter (e.g. ``'f444w'``).
        skip : list of str, optional
            Glob patterns to exclude (matched against the same naming root
            used by the field's ``files`` patterns). Stacks on top of the
            field-wide ``skip`` list from fields.toml.
        with_step : str, optional
            If given, restrict the results to exposures whose primary header
            already records this CFP step keyword (e.g. ``'CFP_OUT'`` to
            select only outlier-detection-finished exposures for resample).
        status : StepStatus, optional
            If given, ``with_step`` filtering consults the cached status
            instead of reopening each FITS. Required for correctness only
            in the orchestrator (which marks fresh CFP_OUT keys onto the
            cache as outlier finishes); other callers can omit it and pay
            the per-file fits.open.
        work : bool, optional
            Keep only exposures that have a combine flag file.
        tiles : str or list of str, optional
            Restrict the result to exposures overlapping the named tile(s),
            gated on each file's ``S_REGION`` footprint via
            :func:`geometry.filter_exposures_to_tiles` (exposure-union: a whole
            dither is kept when any of its detectors overlaps). ``None`` (the
            default) applies no tile restriction.
        epoch : str, optional
            Restrict the result to the named epoch's exposure subset (see
            :meth:`filter_files_to_epoch`). ``None`` (the default) applies no
            epoch restriction. Composes with ``tiles`` as an AND.

        Returns
        -------
        list of str
            Sorted absolute paths.
        """
        from campfire_pipeline.imaging import flags as _flags

        flags_dir = self.flags_dir(filter_name, epoch) if work else None
        result = self._exposure_candidates(filter_name)

        effective_skip = (list(self.skip)
                          + list(self.excluded_exposures.get(filter_name, []))
                          + list(skip or []))
        effective_skip = [p for raw in effective_skip for p in _expand_braces(raw)]
        if effective_skip:
            from fnmatch import fnmatch
            result = [f for f in result if not any(
                fnmatch(os.path.basename(f), p + '*.fits')
                for p in effective_skip)]

        if work:
            result = [f for f in result
                      if os.path.exists(_flags.flag_path(flags_dir, f))]

        if with_step is not None:
            if status is not None:
                result = [f for f in result if status.has(f, with_step)]
            elif work and with_step in _flags.FLAG_KEYS:
                result = [f for f in result
                          if _flags.has_step(flags_dir, f, with_step)]
            else:
                from campfire_pipeline.common import cfp
                result = [f for f in result if cfp.has_step(f, with_step)]

        result = sorted(result)
        if tiles:
            from campfire_pipeline.imaging.geometry import filter_exposures_to_tiles
            result = filter_exposures_to_tiles(self, result, tiles)
        if epoch:
            result = self.filter_files_to_epoch(result, epoch)
        return result

    def _exposure_candidates(self, filter_name):
        """The canonical exposure files of *filter_name* before the skip
        lists and the other filters of :meth:`get_exposure_files`: the
        field's `files` globs in its filter directory."""
        filter_dir = self.filter_dir(filter_name)
        result = []
        for pattern in self.files:
            full_pattern = os.path.join(filter_dir, pattern + '*.fits')
            # Keep only canonical files — exclude transient sidecars and
            # diagnostic outputs that share the directory.
            for path in glob(full_pattern):
                base = os.path.basename(path)
                # Skip transient staging sidecars sharing the directory:
                # atomic_save
                # stages as '<name>.tmp.fits' ('.tmp' before the extension so
                # the datamodel format dispatch still sees '.fits'). An
                # interrupted atomic_save leaves a truncated, WCS-less
                # '.tmp.fits' that the plain '*.fits' glob would otherwise pull
                # in as a phantom input (missing meta.wcs blows up outlier).
                if base.endswith('.tmp') or base.removesuffix('.fits').endswith('.tmp'):
                    continue
                if base.endswith('_jump.fits'):
                    continue
                result.append(path)
        return list(dict.fromkeys(result))

    def get_exposure_path(self, rootname, filter_name, work=False):
        """Return the canonical path for a given exposure rootname.

        ``rootname`` is the JWST filename stem without any ``_<suffix>.fits``
        (e.g. ``'jw01727028001_04101_00003_nrcalong'``). With ``work=True``
        return the path of its combine flag file under
        ``products/nircam_work/…``.
        """
        canon = os.path.join(self.filter_dir(filter_name), f'{rootname}.fits')
        if work:
            from campfire_pipeline.imaging import flags as _flags
            return _flags.flag_path(self.filter_dir(filter_name, work=True),
                                    canon)
        return canon

    def prepare_flags(self, filter_name, status=None, overwrite=False,
                      exclude_not_aligned=False, fuse_spike=False,
                      wcs_maps=None, reset=(), keep_spike_setting=False,
                      epoch=None, read_only=False):
        """Bring a filter's combine flag files up to date; return the admitted
        canonical exposure paths. The stamps loaded into *status* are those
        of a run on *epoch*.

        The combine phase must not modify the canonical per-exposure FITS (the
        frozen process-phase output that gets deployed). It reads them and
        keeps what it adds (the bad-pixel and outlier flags and their stamps)
        in one small flag file per exposure under ``products/nircam_work/…``
        (``nircam/flags.py``). This method is the one gate into the combine:

        * every admitted exposure gets a flag file; one that is missing, or
          whose canonical exposure has been rewritten since (re-processed,
          re-aligned, manual mask changed), or made with a different
          spike-mask setting, or under ``overwrite``, is reset, so bad_pixel /
          outlier derive its flags again. Current flag files are left alone,
          which is what keeps combine incremental;
        * flag files of exposures no longer admitted are removed.

        If a ``StepStatus`` is passed, the combine stamps of the admitted
        exposures are loaded into it from the flag files.

        With ``exclude_not_aligned`` (set by the combine phase for
        align-enabled fields), exposures without a completed alignment — both
        ``CFP_ALGN = NOT_ALIGNED`` rejects and exposures with no ``CFP_ALGN``
        at all — are kept out, so they never drizzle or pollute the ensemble
        with a raw WCS (see :meth:`_quarantine_not_aligned`).

        ``wcs_maps`` (``{basename: map}``, see ``flags.map_cards``) records a
        WCS correction to drizzle each exposure with; used by the
        reference-catalog build only.

        ``reset`` names exposures (basenames) whose flag files are reset even
        though they look current: the combine phase passes the ones whose
        bad_pixel / outlier config hashes no longer match the config.

        With ``keep_spike_setting`` an existing flag file keeps the spike-mask
        setting it was made with, whatever ``fuse_spike`` says: a standalone
        resample runs no step that could derive the flags again, so it must
        not reset them (it checks the setting itself and refuses a change).

        With ``read_only`` no flag file is written or removed (a combine
        shard, ``imaging/shard.py``: the jobs running at once share them).
        ``FlagsNotReady`` when an admitted exposure's flag file is missing
        or not current.
        """
        from campfire_pipeline.imaging import flags as _flags

        canon = self.get_exposure_files(filter_name)          # frozen process outputs
        work_dir = self.filter_dir(filter_name, work=True)
        if not read_only:
            os.makedirs(work_dir, exist_ok=True)

        if exclude_not_aligned:
            canon = self._quarantine_not_aligned(
                canon, work_dir, **({'remove': False} if read_only else {}))
        if read_only:
            stale = []
            for src in canon:
                made = _flags.read_header(work_dir, src)
                if made is None or not _flags.is_current(
                        work_dir, src, bool(made.get('SPKFUSED', False)),
                        refresh=False):
                    stale.append(src)
            if stale:
                raise FlagsNotReady(stale)
            if status is not None:
                status.load_flags(canon, _flags.for_epoch(work_dir, epoch))
            return sorted(canon)

        wanted = set()
        for src in canon:
            wanted.add(os.path.basename(_flags.flag_path(work_dir, src)))
            fuse = fuse_spike
            if keep_spike_setting:
                made = _flags.read_header(work_dir, src)
                if made is not None:
                    fuse = bool(made.get('SPKFUSED', False))
            _flags.ensure(work_dir, src, fuse_spike=fuse,
                          overwrite=overwrite or os.path.basename(src) in reset,
                          wcs_map=(wcs_maps or {}).get(os.path.basename(src)))
        roots = {name.removesuffix(_flags.SUFFIX) for name in wanted}
        for name in os.listdir(work_dir):
            if name.endswith(_flags.SUFFIX) and name not in wanted:
                os.remove(os.path.join(work_dir, name))
            elif ('_flags_' in name and name.endswith('.fits')
                  and name.split('_flags_')[0] not in roots):
                os.remove(os.path.join(work_dir, name))      # an epoch's

        if status is not None:
            status.load_flags(canon, _flags.for_epoch(work_dir, epoch))
        return sorted(canon)

    def has_alignment(self, path, header):
        """Whether the exposure *path* (primary header *header*) carries a
        completed alignment: a real ``CFP_ALGN`` solution."""
        from campfire_pipeline.common import cfp
        return cfp.step_value(header, 'CFP_ALGN') not in (None, cfp.NOT_ALIGNED)

    def _quarantine_not_aligned(self, canon, work_dir, remove=True):
        """Drop exposures without a completed alignment from the combine input.

        For an align-enabled field, only exposures carrying a real align
        solution (``CFP_ALGN`` set to a ``dof=…`` value) may enter the ensemble.
        Two failure modes are excluded — both would otherwise drizzle with a raw
        (unaligned) WCS, doubling sources and defeating CR rejection — and each
        is surfaced with its own fix, because silently omitting data is never
        acceptable:

        * ``CFP_ALGN = NOT_ALIGNED`` — the align phase tried and could not tie
          the exposure to the reference. Retune ``[<field>.<instrument>.align]`` and re-run
          ``cfpipe nircam align`` (NOT_ALIGNED exposures are re-attempted), or
          force it in with ``combine --include-unaligned``.
        * **no ``CFP_ALGN`` at all** — align has not solved this exposure (it was
          never run, was run over a different filter/tile subset, or its worker
          died). This exposure
          has no automatic astrometric correction (at most a manual
          ``wcs_shift`` offset). Run ``cfpipe nircam align``.

        This is the one gate into the combine; the flag file of a rejected
        exposure is deleted so it cannot be picked up by the steps, which
        enumerate the exposures that have one. Returns the kept canonical
        paths.
        """
        from campfire_pipeline.common import cfp

        kept, rejected, unstamped = [], [], []
        for src in canon:
            value = cfp.step_value(src, 'CFP_ALGN')
            if value is not None and value != cfp.NOT_ALIGNED:
                kept.append(src)                      # a real align solution
                continue
            (rejected if value == cfp.NOT_ALIGNED else unstamped).append(src)
            if remove:
                from campfire_pipeline.imaging import flags as _flags
                _flags.remove(work_dir, src)

        if rejected:
            log(f"combine: quarantined {len(rejected)} NOT_ALIGNED exposure(s) "
                f"from the ensemble — failed alignment. Retune [<field>.<instrument>.align] "
                f"and re-run `cfpipe nircam align`, or `combine "
                f"--include-unaligned`.")
        if unstamped:
            log(f"combine: quarantined {len(unstamped)} exposure(s) with NO "
                f"alignment stamp — align has not solved them "
                f"(raw WCS). Run `cfpipe nircam align`, or `combine "
                f"--include-unaligned`.")
        return kept

    def get_tile_wcs(self, tile_name, pixel_scale='30mas'):
        """Get WCS parameters for a tile at the requested pixel scale.

        Tiles only need to declare their WCS at one pixel scale; other
        pixel scales are derived by rescaling ``naxis`` and ``crpix`` so
        the tile covers the same sky region. Explicit ``[<scale>mas]``
        subsections always override the derived values.

        ``fields.toml`` declares ``crpix`` in the natural FITS 1-indexed
        convention (where ``CRPIX = (NAXIS+1)/2`` lands at the array
        centre). The returned ``crpix`` is converted to **0-indexed**
        pixel coordinates so it can be passed straight to
        ``stcal.alignment.util.wcs_from_sregions`` /
        ``jwst.resample.resample_step`` (both document 0-based crpix).
        ``ResampleImage.update_fits_wcsinfo`` then adds 1 back when it
        writes the FITS-WCS keywords, restoring the user's intended
        1-indexed value in the output header.

        Parameters
        ----------
        tile_name : str
            Tile name (e.g. 'A1', 'B3').
        pixel_scale : str
            Pixel scale key (e.g. ``'30mas'`` or ``'60mas'``).

        Returns
        -------
        tuple
            (crpix, crval, shape, rotation). ``crpix`` is 0-indexed; all
            other values match the tile config directly.
        """
        tile = self._tile(tile_name)
        rule = self._rule_of(tile_name)
        if rule is not None:
            problem = rule.check_scale(pixel_scale)
            if problem:
                raise ValueError(
                    f"Tile '{tile_name}': grid '{rule.name}' of field "
                    f"'{self.name}' has no whole-pixel tiles at "
                    f"{pixel_scale}: {problem}.")
        forced = self.tile_pixel_scale(tile_name)
        if forced is not None and pixel_scale != forced:
            raise ValueError(
                f"Tile '{tile_name}' is a Roman sky cell: its grid is "
                f"{forced}, not {pixel_scale} (see tile_pixel_scale)."
            )

        m = _PIXEL_SCALE_RE.match(pixel_scale)
        if not m:
            raise ValueError(
                f"pixel_scale must look like 'NNmas' (got {pixel_scale!r})"
            )
        target_mas = int(m.group(1))

        if pixel_scale in tile and _is_pixel_scale_section(tile[pixel_scale]):
            crpix = list(tile[pixel_scale]['crpix'])
            shape = list(tile[pixel_scale]['naxis'])
        else:
            ref_mas, ref_section = self._reference_pixel_scale(tile_name, tile)
            ratio = ref_mas / target_mas
            ref_crpix = ref_section['crpix']
            ref_naxis = ref_section['naxis']
            crpix = [(c - 0.5) * ratio + 0.5 for c in ref_crpix]
            shape = [int(round(n * ratio)) for n in ref_naxis]

        # Convert FITS 1-indexed crpix (as written in fields.toml and used
        # by _compute_corners_from_wcs / astropy.wcs) to 0-indexed crpix
        # (as expected by stcal.wcs_from_sregions and jwst.resample).
        crpix = [c - 1.0 for c in crpix]

        rotation = tile.get('rotation', 0)
        crval = list(tile.get('tangent_point', list(self.tangent_point)))
        return crpix, crval, shape, rotation

    def _rule_of(self, tile_name):
        """The rule of the grid by rule that *tile_name* (a tile or a range)
        belongs to (``imaging/gridrule.py``), or ``None``. A declared tile
        is never a rule's."""
        if tile_name in self.tiles:
            return None
        for grid in self.grids.values():
            rule = grid.get('rule')
            if rule is not None and rule.names(tile_name):
                return rule
        return None

    def _tile_examples(self):
        """What a tile argument may be besides a declared tile, for an
        error message."""
        rules = [g['rule'] for g in self.grids.values() if g.get('rule')]
        return ''.join(f", a tile of grid '{r.name}' (e.g. {r.central_tile})"
                       for r in rules)

    def _tile(self, tile_name):
        """The tile table of *tile_name*, found in this order: a tile the
        field declares; a tile of one of its grids by rule (``cosx50y50``);
        a Roman sky cell by full name (``149p03x33y40``,
        ``imaging/skycells.py``). A grid name starts with a letter and a sky
        cell with a digit, so the last two never collide. Rule tiles and sky
        cells are not in ``tiles``, so they are drizzled only when named."""
        if tile_name in self.tiles:
            return self.tiles[tile_name]
        rule = self._rule_of(tile_name)
        if rule is not None:
            return rule.tile(tile_name)
        from campfire_pipeline.imaging import skycells
        if skycells.is_skycell(tile_name):
            return skycells.skycell_tile(tile_name)
        raise ValueError(
            f"Tile '{tile_name}' not found for field '{self.name}'. "
            f"Available: {list(self.tiles.keys())}{self._tile_examples()}, "
            f"or a Roman sky cell (e.g. 149p03x33y40)"
        )

    def resolve_tiles(self, names):
        """The tile names a ``--tiles`` argument gives, each spelled in
        full: a tile of the field stays as it is; a tile or range of a grid
        by rule expands (``cosx49-51y50``); a sky cell name or range expands
        (:func:`~campfire_pipeline.imaging.skycells.expand_cells`, relative
        to :attr:`region`). Order kept, duplicates dropped; ``None`` for no
        names. ``ValueError`` for a name that is none of these."""
        if not names:
            return None
        from campfire_pipeline.imaging import skycells
        out = []
        for name in names:
            if name in self.tiles:
                out.append(name)
            elif self._rule_of(name) is not None:
                out.extend(self._rule_of(name).expand(name))
            elif skycells.is_cells(name):
                out.extend(skycells.expand_cells(name, self.region))
            else:
                raise ValueError(
                    f"Tile '{name}' not found for field '{self.name}'. "
                    f"Available: {list(self.tiles.keys())}"
                    f"{self._tile_examples()}, or a Roman sky "
                    "cell (e.g. 149p03x33y40"
                    + (", x33y40 or x30-35y38-42" if self.region else "")
                    + ")")
        return list(dict.fromkeys(out))

    def tile_pixel_scale(self, tile_name):
        """The pixel scale *tile_name* must be drizzled at whatever the
        instrument's ``pixel_scale`` (``'55mas'`` for a Roman sky cell), or
        ``None`` for a tile of the field."""
        if tile_name in self.tiles or self._rule_of(tile_name) is not None:
            return None
        from campfire_pipeline.imaging import skycells
        return skycells.PIXEL_SCALE if skycells.is_skycell(tile_name) else None

    def _reference_pixel_scale(self, tile_name, tile):
        """Return ``(scale_mas, section_dict)`` for the first WCS subsection."""
        for key, value in tile.items():
            m = _PIXEL_SCALE_RE.match(key)
            if m and _is_pixel_scale_section(value):
                return int(m.group(1)), value
        raise ValueError(
            f"Tile '{tile_name}' on field '{self.name}' has no "
            f"`<scale>mas` subsection with `crpix` and `naxis`."
        )

    def fiducial_tile_set(self, pixel_scale='30mas'):
        """The tiles of the field's default grid (:meth:`grid_tiles`): the
        set a field composite is made of (FitsGL) and a reference catalog is
        extracted on. They share one tangent plane by construction, so they
        co-grid. ``[]`` for a default grid with no tiles to list (a grid on
        the Roman sky map, a grid by rule nothing is built on yet) and for a
        field built without a fields file."""
        if not self.default_grid:
            return []
        return self.grid_tiles()

    def grid_tiles(self, grid=None):
        """The tiles of *grid* (the default grid when ``None``) that a run
        builds when none are named (``tilingrecord.grid_tiles``): declared
        tiles, or for a grid by rule the tiles built before."""
        from campfire_pipeline.imaging import tilingrecord
        return tilingrecord.grid_tiles(self, grid)

    def grid_of(self, tile_name):
        """The name of the grid *tile_name* belongs to, or ``None``."""
        for name, grid in self.grids.items():
            if tile_name in grid['tiles']:
                return name
        rule = self._rule_of(tile_name)
        return rule.name if rule is not None else None

    def off_grid_tiles(self, grid_name, pixel_scale):
        """The declared tiles of *grid_name* that do not sit a whole number
        of *pixel_scale* pixels from its first tile, as ``{tile: (dx, dy)}``
        fractions of a pixel. Empty when the grid's tiles are windows of one
        pixel grid at that scale, which is what lets a mosaic of one be cut
        from, or added to, a mosaic of another. A grid by rule cannot fail
        this (``get_tile_wcs`` refuses the scale instead)."""
        tiles = self.grids[grid_name]['tiles']
        if len(tiles) < 2:
            return {}
        first = self.get_tile_wcs(tiles[0], pixel_scale)[0]
        off = {}
        for tile in tiles[1:]:
            crpix = self.get_tile_wcs(tile, pixel_scale)[0]
            frac = tuple(float((c - f + 0.5) % 1.0 - 0.5)
                         for c, f in zip(crpix, first))
            if any(abs(v) > 1e-6 for v in frac):
                off[tile] = frac
        return off

    def get_tile_corners(self, tile_name):
        """Get sky corners for a tile.

        If the tile config provides explicit ``corners``, those are returned
        verbatim. Otherwise corners are derived from the tile's WCS
        (``crpix``/``naxis`` of the first pixel-scale subsection plus the
        tile or field tangent point and rotation).

        Parameters
        ----------
        tile_name : str
            Tile name (e.g. 'A1').

        Returns
        -------
        list
            List of [RA, Dec] corners (4 entries, FITS pixel order:
            (1,1), (nx,1), (nx,ny), (1,ny)).
        """
        tile = self._tile(tile_name)
        if 'corners' in tile:
            return tile['corners']
        return self._compute_corners_from_wcs(tile_name, tile)

    def _compute_corners_from_wcs(self, tile_name, tile):
        """Build a TAN WCS from the tile config and return its sky corners.

        Picks the first ``<scale>mas`` subsection that defines ``crpix`` and
        ``naxis``. The polygon is sky-equivalent across pixel scales as
        long as ``naxis`` and ``crpix`` are defined consistently.
        """
        from astropy.wcs import WCS

        ref_mas, ref_section = self._reference_pixel_scale(tile_name, tile)
        pixel_scale_arcsec = ref_mas / 1000.0
        crpix = list(ref_section['crpix'])
        naxis = list(ref_section['naxis'])

        rotation = tile.get('rotation', 0)
        crval = list(tile.get('tangent_point', list(self.tangent_point)))

        scale_deg = pixel_scale_arcsec / 3600.0
        theta = np.radians(rotation)
        cos_t = np.cos(theta)
        sin_t = np.sin(theta)

        w = WCS(naxis=2)
        w.wcs.crpix = crpix
        w.wcs.crval = crval
        w.wcs.ctype = ['RA---TAN', 'DEC--TAN']
        # North-up east-left at rotation=0; rotation interpreted as PA of
        # output +y measured east-of-north (CCW on sky), matching the
        # `rotation` argument passed to JWST resample.
        w.wcs.cd = np.array([
            [-scale_deg * cos_t,  scale_deg * sin_t],
            [ scale_deg * sin_t,  scale_deg * cos_t],
        ])

        nx, ny = naxis
        pix = np.array(
            [[1, 1], [nx, 1], [nx, ny], [1, ny]], dtype=float,
        )
        sky = w.all_pix2world(pix, 1)
        return sky.tolist()

    def is_sw_filter(self, filter_name):
        """Whether *filter_name* is on a short-wavelength channel that images
        at the same time as a long-wavelength one. Only NIRCam has two."""
        return False

    def is_lw_filter(self, filter_name):
        """The long-wavelength counterpart of :meth:`is_sw_filter`."""
        return False
