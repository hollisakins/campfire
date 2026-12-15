"""
Template grids for redshift fitting.

The continuum SEDs (bagpipes) are precomputed per redshift bin into an "sfhz"
grid file under ``$CAMPFIRE_ROOT/cache/templates/``. Emission line, broadline,
blackbody and modified-blackbody templates are cheap and built at fit time
(``assemble_sfhz_template_grid``).

Each grid file carries a fingerprint of the code and config that built it, and
``load_template_grid`` replaces a missing or stale grid before zfit uses it:
it downloads the published grid with that fingerprint if there is one, and
otherwise builds it. The published grids are GitHub Release assets listed in
``data/template_grids.json`` with their checksums, written by
``scripts/publish_template_grids.py``. Building needs bagpipes with the stellar
grids named by ``SFHZ_STELLAR_FILE``, which PyPI's bagpipes doesn't load (the
hollisakins/bagpipes fork, branch ``custom``, does), so bagpipes is not a
dependency of this package: with the published grids, nobody needs it.
"""

import hashlib
import json
import os
import pickle
import numpy as np

from campfire_pipeline.common.spectral import air_to_vac, planck, MBB


# Emission line dictionary: rest wavelengths in Angstroms.
# Lists encode [primary_wav, companion_wav, ratio, ...] for linked lines.
EMISSION_LINES = {
    'Lya': 1215.670,
    'CIV1550d': 1549.480,
    'OIII1663d': 1663.000,
    'CIII1908d': 1908.734,
    'MgII2799d': air_to_vac(2799.117),
    'OII3727d': air_to_vac(3727.424),
    'NeIII3869d': [air_to_vac(3868.760), air_to_vac(3967.470), 0.3],
    'H-gamma': [air_to_vac(4340.471), air_to_vac(4861.333), 1/.47, air_to_vac(6562.819), 2.86/.47],
    'OIII4363': air_to_vac(4363.210),
    'H-beta': [air_to_vac(4861.333), air_to_vac(6562.819), 2.86],
    'OIII5007d': [air_to_vac(4958.911), air_to_vac(5006.843), 2.98],
    'Halpha': air_to_vac(6562.819),
    'NII6585d': [air_to_vac(6548.050), air_to_vac(6583.460), 2.94],
    'SII6716': [air_to_vac(6716.440), air_to_vac(6562.819), 1.0],
    'SII6731': [air_to_vac(6730.810), air_to_vac(6562.819), 1.0],
    'SIII9068d': [air_to_vac(9068.600), air_to_vac(9531.100), 2.5],
    'HeI': air_to_vac(10830.340),
    'Pa-gamma': [air_to_vac(10938.086), 12821.6, 1.0, 18756.1, 1.0],
    'Pa-beta': [12821.6, 18756.1, 1],
    'Pa-alpha': 18756.1,
}

# Broadline species and velocity widths (km/s)
BROADLINE_SPECIES = {
    'H-beta': air_to_vac(4861.333),
    'Halpha': air_to_vac(6562.819),
}
BROADLINE_VELOCITIES = [1500, 3000]


# ---------------------------------------------------------------------------
# sfhz-style rest-frame template architecture
# ---------------------------------------------------------------------------

_C_KMS = 299792.458

# Default redshift bin edges (covering z=0 to z=20)
DEFAULT_Z_BIN_EDGES = np.array([0, 0.5, 1, 2, 3, 4, 5, 7, 9, 12, 15, 20])

