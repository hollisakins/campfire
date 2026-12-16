"""
outlier: the combine's outlier step, for every imaging instrument.

:func:`outlier_block_campfire` flags the exposures of one filter with the
block pass (``imaging/outlier.py:flag_detectors_block``), on a north-up grid at
the detector's scale: a field's own (``Field.outlier_grid``), or on the
Roman sky map each projection region's.

Outlier flags belong to a selection of exposures, the full field or an
epoch. An exposure is compared with the selected exposures of its
comparison group (``[<instrument>.outlier] compare``) that overlap it,
whatever tiles the run builds, and its flag file records a digest of those
(``OUTSET``): it is flagged again when one of them changes, is added or is
removed, or when the step's config does. The exposures are only read; the
flags and the ``CFP_OUT`` stamp go to the combine flag files
(``imaging/flags.py``), an epoch's to the epoch's own.

The module also holds the growth of large flagged regions
(:func:`grow_outlier_regions`), which the pass runs on each exposure after
its test.
"""

import os

import numpy as np
from matplotlib.path import Path

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import log
from campfire_pipeline.imaging import flags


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
    the basename. Roman: ``r<PPPPP><plan><pass>..._...``, chars 1-6. HST:
    ``<i><ppp><ss>oot_...``, the three-character program code.
    """
    base = os.path.basename(path)
    if _is_hst(base):
        return base[1:4]
    return base[1:6] if base.startswith('r') else base[2:7]


def _is_hst(base):
    """Whether a canonical file name is HST's: a nine-character rootname
    (``ipppssoot``) and the detector, where JWST's and Roman's first part is
    longer."""
    return len(base.split('_')[0]) == 9


#: What ``[<instrument>.outlier] compare`` may be: the exposures an exposure
#: is compared with are those that share this much of its name.
COMPARE = ('all', 'program', 'observation', 'visit')


def comparison_group(path, compare):
    """The group of *path* under *compare*: two exposures are compared only
    when theirs are equal. From the canonical filename: JWST
    ``jw<PPPPP><OOO><VVV>_...``, Roman ``r<PPPPP><plan><pass><seg><OOO><VVV>_...``
    (two, three, three, three and three digits), HST ``<i><ppp><ss>oot_...``
    (a program's visits hold its exposures directly, so ``observation`` is
    the visit)."""
    if compare == 'all':
        return 'all'
    if compare == 'program':
        return _program_id(path)
    base = os.path.basename(path)
    if _is_hst(base) and compare in ('observation', 'visit'):
        return base[:6]
    roman = base.startswith('r')
    if compare == 'observation':
        return base[:17] if roman else base[:10]
    if compare == 'visit':
        return base[:20] if roman else base[:13]
    raise ValueError(f"outlier: compare must be one of {', '.join(COMPARE)}, "
                     f"not {compare!r}")


def compare_of(step_config):
    """``compare`` of a step config (``program`` without one). The settings
    it replaced are refused, not read as something else."""
    if 'cross_program_overlap' in step_config:
        raise ValueError(
            "outlier: cross_program_overlap is no longer a setting; use "
            "compare = \"all\" (it was true) or \"program\" (false), or "
            "remove it for the instrument's default")
    if step_config.get('scope', 'block') != 'block':
        raise ValueError(
            f"outlier: scope = {step_config['scope']!r} is no longer a "
            f"setting: there is one outlier pass. Remove the key.")
    compare = step_config.get('compare', 'program')
    if compare not in COMPARE:
        raise ValueError(f"outlier: compare must be one of "
                         f"{', '.join(COMPARE)}, not {compare!r}")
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


# --- the pass: a grid at the detector's scale, in blocks ---------------------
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
# it, or only those of its ``program``, ``observation`` or ``visit``. The
# default is ``observation`` for NIRCam and MIRI: on RXCJ2211 a wider
# comparison found a few more faint hits (``program`` 10% more at 5 to 8
# sigma than ``visit``, ``all`` 6% more again) and ``all`` flagged the
# diffraction spikes of bright stars along their whole length, the other
# programs having observed at other position angles.

#: Card of a flag file: the digest of what its outlier flags were derived
#: from (:func:`_comparison_digest`).
SET_CARD = flags.SET_CARD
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
    from campfire_pipeline.imaging.exposure import open_detectors
    from campfire_pipeline.imaging.outlier import star_protection

    chips = open_detectors(group_files, flags_dir=flags_dir, jwst=True)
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


def pending_exposures(target_files, filter_files, sregions, flags_dir,
                      step_config, grid=None, protection=None,
                      overwrite=False):
    """The exposures of *target_files* whose outlier flags are not current:
    never flagged, flagged against other exposures than *filter_files* now
    gives them, or under another config of the step. Reads flag-file
    headers only. Returns ``(pending, digests, comparison sets, where each
    exposure lies)``."""
    sets, placed = block_comparison_sets(filter_files, sregions,
                                         compare_of(step_config), grid)
    tokens = {p: _flag_token(flags_dir, p) for p in filter_files}
    digests = {p: _comparison_digest((tokens[q] for q in sets[p]), grid,
                                     protection)
               for p in target_files}
    step_hash = cfp.config_hashes().get('CFP_OUT')
    pending = []
    for path in target_files:
        hdr = flags.read_header(flags_dir, path)
        if overwrite or hdr is None or 'CFP_OUT' not in hdr \
                or hdr.get(SET_CARD) != digests[path] \
                or (step_hash and hdr.get(cfp.hash_key('CFP_OUT')) != step_hash):
            pending.append(path)
    return pending, digests, sets, placed


def outlier_block_campfire(target_files, filter_files, sregions, field,
                           step_config, processes=1, overwrite=False,
                           grid=None, stars=None, stars_hash=None,
                           epoch=None):
    """Outlier detection in blocks of a grid at the detector's scale
    (``imaging/outlier.py:flag_detectors_block``): *grid*, the field's own, or
    without one the grid of each projection region.

    ``target_files`` are the exposures to bring up to date, ``filter_files``
    the selection: every exposure of the filter admitted to the combine, or
    those of *epoch* (the targets among them), ``sregions`` their
    footprints. An exposure is compared with every exposure of
    ``filter_files`` near it (:func:`block_comparison_sets`), whatever the
    run was asked for, and its flag file records a digest of those
    (``OUTSET``): it is flagged again when any of them changes, or one is
    added or removed. With *epoch* the flags are the epoch's own
    (``imaging/flags.py:for_epoch``). Returns the exposures that were
    flagged.

    With *stars* (a reference catalog; *stars_hash* its content hash) and
    ``protect_stars`` on, the cores of catalog stars that moved within an
    exposure's comparison group are not flagged
    (``imaging/outlier.py:star_protection``).
    """
    from collections import defaultdict

    from campfire_pipeline.imaging import skycells
    from campfire_pipeline.imaging.exposure import open_detectors
    from campfire_pipeline.imaging.outlier import flag_detectors_block

    if not target_files:
        return []
    filtname = target_files[0].split('/')[-2]
    flags_dir = flags.for_epoch(field.filter_dir(filtname, work=True), epoch)
    compare = compare_of(step_config)
    protection = _protection_token(step_config, stars_hash)
    pending, digests, sets, placed = pending_exposures(
        target_files, filter_files, sregions, flags_dir, step_config,
        grid=grid, protection=protection, overwrite=overwrite)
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
            chips = open_detectors(
                material, flags_dir=flags_dir,
                good_bits=step_config.get('good_bits', '~DO_NOT_USE'),
                jwst=True)
            for chip in chips:
                # without its own earlier outlier flags: see imaging/outlier.py
                chip.flag_planes = tuple(p for p in flags.PLANES if p != 'OUT')
            flag_detectors_block(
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
