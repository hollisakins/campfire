"""superbg: subtract the super-background and flag warm pixels.

Ensemble step, one run per filter over every exposure of the field (see
``miri/superbg.py`` for what the template is and why). Per group of exposures
sharing a subarray:

1. read every exposure; one that already carries ``CFP_SBKG`` has its stored
   template (the ``SUPERBG`` extension) added back first, so a re-run always
   starts from the same frames whether or not it ran before. A user mask
   (``CFMASK``, from the exposure's ``.reg``) counts as ``DO_NOT_USE`` for
   everything below, so a masked artifact enters no donor's template; the
   DQ written back does not carry it (``masks.with_user_mask``);
2. build templates with no source mask (the median over dithers rejects most
   source flux), subtract, and detect sources on the result with the ``bkg``
   step's mask (``[miri.bkg.mask]`` with ``[miri.superbg.mask]``), both in each exposure and, with
   ``visit_masks``, in the mosaic of each visit (``miri/visitmask.py``),
   the two masks combined. Repeat ``mask_iterations`` times, each round's
   masks feeding the next round's templates;
3. build the final templates (two-scale for ``two_scale_filters``), subtract
   them, and flag warm pixels found in the stack of each visit's pool (in the
   holes of its templates: the isolated pixels of the stack with sources
   left in, ``superbg.isolated_pixels``).

Each exposure is rewritten with the template subtracted, the template kept as
the ``SUPERBG`` extension (the record, and what makes the step reversible),
and ``CFP_SBKG`` describing its pool. Holes of the template (pixels masked in
every donor, or where the donors are noisier than the exposure) are
interpolated at ``hole_fill`` pixels; with ``hole_fill = 0``, or where the
interpolation does not reach, pixels of the fitted regions with no template
are flagged ``DO_NOT_USE``, as are the warm pixels. Per visit, ``reference/miri/<field>/superbg/`` gets the pool's stack
template, its warm-pixel mask, the number of unmasked donors per pixel
(``COVERAGE``: where it is low the dithers did not fill in behind the sources)
and the list of pool members.

The pool is chosen on time and on background level, or with ``pool = "auto"``
by ``_auto_pools`` (``superbg.select_pools``), which tries other pools of
whole visits through the template and the ``bkg`` step and keeps one only if
its visit mosaic is measurably quieter and no less covered. The level is the median
of the frame the first time the step sees it, kept in the ``SBKGLEV`` keyword:
``bkg`` later subtracts it, so a re-run could not measure it again.

Because the template of an exposure depends on the other exposures of its
pool, adding exposures to a field changes the templates of the ones already
there. Each run records every visit's pool (``pools_<filter>.json`` beside
the reference files) and each exposure keeps its final source mask
(``SBKGMASK``); a later run in ``process`` rebuilds only the visits whose
pool changed (:func:`plan`), with the other exposures as donors, read back
through ``bkg`` (which keeps what it did) to the frames first seen.

A filter with fewer than ``min_exposures`` exposures gets no template: the
exposures are stamped ``CFP_SBKG = 'skipped: ...'`` and go on to ``bkg``.
"""

import hashlib
import json
import os

import numpy as np
from astropy.io import fits

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import atomic_save, log
from campfire_pipeline.miri import constants, masks, superbg


def _visit_of(rootname):
    """``jwPPPPPOOOVVV``: program, observation and visit."""
    return rootname[:13]


def _read(path):
    """SCI, ERR, DQ and the header facts of one exposure, as they were before
    this step last ran on it.

    The step stores what it did (``SUPERBG``: the template it subtracted,
    ``SBKGDQ``: the pixels it flagged), and both are undone here whenever they
    are present, whatever the ``CFP_SBKG`` stamp says: ``reset --from superbg``
    clears the stamp and leaves the data, and a re-run must start from the
    same frame as the first run. ``bkg``, which runs after, is undone first
    (:func:`miri.steps.bkg.undo`); an exposure it ran on without keeping what
    it subtracted (``reversible`` False) is read as it is.
    """
    from jwst.datamodels import dqflags
    from campfire_pipeline.miri.steps import bkg

    with fits.open(path, memmap=False) as h:
        hdr = h[0].header
        names = [x.name for x in h]
        reversible = bkg.reversible(hdr, names)
        before = bkg.undo(h) if reversible else None
        if before is not None:
            sci, err, dq, _ = before
        else:
            sci = h['SCI'].data.astype(np.float32)
            err = h['ERR'].data.astype(np.float32)
            dq = h['DQ'].data.astype(np.uint32)
        if 'SUPERBG' in h:
            sci = sci + h['SUPERBG'].data.astype(np.float32)
        if 'SBKGDQ' in h:
            dnu = np.uint32(dqflags.pixel['DO_NOT_USE'])
            dq = np.where(h['SBKGDQ'].data > 0, dq & ~dnu, dq)
        srcmask = h['SBKGMASK'].data > 0 if 'SBKGMASK' in h else None
        mjd = h['SCI'].header.get('MJD-AVG', hdr.get('EXPMID'))
    # fit_dq: what the templates, masks and pool choice use, with the user
    # mask (CFMASK) as DO_NOT_USE; dq: what is written back, without it
    return dict(sci=sci, err=err, dq=dq,
                fit_dq=masks.with_user_mask(path, dq), mjd=float(mjd),
                level=hdr.get('SBKGLEV'), bkg_done='CFP_BKG' in hdr,
                reversible=reversible, srcmask=srcmask,
                subarray=str(hdr.get('SUBARRAY', 'FULL')).upper())


# The stamps of the steps before this one: an exposure whose stamps changed
# (remade from its uncal, a new user mask) has a new frame.
_INPUT_KEYS = ('CFP_DET1', 'CFP_IMG2', 'CFP_EDGE', 'CFP_MASK')


