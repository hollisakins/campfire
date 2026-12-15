"""
outlier: cosmic-ray detection on canonical NIRCam exposures.

``outlier_step_campfire`` runs once per visit. For each visit it finds every
spatially overlapping exposure **from the same program** (so the cross-visit
median has full intra-program statistics on overlap regions), builds a
per-visit intermediate WCS via ``wcs_from_sregions`` (input native pixel
scale, reference-input rotation), drizzles each input through
``drizzle.drizzle_tile_singles``, streams the rasters through
``MedianComputer`` and flags cosmic rays with ``flag_resampled_model_crs``.

The exposures are only read. The flags found for the visit's own exposures,
and the ``CFP_OUT`` stamp, go to their combine flag files
(``nircam/flags.py``); the inputs are taken with the masks and bad-pixel flags
recorded there. Manifests are written at
``products/nircam/<field>/<filter>/outlier_<visit>_manifest.json``.

Cross-program overlap padding (any spatially overlapping exposure regardless
of program) is gated behind ``[nircam.outlier].cross_program_overlap = true``.
Intra-program is the default: it removes the redundant-drizzle scaling problem
in heavily observed footprints (e.g. COSMOS centre), where an exposure would
otherwise be drizzled once for its own visit plus once for every other
program's visit it overlaps.

The ``jwst`` (``Image3Pipeline``) implementation was retired with the working
copies it needed; ``[nircam.outlier].implementation = "jwst"`` is an error.
"""

import os

import numpy as np
from matplotlib.path import Path

from campfire_pipeline.common.io import log
from campfire_pipeline.imaging import flags
from campfire_pipeline.imaging.manifest import (
    file_unchanged, input_entry, load_manifest, write_manifest,
)


def _release_unseeded_children(work, expanded, seeds, npixels=25,
                               nlevels=32, contrast=0.001, peak_ratio=2.0):
    """Deblend expanded components and release distinct-source children.

    Photutils multi-threshold watershed deblending on the (one-sign,
    smoothed) residual: a neighbouring galaxy whose isophotes touch the
    artifact's wings gets its own deblended child and is dropped from the
    mask, while the artifact — whose peak owns the seed — is kept.

    Watershed alone over-segments flat-topped elongated artifacts (noise
    dips along a ridge create saddles), so unseeded children are NOT
    released on segmentation alone: a child is released only when its peak
    also exceeds ``peak_ratio`` x the brightest seeded child of the same
    parent component. Artifact-wing chunks share the artifact's surface
    brightness and stay masked; a distinct galaxy sticks out well above it
    and is released. A galaxy fainter than the artifact stays masked — the
    conservative direction (it was buried in the artifact anyway).
    """
    from scipy import ndimage

    elab, en = ndimage.label(expanded)
    if en == 0:
        return expanded
    data = np.where(expanded, np.maximum(work, 0.0), 0.0)
    try:
        from photutils.segmentation import SegmentationImage, deblend_sources
        deb = deblend_sources(
            data, SegmentationImage(elab), npixels=npixels, nlevels=nlevels,
            contrast=contrast, mode='linear', progress_bar=False,
        )
    except Exception as exc:  # never let a deblend hiccup kill the step
        log(f"  outlier grow: deblend failed ({exc}); keeping full expansion")
        return expanded

    child_ids = np.arange(1, deb.max_label + 1)
    peaks = np.atleast_1d(ndimage.maximum(data, deb.data, child_ids))
    # children partition parents, so elab is constant over each child
    parent_of = np.atleast_1d(
        ndimage.maximum(elab, deb.data, child_ids)).astype(int)
    seeded = np.zeros(deb.max_label + 1, dtype=bool)
    seeded[np.unique(deb.data[seeds & (deb.data > 0)])] = True

    ref_peak = {}  # parent id -> brightest seeded-child peak
    for i, cid in enumerate(child_ids):
        if seeded[cid]:
            p = parent_of[i]
            ref_peak[p] = max(ref_peak.get(p, 0.0), peaks[i])

    keep = seeded.copy()
    for i, cid in enumerate(child_ids):
        if not seeded[cid] and \
                peaks[i] <= peak_ratio * ref_peak.get(parent_of[i], np.inf):
            keep[cid] = True
    return keep[deb.data]


