"""
Configuration loading and environment setup.

Resolves paths in order:
1. Explicit paths in config
2. $CAMPFIRE_ROOT/{raw,products,cache} (defaults to ~/campfire if unset)
"""

import dataclasses
import os
from pathlib import Path

import toml

from campfire_pipeline import instruments
from campfire_layout import cache_path, campfire_root as _layout_campfire_root, roots


# ---------------------------------------------------------------------------
# CAMPFIRE_ROOT resolution
# ---------------------------------------------------------------------------

def _get_campfire_root():
    """Return $CAMPFIRE_ROOT, defaulting to ~/campfire if unset.

    Delegates to the shared layout contract (``campfire_layout``) so the pipeline,
    the deploy/download client, and the contract all resolve one root identically.
    """
    return str(_layout_campfire_root())


# ---------------------------------------------------------------------------
# Deep merge utility
# ---------------------------------------------------------------------------

def deep_merge(base, override):
    """Recursively merge *override* into *base*.

    Dict values are merged recursively; all other types are replaced.
    Neither input is mutated — returns a new dict.
    """
    merged = dict(base)
    for key, val in override.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(val, dict):
            merged[key] = deep_merge(merged[key], val)
        else:
            merged[key] = val
    return merged


# ---------------------------------------------------------------------------
# Package defaults
# ---------------------------------------------------------------------------

def _load_package_defaults():
    """Load the default config shipped as package data."""
    default_path = Path(__file__).parent / 'data' / 'config_default.toml'
    with open(default_path, 'r') as f:
        return toml.load(f)


# ---------------------------------------------------------------------------
# Config loading
# ---------------------------------------------------------------------------

def load_config(config_path=None):
    """Load and return the merged pipeline configuration.

    1. Load package defaults (always).
    2. If *config_path* is given explicitly, it must exist (error if not).
       If *config_path* is None, search:
         a. $CAMPFIRE_ROOT/config/config.toml
         b. ./config.toml
    3. If a user config is found, deep-merge it over defaults.
    4. Return the merged dict.

    The config file is optional — defaults alone are sufficient to run.
    """
    defaults = _load_package_defaults()

    # Determine user config path
    user_path = None
    if config_path is not None:
        if not os.path.isfile(config_path):
            raise FileNotFoundError(f"Config file not found: {config_path}")
        user_path = config_path
    else:
        campfire_root = _get_campfire_root()
        candidate = os.path.join(campfire_root, 'config', 'config.toml')
        if os.path.isfile(candidate):
            user_path = candidate
        if user_path is None and os.path.isfile('config.toml'):
            user_path = 'config.toml'

    if user_path is not None:
        with open(user_path, 'r') as f:
            user_config = toml.load(f)
        if 'version' in (user_config.get('pipeline') or {}):
            raise ValueError(
                f"{user_path}: [pipeline].version is no longer supported (the version "
                "string always comes from the git tag). Remove it; to relabel products "
                "built from an unreleased commit, use `clean-version-string`.")
        return deep_merge(defaults, user_config)

    return defaults


# ---------------------------------------------------------------------------
# Environment and path resolution
# ---------------------------------------------------------------------------

_BLAS_THREAD_VARS = (
    'OPENBLAS_NUM_THREADS',
    'MKL_NUM_THREADS',
    'OMP_NUM_THREADS',
    'NUMEXPR_NUM_THREADS',
    'VECLIB_MAXIMUM_THREADS',
    'BLIS_NUM_THREADS',
)