def _facts(path):
    """What the plan of a re-run needs, from the headers only."""
    with fits.open(path, memmap=False, lazy_load_hdus=True) as h:
        hdr = h[0].header
        mjd = h['SCI'].header.get('MJD-AVG', hdr.get('EXPMID'))
        names = [x.name for x in h]
    sig = '|'.join(str(hdr.get(k)) for k in _INPUT_KEYS)
    return dict(
        subarray=str(hdr.get('SUBARRAY', 'FULL')).upper(), mjd=float(mjd),
        length=f"{hdr.get('READPATT')} {hdr.get('NGROUPS')}",
        level=hdr.get('SBKGLEV'), stamped='CFP_SBKG' in hdr,
        stamp=str(hdr.get('CFP_SBKG', '')),
        stored='SBKGMASK' in names and str(hdr.get('CFP_SBKG', '')
                                            ).startswith('pool='),
        sig=hashlib.sha1(sig.encode()).hexdigest()[:16])


def _source_mask(args):
    """Worker: the tiered source mask of one residual frame."""
    resid, err, good, filt, mask_cfg = args
    sb, _ = masks.mask_builder(filt, mask_cfg)
    dq = np.where(good, 0, 1).astype(np.uint32)
    frame = np.where(good, resid, 0.0).astype(np.float32)
    mask, _ = sb.mask_from_arrays(frame, err, dq)
    return mask


def filter_config(step_config, filt):
    """``[miri.superbg]`` with ``[miri.superbg.by_filter.<filt>]`` applied."""
    by_filter = {str(k).lower(): v for k, v in
                 (step_config.get('by_filter') or {}).items()}
    cfg = {k: v for k, v in step_config.items() if k != 'by_filter'}
    cfg.update(by_filter.get(filt.lower(), {}))
    return cfg


def max_days_of(cfg):
    """``max_days`` in days; 0 or absent-as-zero means no limit (inf)."""
    value = float(cfg.get('max_days', 5.0))
    return value if value > 0 else float('inf')


def _time_pools(mjd, visit, levels, cfg, auxiliary):
    """The pools of :func:`superbg.visit_pools` on the step's settings."""
    tol = cfg.get('level_tolerance')
    return superbg.visit_pools(
        mjd, visit, levels, max_days=max_days_of(cfg),
        level_tolerance=float(tol) if tol else None,
        max_pool=int(cfg.get('max_pool', 48)),
        min_pool=int(cfg.get('min_pool', 12)), auxiliary=auxiliary)[0]


def _build(sci, usable, mjd, visit, cfg, two_scale, levels=None,
           auxiliary=None, region=None, pools=None, match=True,
           targets=None, lengths=None):
    tol = cfg.get('level_tolerance')
    noise = cfg.get('hole_noise', 1.0)
    return superbg.build_templates(
        sci, usable, mjd, visit,
        max_days=max_days_of(cfg),
        level_tolerance=float(tol) if tol else None,
        max_pool=int(cfg.get('max_pool', 48)),
        min_pool=int(cfg.get('min_pool', 12)),
        two_scale=two_scale,
        highpass_size=int(cfg.get('two_scale_highpass', 25)),
        levels=levels, auxiliary=auxiliary,
        hole_fill=float(cfg.get('hole_fill', 0)),
        hole_noise=float(noise) if noise else None, region=region,
        pools=pools,
        donor_match=int(cfg.get('donor_match', 0)) if match else 0,
        fill_pool=int(cfg.get('fill_pool', 0)) if match else 0,
        targets=targets, lengths=lengths,
        length_match=float(cfg.get('length_match', 0)))


def _bkg_frame(args):
    """Worker: one exposure after a candidate template and the background
    step (:func:`miri.steps.bkg.reduce_frame`), and its inverse-variance
    weights (0 off the fitted pixels); None when the step cannot fit the
    frame (photutils finds no box with enough unmasked pixels), which
    disqualifies the candidate."""
    frame, err, dq, path, filt, subarray, bkg_cfg = args
    from campfire_pipeline.miri.steps.bkg import reduce_frame
    from campfire_pipeline.miri.steps.bkg import variance_before
    with fits.open(path, memmap=False) as h:
        var = variance_before(h)
    try:
        corr, _, good, factor, _ = reduce_frame(frame, err, dq, var, filt,
                                                subarray, bkg_cfg)
    except ValueError:
        return None
    out = frame - corr
    ok = good & np.isfinite(out) & np.isfinite(err) & (err > 0)
    w = np.where(ok, 1.0 / (factor * np.where(ok, err, 1.0) ** 2), 0.0)
    return np.where(ok, out, 0.0).astype(np.float32), w.astype(np.float32)


def _warm(z, z_all, members, region, covered, nsig):
    """The stack template of a pool (``members`` of the masked stack ``z``)
    and its warm pixels. In the holes of the visit's templates (``region``
    outside ``covered``, the pixels every own exposure's template covers) the
    masked stack is blind: there the warm pixels are the isolated ones of the
    stack with sources left in (``z_all``)."""
    stack = superbg.stack_template(z, members)
    w = superbg.warm_pixels(stack, region, nsig)
    hole = region & ~covered
    if hole.any():
        w |= hole & superbg.isolated_pixels(
            superbg.stack_template(z_all, members), region, nsig)
    return stack, w