def _expand_seeds(work, sig, seeds, expand_nsigma, max_factor,
                  fallback_radius, deblend):
    """One-sign waterfall expansion with deblend release and growth cap.

    Floods ``seeds`` through connected pixels of ``work`` above
    ``expand_nsigma``·``sig`` (callers pass ``-work`` for negative seeds),
    optionally releases deblended children that contain no seed pixels,
    then applies the per-component ``max_factor`` growth cap with the
    ``fallback_radius`` EDT-dilation fallback.
    """
    from scipy.ndimage import binary_propagation, distance_transform_edt, label

    above = (work > expand_nsigma * sig) | seeds
    expanded = binary_propagation(seeds, mask=above)
    if deblend:
        expanded = _release_unseeded_children(work, expanded, seeds)

    elab, en = label(expanded)
    final = np.zeros_like(expanded)
    for cid in range(1, en + 1):
        comp = elab == cid
        seed_area = np.count_nonzero(comp & seeds)
        if seed_area == 0:
            continue
        if np.count_nonzero(comp) > max_factor * seed_area:
            comp = distance_transform_edt(~(comp & seeds)) <= fallback_radius
        final |= comp
    return final


def grow_outlier_regions(sci, dq, min_area=100, expand_nsigma=1.5,
                         max_factor=40, fallback_radius=12.0, smooth=2.0,
                         skirt=2.0, negative=True, deblend=True,
                         preexisting_dnu=None, edge_buffer=50):
    """Waterfall (hysteresis) expansion of large OUTLIER DQ regions.

    Detector-fixed artifacts (scattered-light arcs, glints) move on-sky
    between dithers, so outlier detection flags their bright cores — but
    their wings survive below the per-pixel threshold and drizzle into the
    mosaic. Two-threshold ("waterfall") masking, SExtractor-isophote style:
    outlier detection provides the high-threshold seeds (connected OUTLIER
    components with area >= ``min_area`` px; cosmic-ray hits and galaxy-core
    speckles stay untouched), and each seed is flooded outward
    (morphological reconstruction) through connected pixels of the lightly
    smoothed science residual above ``expand_nsigma``·sigma — so the mask
    follows the artifact's actual morphology and stops at the background.
    Requires a flat background (the bkg step's conditioning/applied chain
    provides it), since the expansion threshold is global.

    Seeds are split by the sign of the smoothed residual they sit on (the
    base detection thresholds ``|sci - blot|``, so both signs seed): positive
    seeds (scattered light, glints) expand through pixels *above*
    +``expand_nsigma``·sigma, and — when ``negative`` is on — negative seeds
    (oversubtracted wisp/background regions) expand through pixels *below*
    −``expand_nsigma``·sigma. With ``negative=False`` all seeds expand on
    the positive side (the pre-sign-split behavior).

    Three guards:

    * **Deblend release** (``deblend``) — each expanded component is
      photutils-deblended on the smoothed residual; children that contain
      no seed pixels *and* peak clearly above the seeded artifact
      (neighbouring galaxies picked up by the flood) are released from the
      mask. See ``_release_unseeded_children``.
    * **Growth cap** — a seed on a bright star floods the star's own PSF
      halo. Any expanded component larger than ``max_factor`` x its seed
      area is discarded and replaced by a plain EDT dilation of the seed by
      ``fallback_radius`` px (artifact wings measured ~5-15x their seeds on
      rj0911; star halos above threshold run far beyond ``max_factor``).
    * **Skirt** — a final ``skirt`` px dilation covers the sub-threshold
      edge of the expansion.

    ``preexisting_dnu`` (boolean mask) marks pixels that were DO_NOT_USE
    *before* outlier detection ran (exposure-edge trim, bad pixels). Those
    pixels carry no weight in the drizzle, so flagging them as OUTLIER
    changes nothing in the mosaic — and they must not drive expansion:
    outlier detection flags near-contiguous strips along the trimmed
    exposure edges (blot/median mismatch at the frame boundary), and
    without this exclusion any strip over ``min_area`` seeds a flood into
    whatever real galaxy touches the frame edge. Seeds are therefore
    formed only from weight-carrying OUTLIER pixels; a genuine artifact
    overlapping the trim still seeds from its interior bulk, and its
    flood can re-enter the trimmed zone through above-threshold wings.

    ``edge_buffer`` extends the same idea geometrically: OUTLIER pixels
    within ``edge_buffer`` px of the frame edge never seed. Saturated
    star cores falling near the exposure edge get detection-flagged
    (saturation is unstable between dithers) on weight-carrying pixels
    the DNU exclusion can't catch, and would otherwise flood the star's
    own PSF wings. Exclusion is per-pixel, so a large artifact reaching
    the edge still seeds from the part of it deeper than the buffer.

    Grown pixels are flagged OUTLIER|DO_NOT_USE in ``dq`` (in place).
    Returns ``(n_large_seeds, n_added_px, added_mask)`` where ``added_mask``
    is the boolean array of newly flagged pixels (None when no large seeds).
    """
    from astropy.stats import mad_std
    from jwst.datamodels.dqflags import pixel as pf
    from scipy.ndimage import distance_transform_edt, gaussian_filter, label

    outlier = (dq & pf['OUTLIER']) != 0
    seedable = outlier if preexisting_dnu is None \
        else outlier & ~preexisting_dnu
    if edge_buffer > 0:
        b = int(edge_buffer)
        interior = np.zeros_like(outlier)
        interior[b:-b, b:-b] = True
        seedable = seedable & interior
    lab, nlab = label(seedable)
    if nlab == 0:
        return 0, 0, None
    areas = np.bincount(lab.ravel())[1:]
    large_ids = np.flatnonzero(areas >= min_area) + 1
    if large_ids.size == 0:
        return 0, 0, None

    work = gaussian_filter(
        np.nan_to_num(sci - np.nanmedian(sci), nan=0.0), smooth)
    sig = mad_std(work, ignore_nan=True)

    pos_seeds = np.zeros_like(outlier)
    neg_seeds = np.zeros_like(outlier)
    for cid in large_ids:
        comp = lab == cid
        if negative and np.median(work[comp]) < 0:
            neg_seeds |= comp
        else:
            pos_seeds |= comp

    final = np.zeros_like(outlier)
    for w, seeds in ((work, pos_seeds), (-work, neg_seeds)):
        if seeds.any():
            final |= _expand_seeds(w, sig, seeds, expand_nsigma,
                                   max_factor, fallback_radius, deblend)

    if skirt > 0:
        final = distance_transform_edt(~final) <= skirt

    added = final & ~outlier
    dq[added] |= (pf['OUTLIER'] | pf['DO_NOT_USE'])
    return int(large_ids.size), int(added.sum()), added