# Continuum SED parameter grid. Delayed-tau entries scale their age with the age
# of the universe at the bin midpoint (`age` is a fraction of it), their
# metallicity with redshift, and their Av by `boost_av` unless they set `delta`.
# `sfh: 'truncated'` entries are constant star formation for `duration` Gyr that
# stopped `t_quench` Gyr ago (clipped to the age of the universe), at a fixed
# metallicity and a fixed Salim attenuation (`av`, `delta`, never boosted).
_SFHZ_CONTINUUM_PARAMS = {
    'age0.5_av0.8_steep': {'age': 0.5, 'tau': 2.0, 'zmet': 0.01, 'av': 0.8, 'delta': -1.5},
    'age1.0_av0.01': {'age': 0.95, 'tau': 0.1, 'zmet': 0.2, 'av': 0.1},
    'age0_av0.01':   {'age': 0,   'tau': 0.5, 'zmet': 0.2, 'av': 0.0},
    'age0_av0.25':   {'age': 0,   'tau': 0.3, 'zmet': 0.5, 'av': 0.25},
    'age0_av0.50':   {'age': 0,   'tau': 0.1, 'zmet': 1.0, 'av': 0.50},
    'age0_av1.00':   {'age': 0,   'tau': 0.1, 'zmet': 1.0, 'av': 1.00},
    'age0.2_av0.01': {'age': 0.2, 'tau': 0.5, 'zmet': 0.2, 'av': 0.0},
    'age0.2_av0.25': {'age': 0.2, 'tau': 0.3, 'zmet': 0.5, 'av': 0.25},
    'age0.2_av0.50': {'age': 0.2, 'tau': 0.5, 'zmet': 1.0, 'av': 0.50},
    'age0.2_av1.00': {'age': 0.2, 'tau': 0.1, 'zmet': 1.0, 'av': 1.00},
    'age0.5_av0.01': {'age': 0.5, 'tau': 0.5, 'zmet': 0.2, 'av': 0.0},
    'age0.5_av0.50': {'age': 0.5, 'tau': 0.3, 'zmet': 0.5, 'av': 0.50},
    'age0.5_av1.00': {'age': 0.5, 'tau': 0.1, 'zmet': 1.0, 'av': 1.00},
    'age0.8_av0.01': {'age': 0.8, 'tau': 0.1, 'zmet': 0.2, 'av': 0.0},
    'age0.8_av0.25': {'age': 0.8, 'tau': 0.3, 'zmet': 0.5, 'av': 0.25},
    'age0.8_av0.50': {'age': 0.8, 'tau': 0.1, 'zmet': 1.0, 'av': 0.50},
    # Recently quenched burst behind steep dust: red faint rest-UV, a sharp
    # Balmer break and an unreddened rest-optical/NIR. Without it the fitter
    # matches the break of such galaxies with emission lines at the wrong z.
    'psb_tq0.03_av0.5_steep': {'sfh': 'truncated', 't_quench': 0.03, 'duration': 0.05,
                               'zmet': 0.5, 'av': 0.5, 'delta': -1.0},
}


def _sfhz_model_components(params, z_mid, age_universe, boost_av):
    """bagpipes model components (rest frame) for one template in one z-bin.

    Returns (components, sfh_key); sfh_key names the SFH component, since a
    bagpipes model_galaxy can only be update()d with the components it was
    built with.
    """
    if params.get('sfh') == 'truncated':
        age_max = min(params['t_quench'] + params['duration'], 0.95 * age_universe)
        age_min = max(min(params['t_quench'], age_max - 0.05), 0.0)
        return {
            'redshift': 0,
            'constant': {'massformed': 9, 'age_max': age_max, 'age_min': age_min,
                         'metallicity': params['zmet']},
            'dust_atten': {'type': 'Salim', 'Av': params['av'],
                           'delta': params['delta'], 'B': 0},
        }, 'constant'

    Z = params['zmet']
    frac = params['age']
    delayed = {
        'massformed': 9,
        'tau': params['tau'],
        'metallicity': np.interp(z_mid, [0, 10], [Z, Z / 2], left=Z, right=Z / 2),
        'age': 0.01 if frac == 0 else age_universe * frac,
    }
    if 'delta' in params:
        dust = {'type': 'Salim', 'delta': params['delta'], 'B': 0, 'Av': params['av']}
    else:
        dust = {'type': 'Salim', 'Av': params['av'] * boost_av, 'delta': 0, 'B': 0}
    return {'redshift': 0, 'delayed': delayed, 'dust_atten': dust}, 'delayed'


def _make_rest_frame_wave_grid(dv, lam_obs_min=0.54, lam_obs_max=5.6, z_max=20):
    """Build a log-spaced rest-frame wavelength grid in microns.

    The pixel scale is dloglam = dv / c, so one pixel equals one velocity step.
    This ensures the z-shift in the fitting loop is always an integer pixel offset.
    """
    lam_rest_min = lam_obs_min / (1 + z_max)
    lam_rest_max = lam_obs_max
    dloglam = dv / _C_KMS
    n_pix = int(np.log(lam_rest_max / lam_rest_min) / dloglam) + 1
    log_start = np.log(lam_rest_min)
    wave_rest = np.exp(log_start + np.arange(n_pix) * dloglam)
    return wave_rest, dloglam


# Bump when a change to the code below alters the generated grid in a way the
# fingerprint's other inputs (the continuum parameters and the grid config) do
# not capture: the model components, the normalization, the wavelength grid.
# Grids stamped with another version are stale and get rebuilt.
SFHZ_GRID_VERSION = 1