def _auto_pools(sci, usable, mjd, visit, cfg, filt, levels, auxiliary,
                n_processes, geometry, region, err, dq, paths, bkg_config,
                subarray, good, two_scale=False, targets=None, lengths=None):
    """Pools chosen by :func:`superbg.select_pools` on the final masks, each
    checked by the aperture depth of its visit's mosaic after the template
    and the background step, and logged against the time pools. The
    templates are the ones the step builds, with the visit term where
    ``two_scale`` (scored without it, F2100W/F2550W own-visit pools predicted
    0.75-0.94 of the time pool's scatter and measured 1.32-1.44 on SMILES).
    The frames carry the step's own flags (its warm pixels and unfilled
    holes): without them, on Abell 2744 F560W the check predicted 0.93-0.96
    where the written products measured 0.73-0.80, and 0.96 where they
    measured 1.05 (F1130W). A pool that leaves more of the visit's mosaic
    uncovered than the time pool (beyond one aperture) is not used: its own
    visit's exposures at one pointing left the bright sources of Abell 2744
    F560W jw04530001001 without a template in every exposure (3% of the
    visit), which the apertures, all on background, did not see. The
    background step runs in ``n_processes`` workers, the only ones.
    ``targets`` (visits; None: all) limits the search to those visits."""
    from concurrent.futures import ThreadPoolExecutor
    from campfire_pipeline.common.parallel import dispatch
    from campfire_pipeline.miri import visitmask
    z, _ = superbg.zero_median_stack(sci, usable)
    tol = cfg.get('level_tolerance')
    noise = cfg.get('hole_noise', 1.0)
    lev = (np.full(len(z), np.nan) if levels is None
           else np.asarray(levels, float))
    ref = _time_pools(mjd, visit, lev, cfg, auxiliary)
    hole_fill = float(cfg.get('hole_fill', 0))
    hole_noise = float(noise) if noise else None
    sigma = superbg.frame_noise(z) if hole_fill and hole_noise else None
    vis = np.asarray(visit)
    use = np.isfinite(z)
    z_all, _ = superbg.zero_median_stack(sci, good)
    fit_region = good.any(axis=0)
    nsig = float(cfg.get('warm_nsigma', 5.0))
    from jwst.datamodels import dqflags
    dnu = np.uint32(dqflags.pixel["DO_NOT_USE"])
    highpass = int(cfg.get('two_scale_highpass', 25))
    min_pool = int(cfg.get('min_pool', 12))
    nproc = max(1, int(n_processes))
    aperture_px = int(visitmask._aperture().sum())

    match = int(cfg.get('donor_match', 0))
    length_match = float(cfg.get('length_match', 0))

    def frames_of(pair):
        target, pool = pair
        own = np.nonzero(vis == target)[0]
        ts, ok, covs, fills = [], [], [], []
        pool = np.asarray(pool)
        if match:
            zp, sp = superbg.matched_stack(z, pool, match), (
                None if sigma is None else sigma[pool])
        for i in own:
            if match:
                k = int(np.nonzero(pool == i)[0][0])
                t, cov, filled = superbg.exposure_template(
                    zp, k, np.arange(len(pool)), sigma=sp,
                    hole_fill=hole_fill, hole_noise=hole_noise,
                    region=region)
            else:
                t, cov, filled = superbg.exposure_template(
                    z, i, pool, sigma=sigma, hole_fill=hole_fill,
                    hole_noise=hole_noise, region=region)
            if length_match and lengths is not None:
                term = superbg.length_term(z, i, pool, lengths, t, cov,
                                           length_match, match)
                if term is not None:
                    t = t + np.where(cov | filled, term, 0.0)
            ts.append(t)
            ok.append(use[i] & cov)
            covs.append(cov)
            fills.append(filled)
        _, warm = _warm(z, z_all, pool, fit_region,
                        np.all(covs, axis=0), nsig)
        if two_scale and len(own) > 1 and superbg.two_scale_allowed(
                pool, own[0], min_pool):
            resid, ok = z[own] - np.array(ts), np.array(ok)
            ts = [t + superbg.two_scale_term(
                      resid, ok, np.delete(np.arange(len(own)), k), highpass)
                  for k, t in enumerate(ts)]
        flags = [(fit_region & ~c & ~f) | warm for c, f in zip(covs, fills)]
        return [(sci[i] - t, err[i],
                 dq[i] | np.where(fl, dnu, np.uint32(0)), paths[i], filt,
                 subarray, bkg_config) for i, t, fl in zip(own, ts, flags)]

    ref_lost = {}

    def lost_pixels(target, ts):
        # visit-mosaic pixels the exposures cover before this step that no
        # exposure covers once a pool's flags (holes, warm pixels) are set
        own = np.nonzero(vis == target)[0]
        pm, shape = geometry['pixmap'][own], geometry['shape'][target]
        zero = np.zeros((len(own),) + dq.shape[1:], np.float32)
        before = visitmask._mosaic(zero, ((dq[own] & dnu) == 0).astype(
            np.float32), pm, shape)[1] > 0
        after = visitmask._mosaic(zero, np.array(
            [(t[2] & dnu) == 0 for t in ts], np.float32), pm, shape)[1] > 0
        return int((before & ~after).sum())

    def check(pairs):
        grids, scores = {}, []
        # a chunk of pairs at a time: templates in threads, the background
        # step in the step's own workers, then one mosaic per pair
        start = 0
        while start < len(pairs):
            chunk, n = [], 0
            while start < len(pairs) and n < 2 * nproc:
                chunk.append(pairs[start])
                n += int((vis == pairs[start][0]).sum())
                start += 1
            with ThreadPoolExecutor(nproc) as ex:
                tasks = list(ex.map(frames_of, chunk))
            done = dispatch(_bkg_frame, [t for ts in tasks for t in ts],
                            n_processes=nproc)
            k = 0
            for (target, _pool), ts in zip(chunk, tasks):
                res, k = done[k:k + len(ts)], k + len(ts)
                own = np.nonzero(vis == target)[0]
                pm, shape = geometry['pixmap'][own], geometry['shape'][target]
                if any(r is None for r in res):
                    scores.append(np.nan)
                    continue
                # a pool may not uncover what the time pool covers: holes
                # sit on the sources, where the apertures are not
                if target not in ref_lost:
                    ref_lost[target] = lost_pixels(
                        target, frames_of((target, ref[target])))
                lost = lost_pixels(target, ts)
                if lost > ref_lost[target] + aperture_px:
                    log(f"  superbg {filt}: {target} pool of {len(_pool)} "
                        f"leaves {lost} px of the visit uncovered (time "
                        f"pool {ref_lost[target]}); not used")
                    scores.append(np.nan)
                    continue
                if target not in grids:
                    grids[target] = visitmask.aperture_grid(use[own], pm,
                                                            shape)
                w = np.array([r[1] for r in res])
                scores.append(visitmask.aperture_sums(
                    np.array([r[0] for r in res]), w > 0, pm, shape,
                    grids[target], weights=w))
        return scores

    pools, info = superbg.select_pools(
        z, visit, mjd, tol=float(cfg.get('auto_tol', 0.001)),
        max_pool=int(cfg.get('auto_max_pool', 96)),
        margin=float(cfg.get('auto_margin', 0.02)),
        confidence=float(cfg.get('auto_confidence', 0.975)),
        n_threads=nproc, reference=ref, check=check, targets=targets)
    for v, d in info.items():
        if d['visits'] is None:
            log(f"  superbg {filt}: {v} could not be scored; time pool "
                f"of {len(pools[v])}")
            continue
        added = [w for w in d['visits'] if w != v]
        kept = d['kept'] + (', not sure at the confidence'
                            if d.get('sure') is False else '')
        log(f"  superbg {filt}: {v} pool of {len(pools[v])} ({kept}; "
            f"best of {d['tried'] - 1} checked: {d['best']:.3f} of the time "
            f"pool's ({len(ref[v])}) aperture scatter): "
            f"{' '.join(added) or '-'}")
    return pools