def _grow_kwargs(step_config):
    """Waterfall-growth parameters from a ``[nircam.outlier]`` config dict."""
    return dict(
        min_area=int(step_config.get('grow_min_area', 100)),
        expand_nsigma=float(step_config.get('grow_expand_nsigma', 1.5)),
        max_factor=float(step_config.get('grow_max_factor', 40)),
        fallback_radius=float(step_config.get('grow_radius', 12)),
        negative=bool(step_config.get('grow_negative', True)),
        deblend=bool(step_config.get('grow_deblend', True)),
        edge_buffer=int(step_config.get('grow_edge_buffer', 50)),
    )


def _program_id(path):
    """Program id from the canonical filename.

    JWST: ``jw<PPPPP><OOO><VVV>_...``, the 5-digit program id is chars 2-7 of
    the basename. Roman: ``r<PPPPP><plan><pass>..._...``, chars 1-6.
    """
    base = os.path.basename(path)
    return base[1:6] if base.startswith('r') else base[2:7]


#: What ``[<instrument>.outlier] compare`` may be: the exposures an exposure
#: is compared with are those that share this much of its name.
COMPARE = ('all', 'program', 'observation', 'visit')


def comparison_group(path, compare):
    """The group of *path* under *compare*: two exposures are compared only
    when theirs are equal. From the canonical filename: JWST
    ``jw<PPPPP><OOO><VVV>_...``, Roman ``r<PPPPP><plan><pass><seg><OOO><VVV>_...``
    (two, three, three, three and three digits)."""
    if compare == 'all':
        return 'all'
    if compare == 'program':
        return _program_id(path)
    base = os.path.basename(path)
    roman = base.startswith('r')
    if compare == 'observation':
        return base[:17] if roman else base[:10]
    if compare == 'visit':
        return base[:20] if roman else base[:13]
    raise ValueError(f"outlier: compare must be one of {', '.join(COMPARE)}, "
                     f"not {compare!r}")


def compare_of(step_config):
    """``compare`` of a step config; without one, what
    ``cross_program_overlap`` says."""
    compare = step_config.get('compare')
    if compare is None:
        return ('all' if step_config.get('cross_program_overlap', False)
                else 'program')
    return compare


def _polygon_overlap(region_a, region_b):
    """True if either polygon's vertices fall inside the other."""
    ra_a = [float(s) for s in region_a.split()[2::2]]
    dec_a = [float(s) for s in region_a.split()[3::2]]
    poly_a = Path(np.array([ra_a, dec_a]).T, closed=True)

    ra_b = [float(s) for s in region_b.split()[2::2]]
    dec_b = [float(s) for s in region_b.split()[3::2]]
    poly_b = Path(np.array([ra_b, dec_b]).T, closed=True)

    for p in poly_a.vertices:
        if poly_b.contains_point(p):
            return True
    for p in poly_b.vertices:
        if poly_a.contains_point(p):
            return True
    return False


