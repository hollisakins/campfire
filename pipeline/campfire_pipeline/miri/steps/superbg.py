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
   them, and flag warm pixels found in each epoch's stack.

Each exposure is rewritten with the template subtracted, the template kept as
the ``SUPERBG`` extension (the record, and what makes the step reversible),
and ``CFP_SBKG`` naming its epoch and donors. Pixels of the fitted regions
with no template (masked in every donor) are flagged ``DO_NOT_USE``, as are
the warm pixels. The stack template and warm-pixel mask of each epoch are
written to ``reference/miri/<field>/superbg/`` with the list of members.

Because the template of an exposure depends on every other exposure of its
epoch, the step re-runs the whole filter when any member is unstamped, and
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
    """SCI (super-background restored), ERR, DQ and the header facts of one
    exposure."""
    with fits.open(path, memmap=False) as h:
        hdr = h[0].header
        sci = h['SCI'].data.astype(np.float32)
        err = h['ERR'].data.astype(np.float32)
        dq = h['DQ'].data.astype(np.uint32)
        if 'CFP_SBKG' in hdr and 'SUPERBG' in h:
            sci = sci + h['SUPERBG'].data.astype(np.float32)
        mjd = h['SCI'].header.get('MJD-AVG', hdr.get('EXPMID'))
        return dict(sci=sci, err=err, dq=dq, mjd=float(mjd),
                    subarray=str(hdr.get('SUBARRAY', 'FULL')).upper())


def _source_mask(args):
    """Worker: the tiered source mask of one residual frame."""
    resid, err, good, filt, mask_cfg = args
    sb, _ = masks.mask_builder(filt, mask_cfg)
    dq = np.where(good, 0, 1).astype(np.uint32)
    frame = np.where(good, resid, 0.0).astype(np.float32)
    mask, _ = sb.mask_from_arrays(frame, err, dq)
    return mask


def _build(sci, usable, mjd, visit, cfg, two_scale):
    return superbg.build_templates(
        sci, usable, mjd, visit,
        gap_days=float(cfg.get('epoch_gap_days', 10.0)),
        min_pool=int(cfg.get('min_pool', 12)),
        two_scale=two_scale,
        highpass_size=int(cfg.get('two_scale_highpass', 25)))


def reduce_group(sci, err, good, mjd, visit, filt, cfg, mask_cfg,
                 n_processes=1):
    """Templates, source masks and warm pixels for one stack of exposures.

    ``good`` is the fit-eligible pixels of each frame. Returns the dict of
    :func:`superbg.build_templates` plus ``srcmask`` (the final source masks),
    ``warm`` (bool image per exposure's epoch) and ``stacks``
    (``{epoch label: (stack template, warm mask, member indices)}``).
    """
    from campfire_pipeline.common.parallel import dispatch

    two_scale = filt.lower() in [f.lower() for f in
                                 cfg.get('two_scale_filters', [])]
    srcmask = np.zeros(sci.shape, bool)
    for it in range(int(cfg.get('mask_iterations', 2))):
        out = _build(sci, good & ~srcmask, mjd, visit, cfg, two_scale=False)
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
    out = _build(sci, usable, mjd, visit, cfg, two_scale=two_scale)

    # Warm pixels, per epoch stack. An epoch too small to have its own template
    # takes the mask of the largest epoch.
    z, _ = superbg.zero_median_stack(sci, usable)
    region = good.any(axis=0)
    nsig = float(cfg.get('warm_nsigma', 5.0))
    min_pool = int(cfg.get('min_pool', 12))
    labels, counts = np.unique(out['epoch'], return_counts=True)
    stacks = {}
    for lab in labels:
        members = np.where(out['epoch'] == lab)[0]
        stack = superbg.stack_template(z, members)
        stacks[int(lab)] = [stack, superbg.warm_pixels(stack, region, nsig),
                            members]
    biggest = int(labels[np.argmax(counts)])
    warm = np.zeros(sci.shape, bool)
    for lab, n in zip(labels, counts):
        src = int(lab) if n >= min_pool else biggest
        warm[out['epoch'] == lab] = stacks[src][1]
    out.update(srcmask=srcmask, warm=warm, stacks=stacks)
    return out