def reduce_group(sci, err, good, mjd, visit, filt, cfg, mask_cfg,
                 n_processes=1, levels=None, auxiliary=None, region=None,
                 geometry=None, user_mask=None, dq=None, paths=None,
                 bkg_config=None, subarray='FULL', targets=None,
                 fixed_mask=None, lengths=None):
    """Templates, source masks and warm pixels for one stack of exposures.

    ``good`` is the fit-eligible pixels of each frame, ``levels`` the
    background level of each (NaN where unknown; None: no level limit),
    ``region`` the fitted regions of the detector (holes of the template are
    interpolated inside it only), ``geometry`` the pixel maps of
    :func:`visitmask.geometry`: with it, each mask pass adds the detections
    on per-visit mosaics to the per-exposure ones (None: per exposure only),
    ``user_mask`` a bool stack masked in every pass on top of the detections
    (:func:`masks.reproject_sky_mask` of ``mask_file``). ``pool = "auto"``
    also needs ``geometry``, ``dq``, ``paths`` (the files, for their variance
    arrays) and ``bkg_config`` (``[miri.bkg]``), to run the background step on
    the candidate pools.
    ``targets`` (bool per exposure, whole visits; None: all) limits the work
    to those exposures: the others are donors whose source mask is fixed
    (``fixed_mask``, a bool stack), and they get no template, mask or warm
    pixels of their own.
    ``lengths`` (a label per exposure) is used with ``length_match``.
    Returns the dict of :func:`superbg.build_templates` plus ``srcmask`` (the
    final source masks), ``warm`` (bool image per exposure, its visit's) and
    ``stacks`` (``{visit: (stack template, warm mask, member indices,
    coverage)}``, the coverage being the unmasked members per pixel).
    """
    from campfire_pipeline.common.parallel import dispatch

    two_scale = filt.lower() in [f.lower() for f in
                                 cfg.get('two_scale_filters', [])]
    extra = (np.zeros(sci.shape, bool) if user_mask is None
             else np.asarray(user_mask, bool))
    srcmask = extra.copy()
    want = (np.ones(len(sci), bool) if targets is None
            else np.asarray(targets, bool))
    if targets is not None:
        srcmask[~want] = np.asarray(fixed_mask, bool)[~want]
    todo = np.nonzero(want)[0]
    sel = good & want[:, None, None]
    for it in range(int(cfg.get('mask_iterations', 2))):
        # plain templates for the masks: with donor_match here, the mask of
        # a bright source at the top of the Lyot field grew to cover the
        # whole edge in every exposure of Abell 2744 F1500W jw06743001001
        # (100% of it against 62%), leaving that edge to another visit's
        # donors, whose roll-off there is twice as deep
        out = _build(sci, good & ~srcmask, mjd, visit, cfg, two_scale=False,
                     levels=levels, auxiliary=auxiliary, region=region,
                     match=False, targets=targets, lengths=lengths)
        tasks = {}
        for i in todo:
            resid = sci[i] - out['template'][i] - out['levels'][i]
            ok = good[i] & (out['cover'][i] | out['filled'][i])
            r = superbg.remove_row_column_medians(
                np.where(ok, resid, 0.0), ok & ~srcmask[i])
            tasks[i] = (r, err[i], ok, filt, mask_cfg)
        del out
        srcmask[todo] = np.array(dispatch(_source_mask, list(tasks.values()),
                                          n_processes=n_processes))
        msg = f"{srcmask[sel].mean():.1%} of good pixels masked"
        if geometry is not None and cfg.get('visit_masks', True):
            from campfire_pipeline.miri import visitmask
            vis = np.asarray(visit)
            groups = [v for v in dict.fromkeys(vis.tolist())
                      if want[vis == v].all()]
            vmask_cfg = dict(mask_cfg, **(cfg.get('visit_mask') or {}))
            vtasks = []
            for v in groups:
                idx = np.nonzero(vis == v)[0]
                vtasks.append((np.array([tasks[i][0] for i in idx]),
                               np.array([tasks[i][2] for i in idx]),
                               err[idx], geometry['pixmap'][idx],
                               geometry['shape'][v], filt, vmask_cfg))
            exposure_only = srcmask.copy()
            for v, vm in zip(groups, dispatch(visitmask.visit_mask, vtasks,
                                              n_processes=n_processes)):
                srcmask[vis == v] |= vm
            msg = (f"{exposure_only[sel].mean():.1%} of good pixels masked "
                   f"per exposure, {srcmask[sel].mean():.1%} with the visit "
                   f"mosaics")
        if user_mask is not None:
            srcmask[todo] |= extra[todo]
            msg += f", {srcmask[sel].mean():.1%} with the mask file"
        log(f"  superbg {filt}: mask pass {it + 1}, {msg}")

    usable = good & ~srcmask
    pools = None
    if str(cfg.get('pool', 'time')).lower() == 'auto':
        if geometry is None or dq is None or paths is None \
                or bkg_config is None:
            raise ValueError("superbg: pool = 'auto' needs geometry, dq, "
                             "paths and bkg_config")
        pools = _auto_pools(sci, usable, mjd, visit, cfg, filt, levels,
                            auxiliary, n_processes, geometry, region, err,
                            dq, paths, bkg_config, subarray, good,
                            two_scale=two_scale,
                            targets=None if targets is None else set(
                                np.asarray(visit)[want].tolist()),
                            lengths=lengths)
    elif str(cfg.get('pool', 'time')).lower() != 'time':
        raise ValueError(f"superbg: pool = {cfg['pool']!r}; "
                         f"expected 'time' or 'auto'")
    out = _build(sci, usable, mjd, visit, cfg, two_scale=two_scale,
                 levels=levels, auxiliary=auxiliary, region=region,
                 pools=pools, targets=targets, lengths=lengths)
    out['pool_mode'] = 'auto' if pools is not None else 'time'

    # Warm pixels and the record of each visit's pool, from its stack.
    z, _ = superbg.zero_median_stack(sci, usable)
    region = good.any(axis=0)
    nsig = float(cfg.get('warm_nsigma', 5.0))
    stacks = {}
    warm = np.zeros(sci.shape, bool)
    visit = np.asarray(visit)
    z_all, _ = superbg.zero_median_stack(sci, good)
    for v, members in out['pools'].items():
        if not want[visit == v].any():
            continue
        stack, w = _warm(z, z_all, members, region,
                         out['cover'][visit == v].all(axis=0), nsig)
        coverage = np.isfinite(z[members]).sum(axis=0).astype(np.uint16)
        stacks[v] = [stack, w, members, coverage]
        warm[visit == v] = w
    out.update(srcmask=srcmask, warm=warm, stacks=stacks)
    return out