def _compute_overlap_inputs(visit_files, filter_files, sregions, cross_program):
    """Find spatially-overlapping exposures from other visits.

    Returns ``visit_files + overlap_files``. Default scopes overlap to the
    same JWST program (avoids redundantly drizzling each exposure once per
    overlapping program in COSMOS-area footprints); set ``cross_program=True``
    for the legacy all-programs behavior.
    """
    sregion_map = dict(zip(filter_files, sregions))
    visit_set = set(visit_files)
    visit_program = _program_id(visit_files[0])

    overlap_files = []
    overlap_set = set()
    for visit_file in visit_files:
        region_a = sregion_map[visit_file]
        for other_file, region_b in zip(filter_files, sregions):
            if other_file in visit_set or other_file in overlap_set:
                continue
            if not cross_program and _program_id(other_file) != visit_program:
                continue
            if _polygon_overlap(region_a, region_b):
                overlap_files.append(other_file)
                overlap_set.add(other_file)
    return visit_files + overlap_files


def _visit_is_up_to_date(visit, visit_files, all_inputs, manifest_path, status,
                         flags_dir=None):
    """Decide whether a visit can skip outlier detection.

    Returns True only if every visit file has ``CFP_OUT`` stamped and the
    input set + content hashes match the on-disk manifest. Logs the reason
    when a re-run is needed.
    """
    if status is not None:
        all_done = all(status.has(f, 'CFP_OUT') for f in visit_files)
    else:
        all_done = all(flags.has_step(flags_dir, f, 'CFP_OUT')
                       for f in visit_files)
    if not all_done:
        log(f"  CFP_OUT missing on some visit members; running")
        return False

    manifest = load_manifest(manifest_path)
    if manifest is None:
        log(f"  no manifest for visit {visit}; running")
        return False

    new_basenames = sorted(os.path.basename(f) for f in all_inputs)
    old_basenames = sorted(inp['filename'] for inp in manifest['inputs'])
    if new_basenames != old_basenames:
        log(f"  input set changed for visit {visit}")
        return False

    old_by_name = {inp['filename']: inp for inp in manifest['inputs']}
    content_changed = []
    for f in all_inputs:
        bn = os.path.basename(f)
        if bn in old_by_name and not file_unchanged(f, old_by_name[bn]):
            content_changed.append(bn)
    if content_changed:
        log(f"  inputs changed: {', '.join(content_changed)}")
        return False

    log(f"  visit {visit} up-to-date; skipping")
    return True


def _write_outlier_manifest(visit, field, filtname, all_inputs, manifest_path):
    """Write the per-visit outlier manifest (input filenames + content hashes)."""
    write_manifest({
        'visit': visit,
        'field': field.name,
        'filter': filtname,
        'inputs': [input_entry(f) for f in sorted(all_inputs)],
    }, manifest_path)


def outlier_step_campfire(visit, visit_files, filter_files, sregions,
                          field, step_config, overwrite=False, status=None):
    """Per-visit outlier detection (see the module docstring).

    ``visit_files`` and ``filter_files`` are canonical exposure paths admitted
    to the combine; their flag files are in ``field.filter_dir(<filter>,
    work=True)``. ``CFP_OUT`` is stamped there by ``outlier_detect_for_visit``.
    """
    if not visit_files:
        return

    do_plot = step_config.get('plot', True)
    filtname = visit_files[0].split('/')[-2]
    log(f"Outlier (campfire) on visit {visit} ({len(visit_files)} exposures)")

    manifest_path = os.path.join(
        field.filter_dir(filtname), f'outlier_{visit}_manifest.json',
    )

    cross_program = step_config.get('cross_program_overlap', False)
    all_inputs = _compute_overlap_inputs(
        visit_files, filter_files, sregions, cross_program,
    )
    log(f"  including {len(all_inputs)} files (visit + overlap"
        f"{', intra-program' if not cross_program else ''})")

    if not overwrite:
        if _visit_is_up_to_date(visit, visit_files, all_inputs, manifest_path,
                                status,
                                flags_dir=field.filter_dir(filtname, work=True)):
            return
    else:
        log(f"  --overwrite; running unconditionally")

    from campfire_pipeline.imaging.outlier_detect import outlier_detect_for_visit

    snr_str = step_config.get('snr', '3.0 2.0')
    scale_str = step_config.get('scale', '1.2 0.7')
    snr = tuple(float(x) for x in snr_str.split())
    scale = tuple(float(x) for x in scale_str.split())

    grow = (_grow_kwargs(step_config)
            if step_config.get('grow_large_regions', False) else None)

    outlier_detect_for_visit(
        all_inputs, visit_files,
        snr=snr, scale=scale,
        backg=float(step_config.get('backg', 0.0)),
        pixfrac=float(step_config.get('pixfrac', 1.0)),
        kernel=step_config.get('kernel', 'square'),
        weight_type=step_config.get('weight_type', 'ivm'),
        good_bits=step_config.get('good_bits', '~DO_NOT_USE'),
        in_memory=bool(step_config.get('in_memory', False)),
        plot=do_plot,
        grow=grow,
        flags_dir=field.filter_dir(filtname, work=True),
    )

    _write_outlier_manifest(visit, field, filtname, all_inputs, manifest_path)