def setup_environment(config):
    """Set environment variables from config file.

    For CRDS_PATH, priority is:
    1. Existing $CRDS_PATH in the user's environment
    2. [environment].CRDS_PATH in config
    3. $CAMPFIRE_ROOT/cache/crds (CAMPFIRE_ROOT defaults to ~/campfire)

    Also pins BLAS/OpenMP thread counts to 1 (unless the user already set
    them) before any worker pool forks. Pipeline stages parallelize via
    processes; letting numpy/scipy/astropy spawn one BLAS thread per core
    inside each worker leads to N_processes * N_cores threads, which on
    high-core HPC nodes (e.g. candide, 64 cores) exhausts RLIMIT_NPROC and
    surfaces as cascading "OpenBLAS blas_thread_init: pthread_create
    failed" errors plus spurious KeyboardInterrupt tracebacks from workers
    that lost a thread-spawn race inside an astropy.modeling call. Setting
    the env vars here propagates to fork-pool children automatically.
    """
    # BLAS thread caps must be set in the parent before pool forks; OpenBLAS
    # re-reads OPENBLAS_NUM_THREADS in each child on first numpy use.
    for var in _BLAS_THREAD_VARS:
        os.environ.setdefault(var, '1')

    if 'environment' in config:
        env = config['environment']

        # Only set CRDS_PATH fallback if not in config and not already in env
        if 'CRDS_PATH' not in env and 'CRDS_PATH' not in os.environ:
            env['CRDS_PATH'] = str(cache_path('crds'))

        for key, value in env.items():
            if key == 'CRDS_PATH' and 'CRDS_PATH' in os.environ:
                continue
            os.environ[key] = str(value)


def resolve_paths(config=None):
    """Resolve and create the pipeline directory roots.

    Returns dict with keys: ``data_dir``, ``products_dir``, ``reference_dir`` —
    all derived from a single ``$CAMPFIRE_ROOT`` (default ``~/campfire``):
    ``{root}/raw``, ``{root}/products``, ``{root}/reference``.

    There is intentionally no per-path override: relocate the whole tree by
    setting ``$CAMPFIRE_ROOT``, or symlink an individual subdir if it must live
    on a different filesystem. (``config`` is accepted and ignored for
    backward compatibility with existing call sites.)
    """
    r = roots()
    result = {
        'data_dir': str(r.raw),
        'products_dir': str(r.products),
        'reference_dir': str(r.reference),
    }
    for d in result.values():
        os.makedirs(d, exist_ok=True)
    return result


# ---------------------------------------------------------------------------
# Observation / field file resolution
# ---------------------------------------------------------------------------

def resolve_observations_file(explicit_path=None):
    """Find the observations.toml file.

    Search order:
    1. explicit_path (if provided and exists)
    2. $CAMPFIRE_ROOT/config/observations.toml
    3. ./observations.toml (backwards compat)

    Returns
    -------
    str
        Path to the observations file.

    Raises
    ------
    FileNotFoundError
        If no observations file is found.
    """
    tried = []

    if explicit_path and os.path.isfile(explicit_path):
        return explicit_path
    if explicit_path:
        tried.append(explicit_path)

    campfire_root = _get_campfire_root()
    candidate = os.path.join(campfire_root, 'config', 'observations.toml')
    if os.path.isfile(candidate):
        return candidate
    tried.append(candidate)

    if os.path.isfile('observations.toml'):
        return 'observations.toml'
    tried.append('observations.toml')

    raise FileNotFoundError(
        f"observations.toml not found. Searched: {tried}"
    )


def resolve_fields_file(explicit_path=None):
    """Find the fields.toml file for NIRCam field definitions.

    Search order:
    1. explicit_path (if provided and exists)
    2. $CAMPFIRE_ROOT/config/fields.toml
    3. ./fields.toml (backwards compat)

    Returns
    -------
    str
        Path to the fields file.

    Raises
    ------
    FileNotFoundError
        If no fields file is found.
    """
    tried = []

    if explicit_path and os.path.isfile(explicit_path):
        return explicit_path
    if explicit_path:
        tried.append(explicit_path)

    campfire_root = _get_campfire_root()
    candidate = os.path.join(campfire_root, 'config', 'fields.toml')
    if os.path.isfile(candidate):
        return candidate
    tried.append(candidate)

    if os.path.isfile('fields.toml'):
        return 'fields.toml'
    tried.append('fields.toml')

    raise FileNotFoundError(
        f"fields.toml not found. Searched: {tried}"
    )