def _write_reference(field, filt, subarray, visit, stack, warm, coverage,
                     names, mjd, levels, short, cfg, auxiliary=None):
    tag = '' if subarray == 'FULL' else f'_{subarray.lower()}'
    path = os.path.join(field.superbg_dir,
                        f'superbg_{filt}{tag}_{visit}.fits')
    hdr = fits.Header()
    hdr['FILTER'] = filt.upper()
    hdr['SUBARRAY'] = subarray
    hdr['VISIT'] = (str(visit), 'visit this pool was chosen for')
    hdr['NEXP'] = (len(names), 'exposures in the pool')
    if auxiliary is None:
        auxiliary = np.zeros(len(names), bool)
    hdr['NAUX'] = (int(np.sum(auxiliary)), 'of them auxiliary exposures')
    hdr['SHORT'] = (bool(short), 'pool filled from outside the limits')
    hdr['NWARM'] = (int(warm.sum()), 'warm pixels flagged')
    members = fits.BinTableHDU.from_columns([
        fits.Column(name='rootname', format='40A', array=np.array(names)),
        fits.Column(name='mjd', format='D', array=np.asarray(mjd, float)),
        fits.Column(name='level', format='E',
                    array=np.asarray(levels, np.float32)),
        fits.Column(name='auxiliary', format='L',
                    array=np.asarray(auxiliary, bool)),
    ], name='MEMBERS')
    hdul = fits.HDUList([
        fits.PrimaryHDU(header=hdr),
        fits.ImageHDU(np.nan_to_num(stack).astype(np.float32),
                      name='TEMPLATE'),
        fits.ImageHDU(warm.astype(np.uint8), name='WARM'),
        fits.ImageHDU(coverage, name='COVERAGE'),
        members,
    ])
    hdul[0].header['CONFIG'] = (json.dumps(
        {k: cfg[k] for k in sorted(cfg) if not isinstance(cfg[k], dict)}
    )[:60], 'superbg config (truncated)')
    atomic_save(hdul, path)
    return path


class _Rows:
    """Pixel maps of some exposures, indexed like the whole stack's."""

    def __init__(self, rows):
        self.rows = rows

    def __getitem__(self, idx):
        return np.array([self.rows[int(i)] for i in np.atleast_1d(idx)])


def _record_path(field, filt, subarray):
    tag = '' if subarray == 'FULL' else f'_{subarray.lower()}'
    return os.path.join(field.superbg_dir, f'pools_{filt}{tag}.json')


def _load_record(path):
    try:
        with open(path) as f:
            rec = json.load(f)
    except (OSError, ValueError):
        return None
    return rec if rec.get('version') == 1 else None