def outlier_filter_campfire(visits, filter_files, sregions, field, step_config,
                            processes=1, overwrite=False, status=None):
    """Outlier detection over many visits in one pass per program
    (``scope = "filter"``; ``imaging/outlier.py:flag_chips_once``).

    ``visits`` is ``{visit: visit_files}``. Each visit is judged up to date
    and recorded exactly as :func:`outlier_step_campfire` does: the same
    comparison set (``_compute_overlap_inputs``), the same manifest. What
    changes is the work: the pending visits of one program are flagged
    together, each exposure drizzled once onto a grid covering them and their
    comparison exposures, against one median. Only programs are kept apart
    (one pass each), as the per-visit pass keeps them apart unless
    ``cross_program_overlap`` is set. Needs inputs with an exposure adapter
    (Roman WFI): the JWST datamodel pass has no single-pass form.
    """
    from collections import defaultdict

    from campfire_pipeline.imaging.exposure import open_chips
    from campfire_pipeline.imaging.outlier import flag_chips_once

    visits = {v: files for v, files in visits.items() if files}
    if not visits:
        return
    filtname = next(iter(visits.values()))[0].split('/')[-2]
    flags_dir = field.filter_dir(filtname, work=True)
    cross_program = step_config.get('cross_program_overlap', False)

    todo = {}
    for visit, visit_files in sorted(visits.items()):
        all_inputs = _compute_overlap_inputs(
            visit_files, filter_files, sregions, cross_program)
        manifest_path = os.path.join(
            field.filter_dir(filtname), f'outlier_{visit}_manifest.json')
        if not overwrite and _visit_is_up_to_date(
                visit, visit_files, all_inputs, manifest_path, status,
                flags_dir=flags_dir):
            continue
        todo[visit] = (visit_files, all_inputs, manifest_path)
    if not todo:
        return

    passes = defaultdict(list)
    for visit, (visit_files, _, _) in todo.items():
        passes['all' if cross_program else _program_id(visit_files[0])].append(
            visit)

    snr = tuple(float(x) for x in step_config.get('snr', '3.0 2.0').split())
    scale = tuple(float(x) for x in step_config.get('scale', '1.2 0.7').split())
    workdir = step_config.get('scratch_dir') or None
    if workdir:
        workdir = os.path.expandvars(os.path.expanduser(workdir))
    else:
        from campfire_layout import scratch_work_dir
        workdir = scratch_work_dir()
        workdir = None if workdir is None else str(workdir)
    if workdir:
        os.makedirs(workdir, exist_ok=True)
    for program, members in sorted(passes.items()):
        targets = sorted({f for v in members for f in todo[v][0]})
        material = sorted({f for v in members for f in todo[v][1]})
        log(f"Outlier (campfire, one pass) on {len(members)} visits of "
            f"program {program}: {len(targets)} exposures to flag, "
            f"{len(material)} in the stack")
        chips = open_chips(
            material, flags_dir=flags_dir,
            good_bits=step_config.get('good_bits', '~DO_NOT_USE'))
        if chips is None:
            raise ValueError(
                'outlier: scope = "filter" needs exposures with an adapter '
                '(Roman WFI); NIRCam and MIRI run per visit (scope = "visit")')
        flag_chips_once(
            chips, targets, flags_dir, snr=snr, scale=scale,
            pixfrac=float(step_config.get('pixfrac', 1.0)),
            kernel=step_config.get('kernel', 'square'),
            processes=processes, workdir=workdir,
            plot=step_config.get('plot', False))
        for visit in members:
            _, all_inputs, manifest_path = todo[visit]
            _write_outlier_manifest(visit, field, filtname, all_inputs,
                                    manifest_path)


