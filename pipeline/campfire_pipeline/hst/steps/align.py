"""align: tie the exposures of one HST visit to the field's reference catalog.

The solver is the shared one (``imaging/align/solve.py``): clip the reference
catalog to the footprint, find the gross offset with the offset-histogram
matcher, fit a pool of chips. The recipe is HST's own and is set with HST's
own settings (``[<instrument>.align]``); it differs from NIRCam's on purpose,
because the two are wrong in different ways. NIRCam's ten detectors each sit
at an offset of their own, so NIRCam fits each detector. The two ACS/WFC
chips are one focal plane and do not stand apart; what a shift and rotation
leaves there is a linear term across the whole field (a skew of 3 to 7 mas
per 100 arcsec on the visits measured).

* **Exposure to exposure first** (``pool = "visit"``, the default). Each
  exposure, its chips as one body, is fitted to the detections of the visit's
  richest exposure on their common sources (hundreds to thousands). The
  dither offsets in the headers are not relied on: they are measured here, to
  better than a milliarcsecond, which a reference catalog with tens of
  sources per exposure cannot do. An exposure that cannot be fitted to the
  others is fitted to the reference catalog on its own. ``pool = "exposure"``
  fits every exposure to the catalog on its own.
* **Then the pool to the reference catalog** (``fit``). ``"rigid"`` is one
  shift and rotation; ``"linear"`` adds scale and skew, six numbers for the
  whole pool; ``"auto"`` (the default) uses the linear fit when the matches
  can hold a linear term to ``linear_max_error`` (3 mas per 100 arcsec) and
  the rigid fit otherwise. A dense NIRCam-derived catalog or a rich Gaia
  field passes; HSC or Legacy Surveys used directly do not.
* **Chip fits are off by default** (``chip_fits = false``). With them on, the
  chips are treated the way NIRCam treats its detectors: one fit per chip for
  the visit, shared by that chip in every tied exposure and accepted only
  when significant; if one is accepted the exposures are tied a second time
  and the pool is fitted again; on top (``exposure_fits``), a fit of every
  chip in every exposure, each accepted when its shift is significant against
  its own standard error. ACS/WFC showed no chip offsets for these to
  correct: on nine visits a chip fit never improved the check against an
  independent catalog, and on one visit with precise catalogs it made the
  check worse. The linear fit of the pool is the ACS geometry correction.
* **WCS.** An HST chip's WCS is an ``astropy.wcs.WCS`` (FITS keywords, SIP
  and lookup-table distortion), which the solver gives the arcsec-plane FITS
  corrector (``imaging/align/fitswcs.py``). A solution changes ``CRVAL`` and
  the ``CD`` matrix only; the distortion model is untouched.

Write-back. The corrected ``CRVAL`` / ``CD`` go into each detector file's
``SCI`` header and ``WCSNAME`` gains the suffix ``-CFALIGN``. The
pre-alignment values are kept in ``CFOCRV1/2`` and ``CFOCD11..22`` the first
time a file is aligned, and every later solve starts from them, so re-running
never compounds a correction (the role ``ALGN_BAK`` plays for NIRCam).
``CFP_ALGN`` on the primary header carries the solve summary, or
``NOT_ALIGNED`` when the pool or one of the exposure's chips was rejected;
the WCS is left as it was in that case.

Detection uses the adapter's arrays, so cosmic rays flagged by ``crreject``
and bad pixels are already excluded. CCD exposures need those flags before
this step: a 400 s ACS exposure gave about 10,000 detections per chip without
them against 140-400 with them, the exposure-to-exposure stage then failed,
and a fit to a dense catalog was rejected.
"""

import dataclasses
import os
import shutil

import numpy as np
from astropy.io import fits

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import log
from campfire_pipeline.hst.constants import rootname_of
from campfire_pipeline.hst.exposure import open_detector, read_wcs
from campfire_pipeline.hst.steps.calibrate import NATIVE_DQ