def _write_reference(field, filt, subarray, lab, stack, warm, names, cfg):
    tag = '' if subarray == 'FULL' else f'_{subarray.lower()}'
    path = os.path.join(field.superbg_dir, f'superbg_{filt}{tag}_e{lab}.fits')
    hdr = fits.Header()
    hdr['FILTER'] = filt.upper()
    hdr['SUBARRAY'] = subarray
    hdr['EPOCH'] = (lab, 'epoch label within the filter')
    hdr['NEXP'] = (len(names), 'exposures in the stack')
    hdr['NWARM'] = (int(warm.sum()), 'warm pixels flagged')
    members = fits.BinTableHDU.from_columns(
        [fits.Column(name='rootname', format='40A', array=np.array(names))],
        name='MEMBERS')
    hdul = fits.HDUList([
        fits.PrimaryHDU(header=hdr),
        fits.ImageHDU(np.nan_to_num(stack).astype(np.float32),
                      name='TEMPLATE'),
        fits.ImageHDU(warm.astype(np.uint8), name='WARM'),
        members,
    ])
    hdul[0].header['CONFIG'] = (json.dumps(
        {k: cfg[k] for k in sorted(cfg) if not isinstance(cfg[k], dict)}
    )[:60], 'superbg config (truncated)')
    atomic_save(hdul, path)
    return path


def run_superbg(exposure_files, field, filt, step_config, mask_config,
                n_processes=1):
    """Run the step on every exposure of one filter. Returns the paths
    written."""
    from jwst.datamodels import dqflags

    cfg = step_config
    min_exposures = int(cfg.get('min_exposures', 4))
    data = {p: _read(p) for p in exposure_files}
    written = []
    for subarray in sorted({d['subarray'] for d in data.values()}):
        paths = [p for p in exposure_files if data[p]['subarray'] == subarray]
        names = [os.path.basename(p).removesuffix('.fits') for p in paths]
        if len(paths) < min_exposures:
            log(f"superbg {filt} {subarray}: {len(paths)} exposure(s), fewer "
                f"than min_exposures={min_exposures}; no template")
            for p in paths:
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
        log(f"superbg {filt} {subarray}: {len(paths)} exposures, "
            f"{len(set(visit))} visits")

        out = reduce_group(sci, err, good, mjd, visit, filt, cfg, mask_config,
                           n_processes=n_processes)

        for lab, (stack, warm, members) in out['stacks'].items():
            _write_reference(field, filt, subarray, lab, stack, warm,
                             [names[i] for i in members], cfg)
        log(f"superbg {filt} {subarray}: epochs "
            f"{ {k: len(v[2]) for k, v in out['stacks'].items()} }, "
            f"warm pixels { {k: int(v[1].sum()) for k, v in out['stacks'].items()} }")

        dnu = np.uint32(dqflags.pixel['DO_NOT_USE'])
        for i, p in enumerate(paths):
            template = out['template'][i]
            flag = (region & ~out['cover'][i]) | out['warm'][i]
            with fits.open(p, memmap=False) as h:
                h['SCI'].data = (sci[i] - template).astype(np.float32)
                h['DQ'].data = (h['DQ'].data.astype(np.uint32)
                                | np.where(flag, dnu, np.uint32(0)))
                stamp = (f"epoch={int(out['epoch'][i])}, "
                         f"donors={int(out['n_donors'][i])}, "
                         f"two_scale={bool(out['two_scale'][i])}, "
                         f"borrowed={bool(out['small'][i])}, "
                         f"warm={int(out['warm'][i].sum())}")
                atomic_save(
                    h, p,
                    header_updates=cfp.format(keyset=cfp.MIRI, CFP_SBKG=stamp),
                    extra_hdus=[fits.ImageHDU(template, name='SUPERBG')])
            written.append(p)
    return written