# --- scope = "block": a grid at the detector's scale, in blocks ---------------
#
# The grid is north-up at the detector's native pixel scale: a field's own
# (``Field.outlier_grid``), or on the Roman sky map each projection region's.
# Every exposure is drizzled onto it once, by itself, whatever it is compared
# with. A grid made for a visit, at the visit's angle, finds nothing more: an
# exposure is resampled by about a pixel on any grid its dithers do not land
# on whole pixels of, and the test's gradient term allows for that. Measured
# on synthetic exposures (three visits 37 and 71 degrees apart, four dithers
# each, Gaussian stars, injected hits): the same hits found and no star core
# flagged at the native scale on either grid; 10 percent of star-core pixels
# flagged at twice the native scale; nothing gained below it.
#
# ``compare`` says which exposures one is compared with: ``all`` that overlap
# it, or only those of its ``program``, ``observation`` or ``visit``. Without
# it, ``cross_program_overlap`` decides between ``all`` and ``program``.

#: Card of a flag file: the digest of what its outlier flags were derived
#: from (:func:`_comparison_digest`).
SET_CARD = 'OUTSET'
#: Bump when the block pass changes what it finds from the same inputs.
_BLOCK_PASS_VERSION = 2
#: Grid pixels (110 mas) by which two exposures' outlines may miss each
#: other and still be compared: beyond what the pass reads around a chip.
_NEAR = 48


def _flag_token(flags_dir, path):
    """What the outlier pass reads of one exposure, as a string: the
    digest of its content, its WCS correction, its user mask and its
    bad-pixel stamp, all from its flag file."""
    hdr = flags.read_header(flags_dir, path)
    if hdr is None:
        return f"{os.path.basename(path)}:none"
    parts = [os.path.basename(path), str(hdr.get('CANID', '')),
             str(hdr.get(flags.MASK_CARD, '')), str(hdr.get('CFP_BPIX', ''))]
    parts += [repr(float(hdr[k])) for k in flags._MAP_KEYS if k in hdr]
    return ':'.join(parts)


def _comparison_digest(tokens, grid=None, protection=None):
    """Digest of what an exposure's flags were derived from: the exposures
    it was compared with (:func:`_flag_token`); on a field's own *grid*, the
    grid, which follows the field's tangent point (a projection region's
    grid is fixed by the sky map); and, with star *protection*, the catalog
    and the two values it works from (:func:`_protection_token`)."""
    import hashlib
    head = [f'block-pass-{_BLOCK_PASS_VERSION}']
    if protection:
        head.append(protection)
    if grid is not None:
        head.append('grid:' + ':'.join(repr(float(v)) for v in (
            *grid.crval, *grid.crpix, grid.rotation, grid.pixel_scale)))
    text = '\n'.join(head + sorted(tokens))
    return hashlib.sha256(text.encode()).hexdigest()[:20]


#: The one "region" of a field with a grid of its own (:func:`outlier_grid`).
FIELD_GRID = 'field'


def _protection_token(step_config, stars_hash):
    """What star protection works from, for an exposure's digest, or None
    when it is off or there is no catalog."""
    if stars_hash is None or not step_config.get('protect_stars', True):
        return None
    return (f"protect:{stars_hash}"
            f":{float(step_config.get('protect_radius', 0.4))!r}"
            f":{float(step_config.get('protect_min_motion', 0.15))!r}")


def _group_protection(group, group_files, wanted, stars, step_config,
                      flags_dir):
    """Circles of the stars that moved within comparison *group*, for the
    exposures *wanted* of it (``imaging/outlier.py:star_protection``). The
    whole group says where and when a star was seen, so an exposure's
    circles do not depend on the block it is flagged in."""
    from campfire_pipeline.imaging.exposure import open_chips
    from campfire_pipeline.imaging.outlier import star_protection

    chips = open_chips(group_files, flags_dir=flags_dir, jwst=True)
    undated = [c.key for c in chips if getattr(c, 'mid_mjd', None) is None]
    if undated:
        log(f"outlier: no exposure date for {len(undated)} exposure(s) of "
            f"{group}; no star is protected there")
        return {}
    wanted = set(wanted)
    circles, info = star_protection(
        chips, stars, {c.key: c.mid_mjd for c in chips},
        radius=float(step_config.get('protect_radius', 0.4)),
        min_motion=float(step_config.get('protect_min_motion', 0.15)),
        circles_for=[c.key for c in chips if c.path in wanted])
    if info['n_protected']:
        log(f"outlier: {info['n_protected']} of {info['n_stars']} catalog "
            f"stars with a proper motion moved {info['min_motion']:g} px or "
            f"more among the exposures compared ({group}) and are protected within "
            f"{info['radius']:g} arcsec")
    return circles


def outlier_grid(region, grid=None):
    """The grid the pass stacks on: *grid*, a field's own (north-up, at the
    detector's scale; ``Field.outlier_grid``), or without one the grid of
    the projection *region* at the detector's scale."""
    if grid is not None:
        return grid
    from campfire_pipeline.imaging import skycells
    return skycells.region_grid(region, binning=2)