_BACKUP = {'CRVAL1': 'CFOCRV1', 'CRVAL2': 'CFOCRV2', 'CD1_1': 'CFOCD11',
           'CD1_2': 'CFOCD12', 'CD2_1': 'CFOCD21', 'CD2_2': 'CFOCD22'}
ALIGN_SUFFIX = '-CFALIGN'

# The settings that choose the recipe; the detection settings; the rest of
# [<instrument>.align] goes to the solver.
RECIPE_KEYS = ('pool', 'fit', 'linear_max_error', 'chip_fits', 'exposure_fits',
               'tie_min_matched')
DETECT_KEYS = ('detect_fwhm', 'detect_snr_thresh', 'detect_minarea', 'snr_min',
               'saturation_grow')
# Read by the phase, not the solver: the field's catalogs.
FIELD_KEYS = ('enabled', 'absolute', 'refcat', 'reference')
# DQ value of a saturated pixel in calibrated ACS and WFC3 files (the DQ flag
# tables of the ACS and WFC3 Data Handbooks give 256 for both).
SATURATED_BIT = 256


def original_wcs(path):
    """A detector file's pre-alignment WCS: the current one with any
    backed-up ``CRVAL`` / ``CD`` restored."""
    with fits.open(path, memmap=False) as hdul:
        w = read_wcs(hdul)
        header = hdul['SCI'].header
        if all(k in header for k in _BACKUP.values()):
            w.wcs.crval = [header[_BACKUP['CRVAL1']], header[_BACKUP['CRVAL2']]]
            w.wcs.cd = [[header[_BACKUP['CD1_1']], header[_BACKUP['CD1_2']]],
                        [header[_BACKUP['CD2_1']], header[_BACKUP['CD2_2']]]]
            w.wcs.set()
    return w


def detect(chip, config):
    """Source catalog of one detector file (0-indexed pixels), from the
    adapter's arrays.

    Sources on or next to saturated pixels are dropped. The adapter masks a
    saturated core, so what is left of such a star is detected as one or more
    pieces of its wings with centroids off by tens of milliarcseconds; on the
    first real visit two saturated stars supplied 14 of 40 matches to Gaia
    and pulled the fit by about 10 mas.
    """
    from scipy.ndimage import maximum_filter

    from campfire_pipeline.imaging.align.detect import detect_sources

    a = chip.load()
    # Background noise only (the source-independent variance). The shared
    # extraction measures positions on sci / err; with the source's own
    # Poisson noise in err that image goes as the square root of the flux for
    # a bright star, its wings outweigh its core, and the position moved by a
    # quarter of an ACS pixel (12 mas) on real stars.
    with np.errstate(invalid='ignore'):
        err = np.sqrt(a.var_rnoise.astype(np.float64))
    cat = detect_sources(
        a.sci.astype(np.float64), err, mask=~a.good,
        fwhm=float(config['detect_fwhm']),
        snr_thresh=float(config['detect_snr_thresh']),
        minarea=int(config['detect_minarea']),
        snr_min=config['snr_min'],
    )
    grow = int(config['saturation_grow'])
    if len(cat) and grow >= 0:
        dq = fits.getdata(chip.path, NATIVE_DQ)
        near = maximum_filter((dq & SATURATED_BIT) != 0, size=2 * grow + 1)
        ny, nx = near.shape
        i = np.clip(np.rint(np.asarray(cat['x'], float)).astype(int), 0, nx - 1)
        j = np.clip(np.rint(np.asarray(cat['y'], float)).astype(int), 0, ny - 1)
        cat = cat[~near[j, i]]
    return cat


