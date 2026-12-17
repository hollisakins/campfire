"""calibrate: a RAW exposure to canonical calibrated files, one per detector.

The HST counterpart of NIRCam's ``detector1`` and ``image2``. For one RAW
file it

1. selects reference files with ``crds bestrefs`` under an explicit HST CRDS
   context, writing their names into the RAW header and downloading any the
   reference cache lacks;
2. runs ``calacs.e`` (ACS/WFC) or ``calwf3.e`` (WFC3/IR) from the ``hstcal``
   package;
3. writes the distortion model into the headers with ``stwcs.updatewcs``;
4. writes one canonical file per detector (:func:`write_detectors`) and
   stamps ``CFP_CAL`` with the calibration program's version and the context.

Why from RAW: the calibrated files the archive serves depend on when it last
reprocessed them (monthly ACS darks, CTE model generations, WFC3/IR zeropoints
and flats). Starting from RAW under a pinned context makes the pixels a
function of the input, this pipeline's version and one context string
(``[<instrument>.calibrate].crds_context``, part of the step's hash).

The distortion. ``calacs`` and ``calwf3`` leave a linear WCS. The distortion
(the polynomial of the ``IDCTAB``; for ACS also the ``NPOLFILE`` and
``D2IMFILE`` lookup tables, the time-dependent skew and velocity aberration)
is added by ``stwcs.updatewcs``, run here with the astrometry database off
(``use_db=False``): every exposure gets the plain distortion-model WCS of the
pinned reference files, named ``IDC_<idctab>``, and no catalog-fitted solution
that depends on the state of the archive. Absolute astrometry is the align
phase's job.

The canonical file. One per detector, in the layout the shared imaging code
reads by extension name, which is that of a JWST ``cal`` file and of Roman's
canonical file (``roman/exposure.py``):

====================  =====================================================
``PRIMARY``           the calibrated file's primary header, ``XPOSURE``, the
                      ``CFP_*`` stamps and ``CFINSTR`` (the instrument)
``SCI``               MJy/sr, float32, sky still in. Header: the detector's
                      FITS WCS (TAN-SIP and the lookup tables), ``PHOTMJSR``
                      (the factor that was applied), ``PIXAR_SR`` /
                      ``PIXAR_A2``, ``S_REGION``, ``CFNATIVE`` (the unit the
                      calibration program wrote)
``ERR``               MJy/sr: the calibrated ``ERR``
``DQ``                uint32 in the JWST bit convention: ``DO_NOT_USE`` for
                      a pixel with a bit outside the detector's tolerated
                      set (``hst/constants.py``), ``SATURATED``, ``JUMP_DET``
``VAR_RNOISE``        (MJy/sr)^2: the background-limited variance, which
                      weights the drizzle
``VAR_POISSON``       (MJy/sr)^2: what ``ERR**2`` holds above it
``DQ_HST``            the calibrated 16-bit ``DQ``, unchanged
``TIME``              WFC3/IR: seconds of the ramp each pixel was fitted on
``WCSDVARR``,         the lookup tables the SCI header names, numbered
``D2IMARR``           from 1
====================  =====================================================

Units. HST calibrated pixels are electrons (ACS) or electrons per second
(WFC3/IR) per native pixel, flat-fielded so that a uniform sky is flat::

    rate [e-/s]       = SCI / EXPTIME   (ACS)   or   SCI   (WFC3/IR)
    PHOTFNU [Jy s/e-] = 3.33564e4 * PHOTFLAM * PHOTPLAM**2   (if not given)
    SB [MJy/sr]       = rate * PHOTFNU * 1e-6 / (IDCSCALE arcsec)**2 [sr]

``PHOTFLAM`` is the exposure's own, so the time dependence of the sensitivity
is applied per exposure. ``IDCSCALE`` is the reference pixel scale of the
distortion solution: the pixel size at which the flat-fielded count rate is a
surface brightness.

Variance. HST gives one ``ERR``, computed from the noisy counts and including
the Poisson noise of sources. A drizzle weight that follows the pixel's own
value biases the weighted mean (the DrizzlePac Handbook, 5.2, quotes 1 to 2
percent for sources), so ``VAR_RNOISE`` is one background level per detector
(sky, dark and read noise),

    C = median over good pixels of (ERR**2 - source Poisson) * t

applied as ``C / t``. For a CCD ``t`` is the exposure time and the result is
a constant; for WFC3/IR it is the per-pixel ``TIME``, so a pixel whose ramp
was cut short gets proportionally more variance and less weight. The source
term is taken above a sigma-clipped median sky. What ``ERR**2`` holds above
the level goes to ``VAR_POISSON``, so a mosaic's ``ERR`` still reflects the
per-pixel errors.

One file per detector. An ACS/WFC exposure is two CCDs, which the archive
keeps as two image sets of one file. The shared code, the flag files and the
tools around them take one detector per file, so the exposure is written as
two files (``hst/constants.py``), each with the lookup tables its header
names. The tables are part of the WCS: without them ACS positions are off by
up to 3 mas. Sky positions of the written file are those of the two-detector
file exactly (checked on RELICS F814W; ``tests/test_hst_calibrate.py`` holds
the rule on a synthetic file). The archive's per-file bookkeeping extensions
(``HDRLET``, ``WCSCORR``) describe both detectors and are not carried.

Isolation. The JWST CRDS variables of the pipeline process are never touched:
``CRDS_SERVER_URL``, ``CRDS_PATH``, ``CRDS_CONTEXT`` and the ``jref`` /
``iref`` reference directories are set in the environment of the subprocesses
and, for ``updatewcs``, for the duration of the call. The HST reference cache
is its own directory (``cache/crds_hst``).

Everything happens in a private directory beside the destination, removed
afterwards; an interrupted run leaves no partial canonical file.

Threads: ``calacs.e`` runs its CTE correction on every core unless told
otherwise and ignores ``OMP_NUM_THREADS``; ``nthreads`` (default 1) is passed
to it, since exposures are calibrated in parallel.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager

import numpy as np
from astropy.io import fits
from astropy.stats import sigma_clipped_stats

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import log
from campfire_pipeline.hst.constants import (
    camera_for, canonical_names, rootname_of,
)

HST_CRDS_SERVER = 'https://hst-crds.stsci.edu'
ADAPTER_KEY = 'CFINSTR'
# The lookup tables a SCI header names by ``<key><axis>.EXTVER``.
_TABLES = (('DP', 'WCSDVARR'), ('D2IM', 'D2IMARR'))
_ARCSEC_TO_RAD = np.pi / (180.0 * 3600.0)
# The calibrated file's own data-quality array, kept beside the canonical one.
NATIVE_DQ = 'DQ_HST'
# JWST-convention bits the canonical DQ uses, and the HST bits they come from
# (256 is saturation and 4096 / 8192 cosmic rays for ACS and WFC3 alike).
DQ_DO_NOT_USE, DQ_SATURATED, DQ_JUMP_DET = (np.uint32(1), np.uint32(2),
                                            np.uint32(4))
HST_SATURATED, HST_COSMIC_RAY = 256, 4096 | 8192


def check_context(context, where='[<instrument>.calibrate].crds_context'):
    """Refuse anything but an HST context name, with the place it came from."""
    text = str(context or '').strip()
    if not text.lower().startswith(('hst_', 'hst-')):
        raise ValueError(
            f'{where} = {text!r} is not an HST CRDS context (expected '
            f'something like "hst_1372.pmap")')
    return text


def reference_dir(crds_path, camera):
    """Directory the detector's reference files are in, inside a CRDS cache.

    CRDS keeps HST references under the IRAF-style name (``jref``, ``iref``)
    or under the instrument name; use whichever this cache has.
    """
    base = os.path.join(str(crds_path), 'references', 'hst')
    for name in (camera.reference_var, camera.instrume.lower()):
        if os.path.isdir(os.path.join(base, name)):
            return os.path.join(base, name)
    return os.path.join(base, camera.reference_var)


@contextmanager
def reference_environment(variables):
    """Set HST reference-directory variables (``jref``, ``iref``) for the
    duration of the block. A trailing separator is added, because the HST
    convention ``jref$name.fits`` is expanded by plain concatenation."""
    saved = {}
    try:
        for key, value in (variables or {}).items():
            saved[key] = os.environ.get(key)
            os.environ[key] = os.path.join(str(value), '')
        yield
    finally:
        for key, old in saved.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


def _run(cmd, *, cwd, env, what):
    proc = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = (proc.stdout + '\n' + proc.stderr)[-2000:]
        raise RuntimeError(f'{what} failed (exit {proc.returncode}):\n{tail}')
    return proc


# What a failure of the CRDS server (not of the request) looks like in the
# output of `crds bestrefs`. The server is asked for the context's mappings
# on every call, also when every reference file is already in the cache.
_SERVER_TROUBLE = ('ServiceError', 'HTTP Error 5', 'Gateway Time-out',
                   'timed out', 'Connection reset', 'Temporary failure',
                   'Service Unavailable')


def _run_crds(cmd, *, cwd, env, what, attempts=4, wait=30.0):
    """``_run`` for a CRDS call, repeated when the server fails (one 504
    stopped a run of twenty exposures; the same call succeeded a minute
    later). A failure that is not the server's is raised at once."""
    for attempt in range(1, attempts + 1):
        try:
            return _run(cmd, cwd=cwd, env=env, what=what)
        except RuntimeError as e:
            transient = any(s in str(e) for s in _SERVER_TROUBLE)
            if not transient or attempt == attempts:
                raise
            log(f'{what}: the CRDS server failed (attempt {attempt} of '
                f'{attempts}); trying again in {wait * attempt:.0f} s')
            time.sleep(wait * attempt)