def _block_geometry(filter_files, sregions, grid=None):
    """Where each exposure is on its outlier grid.

    Returns ``{path: (region, (x0, y0, x1, y1))}``: the region the
    exposure's centre is in (``skycells.region_at``) and its outline's
    bounds there, in pixels of ``skycells.region_grid(region, binning=2)``,
    and ``{region: {path: bounds}}`` with the bounds on a region's grid of
    every exposure within reach of it. With *grid* every exposure is on it,
    and the one region is :data:`FIELD_GRID`."""
    from campfire_pipeline.imaging import skycells

    if grid is not None:
        bounds = {}
        for path, sregion in zip(filter_files, sregions):
            parts = sregion.split()
            x, y = grid.world_to_pixel(
                np.array([float(v) for v in parts[2::2]]),
                np.array([float(v) for v in parts[3::2]]))
            bounds[path] = (float(x.min()), float(y.min()),
                            float(x.max()), float(y.max()))
        return ({p: (FIELD_GRID, bounds[p]) for p in filter_files},
                {FIELD_GRID: bounds})

    corners = {}
    for path, sregion in zip(filter_files, sregions):
        parts = sregion.split()
        ra = np.array([float(v) for v in parts[2::2]])
        dec = np.array([float(v) for v in parts[3::2]])
        corners[path] = (ra, dec)
    home, by_region = {}, {}
    for path, (ra, dec) in corners.items():
        rc = (ra - ra[0] + 180.0) % 360.0 - 180.0 + ra[0]      # across RA 0
        home[path] = skycells.region_at(float(rc.mean()) % 360.0,
                                        float(dec.mean()))
    for region in sorted(set(home.values())):
        grid = skycells.region_grid(region, binning=2)
        ra0, dec0 = skycells.region_tangent_point(region)
        bounds = by_region.setdefault(region, {})
        for path, (ra, dec) in corners.items():
            # a tangent plane is good for the region and what borders it
            dra = ((ra - ra0 + 180.0) % 360.0 - 180.0) * np.cos(np.radians(dec0))
            if home[path] != region and max(np.abs(dra).max(),
                                            np.abs(dec - dec0).max()) > 8.0:
                continue
            x, y = grid.world_to_pixel(ra, dec)
            bounds[path] = (float(x.min()), float(y.min()),
                            float(x.max()), float(y.max()))
    return {p: (home[p], by_region[home[p]][p]) for p in filter_files}, by_region


def block_comparison_sets(filter_files, sregions, compare='program',
                          grid=None):
    """``{path: [paths]}``: for each exposure, the exposures of its
    comparison group (:func:`comparison_group`) whose outlines come within
    ``_NEAR`` grid pixels of its own, itself included, sorted. The rule is
    about a pair of exposures only, so a set does not depend on which other
    exposures a run is asked for."""
    from shapely import STRtree, box

    placed, by_region = _block_geometry(filter_files, sregions, grid)
    group = {p: comparison_group(p, compare) for p in filter_files}
    sets = {}
    for region, bounds in by_region.items():
        paths = sorted(bounds)
        tree = STRtree([box(*bounds[p]) for p in paths])
        for path in filter_files:
            if placed[path][0] != region:
                continue
            x0, y0, x1, y1 = placed[path][1]
            near = tree.query(box(x0 - _NEAR, y0 - _NEAR, x1 + _NEAR,
                                  y1 + _NEAR))
            sets[path] = sorted(
                paths[i] for i in near if group[paths[i]] == group[path])
    return sets, placed


