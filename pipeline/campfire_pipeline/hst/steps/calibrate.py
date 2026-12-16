"""calibrate: a RAW exposure to canonical calibrated files, one per detector.

The HST counterpart of NIRCam's ``detector1`` and ``image2``. For one RAW
file it

1. selects reference files with ``crds bestrefs`` under an explicit HST CRDS
   context, writing their names into the RAW header and downloading any the
   reference cache lacks;
2. runs ``calacs.e`` (ACS/WFC) or ``calwf3.e`` (WFC3/IR) from the ``hstcal``
   package;
3. writes the distortion model into the headers with ``stwcs.updatewcs``;
4. writes one canonical file per detector (:func:`split`) and stamps
   ``CFP_CAL`` with the calibration program's version and the context.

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

One file per detector. An ACS/WFC exposure is two CCDs, which the archive
keeps as two image sets of one file. The shared code, the flag files and the
tools around them take one detector per file, so the exposure is written as
two files (``hst/constants.py``). A detector's file holds its ``SCI``, ``ERR``
and ``DQ`` (and for WFC3/IR ``SAMP`` and ``TIME``) as ``EXTVER`` 1 and the
lookup tables its header names, renumbered from 1. The tables are part of the
WCS: without them ACS positions are off by up to 3 mas. Sky positions of the
written file are those of the two-detector file exactly (checked on RELICS
F814W; ``tests/test_hst_calibrate.py`` holds the rule on a synthetic file).
The archive's per-file bookkeeping extensions (``HDRLET``, ``WCSCORR``)
describe both detectors and are not carried.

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

from astropy.io import fits

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import log
from campfire_pipeline.hst.constants import (
    camera_for, canonical_names, rootname_of,
)

HST_CRDS_SERVER = 'https://hst-crds.stsci.edu'
ADAPTER_KEY = 'CFINSTR'
# Image extensions of a detector's image set, and the lookup tables a SCI
# header names by ``<key><axis>.EXTVER``.
_IMSET = ('SCI', 'ERR', 'DQ', 'SAMP', 'TIME')
_TABLES = (('DP', 'WCSDVARR'), ('D2IM', 'D2IMARR'))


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


def split(calibrated, out_paths, header_updates=None):
    """Write each detector of the calibrated file *calibrated* as a file of
    its own; *out_paths* maps ``EXTVER`` to the path. *header_updates*
    (``{key: value or (value, comment)}``) go on every primary header."""
    with fits.open(calibrated, memmap=False) as hdul:
        for extver, out in out_paths.items():
            sci = hdul['SCI', extver].header.copy()
            new = fits.HDUList([fits.PrimaryHDU(header=hdul[0].header.copy())])
            for name in _IMSET:
                if (name, extver) not in hdul:
                    continue
                hdu = hdul[name, extver]
                header = sci if name == 'SCI' else hdu.header.copy()
                new.append(fits.ImageHDU(hdu.data, header, name=name, ver=1))
            for key, extname in _TABLES:
                n = 0
                for axis in (1, 2):
                    card = f'{key}{axis}.EXTVER'
                    if card not in sci:
                        continue
                    n += 1
                    table = hdul[extname, int(sci[card])]
                    new.append(fits.ImageHDU(table.data, table.header.copy(),
                                             name=extname, ver=n))
                    new['SCI', 1].header[card] = float(n)
            primary = new[0].header
            primary['NEXTEND'] = len(new) - 1
            for key, value in (header_updates or {}).items():
                primary[key] = value
            tmp = out + '.tmp'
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
        split(product, out_paths, header_updates=updates)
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