def _save_record(path, rec):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(rec, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def mask_files(field, cfg):
    """The paths of ``mask_file``: one name or a list, each relative to the
    field's ``mask_dir`` (or absolute) and possibly a glob, such as the
    tiles ``cfpipe miri srcmask`` writes. A name that finds nothing is an
    error."""
    import glob
    entry = cfg.get('mask_file') or []
    out = []
    for name in ([entry] if isinstance(entry, str) else list(entry)):
        path = os.path.join(field.mask_dir, name)
        found = sorted(glob.glob(path))
        if not found:
            raise FileNotFoundError(
                f"superbg: mask_file {name!r} not found (looked for {path})")
        out += [f for f in found if f not in out]
    return out


def _mask_identity(paths):
    """What says a mask file changed: its path, size and time."""
    return sorted([p, os.stat(p).st_size, os.stat(p).st_mtime_ns]
                  for p in paths) or None


def _bits_hash(mask):
    return hashlib.sha1(np.packbits(np.asarray(mask, bool)).tobytes()
                        ).hexdigest()[:16]


def plan(names, visit, sig, mf, stored, time_pools, record, config_hash):
    """The visits a re-run must rebuild, or None when it must rebuild all.

    An exposure has changed when it is new, its frame or user mask changed
    (``sig``: its earlier steps' stamps), its share of the mask file changed
    (``mf``), or it has no stored source mask (``stored``). A visit is
    rebuilt when one of its own exposures changed, its pool holds one that
    changed or left the filter, or its pool by time (``time_pools``, visit ->
    rootnames) is not the one recorded (an exposure arrived nearby). A visit
    whose template took pixels from every other visit (``fill_pool``,
    recorded as ``fill``) is rebuilt whenever any visit is: the rebuilt ones'
    new masks change that median too. The other visits' exposures are donors
    only, with the source masks they keep, so all of them must have one; with
    no ``record`` of the last run, or one made under another config
    (``config_hash``), every visit is rebuilt.
    """
    if record is None or record.get('config') != config_hash:
        return None
    seen = record['exposures']
    changed = {n for n, s_, m, ok in zip(names, sig, mf, stored)
               if not ok or n not in seen or seen[n]['sig'] != s_
               or seen[n]['mf'] != m}
    gone = set(seen) - set(names)
    visit = np.asarray(visit)
    targets = set()
    for v in dict.fromkeys(visit.tolist()):
        rec = record['visits'].get(v)
        own = {n for n, w in zip(names, visit) if w == v}
        if (rec is None or own & changed
                or set(rec['pool']) & (changed | gone)
                or set(rec['time_pool']) != set(time_pools[v])):
            targets.add(v)
    if targets:
        targets |= {v for v in dict.fromkeys(visit.tolist())
                    if record['visits'].get(v, {}).get('fill')}
    if any(not ok for ok, w in zip(stored, visit) if w not in targets):
        return None
    return targets


def run_superbg(exposure_files, field, filt, step_config, mask_config,
                n_processes=1, auxiliary=(), bkg_config=None, hold=(),
                partial=False):
    """Run the step on every exposure of one filter. Returns the paths
    written.

    ``hold`` names members of ``exposure_files`` that are donors like any
    other (read as they were before the step first ran on them) and are not
    written: exposures left under another config, whose later steps already
    ran on the frame this step made (``nircam.orchestrate._held_exposures``).

    ``auxiliary`` names the members of ``exposure_files`` that are not the
    field's own. They are treated like any other exposure (masked, given a
    template, written), since a donor must have its sources masked; only the
    reference files and the short-pool warning are kept to the field's visits.
    ``bkg_config`` (``[miri.bkg]``) is needed by ``pool = "auto"``.

    With ``partial``, only the visits whose pool changed since the last run
    are rebuilt (:func:`plan`, on the ``pools_<filter>.json`` record of the
    last run in the field's superbg directory); the others' exposures are
    donors, read back to the frame the step first saw, with the source masks
    they keep (``SBKGMASK``). Their own masks are not searched again, so a
    rebuilt template can differ a little from a full run's. A filter whose
    exposures all carry the step but has no record (made before it was kept)
    is left as it is.

    A written exposure ``bkg`` had run on is written as it was before
    ``bkg``, without its ``CFP_BKG`` and ``CFP_PREV``: those steps run again.
    """
    from jwst.datamodels import dqflags

    cfg = filter_config(step_config, filt)
    min_exposures = int(cfg.get('min_exposures', 4))
    facts = {p: _facts(p) for p in exposure_files}
    auxiliary = set(auxiliary)
    hold = set(hold)
    written = []
    config_hash = cfp.config_hashes().get('CFP_SBKG')
    mpaths = mask_files(field, cfg)
    mask_id = _mask_identity(mpaths)
    for subarray in sorted({d['subarray'] for d in facts.values()}):
        paths = [p for p in exposure_files if facts[p]['subarray'] == subarray]
        names = [os.path.basename(p).removesuffix('.fits') for p in paths]
        if len(paths) < min_exposures:
            skipped = f'skipped: {len(paths)} exposures'
            if partial and all(facts[p]['stamp'] == skipped for p in paths):
                continue
            log(f"superbg {filt} {subarray}: {len(paths)} exposure(s), fewer "
                f"than min_exposures={min_exposures}; no template")
            for p in paths:
                if p in hold:
                    continue
                # a frame an earlier run gave a template goes back to the
                # one first seen (bkg undone too: it runs again)
                d = _read(p) if _needs_restore(p) else None
                with fits.open(p, memmap=False) as h:
                    if d is not None:
                        _undo_bkg_arrays(h)
                        h['SCI'].data = d['sci']
                        h['DQ'].data = d['dq']
                        for name in ('SUPERBG', 'SBKGDQ'):
                            if name in h:
                                h[name].data = np.zeros_like(h[name].data)
                    atomic_save(h, p, header_updates=cfp.format(
                        keyset=cfp.MIRI, CFP_SBKG=skipped))
                written.append(p)
            continue

        mjd = np.array([facts[p]['mjd'] for p in paths])
        visit = np.array([_visit_of(n) for n in names])
        is_aux = np.array([p in auxiliary for p in paths])
        rpath = _record_path(field, filt, subarray)
        record = _load_record(rpath)
        # the mask file's share of each exposure: recorded while the file
        # is the same, else reprojected
        user_mask, mf = None, [''] * len(paths)
        if mpaths:
            if (record is not None and record.get('mask_file') == mask_id
                    and all(n in record['exposures'] for n in names)):
                mf = [record['exposures'][n]['mf'] for n in names]
            else:
                user_mask = masks.reproject_sky_mask(mpaths, paths)
                mf = [_bits_hash(m) for m in user_mask]
        known = np.array([np.nan if facts[p]['level'] is None
                          else float(facts[p]['level']) for p in paths])
        targets = None
        if partial:
            if record is None and all(facts[p]['stamped'] for p in paths):
                log(f"superbg {filt} {subarray}: every exposure carries "
                    f"CFP_SBKG and the last run left no record of its pools "
                    f"({os.path.basename(rpath)}); nothing to rebuild")
                continue
            tp = _time_pools(mjd, visit, known, cfg, is_aux)
            targets = plan(names, visit, [facts[p]['sig'] for p in paths],
                           mf, [facts[p]['stored'] for p in paths],
                           {v: [names[i] for i in tp[v]] for v in tp},
                           record, config_hash)
            if targets is not None and not targets:
                log(f"superbg {filt} {subarray}: no pool changed; skipping")
                continue
        want = (np.ones(len(paths), bool) if targets is None
                else np.isin(visit, sorted(targets)))
        if targets is not None:
            log(f"superbg {filt} {subarray}: rebuilding {len(targets)} of "
                f"{len(set(visit))} visits ({int(want.sum())} exposures); "
                f"the others are donors with their kept masks")

        data = {p: _read(p) for p in paths}
        sci = np.array([data[p]['sci'] for p in paths])
        err = np.array([data[p]['err'] for p in paths])
        dqs = [data[p]['dq'] for p in paths]
        fit_dqs = np.array([data[p]['fit_dq'] for p in paths])
        region = constants.region_mask(sci.shape[1:], subarray)
        good = np.array([masks.good_pixels(s, d, region)
                         for s, d in zip(sci, fit_dqs)])
        n_user = sum(int(((f != d) & region).any()) for f, d in
                     zip(fit_dqs, dqs))
        if n_user:
            log(f"superbg {filt} {subarray}: user masks (CFMASK) on {n_user} "
                f"exposure(s)")
        log(f"superbg {filt} {subarray}: {len(paths)} exposures, "
            f"{len(set(visit))} visits"
            + (f" ({int(is_aux.sum())} auxiliary exposures in "
               f"{len(set(visit[is_aux]))} visits)" if is_aux.any() else ''))

        # The level: kept from the first run, else measured now, unless bkg
        # has subtracted it and cannot be undone (then it is unknown and sets
        # no limit).
        measured = superbg.zero_median_stack(sci, good)[1]
        levels = np.array([
            float(data[p]['level']) if data[p]['level'] is not None
            else (np.nan if data[p]['bkg_done'] and not data[p]['reversible']
                  else float(measured[i]))
            for i, p in enumerate(paths)])
        if np.isnan(levels).any():
            log(f"superbg {filt} {subarray}: the background level of "
                f"{int(np.isnan(levels).sum())} exposure(s) is not known "
                f"(bkg ran before SBKGLEV was recorded); no level limit "
                f"applies to them")

        geometry = None
        if (cfg.get('visit_masks', True)
                or str(cfg.get('pool', 'time')).lower() == 'auto'):
            from campfire_pipeline.miri import visitmask
            idx = np.nonzero(want)[0]
            geometry = visitmask.geometry([paths[i] for i in idx], visit[idx])
            if targets is not None:
                geometry['pixmap'] = _Rows(dict(zip(idx.tolist(),
                                                    geometry['pixmap'])))
        if mpaths:
            if user_mask is None:
                user_mask = np.zeros(sci.shape, bool)
                user_mask[want] = masks.reproject_sky_mask(
                    mpaths, [p for p, w in zip(paths, want) if w])
            log(f"superbg {filt} {subarray}: mask file(s) "
                f"{', '.join(mpaths)} mask "
                f"{user_mask[good & want[:, None, None]].mean():.1%} of good "
                f"pixels")
        fixed = None
        if targets is not None:
            fixed = np.array([data[p]['srcmask'] if not w
                              else np.zeros(sci.shape[1:], bool)
                              for p, w in zip(paths, want)])
        out = reduce_group(sci, err, good, mjd, visit, filt, cfg, mask_config,
                           n_processes=n_processes, levels=levels,
                           auxiliary=is_aux, region=region, geometry=geometry,
                           user_mask=user_mask, dq=fit_dqs, paths=paths,
                           bkg_config=bkg_config, subarray=subarray,
                           targets=None if targets is None else want,
                           fixed_mask=fixed,
                           lengths=[facts[p]['length'] for p in paths])

        max_days = max_days_of(cfg)
        min_pool = int(cfg.get('min_pool', 12))
        own_stacks = {v: s for v, s in out['stacks'].items()
                      if not is_aux[visit == v].all()}
        for v, (stack, warm, members, coverage) in own_stacks.items():
            is_short = bool(out['short'][visit == v].any())
            _write_reference(field, filt, subarray, v, stack, warm, coverage,
                             [names[i] for i in members], mjd[members],
                             levels[members], is_short, cfg,
                             auxiliary=is_aux[members])
            if is_short:
                from astropy.time import Time
                t = mjd[visit == v].mean()
                when = Time(t, format='mjd').strftime('%Y-%m-%d')
                if np.isfinite(max_days):
                    within = f" within {max_days:g} d"
                    wanted = f"taken within {max_days:g} d of {when}"
                else:
                    within = ""
                    wanted = "taken at any time"
                log(f"WARNING superbg {filt}: visit {v} has fewer than "
                    f"min_pool={min_pool} exposures{within}"
                    f"{' (and the level tolerance)' if cfg.get('level_tolerance') else ''}"
                    f"; its template uses the "
                    f"nearest {len(members)}, up to "
                    f"{np.abs(mjd[members] - t).max():.1f} d away. Other "
                    f"MIRI {filt.upper()} imaging {wanted} "
                    f"(auxiliary exposures) would give it a matched one.")
        if own_stacks:
            sizes = [len(v[2]) for v in own_stacks.values()]
            n_aux = [int(is_aux[v[2]].sum()) for v in own_stacks.values()]
            mine = want & ~is_aux
            log(f"superbg {filt} {subarray}: {len(sizes)} pools of "
                f"{min(sizes)}-{max(sizes)} exposures"
                + (f" ({min(n_aux)}-{max(n_aux)} of them auxiliary)"
                   if is_aux.any() else '')
                + f", donors up to {out['span_days'][mine].max():.1f} d "
                f"away; {int(out['short'][mine].sum())} exposure(s) in short "
                f"pools; warm pixels "
                f"{min(int(v[1].sum()) for v in own_stacks.values())}"
                f"-{max(int(v[1].sum()) for v in own_stacks.values())}")

        dnu = np.uint32(dqflags.pixel['DO_NOT_USE'])
        for i, p in enumerate(paths):
            if p in hold or not want[i]:
                continue
            template = out['template'][i]
            flag = ((region & ~out['cover'][i] & ~out['filled'][i])
                    | out['warm'][i])
            with fits.open(p, memmap=False) as h:
                _undo_bkg_arrays(h)
                h['SCI'].data = (sci[i] - template).astype(np.float32)
                # only the pixels this step newly flags, so a re-run can
                # clear exactly those (see _read)
                added = flag & ((dqs[i] & dnu) == 0)
                h['DQ'].data = dqs[i] | np.where(added, dnu, np.uint32(0))
                # pixels the donors' median does not give, among those that
                # were usable, and how many of them stay without a template
                holes = ((good[i] & ~out['cover'][i]).sum()
                         / max(1, int(good[i].sum())))
                unfilled = ((good[i] & ~out['cover'][i]
                             & ~out['filled'][i]).sum()
                            / max(1, int(good[i].sum())))
                pool = out['pools'][visit[i]]
                stamp = (f"pool={out['pool_mode']}, "
                         f"donors={int(out['n_donors'][i])}, "
                         f"aux={int(is_aux[pool[pool != i]].sum())}, "
                         f"span={out['span_days'][i]:.1f}d, "
                         f"two_scale={bool(out['two_scale'][i])}, "
                         f"short={bool(out['short'][i])}, "
                         f"holes={holes:.2%}, "
                         f"unfilled={unfilled:.2%}, "
                         f"warm={int(out['warm'][i].sum())}")
                if out['length_matched'][i]:
                    stamp += ", length_match=True"
                updates = cfp.format(keyset=cfp.MIRI, CFP_SBKG=stamp)
                if np.isfinite(levels[i]):
                    updates['SBKGLEV'] = (
                        float(levels[i]),
                        'campfire: background level before superbg/bkg')
                atomic_save(
                    h, p, header_updates=updates,
                    extra_hdus=[fits.ImageHDU(template, name='SUPERBG'),
                                fits.ImageHDU(added.astype(np.uint8),
                                              name='SBKGDQ'),
                                fits.ImageHDU(
                                    out['srcmask'][i].astype(np.uint8),
                                    name='SBKGMASK')])
            written.append(p)

        # the record the next partial run plans from
        tp = _time_pools(mjd, visit, levels, cfg, is_aux)
        old = record if targets is not None else None
        rec = {'version': 1, 'config': config_hash, 'mask_file': mask_id,
               'exposures': {}, 'visits': {}}
        for i, n in enumerate(names):
            if want[i]:
                rec['exposures'][n] = {'sig': facts[paths[i]]['sig'],
                                       'mf': mf[i] if not mpaths or
                                       user_mask is None else
                                       _bits_hash(user_mask[i])}
            else:
                rec['exposures'][n] = old['exposures'][n]
        for v in dict.fromkeys(visit.tolist()):
            if want[visit == v].any():
                rec['visits'][v] = {
                    'pool': [names[i] for i in out['pools'][v]],
                    'time_pool': [names[i] for i in tp[v]],
                    'fill': bool(out['fill_used'][visit == v].any())}
            else:
                rec['visits'][v] = old['visits'][v]
        _save_record(rpath, rec)
    return written


def _needs_restore(path):
    """Whether an exposure carries a template of an earlier run (``bkg``,
    after it, is then undone too)."""
    with fits.open(path, memmap=False) as h:
        return 'SUPERBG' in h and bool(h['SUPERBG'].data.any())


def rebuildable(path):
    """Whether a partial run can read this exposure back to the frame the
    step first saw: ``bkg`` kept what it did, and the step kept its source
    mask (or has not run)."""
    from campfire_pipeline.miri.steps import bkg
    with fits.open(path, memmap=False) as h:
        hdr = h[0].header
        names = [x.name for x in h]
    return bkg.reversible(hdr, names) and (
        'CFP_SBKG' not in hdr or 'SBKGMASK' in names)


def _undo_bkg_arrays(h):
    """Put ``bkg``'s ERR and variance arrays of an open exposure back as they
    were before it, and drop its stamps (and the preview's, made after it), so
    both run again on the frame written."""
    from campfire_pipeline.miri.steps import bkg
    hdr = h[0].header
    if 'BKGVARF' not in hdr or 'BKGCORR' not in h:
        return
    _, err, _, var = bkg.undo(h)
    h['ERR'].data = err
    for k, a in var.items():
        h[k].data = a
    for k in ('CFP_BKG', cfp.hash_key('CFP_BKG'), 'BKGVARF', 'CFP_PREV',
              cfp.hash_key('CFP_PREV')):
        hdr.remove(k, ignore_missing=True, remove_all=True)