def _write_back(path, wcs, cfp_value):
    """Write a detector file's corrected WCS keywords (``None`` leaves the
    WCS) and stamp ``CFP_ALGN``. All or nothing."""
    tmp = f'{path}.algn.tmp'
    try:
        shutil.copyfile(path, tmp)
        with fits.open(tmp, mode='update', memmap=False) as hdul:
            if wcs is not None:
                h = hdul['SCI'].header
                new = {'CRVAL1': wcs.wcs.crval[0], 'CRVAL2': wcs.wcs.crval[1],
                       'CD1_1': wcs.wcs.cd[0, 0], 'CD1_2': wcs.wcs.cd[0, 1],
                       'CD2_1': wcs.wcs.cd[1, 0], 'CD2_2': wcs.wcs.cd[1, 1]}
                for key, backup in _BACKUP.items():
                    if backup not in h:
                        h[backup] = (h[key], f'campfire: pre-align {key}')
                for key, value in new.items():
                    h[key] = float(value)
                name = str(h.get('WCSNAME', '') or '')
                if not name.endswith(ALIGN_SUFFIX):
                    h['WCSNAME'] = name + ALIGN_SUFFIX
            for key, val in cfp.format(keyset=cfp.HST,
                                       CFP_ALGN=cfp_value).items():
                hdul[0].header[key] = val
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def align_visit(files, refcat, *, key, config, refcat_hash=None):
    """Align the detector files of one visit and filter; return the
    ``GroupSolution``.

    *refcat* is a campfire reference catalog table (``RA``, ``DEC``, optional
    proper-motion columns). *config* is ``[<instrument>.align]``: the recipe
    (:data:`RECIPE_KEYS`), the detection settings (:data:`DETECT_KEYS`) and
    matching settings passed to the solver (``coarse_searchrad``,
    ``match_radius``, ``min_matched``, ``max_residual_arcsec``, ...).
    NIRCam's names for the fit geometry (``fine_fitgeom``,
    ``coarse_fitgeom``) are refused here.

    The returned solution lists every chip; its ``diagnostics`` give the fit
    used by each pool and the number of exposures in it.
    """
    from campfire_pipeline.imaging.align.solve import (
        DetectorInput, GroupSolution, solve_exposure_group,
    )
    from campfire_pipeline.imaging.refcat.motion import propagate_to_epoch

    cfg = {k: v for k, v in dict(config).items()
           if k not in FIELD_KEYS and not k.startswith('_')}
    detect_cfg = {k: cfg.pop(k) for k in DETECT_KEYS}
    borrowed = sorted(set(cfg) & {'relative', 'fine_fitgeom', 'coarse_fitgeom'})
    if borrowed:
        raise ValueError(
            f'{", ".join(borrowed)}: not a setting of the HST align step. Its '
            f'recipe is set with pool, fit, chip_fits and exposure_fits '
            f'(see hst/steps/align.py).')
    opt = {k: cfg.pop(k) for k in RECIPE_KEYS}
    if opt['pool'] not in ('visit', 'exposure'):
        raise ValueError(f"pool = {opt['pool']!r}: expected 'visit' or 'exposure'")
    if opt['fit'] not in ('auto', 'linear', 'rigid'):
        raise ValueError(
            f"fit = {opt['fit']!r}: expected 'auto', 'linear' or 'rigid'")

    # an exposure is the detector files of one rootname
    by_exposure, where = {}, {}
    for f in sorted(files):
        chip = open_detector(f)
        catalog = detect(chip, detect_cfg)
        by_exposure.setdefault(rootname_of(f), []).append(DetectorInput(
            detector=chip.key, wcs=original_wcs(f), wcsinfo=None,
            catalog=catalog))
        where[chip.key] = f
        log(f'align[{key}]: {chip.key} {len(catalog)} sources')
    exposures = sorted(by_exposure)
    mjd = open_detector(where[by_exposure[exposures[0]][0].detector]).mid_mjd
    if mjd is not None:
        refcat = propagate_to_epoch(refcat, mjd)

    # Which exposures are fitted to the reference catalog together. No pool
    # ever relies on the dither offsets in the headers: exposures share a pool
    # only after they have been fitted to each other, and an exposure that
    # could not be fitted to the others is fitted to the catalog on its own.
    rel = {e: '0' for e in exposures}
    pools = [[e] for e in exposures]
    if opt['pool'] == 'visit' and len(exposures) > 1:
        rel = _tie(by_exposure, key=key, min_matched=int(opt['tie_min_matched']),
                   solve=solve_exposure_group, config=cfg)
        pools = ([[e for e in exposures if rel[e] != '0']]
                 + [[e] for e in exposures if rel[e] == '0'])
        pools = [p for p in pools if p]

    rc = f' rc={refcat_hash}' if refcat_hash else ''
    solved, all_detectors, n_matched, first, fits_used = False, [], 0, None, []
    chip_marks = []

    def fit_pool(members, inputs, pool_key):
        dets = [d for e in members for d in inputs[e]]
        # the same chip in every exposure of the pool shares one fit
        groups = ({d.detector: d.detector.rsplit('_', 1)[1] for d in dets}
                  if len(members) > 1 else None)
        return _fit_pool(
            dets, refcat, key=pool_key, fit=opt['fit'],
            linear_max_error=float(opt['linear_max_error']),
            chip_fits=bool(opt['chip_fits']), exposure_fits=opt['exposure_fits'],
            groups=groups, solve=solve_exposure_group, config=cfg)

    for members in pools:
        together = len(members) > 1
        pool_key = key if together else f'{key}:{members[0]}'
        sol, used, lin_err = fit_pool(members, by_exposure, pool_key)
        carried = False
        if (together and sol.status == 'SOLVED'
                and (sol.diagnostics or {}).get('shared_fits')):
            # A chip was corrected in its own frame after the exposures were
            # tied; its rotation moves a source by a different amount in each
            # dither, so the tie is slightly off. Tie once more with the
            # corrected chips (the shared fits alone) and fit again from
            # there, as NIRCam does.
            fitted = {d.detector: d.wcs for d in sol.shared_detectors}
            corrected = {e: [dataclasses.replace(d, wcs=fitted[d.detector])
                             for d in by_exposure[e]] for e in members}
            again = _tie(corrected, key=key,
                         min_matched=int(opt['tie_min_matched']),
                         solve=solve_exposure_group, config=cfg)
            if all(t != '0' for t in again.values()):
                second = fit_pool(members, corrected, pool_key)
                if second[0].status == 'SOLVED':
                    sol, used, lin_err = second
                    carried = True
        # chip: 'x' some chip of this pool took a fit of its own in one
        # exposure, 'v' a fit shared by the visit only, '-' no chip fit.
        if any(getattr(d, 'own_fit', False) for d in sol.detectors):
            mark = 'x'
        elif carried or (sol.diagnostics or {}).get('shared_fits'):
            mark = 'v'
        else:
            mark = '-'
        chip_marks.append(mark)
        first = first or sol
        fits_used.append(used)
        all_detectors.extend(sol.detectors)
        summary = {e: [] for e in members}
        for d in sol.detectors:
            ok = sol.status == 'SOLVED' and d.aligned
            summary[rootname_of(where[d.detector])].append((ok, d))
        for e in members:
            if sol.status != 'SOLVED' or not all(ok for ok, _ in summary[e]):
                for d in by_exposure[e]:
                    _write_back(where[d.detector], None, cfp.NOT_ALIGNED)
                log(f'align[{key}]: {e} NOT_ALIGNED (WCS preserved)')
                continue
            solved = True
            res = max(d.residual_arcsec for _, d in summary[e])
            n = sum(d.n_matched for _, d in summary[e])
            n_matched += n
            value = (f'fit={used} pool={"visit" if together else "exposure"} '
                     f'chip={mark} res={res * 1000:.1f}mas n={n} '
                     f'rel={rel[e]}{rc}')
            for _, d in summary[e]:
                _write_back(where[d.detector], d.wcs, value)
            log(f'align[{key}]: {e} {value}')
    return GroupSolution(
        key=key, status='SOLVED' if solved else 'NOT_ALIGNED', shift=first.shift,
        rot_deg=first.rot_deg, rmse_arcsec=first.rmse_arcsec, n_matched=n_matched,
        detectors=all_detectors,
        diagnostics={'fit': fits_used, 'pools': [len(m) for m in pools],
                     'chip': chip_marks})