def _crds_env(crds_context, crds_path, crds_server):
    env = dict(os.environ, CRDS_SERVER_URL=crds_server,
               CRDS_PATH=str(crds_path), CRDS_CONTEXT=crds_context)
    env.pop('CRDS_OBSERVATORY', None)
    return env


def prefetch_references(raw_files, *, crds_context, crds_path,
                        crds_server=HST_CRDS_SERVER, batch=100):
    """Download every reference file the RAW files need, in one process.

    :func:`calibrate_exposure` fetches what it lacks, but several of them at
    once would download the same file into the same cache at the same time.
    This runs ``crds bestrefs`` over all the files first, without changing
    them, so the parallel calibrations find the cache complete.
    """
    check_context(crds_context)
    files = [str(f) for f in raw_files]
    if not files:
        return
    os.makedirs(str(crds_path), exist_ok=True)
    env = _crds_env(crds_context, crds_path, crds_server)
    log(f'calibrate: checking reference files for {len(files)} RAW files '
        f'under {crds_context} (cache: {crds_path})')
    for i in range(0, len(files), batch):
        _run_crds([sys.executable, '-m', 'crds.bestrefs', '--files',
                   *files[i:i + batch], '--new-context', crds_context,
                   '--sync-references=1'],
                  cwd=str(crds_path), env=env,
                  what='crds bestrefs (reference prefetch)')