# The stellar population models the continuum SEDs are built from, as bagpipes
# names their grid file. A build refuses a bagpipes configured with any other,
# and the name is part of the fingerprint.
SFHZ_STELLAR_FILE = 'bpass_2.2.1_bin_imf135_300_stellar_grids.fits'

# Grids published for download, keyed by fingerprint (see the module docstring).
PUBLISHED_GRIDS_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'data', 'template_grids.json')


class TemplateGridError(RuntimeError):
    """A template grid is missing or stale and could not be (re)built."""


def _effective_bin_edges(z_min, z_max, z_bin_edges=None):
    """The z-bin edges a grid is built on: the given (or default) edges clipped
    to [z_min, z_max], padded with z_min / z_max if needed."""
    if z_bin_edges is None:
        z_bin_edges = DEFAULT_Z_BIN_EDGES
    z_bin_edges = np.asarray(z_bin_edges, dtype=float)
    z_bin_edges = z_bin_edges[(z_bin_edges >= z_min) & (z_bin_edges <= z_max)]
    if z_bin_edges[0] > z_min:
        z_bin_edges = np.concatenate([[z_min], z_bin_edges])
    if z_bin_edges[-1] < z_max:
        z_bin_edges = np.concatenate([z_bin_edges, [z_max]])
    return z_bin_edges


def sfhz_grid_spec(grid_config):
    """The generator arguments one ``[nirspec.template_grids.<name>]`` entry
    asks for, normalized so the same config always gives the same spec."""
    fmt = grid_config.get('format', 'sfhz')
    if fmt != 'sfhz':
        raise TemplateGridError(
            f"template grid format {fmt!r} is not supported; only 'sfhz' is")
    z_min = float(grid_config.get('z_min', 0))
    z_max = float(grid_config.get('z_max', 20))
    return {
        'z_min': z_min,
        'z_max': z_max,
        'dv': float(grid_config['dv']),
        'z_bin_edges': _effective_bin_edges(
            z_min, z_max, grid_config.get('z_bin_edges')).tolist(),
    }