def resolve_programs_file(explicit_path=None):
    """Find the programs.toml file mapping program slugs to metadata.

    Search order:
    1. explicit_path (if provided and exists)
    2. $CAMPFIRE_ROOT/config/programs.toml
    3. ./programs.toml (backwards compat)

    Returns
    -------
    str

    Raises
    ------
    FileNotFoundError
        If no programs file is found. Callers that treat the cross-check as
        best-effort should catch this.
    """
    tried = []

    if explicit_path and os.path.isfile(explicit_path):
        return explicit_path
    if explicit_path:
        tried.append(explicit_path)

    campfire_root = _get_campfire_root()
    candidate = os.path.join(campfire_root, 'config', 'programs.toml')
    if os.path.isfile(candidate):
        return candidate
    tried.append(candidate)

    if os.path.isfile('programs.toml'):
        return 'programs.toml'
    tried.append('programs.toml')

    raise FileNotFoundError(
        f"programs.toml not found. Searched: {tried}"
    )


# ---------------------------------------------------------------------------
# Stage config getters
# ---------------------------------------------------------------------------

def get_stage_config(stage_name, config, obs):
    """Build effective config for a NIRSpec pipeline stage.

    Merges two layers (highest priority wins):
        1. Observation-specific overrides  (observations.toml  [obs.stageN])
        2. Config defaults + user overrides (already merged in load_config)

    When ``[nirspec.stage2].extend_g140m_g235m`` is enabled for this
    observation, stage1's background-subtraction wavelength caps for the
    extended gratings are auto-widened (see
    ``_widen_stage1_ranges_for_extension``) so stage1 does not subtract the
    extended-order flux as background before stage2 can recover it.
    """
    merged = dict(config.get('nirspec', {}).get(stage_name, {}))
    if getattr(obs, 'mode', 'msa') == 'ifu':
        # An IFU observation: [nirspec.ifu.<stage>] holds the stages the MSA
        # does not share (stage2, stage3) and, for stage1, the settings that
        # differ from the MSA's.
        ifu = config.get('nirspec', {}).get('ifu', {}).get(stage_name, {})
        merged = _merge_nested(merged if stage_name == 'stage1' else {}, ifu)
    merged = _merge_nested(merged, obs.stage_overrides.get(stage_name, {}))

    if stage_name == 'stage1':
        stage2 = dict(config.get('nirspec', {}).get('stage2', {}))
        stage2.update(obs.stage_overrides.get('stage2', {}))
        if stage2.get('extend_g140m_g235m'):
            merged = _widen_stage1_ranges_for_extension(merged)

    return merged


def _merge_nested(base, override):
    """*base* updated with *override*, tables merged key by key."""
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge_nested(out[key], value)
        else:
            out[key] = value
    return out


def _widen_stage1_ranges_for_extension(stage1_config):
    """Widen stage1's background-subtraction wavelength caps for extended gratings.

    Extended-wavelength reductions (``[nirspec.stage2].extend_g140m_g235m``) push
    the extracted range of G140M/F100LP and G235M/F170LP out to
    ``EXTENDED_MAX_WAVELENGTH_UM``. Stage1's ``override_wavelength_range`` defines
    the science footprint protected from the background estimate; if its red caps
    stay at the nominal values, the extended-order flux is treated as background and
    subtracted in place before stage2 runs.

    Returns a copy of *stage1_config* with the red edge of the extended gratings
    raised to the extension limit (the blue edge is preserved). The nested
    ``override_wavelength_range`` dict is deep-copied before mutation so the loaded
    config is never modified.
    """
    import copy
    from campfire_pipeline.common.io import log
    from campfire_pipeline.nirspec.constants import (
        EXTENDED_MAX_WAVELENGTH_UM, EXTENDED_GRATING_FILTERS,
    )

    gratings_to_widen = {grating for grating, _filt in EXTENDED_GRATING_FILTERS}

    merged = dict(stage1_config)
    ranges = copy.deepcopy(merged.get('override_wavelength_range', {}))
    for grating in gratings_to_widen:
        if grating in ranges:
            lo, hi = ranges[grating]
            if hi < EXTENDED_MAX_WAVELENGTH_UM:
                ranges[grating] = [lo, EXTENDED_MAX_WAVELENGTH_UM]
                log(f"extend_g140m_g235m: widened stage1 {grating} background mask "
                    f"red edge {hi} -> {EXTENDED_MAX_WAVELENGTH_UM} um")
        else:
            log(f"extend_g140m_g235m: no stage1 override_wavelength_range entry for "
                f"{grating}; extended-order flux may be subtracted as background")
    merged['override_wavelength_range'] = ranges
    return merged