def _photfnu(*headers):
    """Inverse sensitivity in Jy per e-/s, from the first header that has it."""
    for header in headers:
        if header.get('PHOTFNU'):
            return float(header['PHOTFNU'])
        flam, plam = header.get('PHOTFLAM'), header.get('PHOTPLAM')
        if flam and plam:
            return 3.33564e4 * float(flam) * float(plam) ** 2
    raise ValueError('no PHOTFNU and no PHOTFLAM/PHOTPLAM in the headers')


def _s_region(wcs, shape):
    """``POLYGON ICRS ...`` of the detector's corners under its full WCS."""
    ny, nx = shape
    x = np.array([-0.5, nx - 0.5, nx - 0.5, -0.5])
    y = np.array([-0.5, -0.5, ny - 0.5, ny - 0.5])
    ra, dec = wcs.all_pix2world(x, y, 0)
    return 'POLYGON ICRS ' + ' '.join(
        f'{a:.9f} {d:.9f}' for a, d in zip(ra, dec))


def dq_from_native(native, tolerated_bits, also_bad=None):
    """The canonical ``DQ`` (JWST convention) of a calibrated 16-bit one:
    ``DO_NOT_USE`` for a bit outside *tolerated_bits* and wherever *also_bad*
    is set, ``SATURATED`` and ``JUMP_DET`` beside it."""
    native = np.asarray(native).astype(np.int64)
    bad = (native & ~np.int64(tolerated_bits)) != 0
    if also_bad is not None:
        bad |= also_bad
    out = np.zeros(native.shape, dtype=np.uint32)
    out[bad] |= DQ_DO_NOT_USE
    out[(native & HST_SATURATED) != 0] |= DQ_SATURATED
    out[(native & HST_COSMIC_RAY) != 0] |= DQ_JUMP_DET
    return out