def outlier_block_campfire(target_files, filter_files, sregions, field,
                           step_config, processes=1, overwrite=False,
                           grid=None, stars=None, stars_hash=None):
    """Outlier detection in blocks of a grid at the detector's scale
    (``scope = "block"``; ``imaging/outlier.py:flag_chips_block``): *grid*,
    the field's own, or without one the grid of each projection region.

    ``target_files`` are the exposures to bring up to date, ``filter_files``
    every exposure of the filter admitted to the combine (the targets among
    them), ``sregions`` their footprints. An exposure is compared with every
    exposure of ``filter_files`` near it (:func:`block_comparison_sets`),
    whatever the run was asked for, and its flag file records a digest of
    those (``OUTSET``): it is flagged again when any of them changes, or one
    is added or removed. Returns the exposures that were flagged.

    With *stars* (a reference catalog; *stars_hash* its content hash) and
    ``protect_stars`` on, the cores of catalog stars that moved within an
    exposure's comparison group are not flagged
    (``imaging/outlier.py:star_protection``).
    """
    from collections import defaultdict

    from campfire_pipeline.imaging import skycells
    from campfire_pipeline.imaging.exposure import open_chips
    from campfire_pipeline.imaging.outlier import flag_chips_block

    if not target_files:
        return []
    filtname = target_files[0].split('/')[-2]
    flags_dir = field.filter_dir(filtname, work=True)
    compare = compare_of(step_config)
    sets, placed = block_comparison_sets(filter_files, sregions, compare, grid)
    tokens = {p: _flag_token(flags_dir, p) for p in filter_files}
    protection = _protection_token(step_config, stars_hash)
    digests = {p: _comparison_digest((tokens[q] for q in sets[p]), grid,
                                     protection)
               for p in target_files}

    pending = []
    for path in target_files:
        hdr = flags.read_header(flags_dir, path)
        if overwrite or hdr is None or 'CFP_OUT' not in hdr \
                or hdr.get(SET_CARD) != digests[path]:
            pending.append(path)
    log(f"outlier: {len(pending)} of {len(target_files)} exposure(s) of "
        f"{filtname} to flag (the others were flagged against the same "
        f"exposures)")
    if not pending:
        return []

    # blocks: the pending exposures of a comparison group whose centres
    # share a square of their grid
    size = max(int(step_config.get('block_cells', 8)), 1) * skycells.STEP // 2
    blocks = defaultdict(list)
    for path in pending:
        region, (x0, y0, x1, y1) = placed[path]
        program = comparison_group(path, compare)
        blocks[(program, region, int((x0 + x1) / 2 // size),
                int((y0 + y1) / 2 // size))].append(path)

    snr = tuple(float(x) for x in step_config.get('snr', '3.0 2.0').split())
    scale = tuple(float(x) for x in step_config.get('scale', '1.2 0.7').split())
    workdir = step_config.get('scratch_dir') or None
    if workdir:
        workdir = os.path.expandvars(os.path.expanduser(workdir))
    else:
        from campfire_layout import scratch_work_dir
        workdir = scratch_work_dir()
        workdir = None if workdir is None else str(workdir)
    if workdir:
        os.makedirs(workdir, exist_ok=True)
    from campfire_pipeline.imaging.outlier import SingleStore
    passes = [(key, targets, sorted({q for p in targets for q in sets[p]}))
              for key, targets in sorted(blocks.items())]
    # what each pass leaves for the later passes on its region's grid
    keep, later = [], defaultdict(set)
    for key, _, material in reversed(passes):
        keep.append(later[key[1]].intersection(material))
        later[key[1]].update(material)
    keep.reverse()
    # stars that moved, per comparison group with something to flag
    protect = {}
    if protection is not None and stars is not None:
        members = defaultdict(list)
        for path in filter_files:
            members[comparison_group(path, compare)].append(path)
        for group in sorted({comparison_group(p, compare) for p in pending}):
            protect.update(_group_protection(
                group, members[group],
                [p for p in pending if comparison_group(p, compare) == group],
                stars, step_config, flags_dir))
    store = SingleStore(workdir or flags_dir)
    try:
        for n, (key, targets, material) in enumerate(passes, start=1):
            program, region = key[0], key[1]
            log(f"Outlier (campfire, block {n}/{len(passes)}) on "
                f"{compare} {program}, region {region}: {len(targets)} "
                f"exposures to flag, {len(material)} in the stack")
            chips = open_chips(
                material, flags_dir=flags_dir,
                good_bits=step_config.get('good_bits', '~DO_NOT_USE'),
                jwst=True)
            for chip in chips:
                # without its own earlier outlier flags: see imaging/outlier.py
                chip.flag_planes = tuple(p for p in flags.PLANES if p != 'OUT')
            flag_chips_block(
                chips, targets, flags_dir,
                outlier_grid(region, grid), snr=snr, scale=scale,
                **({'maskpt': float(step_config['maskpt'])}
                   if 'maskpt' in step_config else {}),
                cards={p: {SET_CARD: digests[p]} for p in targets},
                pixfrac=float(step_config.get('pixfrac', 1.0)),
                kernel=step_config.get('kernel', 'square'),
                processes=processes, workdir=workdir,
                store=store, scope=region, keep=keep[n - 1],
                grow=(_grow_kwargs(step_config)
                      if step_config.get('grow_large_regions', False)
                      else None),
                plot=bool(step_config.get('plot', False)),
                protect=protect)
    finally:
        store.close()
    if store.reused:
        log(f"outlier: {store.reused} single drizzle(s) came from an earlier "
            f"pass")
    return pending