def align_visit_task(task, refcat=None, config=None, refcat_hash=None):
    """One dispatched ``(visit key, detector files)``. Returns
    ``(key, status, files)``."""
    key, files = task
    sol = align_visit(files, refcat, key=key, config=config,
                      refcat_hash=refcat_hash)
    return key, sol.status, files


def _linear_term_error(sol, detectors):
    """Expected error of a linear term fitted to this solution's matches, in
    mas per 100 arcsec, or ``inf`` when it cannot be estimated.

    For a slope fitted to N independent points with scatter s per axis over
    positions of spread d, the error is ``s / (sqrt(N) * d)``. N counts
    distinct reference sources (a source matched in four exposures carries the
    same catalog error four times). s is the scatter of the matches about a
    linear term (fitted here to the residuals with clipping, so that a real
    term is not counted as noise), and d is the spread of the matched sources
    along the direction in which they are most narrowly distributed.
    """
    catalogs = {d.detector: d.catalog for d in detectors}
    rows = []
    for d in sol.detectors:
        if d.matched is None or not d.aligned:
            continue
        m = np.asarray(d.matched, bool)
        cat = catalogs[d.detector]
        ra, dec = d.wcs.all_pix2world(np.asarray(cat['x'], float)[m],
                                      np.asarray(cat['y'], float)[m], 0)
        rows.append(np.column_stack([np.asarray(d.ref_ra, float)[m],
                                     np.asarray(d.ref_dec, float)[m], ra, dec]))
    if not rows:
        return float('inf')
    a = np.vstack(rows)
    sources = np.unique(a[:, :2], axis=0)
    if len(sources) < 6:
        return float('inf')
    cosd = np.cos(np.radians(sources[:, 1].mean()))
    xi = (a[:, 0] - sources[:, 0].mean()) * cosd * 3600.0
    eta = (a[:, 1] - sources[:, 1].mean()) * 3600.0
    design = np.column_stack([np.ones(len(a)), xi, eta])
    scatter = []
    for resid in ((a[:, 2] - a[:, 0]) * cosd * 3.6e6, (a[:, 3] - a[:, 1]) * 3.6e6):
        keep = np.ones(len(a), bool)
        for _ in range(4):
            coef, *_ = np.linalg.lstsq(design[keep], resid[keep], rcond=None)
            r = resid - design @ coef
            mad = 1.4826 * np.median(np.abs(r[keep] - np.median(r[keep])))
            keep = np.abs(r - np.median(r[keep])) <= 3 * max(mad, 1e-6)
        scatter.append(mad)
    sx = (sources[:, 0] - sources[:, 0].mean()) * cosd * 3600.0
    sy = (sources[:, 1] - sources[:, 1].mean()) * 3600.0
    spread = np.sqrt(max(np.linalg.eigvalsh(np.cov(np.vstack([sx, sy])))[0], 0.0))
    if not spread > 0:
        return float('inf')
    return float(np.mean(scatter) / (np.sqrt(len(sources)) * spread) * 100.0)