def to_canonical(sci, err, dq, time, *, exptime, is_rate, sb_per_rate,
                 tolerated_bits):
    """Native HST arrays of one detector as the canonical file's.

    Returns ``(sci, err, dq, var_poisson, var_rnoise)``: surface brightness
    in MJy/sr with its sky still in, the JWST-convention ``dq``, and the
    variance split described in this module's docstring.
    """
    sci = np.asarray(sci, dtype=np.float64)
    err = np.asarray(err, dtype=np.float64)
    native = np.asarray(dq).astype(np.int64)
    if is_rate:
        t_eff = (np.full(sci.shape, float(exptime)) if time is None
                 else np.asarray(time, dtype=np.float64))
        rate, var_rate = sci, err ** 2
    else:
        t_eff = np.full(sci.shape, float(exptime))
        rate, var_rate = sci / exptime, (err / exptime) ** 2

    out = dq_from_native(
        native, tolerated_bits,
        ~np.isfinite(sci) | ~np.isfinite(err) | (err <= 0) | (t_eff <= 0))
    good = (out & DQ_DO_NOT_USE) == 0
    sky = (float(sigma_clipped_stats(rate[good], sigma=3.0, maxiters=5)[1])
           if good.any() else 0.0)
    with np.errstate(divide='ignore', invalid='ignore'):
        var_source = np.where(t_eff > 0, np.clip(rate - sky, 0, None) / t_eff,
                              0.0)
        resid = (var_rate - var_source) * t_eff
        ok = good & np.isfinite(resid) & (resid > 0)
        level = float(np.median(resid[ok])) if ok.any() else 0.0
        var_model = np.where(t_eff > 0, level / t_eff, 0.0)
    var_excess = np.clip(np.where(np.isfinite(var_rate), var_rate, 0.0)
                         - var_model, 0.0, None)
    f = float(sb_per_rate)
    as32 = lambda a: np.nan_to_num(a, nan=0.0, posinf=0.0,
                                   neginf=0.0).astype(np.float32)
    return (as32(rate * f), as32(np.sqrt(np.clip(var_rate, 0, None)) * f),
            out, as32(var_excess * f * f), as32(var_model * f * f))