def get_step_config(step_name, config, field):
    """The effective config of one step of *field*'s instrument.

    Reads ``[<instrument>.<step>]`` of ``config_default.toml`` (the instrument
    is ``field.instrument``) and the field's own overrides for the step in
    ``fields.toml``.

    Merges (highest priority wins):
        1. Field-specific step overrides  (fields.toml [<field>.<instrument>.<step>])
        2. Config defaults + user overrides (already merged in load_config)
        3. For a section the instrument takes from another
           (``Instrument.config_from``, e.g. MIRI's ``align`` from NIRCam's),
           that instrument's section: the instrument's own table then only
           names what differs.
    """
    instrument = instruments.of(field)
    base = config.get(instrument.name, {}).get(step_name, {})
    other = instrument.config_from.get(step_name)
    if other:
        base = deep_merge(config.get(other, {}).get(step_name, {}), base)
    return deep_merge(base, field.step_overrides.get(step_name, {}))


# The earlier name (NIRCam was the only imaging instrument).
get_nircam_step_config = get_step_config


# ---------------------------------------------------------------------------
# Imaging config hashes
# ---------------------------------------------------------------------------
# Each hashed step stamps a short hash of its pixel-affecting config on the
# exposures it touches (``CFH_<step>`` beside ``CFP_<step>``, see
# ``common/cfp.py``). Combine compares the stamps with the current config, so
# the one resolved config a mosaic manifest records is true for every input;
# process reprocesses an exposure whose stamps no longer match.
#
# Which steps are hashed is said by each instrument's description
# (``<package>/instrument.py``; :data:`HASHED_STEPS` is read off them, by
# ``field.instrument``); everything below reads the table, the config section
# and the key chain of the field it is given and names no instrument.
#
# Not in a table on purpose: the steps that only move the astrometry
# (wcs_shift, jhat, align) are covered by the WCS hash and the align card's
# catalog hash; preview and apply_mask have no pixel-affecting config;
# resample has its own ``config_hash`` in the mosaic manifest.
@dataclasses.dataclass(frozen=True)
class HashedSteps:
    """One instrument's hashed steps: ``{step name: CFP key}`` for the process
    phase and for the combine phase, and the steps a config can switch off
    with the default each runner applies."""
    process: dict
    combine: dict
    enabled_default: dict = dataclasses.field(default_factory=dict)

    @property
    def steps(self):
        return {**self.process, **self.combine}

    @property
    def switchable_keys(self):
        """The CFP keys of the steps a config can switch on or off."""
        return frozenset(self.steps[name] for name in self.enabled_default)


def _hashed_steps(instrument):
    def table(steps):
        return {s.name: s.card for s in steps if s.hashed}
    return HashedSteps(
        process=table(instrument.process),
        combine=table(instrument.combine),
        enabled_default={s.name: s.enabled_default for s in instrument.steps
                         if s.enabled_default is not None})


# Read off each instrument's description (``<package>/instrument.py``).
HASHED_STEPS = {name: _hashed_steps(instruments.get(name))
                for name in instruments.NAMES}

# Config of another step that a hashed step also runs with:
# ``{instrument: {step: [(other step, key of its section or None for the
# whole section), ...]}}``, from each step's ``hash_with``.
_HASH_EXTRA = {
    name: {s.name: s.hash_sections
           for s in instruments.get(name).steps if s.hash_with}
    for name in instruments.NAMES
}