def _fit_pool(detectors, refcat, *, key, fit, linear_max_error, chip_fits,
              exposure_fits, groups, solve, config):
    """Fit one pool of chips to the reference catalog; return
    ``(solution, 'rigid' | 'linear', expected linear-term error)``.

    ``rigid`` is one shift and rotation for the pool. ``linear`` adds scale and
    skew (six numbers). With ``fit = 'auto'`` the rigid fit runs first and the
    linear fit replaces it when the matches can hold a linear term to
    ``linear_max_error`` (mas per 100 arcsec).

    With ``chip_fits`` each chip then gets a fit of its own: one for the pool,
    shared by that chip in every exposure (``groups``), and with
    ``exposure_fits`` a fit per chip and exposure on top, each accepted on the
    significance of its shift. A pool of one exposure has no ``groups``; its
    chip fits are simply its own.
    """
    if not chip_fits:
        chips = {'fine_fitgeom': 'none'}
    elif groups:
        chips = {'fine_groups': groups, 'fine_individual': bool(exposure_fits)}
    else:
        chips = {}
    if fit == 'linear':
        sol = solve(detectors, refcat, key=key, dva_repivot=False,
                    coarse_fitgeom='general', **chips, **config)
        return sol, 'linear', float('nan')
    if fit == 'rigid':
        sol = solve(detectors, refcat, key=key, dva_repivot=False,
                    coarse_fitgeom='rshift', **chips, **config)
        return sol, 'rigid', float('nan')
    # 'auto': can the matches hold a linear term? Judged on the pooled shift
    # and rotation alone. Chip fits would absorb part of a field-wide term chip
    # by chip and leave residuals that no single linear term describes.
    probe = solve(detectors, refcat, key=key, dva_repivot=False,
                  coarse_fitgeom='rshift', fine_fitgeom='none', **config)
    err = (_linear_term_error(probe, detectors) if probe.status == 'SOLVED'
           else float('inf'))
    if err <= linear_max_error:
        lin = solve(detectors, refcat, key=key, dva_repivot=False,
                    coarse_fitgeom='general', **chips, **config)
        if lin.status == 'SOLVED' and all(d.aligned for d in lin.detectors):
            log(f'align[{key}]: linear fit (a linear term can be held to '
                f'{err:.1f} mas per 100 arcsec; limit {linear_max_error:g})')
            return lin, 'linear', err
    sol = (solve(detectors, refcat, key=key, dva_repivot=False,
                 coarse_fitgeom='rshift', **chips, **config)
           if chip_fits and probe.status == 'SOLVED' else probe)
    if sol.status == 'SOLVED':
        log(f'align[{key}]: shift and rotation only (a linear term would be '
            f'uncertain by {err:.1f} mas per 100 arcsec; limit {linear_max_error:g})')
    return sol, 'rigid', err