def write_detectors(calibrated, out_paths, camera, header_updates=None):
    """Write each detector of the calibrated file *calibrated* as a canonical
    file of its own; *out_paths* maps ``EXTVER`` to the path. *header_updates*
    (``{key: value or (value, comment)}``) go on every primary header."""
    from astropy.wcs import WCS

    with fits.open(calibrated, memmap=False) as hdul:
        primary = hdul[0].header
        exptime = float(primary['EXPTIME'])
        for extver, out in out_paths.items():
            native = hdul['SCI', extver]
            header = native.header.copy()
            bunit = str(header.get('BUNIT', '')).upper().replace(' ', '')
            if bunit not in ('ELECTRONS', 'ELECTRONS/S'):
                raise ValueError(
                    f"{os.path.basename(calibrated)} [SCI,{extver}]: "
                    f"unsupported BUNIT {header.get('BUNIT')!r}")
            idcscale = header.get('IDCSCALE')
            if not idcscale:
                raise ValueError(
                    f"{os.path.basename(calibrated)} [SCI,{extver}] has no "
                    f"IDCSCALE")
            fnu = _photfnu(header, primary)
            pixar_sr = (float(idcscale) * _ARCSEC_TO_RAD) ** 2
            sb_per_rate = fnu * 1e-6 / pixar_sr
            time = (hdul['TIME', extver].data
                    if ('TIME', extver) in hdul else None)
            sci, err, dq, var_poisson, var_rnoise = to_canonical(
                native.data, hdul['ERR', extver].data, hdul['DQ', extver].data,
                time, exptime=exptime, is_rate=(bunit == 'ELECTRONS/S'),
                sb_per_rate=sb_per_rate, tolerated_bits=camera.tolerated_bits)

            # the lookup tables this detector's header names, from 1
            tables = []
            for key, extname in _TABLES:
                n = 0
                for axis in (1, 2):
                    card = f'{key}{axis}.EXTVER'
                    if card not in header:
                        continue
                    n += 1
                    table = hdul[extname, int(header[card])]
                    tables.append(fits.ImageHDU(
                        table.data, table.header.copy(), name=extname, ver=n))
                    header[card] = float(n)

            header['EXTVER'] = 1
            header['BUNIT'] = 'MJy/sr'
            header['CFNATIVE'] = (bunit, 'unit of the calibrated HST pixels')
            header['PHOTMJSR'] = (sb_per_rate,
                                  'MJy/sr per e-/s in a native pixel (applied)')
            header['PHOTFNU'] = (fnu, 'Jy per e-/s')
            header['PIXAR_SR'] = (pixar_sr, '[sr] nominal pixel area')
            header['PIXAR_A2'] = (float(idcscale) ** 2,
                                  '[arcsec2] nominal pixel area')
            sci_hdu = fits.ImageHDU(sci, header, name='SCI')
            new = fits.HDUList([fits.PrimaryHDU(header=primary.copy()),
                                sci_hdu])
            for name, data, unit in (('ERR', err, 'MJy/sr'), ('DQ', dq, ''),
                                     ('VAR_POISSON', var_poisson, '(MJy/sr)^2'),
                                     ('VAR_RNOISE', var_rnoise, '(MJy/sr)^2')):
                hdu = fits.ImageHDU(data, name=name)
                hdu.header['BUNIT'] = unit
                new.append(hdu)
            new.append(fits.ImageHDU(
                np.asarray(hdul['DQ', extver].data, dtype=np.int16),
                name=NATIVE_DQ))
            if time is not None:
                new.append(fits.ImageHDU(np.asarray(time, dtype=np.float32),
                                         name='TIME'))
            new.extend(tables)
            # no comment: the value is a long string (CONTINUE cards)
            sci_hdu.header['S_REGION'] = _s_region(
                WCS(sci_hdu.header, new), sci.shape)

            head = new[0].header
            head['NEXTEND'] = len(new) - 1
            head['XPOSURE'] = (exptime, '[s] exposure time')
            for key, value in (header_updates or {}).items():
                head[key] = value
            base, ext = os.path.splitext(out)
            tmp = f'{base}.tmp{ext}'
            new.writeto(tmp, overwrite=True)
            os.replace(tmp, out)


