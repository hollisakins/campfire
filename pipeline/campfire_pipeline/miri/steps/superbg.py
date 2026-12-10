"""superbg: subtract the super-background and flag warm pixels.

Ensemble step, one run per filter over every exposure of the field (see
``miri/superbg.py`` for what the template is and why). Per group of exposures
sharing a subarray:

1. read every exposure; one that already carries ``CFP_SBKG`` has its stored
   template (the ``SUPERBG`` extension) added back first, so a re-run always
   starts from the same frames whether or not it ran before;
2. build templates with no source mask (the median over dithers rejects most
   source flux), subtract, and detect sources on the result with the ``bkg``
   step's mask (``[miri.bkg.mask]``). Repeat ``mask_iterations`` times, each
   round's masks feeding the next round's templates;
3. build the final templates (two-scale for ``two_scale_filters``), subtract
   them, and flag warm pixels found in the stack of each visit's pool.

Each exposure is rewritten with the template subtracted, the template kept as
the ``SUPERBG`` extension (the record, and what makes the step reversible),
and ``CFP_SBKG`` describing its pool. Pixels of the fitted regions with no
template (masked in every donor) are flagged ``DO_NOT_USE``, as are the warm
pixels. Per visit, ``reference/miri/<field>/superbg/`` gets the pool's stack
template, its warm-pixel mask, the number of unmasked donors per pixel
(``COVERAGE``: where it is low the dithers did not fill in behind the sources)
and the list of pool members.

The pool is chosen on time and on background level. The level is the median
of the frame the first time the step sees it, kept in the ``SBKGLEV`` keyword:
``bkg`` later subtracts it, so a re-run could not measure it again.

Because the template of an exposure depends on the other exposures of its
pool, the step re-runs the whole filter when any member is unstamped, and
adding exposures to a field changes the templates of the ones already there.

A filter with fewer than ``min_exposures`` exposures gets no template: the
exposures are stamped ``CFP_SBKG = 'skipped: ...'`` and go on to ``bkg``.
"""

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
    same frame as the first run.
    """
    from jwst.datamodels import dqflags

    with fits.open(path, memmap=False) as h:
        hdr = h[0].header
        sci = h['SCI'].data.astype(np.float32)
        err = h['ERR'].data.astype(np.float32)
        dq = h['DQ'].data.astype(np.uint32)
        if 'SUPERBG' in h:
            sci = sci + h['SUPERBG'].data.astype(np.float32)
        if 'SBKGDQ' in h:
            dnu = np.uint32(dqflags.pixel['DO_NOT_USE'])
            dq = np.where(h['SBKGDQ'].data > 0, dq & ~dnu, dq)
        mjd = h['SCI'].header.get('MJD-AVG', hdr.get('EXPMID'))
        return dict(sci=sci, err=err, dq=dq, mjd=float(mjd),
                    level=hdr.get('SBKGLEV'), bkg_done='CFP_BKG' in hdr,
                    subarray=str(hdr.get('SUBARRAY', 'FULL')).upper())


def _source_mask(args):
    """Worker: the tiered source mask of one residual frame."""
    resid, err, good, filt, mask_cfg = args
    sb, _ = masks.mask_builder(filt, mask_cfg)
    dq = np.where(good, 0, 1).astype(np.uint32)
    frame = np.where(good, resid, 0.0).astype(np.float32)
    mask, _ = sb.mask_from_arrays(frame, err, dq)
    return mask


def _build(sci, usable, mjd, visit, cfg, two_scale, levels=None,
           auxiliary=None):
    tol = cfg.get('level_tolerance')
    return superbg.build_templates(
        sci, usable, mjd, visit,
        max_days=float(cfg.get('max_days', 5.0)),
        level_tolerance=float(tol) if tol else None,
        max_pool=int(cfg.get('max_pool', 48)),
        min_pool=int(cfg.get('min_pool', 12)),
        two_scale=two_scale,
        highpass_size=int(cfg.get('two_scale_highpass', 25)),
        levels=levels, auxiliary=auxiliary)


def reduce_group(sci, err, good, mjd, visit, filt, cfg, mask_cfg,
                 n_processes=1, levels=None, auxiliary=None):
    """Templates, source masks and warm pixels for one stack of exposures.

    ``good`` is the fit-eligible pixels of each frame, ``levels`` the
    background level of each (NaN where unknown; None: no level limit).
    Returns the dict of :func:`superbg.build_templates` plus ``srcmask`` (the
    final source masks), ``warm`` (bool image per exposure, its visit's) and
    ``stacks`` (``{visit: (stack template, warm mask, member indices,
    coverage)}``, the coverage being the unmasked members per pixel).
    """
    from campfire_pipeline.common.parallel import dispatch

    two_scale = filt.lower() in [f.lower() for f in
                                 cfg.get('two_scale_filters', [])]
    srcmask = np.zeros(sci.shape, bool)
    for it in range(int(cfg.get('mask_iterations', 2))):
        out = _build(sci, good & ~srcmask, mjd, visit, cfg, two_scale=False,
                     levels=levels, auxiliary=auxiliary)
        resid = sci - out['template'] - out['levels'][:, None, None]
        tasks = []
        for i in range(len(sci)):
            ok = good[i] & out['cover'][i]
            r = superbg.remove_row_column_medians(
                np.where(ok, resid[i], 0.0), ok & ~srcmask[i])
            tasks.append((r, err[i], ok, filt, mask_cfg))
        srcmask = np.array(dispatch(_source_mask, tasks,
                                    n_processes=n_processes))
        log(f"  superbg {filt}: mask pass {it + 1}, "
            f"{srcmask[good].mean():.1%} of good pixels masked")

    usable = good & ~srcmask
    out = _build(sci, usable, mjd, visit, cfg, two_scale=two_scale,
                 levels=levels, auxiliary=auxiliary)

    # Warm pixels and the record of each visit's pool, from its stack.
    z, _ = superbg.zero_median_stack(sci, usable)
    region = good.any(axis=0)
    nsig = float(cfg.get('warm_nsigma', 5.0))
    stacks = {}
    warm = np.zeros(sci.shape, bool)
    visit = np.asarray(visit)
    for v, members in out['pools'].items():
        stack = superbg.stack_template(z, members)
        w = superbg.warm_pixels(stack, region, nsig)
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


def run_superbg(exposure_files, field, filt, step_config, mask_config,
                n_processes=1, auxiliary=(), hold=()):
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
    """
    from jwst.datamodels import dqflags

    cfg = step_config
    min_exposures = int(cfg.get('min_exposures', 4))
    data = {p: _read(p) for p in exposure_files}
    auxiliary = set(auxiliary)
    hold = set(hold)
    written = []
    for subarray in sorted({d['subarray'] for d in data.values()}):
        paths = [p for p in exposure_files if data[p]['subarray'] == subarray]
        names = [os.path.basename(p).removesuffix('.fits') for p in paths]
        if len(paths) < min_exposures:
            log(f"superbg {filt} {subarray}: {len(paths)} exposure(s), fewer "
                f"than min_exposures={min_exposures}; no template")
            for p in paths:
                if p in hold:
                    continue
                with fits.open(p, memmap=False) as h:
                    atomic_save(h, p, header_updates=cfp.format(
                        keyset=cfp.MIRI,
                        CFP_SBKG=f'skipped: {len(paths)} exposures'))
                written.append(p)
            continue

        sci = np.array([data[p]['sci'] for p in paths])
        err = np.array([data[p]['err'] for p in paths])
        dqs = [data[p]['dq'] for p in paths]
        region = constants.region_mask(sci.shape[1:], subarray)
        good = np.array([masks.good_pixels(s, d, region)
                         for s, d in zip(sci, dqs)])
        mjd = np.array([data[p]['mjd'] for p in paths])
        visit = np.array([_visit_of(n) for n in names])
        is_aux = np.array([p in auxiliary for p in paths])
        log(f"superbg {filt} {subarray}: {len(paths)} exposures, "
            f"{len(set(visit))} visits"
            + (f" ({int(is_aux.sum())} auxiliary exposures in "
               f"{len(set(visit[is_aux]))} visits)" if is_aux.any() else ''))

        # The level: kept from the first run, else measured now, unless bkg
        # has already subtracted it (then it is unknown and sets no limit).
        measured = superbg.zero_median_stack(sci, good)[1]
        levels = np.array([
            float(data[p]['level']) if data[p]['level'] is not None
            else (np.nan if data[p]['bkg_done'] else float(measured[i]))
            for i, p in enumerate(paths)])
        if np.isnan(levels).any():
            log(f"superbg {filt} {subarray}: the background level of "
                f"{int(np.isnan(levels).sum())} exposure(s) is not known "
                f"(bkg ran before SBKGLEV was recorded); no level limit "
                f"applies to them")

        out = reduce_group(sci, err, good, mjd, visit, filt, cfg, mask_config,
                           n_processes=n_processes, levels=levels,
                           auxiliary=is_aux)

        max_days = float(cfg.get('max_days', 5.0))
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
                log(f"WARNING superbg {filt}: visit {v} has fewer than "
                    f"min_pool={min_pool} exposures within {max_days:g} d"
                    f"{' (and the level tolerance)' if cfg.get('level_tolerance') else ''}"
                    f"; its template uses the "
                    f"nearest {len(members)}, up to "
                    f"{np.abs(mjd[members] - t).max():.1f} d away. Other "
                    f"MIRI {filt.upper()} imaging taken within "
                    f"{max_days:g} d of "
                    f"{Time(t, format='mjd').strftime('%Y-%m-%d')} "
                    f"(auxiliary exposures) would give it a matched one.")
        sizes = [len(v[2]) for v in own_stacks.values()]
        n_aux = [int(is_aux[v[2]].sum()) for v in own_stacks.values()]
        log(f"superbg {filt} {subarray}: {len(sizes)} pools of "
            f"{min(sizes)}-{max(sizes)} exposures"
            + (f" ({min(n_aux)}-{max(n_aux)} of them auxiliary)"
               if is_aux.any() else '')
            + f", donors up to {out['span_days'][~is_aux].max():.1f} d away; "
            f"{int(out['short'][~is_aux].sum())} exposure(s) in short pools; "
            f"warm pixels {min(int(v[1].sum()) for v in own_stacks.values())}"
            f"-{max(int(v[1].sum()) for v in own_stacks.values())}")

        dnu = np.uint32(dqflags.pixel['DO_NOT_USE'])
        for i, p in enumerate(paths):
            if p in hold:
                continue
            template = out['template'][i]
            flag = (region & ~out['cover'][i]) | out['warm'][i]
            with fits.open(p, memmap=False) as h:
                h['SCI'].data = (sci[i] - template).astype(np.float32)
                # only the pixels this step newly flags, so a re-run can
                # clear exactly those (see _read)
                added = flag & ((dqs[i] & dnu) == 0)
                h['DQ'].data = dqs[i] | np.where(added, dnu, np.uint32(0))
                # pixels no donor covers, among those that were usable
                holes = ((good[i] & ~out['cover'][i]).sum()
                         / max(1, int(good[i].sum())))
                pool = out['pools'][visit[i]]
                stamp = (f"donors={int(out['n_donors'][i])}, "
                         f"aux={int(is_aux[pool[pool != i]].sum())}, "
                         f"span={out['span_days'][i]:.1f}d, "
                         f"two_scale={bool(out['two_scale'][i])}, "
                         f"short={bool(out['short'][i])}, "
                         f"holes={holes:.2%}, "
                         f"warm={int(out['warm'][i].sum())}")
                updates = cfp.format(keyset=cfp.MIRI, CFP_SBKG=stamp)
                if np.isfinite(levels[i]):
                    updates['SBKGLEV'] = (
                        float(levels[i]),
                        'campfire: background level before superbg/bkg')
                atomic_save(
                    h, p, header_updates=updates,
                    extra_hdus=[fits.ImageHDU(template, name='SUPERBG'),
                                fits.ImageHDU(added.astype(np.uint8),
                                              name='SBKGDQ')])
            written.append(p)
    return written