def _tie(by_exposure, *, key, min_matched, solve, config):
    """Fit each exposure to the visit's richest one on their common sources, in
    place. The offsets between exposures are measured here, not read from the
    headers.

    ``by_exposure`` maps exposure -> its chips' ``DetectorInput``; the WCS of
    every exposure that solves is replaced by the corrected one. Returns
    exposure -> the
    ``rel=`` token for the step stamp: ``ref`` for the reference exposure, the
    number of matched sources for a fitted one, ``0`` for one that could not be
    fitted (the caller then fits it to the reference catalog on its own).
    """
    from astropy.table import Table

    reference = max(by_exposure,
                    key=lambda f: sum(len(d.catalog) for d in by_exposure[f]))
    ra, dec = [], []
    for d in by_exposure[reference]:
        r, c = d.wcs.all_pix2world(np.asarray(d.catalog['x'], float),
                                   np.asarray(d.catalog['y'], float), 0)
        ra.append(r)
        dec.append(c)
    relcat = Table({'RA': np.concatenate(ra), 'DEC': np.concatenate(dec)})

    # Always one shift and rotation per exposure, both chips together.
    cfg = {k: v for k, v in config.items() if k != 'min_matched'}
    token = {reference: 'ref'}
    for f, dets in by_exposure.items():
        if f == reference:
            continue
        name = os.path.basename(f)
        sol = solve(dets, relcat, key=f'{key}:rel', dva_repivot=False,
                    fine_fitgeom='none', min_matched=min_matched, **cfg)
        if sol.status != 'SOLVED' or not all(d.aligned for d in sol.detectors):
            token[f] = '0'
            log(f'align[{key}]: {name} could not be fitted to '
                f'{os.path.basename(reference)} (too few common sources); it is '
                f'fitted to the reference catalog on its own')
            continue
        fitted = {d.detector: d.wcs for d in sol.detectors}
        by_exposure[f] = [dataclasses.replace(d, wcs=fitted[d.detector])
                          for d in dets]
        token[f] = str(sol.n_matched)
        log(f'align[{key}]: {name} tied to {os.path.basename(reference)}: '
            f'shift ({sol.shift[0] * 1000:+.1f}, {sol.shift[1] * 1000:+.1f}) mas, '
            f'{sol.n_matched} sources, rms {sol.rmse_arcsec * 1000:.1f} mas')
    return token