def calibrate_exposure(raw_file, out_dir, *, crds_context, crds_path,
                       crds_server=HST_CRDS_SERVER, nthreads=1,
                       reduction_version=None):
    """Calibrate one RAW exposure; return its canonical files' paths."""
    check_context(crds_context)
    with fits.open(raw_file, memmap=False) as hdul:
        primary = hdul[0].header
        camera = camera_for(primary.get('INSTRUME'), primary.get('DETECTOR'))
    rootname = rootname_of(raw_file)
    exe = shutil.which(camera.executable, path=os.pathsep.join(
        [os.path.dirname(sys.executable), os.environ.get('PATH', '')]))
    if exe is None:
        raise RuntimeError(
            f"{camera.executable} not found. The HST calibration programs "
            f"come from the conda-forge package 'hstcal' "
            f"(python install.py --hst).")

    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(str(crds_path), exist_ok=True)
    work = tempfile.mkdtemp(prefix=f'.cal_{rootname}_', dir=out_dir)
    try:
        local_raw = os.path.join(work, f'{rootname}_raw.fits')
        shutil.copyfile(raw_file, local_raw)
        _run_crds([sys.executable, '-m', 'crds.bestrefs', '--files', local_raw,
                   '--new-context', crds_context, '--update-bestrefs',
                   '--sync-references=1'],
                  cwd=work, env=_crds_env(crds_context, crds_path, crds_server),
                  what=f'crds bestrefs ({rootname})')

        references = {camera.reference_var: reference_dir(crds_path, camera)}
        cal_env = dict(os.environ)
        for var, path in references.items():
            cal_env[var] = os.path.join(path, '')
        cmd = [exe]
        if camera.token == 'acswfc' and nthreads:
            cmd += ['--nthreads', str(int(nthreads))]
        cmd.append(os.path.basename(local_raw))
        _run(cmd, cwd=work, env=cal_env,
             what=f'{camera.executable} ({rootname})')
        product = os.path.join(
            work, f'{rootname}_{camera.calibrated_suffix}.fits')
        if not os.path.exists(product):
            raise RuntimeError(
                f'{camera.executable} produced no '
                f'{os.path.basename(product)} for {rootname}')

        from stwcs import updatewcs
        with reference_environment(references):
            updatewcs.updatewcs(product, use_db=False)

        with fits.open(product, memmap=False) as hdul:
            cal_ver = str(hdul[0].header.get('CAL_VER', '')).strip()
            wcsname = str(hdul['SCI', 1].header.get('WCSNAME', ''))
            if 'A_ORDER' not in hdul['SCI', 1].header:
                raise RuntimeError(
                    f"{rootname}: updatewcs ran but left no distortion "
                    f"polynomial in [SCI,1] (WCSNAME={wcsname!r})")
        stamp = f'raw {cal_ver.split()[0] if cal_ver else "?"} {crds_context}'
        updates = dict(cfp.format(keyset=cfp.keyset_for(camera.token),
                                  CFP_CAL=stamp))
        updates[ADAPTER_KEY] = (camera.token, 'CAMPFIRE instrument token')
        updates['CRDS_CTX'] = (crds_context, 'CRDS context used')
        if reduction_version:
            updates['CMPFRVER'] = (reduction_version,
                                   'CAMPFIRE git commit (or pinned version)')
            updates['CMPFRTIM'] = (
                cfp.iso_now(), 'UTC date/time of CAMPFIRE reduction (ISO 8601)')
        names = canonical_names(camera, rootname)
        out_paths = {extver: os.path.join(out_dir, name)
                     for extver, name in zip(camera.chips, names)}
        write_detectors(product, out_paths, camera, header_updates=updates)
        log(f'calibrate: {rootname} -> {", ".join(names)} ({stamp}, {wcsname})')
        return list(out_paths.values())
    finally:
        shutil.rmtree(work, ignore_errors=True)


def calibrate_step(raw_file, field=None, step_config=None, overwrite=False,
                   status=None, reduction_version=None):
    """The step for one RAW file of *field* (``[<instrument>.calibrate]``)."""
    from campfire_layout import cache_path

    with fits.open(raw_file, memmap=False) as hdul:
        from campfire_pipeline.hst.constants import filter_name
        filt = filter_name(hdul[0].header)
    return calibrate_exposure(
        raw_file, field.filter_dir(filt),
        crds_context=step_config['crds_context'],
        crds_path=cache_path('crds_hst'),
        crds_server=step_config.get('crds_server', HST_CRDS_SERVER),
        nthreads=step_config.get('nthreads', 1),
        reduction_version=reduction_version)