def sfhz_fingerprint(spec):
    """Hash of everything in this package that determines an sfhz grid's
    contents: the grid version, the stellar models, the continuum parameters
    and ``spec``. Not covered: the bagpipes code itself.
    """
    payload = {
        'version': SFHZ_GRID_VERSION,
        'stellar': SFHZ_STELLAR_FILE,
        'continuum': _SFHZ_CONTINUUM_PARAMS,
        'spec': {k: spec[k] for k in ('z_min', 'z_max', 'dv', 'z_bin_edges')},
    }
    blob = json.dumps(payload, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(blob.encode()).hexdigest()


def _import_bagpipes():
    """Import bagpipes, failing with the actual cause instead of the
    AttributeError bagpipes raises deep inside model building when its stellar
    grids are absent."""
    try:
        import bagpipes as bp
    except ImportError as e:
        raise TemplateGridError(
            f"cannot build template grids: importing bagpipes failed ({e})") from e
    from bagpipes import config as bp_config
    stellar_file = getattr(bp_config, 'stellar_file', None)
    if stellar_file != SFHZ_STELLAR_FILE:
        raise TemplateGridError(
            f"cannot build template grids: bagpipes uses the stellar grids "
            f"{stellar_file}, but the templates are built from {SFHZ_STELLAR_FILE} "
            "(install the hollisakins/bagpipes fork, branch custom)")
    if not hasattr(bp_config, 'live_frac'):
        raise TemplateGridError(
            "cannot build template grids: bagpipes has no stellar grids; place "
            f"{stellar_file} in "
            f"{getattr(bp_config, 'grid_dir', 'bagpipes/models/grids/')}")
    return bp, bp_config


def make_sfhz_template_grid(z_min=0, z_max=20, dv=500, z_bin_edges=None,
                            output_file='templates/sfhz_templates.pickle'):
    """Generate rest-frame continuum SEDs on a log-lambda grid for each z-bin.

    For each redshift bin, generates the _SFHZ_CONTINUUM_PARAMS bagpipes SEDs
    at redshift=0, with physical parameters (age, metallicity, dust) appropriate for the bin's
    midpoint redshift. This decouples the template grid from the redshift grid.

    The file is written atomically, so a failed run leaves any previous grid
    untouched, and it carries the fingerprint ``load_template_grid`` checks.

    Parameters
    ----------
    z_min : float
        Minimum redshift (default: 0)
    z_max : float
        Maximum redshift (default: 20)
    dv : float
        Velocity spacing in km/s (default: 500)
    z_bin_edges : array-like, optional
        Explicit bin edges (default: DEFAULT_Z_BIN_EDGES clipped to [z_min, z_max])
    output_file : str
        Output pickle file path
    """
    from astropy.cosmology import Planck18 as cosmo

    bp, bp_config = _import_bagpipes()

    spec = sfhz_grid_spec({'z_min': z_min, 'z_max': z_max, 'dv': dv,
                           'z_bin_edges': z_bin_edges})
    z_bin_edges = np.asarray(spec['z_bin_edges'])
    n_bins = len(z_bin_edges) - 1

    wave_rest, dloglam = _make_rest_frame_wave_grid(dv, z_max=z_max)
    # Bagpipes uses Angstroms
    spec_wavs_ang = wave_rest * 1e4
    n_rest = len(wave_rest)

    templates = _SFHZ_CONTINUUM_PARAMS
    n_cont = len(templates)
    grid = np.zeros((n_bins, n_cont, n_rest), dtype=np.float32)

    print(f"Generating sfhz template grid: {n_bins} z-bins, {n_cont} SEDs, "
          f"{n_rest} rest-frame pixels, dv={dv} km/s")

    models = {}  # one bagpipes model_galaxy per SFH component
    for b in range(n_bins):
        z_lo, z_hi = z_bin_edges[b], z_bin_edges[b + 1]
        z_mid = 0.5 * (z_lo + z_hi)
        age_universe = cosmo.age(z_mid).to('Gyr').value
        boost_av = 1 + 3 * np.exp(-0.5 * (z_mid - 2.8)**2 / 4)

        print(f"  Bin {b}: z=[{z_lo:.1f}, {z_hi:.1f}], z_mid={z_mid:.2f}, "
              f"age_universe={age_universe:.2f} Gyr")

        for j, (name, params) in enumerate(templates.items()):
            model_components, sfh_key = _sfhz_model_components(
                params, z_mid, age_universe, boost_av)
            if sfh_key not in models:
                models[sfh_key] = bp.model_galaxy(model_components, spec_wavs=spec_wavs_ang)
            else:
                models[sfh_key].update(model_components)
            mgal = models[sfh_key]

            flam = mgal.spectrum[:, 1]
            fnu = flam * spec_wavs_ang**2
            med = np.nanmedian(fnu)
            if med > 0:
                fnu = fnu / med
            grid[b, j, :] = fnu

    output = {
        'type': 'sfhz',
        'z_bin_edges': z_bin_edges,
        'continuum_names': list(templates.keys()),
        'wave_rest': wave_rest,
        'dloglam': dloglam,
        'grid': grid,
        'dv': dv,
        'z_min': z_min,
        'z_max': z_max,
        'fingerprint': sfhz_fingerprint(spec),
        'bagpipes_stellar_file': getattr(bp_config, 'stellar_file', None),
    }
    _atomic_pickle(output, output_file)
    print(f"Saved sfhz template grid to {output_file} "
          f"(shape={grid.shape}, {grid.nbytes / 1e6:.1f} MB)")


def _atomic_pickle(obj, path):
    """Pickle ``obj`` to a temp file beside ``path``, then rename it into place."""
    import tempfile
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix='.part')
    try:
        with os.fdopen(fd, 'wb') as f:
            pickle.dump(obj, f)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def template_grid_status(path, fingerprint):
    """``(grid, problem)`` for the grid file at ``path``.

    ``problem`` is None when the file holds a grid with ``fingerprint``, else a
    short reason ('missing', 'stale', ...) and ``grid`` is None.
    """
    if not os.path.exists(path):
        return None, 'missing'
    try:
        with open(path, 'rb') as f:
            grid = pickle.load(f)
    except Exception as e:
        return None, f'unreadable ({type(e).__name__}: {e})'
    if not isinstance(grid, dict) or grid.get('type') != 'sfhz':
        return None, 'not an sfhz grid'
    if grid.get('fingerprint') != fingerprint:
        return None, 'stale (built by other code or config)'
    return grid, None


def published_grid(fingerprint):
    """The published grid with ``fingerprint`` (``{'url', 'sha256', 'bytes'}``),
    or None if there is none."""
    try:
        with open(PUBLISHED_GRIDS_FILE) as f:
            published = json.load(f)
    except FileNotFoundError:
        return None
    return published.get('grids', {}).get(fingerprint)