# NIRCam's table under its earlier names.
NIRCAM_PROCESS_HASHED = HASHED_STEPS['nircam'].process
NIRCAM_COMBINE_HASHED = HASHED_STEPS['nircam'].combine
NIRCAM_HASHED_STEPS = HASHED_STEPS['nircam'].steps
_NIRCAM_STEP_ENABLED_DEFAULT = HASHED_STEPS['nircam'].enabled_default

# Keys that never change a pixel, at any nesting level. Everything else in a
# hashed step's section counts. Adding a key here stops a change to it from
# reprocessing exposures; leaving a cosmetic key out makes a change to it
# reprocess them. tests/test_nircam_config_hash.py pins the classification.
# ``in_memory`` and ``scratch_dir`` ([<instrument>.outlier]) only choose
# where the median's intermediate arrays are held; ``block_cells`` how much
# is done at once (a sky cell and an exposure's flags are the same from any
# block: imaging/blocks.py, imaging/outlier.py). ``nthreads`` and
# ``crds_server`` ([<HST instrument>.calibrate]) say how the calibration
# program runs and where reference files are fetched from; the context that
# selects them is hashed.
_NON_PIXEL_KEYS = frozenset({'plot', 'in_memory', 'scratch_dir',
                              'block_cells', 'nthreads', 'crds_server'})
_NIRCAM_NON_PIXEL_KEYS = _NON_PIXEL_KEYS


def hashed_steps(field):
    """The :class:`HashedSteps` table of *field*'s instrument."""
    instrument = getattr(field, 'instrument', 'nircam')
    try:
        return HASHED_STEPS[instrument]
    except KeyError:
        raise ValueError(
            f"no table of hashed steps for instrument {instrument!r}; it "
            f"needs a description (campfire_pipeline/instruments.py)") from None


def _pixel_config(value):
    """*value* without the non-pixel and private (``_``-prefixed) keys."""
    if isinstance(value, dict):
        return {k: _pixel_config(v) for k, v in value.items()
                if k not in _NON_PIXEL_KEYS and not str(k).startswith('_')}
    if isinstance(value, (list, tuple)):
        return [_pixel_config(v) for v in value]
    return value


def canonical_json(value):
    """Deterministic JSON: sorted keys, no whitespace, non-JSON values as str."""
    import json
    return json.dumps(value, sort_keys=True, separators=(',', ':'), default=str)


def config_digest(value, length=12):
    """Short sha256 hex digest of *value*'s canonical JSON."""
    import hashlib
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()[:length]


def align_enabled(config, field):
    """Whether *field* is aligned by the ``align`` phase.

    A NIRCam, ACS/WFC or WFC3/IR field always is: ``align`` is its only
    alignment method. MIRI and Roman fields still switch it with ``enabled``
    in their own align table.
    """
    if getattr(field, 'instrument', 'nircam') in ('nircam', 'acswfc', 'wfc3ir'):
        return True
    return bool(get_step_config('align', config, field).get(
        'enabled', False))


def step_enabled(step_name, config, field):
    """False when the config switches *step_name* off; True otherwise."""
    defaults = hashed_steps(field).enabled_default
    if step_name not in defaults:
        return True
    cfg = get_step_config(step_name, config, field)
    return bool(cfg.get('enabled', defaults[step_name]))


def step_hash_config(step_name, config, field):
    """What a hashed step's hash is taken over: its own section, and the parts
    of other sections it runs with (``_HASH_EXTRA``), pixel-affecting keys
    only."""
    own = _pixel_config(get_step_config(step_name, config, field))
    extra = _HASH_EXTRA.get(getattr(field, 'instrument', 'nircam'), {}).get(
        step_name)
    if not extra:
        return own
    def section(other, key):
        cfg = get_step_config(other, config, field)
        return cfg if key is None else cfg.get(key, {})
    return {'step': own, 'with': {
        (other if key is None else f'{other}.{key}'):
            _pixel_config(section(other, key))
        for other, key in extra}}


def step_config_hashes(config, field):
    """``{CFP key: hash}`` of every hashed step's pixel-affecting config, for
    *field*'s instrument.

    A step the config switches off maps to ``None``: an exposure that still
    carries its hash card was processed with the step on, which no longer
    matches.
    """
    hashes = {}
    for step, key in hashed_steps(field).steps.items():
        if not step_enabled(step, config, field):
            hashes[key] = None
            continue
        hashes[key] = config_digest(step_hash_config(step, config, field))
    return hashes


def resolve_imaging_config(config, field):
    """The config of *field*'s instrument as resolved for it: every step
    section with the field's overrides merged in, plus the field's wcs_shift
    rules. This is the one config a mosaic manifest records."""
    section = config.get(getattr(field, 'instrument', 'nircam'), {})
    steps = set(section) | set(field.step_overrides)
    resolved = {
        step: get_step_config(step, config, field)
        for step in sorted(steps)
        if isinstance(section.get(step, {}), dict)
    }
    rules = getattr(field, 'wcs_shift_rules', None)
    if rules:
        resolved['wcs_shift_rules'] = rules
    return resolved


# Earlier names (NIRCam was the only imaging instrument).
nircam_step_enabled = step_enabled
nircam_config_hashes = step_config_hashes
resolve_nircam_config = resolve_imaging_config


# ---------------------------------------------------------------------------
# Template grid paths
# ---------------------------------------------------------------------------

def resolve_template_grid_paths(config):
    """Resolve template grid pickle file paths.

    If a path in template_grids.*.file is relative, resolve it relative
    to $CAMPFIRE_ROOT/cache/templates/. Absolute paths are used as-is.
    """
    template_grids = config.get('nirspec', {}).get('template_grids', {})

    for name, grid_config in template_grids.items():
        filepath = grid_config.get('file', '')
        if filepath and not os.path.isabs(filepath):
            grid_config['file'] = str(cache_path('templates', filepath))

    return template_grids


# ---------------------------------------------------------------------------
# Package data helpers
# ---------------------------------------------------------------------------

def get_r_curve_path(grating):
    """Get the path to an r-curve FITS file shipped as package data.

    Parameters
    ----------
    grating : str
        Grating name (e.g. 'prism', 'g395m'). Case-insensitive.

    Returns
    -------
    str
        Absolute path to the r-curve FITS file.
    """
    data_dir = Path(__file__).parent / 'data'
    filename = f'jwst_nirspec_{grating.lower()}_disp.fits'
    path = data_dir / filename
    if not path.exists():
        available = sorted(p.name for p in data_dir.glob('jwst_nirspec_*_disp.fits'))
        raise FileNotFoundError(
            f"R-curve file not found: {path}\nAvailable: {available}"
        )
    return str(path)


def get_extended_photom_path(fixed_slit=False):
    """Get the path to the committed extended-wavelength photom reference file.

    This is the SPURS-derived calibrated photom for the extended-wavelength
    feature (``[nirspec.stage2].extend_g140m_g235m``), shipped as package data.
    Fixed-slit sources require a different flux calibration than MSA sources, so
    they use a dedicated photom reference (v0014) when *fixed_slit* is True.

    Parameters
    ----------
    fixed_slit : bool, optional
        If True, return the fixed-slit photom reference
        (``extended_jwst_nirspec_photom_0014.fits``) instead of the MSA one
        (``extended_jwst_nirspec_photom_0015.fits``).

    Returns
    -------
    str
        Absolute path to the appropriate extended photom reference file.
    """
    data_dir = Path(__file__).parent / 'data'
    fname = ('extended_jwst_nirspec_photom_0014.fits' if fixed_slit
             else 'extended_jwst_nirspec_photom_0015.fits')
    path = data_dir / fname
    if not path.exists():
        raise FileNotFoundError(
            f"Extended photom reference not found: {path}\n"
            "It ships with the pipeline (PR #163); ensure the package data is installed."
        )
    return str(path)