def download_template_grid(entry, path, timeout=60):
    """Download the published grid ``entry`` to ``path``.

    The file is written beside ``path`` and renamed into place only if its
    SHA-256 matches the published one, so it is never unpickled unverified and
    a failed download leaves any previous file alone.
    """
    import tempfile
    import urllib.request
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix='.part')
    try:
        digest = hashlib.sha256()
        with os.fdopen(fd, 'wb') as out, \
                urllib.request.urlopen(entry['url'], timeout=timeout) as response:
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != entry['sha256']:
            raise TemplateGridError(
                f"{entry['url']} does not match its published checksum")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_template_grid(name, grid_config, *, build=True):
    """Load the sfhz grid ``grid_config`` describes, replacing it first if it
    is missing or stale.

    The file at ``grid_config['file']`` is used only if its fingerprint matches
    what the current code and config would build. Otherwise (``build=True``)
    the published grid with that fingerprint is downloaded in its place, or,
    if there is none or the download fails, the grid is built; with
    ``build=False`` a ``TemplateGridError`` is raised. If neither works it
    raises as well: an out-of-date grid is never used.
    """
    path = grid_config['file']
    spec = sfhz_grid_spec(grid_config)
    fingerprint = sfhz_fingerprint(spec)
    grid, problem = template_grid_status(path, fingerprint)
    if problem is None:
        return grid
    if not build:
        raise TemplateGridError(f"template grid '{name}' at {path} is {problem}")

    failures = []
    entry = published_grid(fingerprint)
    if entry is None:
        failures.append('no grid with its fingerprint is published')
    else:
        print(f"Template grid '{name}' at {path} is {problem}; downloading it "
              f"({entry['bytes'] / 1e6:.1f} MB) from {entry['url']}")
        try:
            download_template_grid(entry, path)
        except (TemplateGridError, OSError) as e:
            failures.append(f"downloading it failed: {e}")
        else:
            grid, downloaded_problem = template_grid_status(path, fingerprint)
            if downloaded_problem is None:
                return grid
            failures.append(f"the downloaded grid is {downloaded_problem}")

    print(f"Template grid '{name}' at {path} is {problem}; building it")
    try:
        make_sfhz_template_grid(**spec, output_file=path)
    except TemplateGridError as e:
        failures.append(f"building it failed: {e}")
        raise TemplateGridError(f"template grid '{name}' at {path} is {problem}: "
                                + '; '.join(failures)) from e
    grid, problem = template_grid_status(path, fingerprint)
    if problem is not None:  # pragma: no cover - make_sfhz_template_grid wrote it
        raise TemplateGridError(f"rebuilt template grid '{name}' at {path} is {problem}")
    return grid


def build_rest_frame_emission_lines(wave_rest, dloglam):
    """Build narrow emission line templates on the rest-frame log-lambda grid.

    Lines are placed as delta functions with sub-pixel positioning: flux is
    split between the two bracketing pixels using linear interpolation weights.

    Parameters
    ----------
    wave_rest : ndarray, shape (n_rest,)
        Rest-frame wavelength grid in microns (log-spaced)
    dloglam : float
        Log-lambda pixel scale

    Returns
    -------
    grid : ndarray, shape (n_lines, n_rest)
    names : list of str
    """
    n_rest = len(wave_rest)
    log_start = np.log(wave_rest[0])
    n_lines = len(EMISSION_LINES)
    grid = np.zeros((n_lines, n_rest), dtype=np.float32)

    for j, (name, rest_wav) in enumerate(EMISSION_LINES.items()):
        if isinstance(rest_wav, list):
            wavs = [rest_wav[0] / 1e4]  # primary in microns
            fluxes = [1.0]
            extra_wavs = rest_wav[1::2]
            extra_ratios = rest_wav[2::2]
            for w, r in zip(extra_wavs, extra_ratios):
                wavs.append(w / 1e4)
                fluxes.append(r)
        else:
            wavs = [rest_wav / 1e4]
            fluxes = [1.0]

        for wav_um, flux_val in zip(wavs, fluxes):
            if wav_um <= 0:
                continue
            # Fractional pixel index
            frac_idx = (np.log(wav_um) - log_start) / dloglam
            idx = int(np.floor(frac_idx))
            if idx < 1 or idx >= n_rest - 2:
                continue
            alpha = frac_idx - idx
            grid[j, idx] += flux_val * (1 - alpha)
            grid[j, idx + 1] += flux_val * alpha

    return grid, list(EMISSION_LINES.keys())


def build_rest_frame_broadlines(wave_rest):
    """Build broad emission line templates on the rest-frame log-lambda grid.

    Gaussian profiles with constant width in log-lambda (velocity space).

    Parameters
    ----------
    wave_rest : ndarray, shape (n_rest,)
        Rest-frame wavelength grid in microns

    Returns
    -------
    grid : ndarray, shape (n_broad, n_rest)
    names : list of str
    """
    n_rest = len(wave_rest)
    log_wav = np.log(wave_rest)
    combos = [(line, velo) for line in BROADLINE_SPECIES for velo in BROADLINE_VELOCITIES]
    n_broad = len(combos)
    grid = np.zeros((n_broad, n_rest), dtype=np.float32)

    for j, (line_name, velocity) in enumerate(combos):
        rest_wav_ang = BROADLINE_SPECIES[line_name]
        rest_wav_um = rest_wav_ang / 1e4
        sigma_loglam = velocity / (_C_KMS * 2.355)
        log_center = np.log(rest_wav_um)
        fnu = np.exp(-(log_wav - log_center)**2 / (2 * sigma_loglam**2))
        fnu[fnu < 1e-3] = 0
        grid[j, :] = fnu

    grid[~np.isfinite(grid)] = 0
    names = [f"{line}_{velo}kms" for line, velo in combos]
    return grid, names


def build_rest_frame_blackbodies(wave_rest, temperatures=None):
    """Build blackbody templates on the rest-frame wavelength grid.

    Includes Lyman break at lambda < 0.1216 um.

    Parameters
    ----------
    wave_rest : ndarray, shape (n_rest,)
        Rest-frame wavelength grid in microns
    temperatures : list of float, optional
        Blackbody temperatures in K (default: [500, 2500, 5000])

    Returns
    -------
    grid : ndarray, shape (n_bb, n_rest)
    names : list of str
    """
    if temperatures is None:
        temperatures = [500, 2500, 5000]
    n_rest = len(wave_rest)
    grid = np.zeros((len(temperatures), n_rest), dtype=np.float32)

    for j, T in enumerate(temperatures):
        fnu = planck(wave_rest, T)
        fnu[wave_rest < 0.121567] = 0  # Lyman break
        max_val = np.max(fnu)
        if max_val > 0:
            fnu = fnu / max_val
        grid[j, :] = fnu

    return grid, [f"BB_{T}K" for T in temperatures]


def build_rest_frame_mbb(wave_rest):
    """Build modified blackbody template on the rest-frame wavelength grid.

    Parameters
    ----------
    wave_rest : ndarray, shape (n_rest,)
        Rest-frame wavelength grid in microns

    Returns
    -------
    grid : ndarray, shape (1, n_rest)
    names : list of str
    """
    fnu = MBB(wave_rest, T=3973, pivot=0.55, beta=0.6656)
    max_val = np.max(fnu)
    if max_val > 0:
        fnu = fnu / max_val
    fnu[~np.isfinite(fnu)] = 0
    fnu[fnu < 1e-3] = 0
    grid = fnu[np.newaxis, :].astype(np.float32)
    return grid, ['MBB_3973K']


def assemble_sfhz_template_grid(sfhz_templates):
    """Assemble continuum and line grids from sfhz-format templates.

    Parameters
    ----------
    sfhz_templates : dict
        Loaded sfhz pickle (with 'type': 'sfhz')

    Returns
    -------
    cont_grid : ndarray, shape (n_bins, n_cont, n_rest)
        Per-bin continuum templates
    line_grid : ndarray, shape (n_lines_bb_broad, n_rest)
        Shared z-independent templates (emission lines + BBs + MBB + broadlines)
    line_names : list of str
        Names for each row of line_grid
    """
    wave_rest = sfhz_templates['wave_rest']
    dloglam = sfhz_templates['dloglam']

    cont_grid = sfhz_templates['grid']  # (n_bins, n_cont, n_rest)

    emline_grid, emline_names = build_rest_frame_emission_lines(wave_rest, dloglam)
    bb_grid, bb_names = build_rest_frame_blackbodies(wave_rest)
    mbb_grid, mbb_names = build_rest_frame_mbb(wave_rest)
    broad_grid, broad_names = build_rest_frame_broadlines(wave_rest)

    line_grid = np.vstack([emline_grid, bb_grid, mbb_grid, broad_grid])
    line_names = emline_names + bb_names + mbb_names + broad_names

    return cont_grid, line_grid, line_names
