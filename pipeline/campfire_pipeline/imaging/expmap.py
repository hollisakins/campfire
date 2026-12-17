"""
expmap: per-filter exposure maps + footprint region files + diagnostic plots.

Stacks each input exposure's S_REGION polygon weighted by its XPOSURE into
a coarse-pixel mosaic. No drizzling — exposure time is a scalar per-exposure
property; drizzle's fractional-kernel weighting would underestimate exposure
at footprint edges, which is the wrong physics for an exposure map.

The grid is the field's, not the run's (``canonical`` stage). It is a north-up
TAN projection at a user-chosen pixel scale whose tangent point is the field's
``tangent_point`` (fields.toml), with that point at the center of a pixel: one
fixed lattice of pixels per field and scale. A map covers the window of that
lattice that encloses the footprints of every selected calibrated exposure of
the field, in every filter (not only the filters of the run), plus padding.
So every map of a field is on the same pixel lattice, whichever filters a run
was asked for and whichever machine built it: two maps differ at most by a
whole-pixel offset, which their ``CRPIX`` gives exactly, and maps built from
the same set of exposures on disk are the same array shape and can be stacked
directly.

A field may give its own footprint in place of ``S_REGION``
(``_coverage_hook``): MIRI's is the science pixels of the array, since its
``S_REGION`` takes in the coronagraph fields.

A map already on disk is reused only when its grid, its kind of footprint, its
number of exposures and their summed time are the current ones; otherwise it is rebuilt. No tile
dependency — works on fields without a ``[tiles]`` block, suitable for
full-field diagnostics. The reducer-only ``uncal`` quick-look keeps the older
rule: a grid centered on the footprints of the filters of that one run.

Outputs (per invocation, rooted at ``{products_dir}`` = ``products/nircam/<field>/``).
The fiducial ``canonical`` map is undecorated — to a user it is simply *the*
exposure map — while the reducer-only ``uncal`` quick-look keeps an explicit
``_uncal`` suffix (shown below as ``[_uncal]``):

    <filter>/expmap_{field}_{filter}[_uncal].fits   float32, ``BUNIT='s'``, ``AREA`` header, WCS
    <filter>/expmap_{field}_{filter}[_uncal].pdf    light diagnostic (RA/Dec grid + tiles + colorbar)
    <filter>/expmap_{field}_{filter}.png            depth image for the web (canonical only, deployable)
    {field}_layout[_uncal].png                      stacked-filter coverage + tile outlines (dark)
    {field}_layout[_uncal].json                     coverage summary: exact area, per-filter areas, footprint
    footprints[_uncal].reg                          ds9 fk5 polygons across all filters

The per-filter FITS sits in the canonical filter directory alongside the
mosaics/exposures so the deployed coverage map carries a real filter in the
registry (same key shape as every other per-filter NIRCam product).

The per-filter ``.pdf`` (light, local diagnostic) plots share one colorbar
``vmin``/``vmax`` (log-norm across the union of nonzero pixels), so they show
the same colour scale and are easy to tab through; the layout JSON records
that range (``texp_range_s``) for the web to draw every filter on it too. The
PDF carries a title (stage labelled only for ``uncal``). Every plot — per-filter
and layout — has a square main panel (WCS aspect preserved), tick marks
pointing inward, and the tile footprints overlaid so a single filter's
coverage reads against the tile grid. The ``{field}_layout`` plot (dark, to
match CAMPFIRE's data wells) stacks every per-filter expmap (total exposure
across filters) with the same tile footprints; the companion ``.json`` records
the exact survey area (non-zero pixels of the stack × pixel area) and the
outline of that area (``footprint``: rings of ``[ra, dec]``) for the deploy/DB
layer.

The per-filter ``.png`` is data, not a figure: the map itself for the web's
coverage panel, which draws it (``_write_depth_png``). It is the map averaged
over blocks of whole pixels to at most ``_VIEW_MAX_PIX`` on a side, with the
exposure time of a pixel, in whole seconds, packed into its colour
(``R << 16 | G << 8 | B``), stored losslessly. A ``campfire`` text chunk holds
the JSON that places it on the sky (``crval``, ``crpix``, ``scale_arcsec``),
so a file says where it is whatever run wrote it. The blocks are counted from
the tangent point, so they do not move when the field's window grows.

The .reg file only contains polygons for filters that were (re)built in this
invocation. To regenerate a combined .reg after up-to-date FITS already exist,
pass ``--overwrite``.

Stages: ``'uncal'`` (raw, fast quick-look) or ``'canonical'`` (processed
canonical exposures post-jhat). These are the only two stages campfire
writes; ``crf``/``cal`` files don't exist in the canonical-exposure layout.
"""

from __future__ import annotations

import concurrent.futures
import json
import multiprocessing as mp
import os
from dataclasses import dataclass
from typing import Dict, List, Optional

import numpy as np
import tqdm
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.wcs import WCS
from astropy.wcs.utils import proj_plane_pixel_area
from regions import PolygonSkyRegion

from campfire_pipeline.common.io import log
from campfire_pipeline.imaging.field import Field


# Cycled per-filter colors for the combined .reg overlay.
_REG_COLORS = [
    'green', 'red', 'blue', 'yellow', 'cyan', 'magenta',
    'orange', 'white', 'pink', 'purple',
]

# Header-scan tuning. Header reads are I/O-bound (open syscall +
# two header blocks per file), so threads release the GIL during reads
# and give near-linear speedup against IOPS-limited backends. The cache
# lives under ``out_dir`` keyed by (abspath, mtime_ns, size), which
# self-invalidates on rsync or pipeline re-reduction.
_DEFAULT_SCAN_THREADS = 8
_CACHE_VERSION = 1
_CACHE_FILENAME = '.expmap_cache.json'


@dataclass
class _ExposureMeta:
    path: str
    rootname: str
    xposure: float
    ra: List[float]
    dec: List[float]


def _parse_sregion(s):
    """Parse 'POLYGON ICRS ra1 dec1 ra2 dec2 ...' into parallel RA/Dec lists."""
    parts = s.split()
    ra = [float(x) for x in parts[2::2]]
    dec = [float(x) for x in parts[3::2]]
    return ra, dec


def _read_metadata(path):
    """Return ``_ExposureMeta`` for one file, or ``None`` if keys are missing.

    Both uncal and canonical files put XPOSURE on the primary and S_REGION
    on the SCI extension; uncals also carry both on primary as a fallback.
    """
    rootname = os.path.basename(path)
    if rootname.endswith('.fits'):
        rootname = rootname[:-5]
    rootname = rootname.split('_')[0]

    with fits.open(path, memmap=False) as hdul:
        prim = hdul[0].header
        sci_hdr = None
        for hdu in hdul[1:]:
            if hdu.header.get('EXTNAME', '').upper() == 'SCI':
                sci_hdr = hdu.header
                break
        if sci_hdr is None and len(hdul) > 1:
            sci_hdr = hdul[1].header
        xposure = prim.get('XPOSURE')
        if xposure is None and sci_hdr is not None:
            xposure = sci_hdr.get('XPOSURE')
        s_region = None
        if sci_hdr is not None:
            s_region = sci_hdr.get('S_REGION')
        if s_region is None:
            s_region = prim.get('S_REGION')

    if xposure is None or s_region is None:
        return None
    ra, dec = _parse_sregion(s_region)
    return _ExposureMeta(path=path, rootname=rootname,
                         xposure=float(xposure), ra=ra, dec=dec)


def _auto_wcs(metas, pixel_scale_arcsec, padding_arcsec):
    """Build a TAN WCS sized to enclose the union of all polygons + padding.

    Uses a small-area tangent-plane approximation (cos(dec) at field center).
    NIRCam fields are at most a few arcmin across, well inside the regime
    where this is accurate to <0.1 pix.
    """
    all_ra = np.concatenate([np.asarray(m.ra) for m in metas])
    all_dec = np.concatenate([np.asarray(m.dec) for m in metas])
    ra_c = 0.5 * (all_ra.min() + all_ra.max())
    dec_c = 0.5 * (all_dec.min() + all_dec.max())
    cosd = np.cos(np.deg2rad(dec_c))

    dx_arcsec = (all_ra.max() - all_ra.min()) * cosd * 3600.0 + 2 * padding_arcsec
    dy_arcsec = (all_dec.max() - all_dec.min()) * 3600.0 + 2 * padding_arcsec
    nx = int(np.ceil(dx_arcsec / pixel_scale_arcsec))
    ny = int(np.ceil(dy_arcsec / pixel_scale_arcsec))

    w = WCS(naxis=2)
    w.wcs.ctype = ['RA---TAN', 'DEC--TAN']
    w.wcs.crval = [ra_c, dec_c]
    w.wcs.crpix = [nx / 2.0 + 0.5, ny / 2.0 + 0.5]
    w.wcs.cdelt = [-pixel_scale_arcsec / 3600.0, pixel_scale_arcsec / 3600.0]
    return w, (ny, nx)


def _field_wcs(metas, pixel_scale_arcsec, padding_arcsec, tangent_point):
    """The field's exposure-map grid, windowed to enclose ``metas``.

    A north-up TAN projection with the field's tangent point at the center of
    a pixel. That fixes one lattice of pixels per field and scale; the window
    is the smallest block of whole lattice pixels that holds every polygon
    plus the padding. ``CRPIX`` is therefore always an integer, and any two
    maps of the field at this scale are registered: the same pixels where they
    overlap, a whole-pixel ``CRPIX`` difference between them.
    """
    scale = pixel_scale_arcsec / 3600.0
    w = WCS(naxis=2)
    w.wcs.ctype = ['RA---TAN', 'DEC--TAN']
    w.wcs.crval = [float(tangent_point[0]), float(tangent_point[1])]
    w.wcs.cdelt = [-scale, scale]
    w.wcs.crpix = [1.0, 1.0]        # tangent point = center of lattice pixel (0, 0)
    all_ra = np.concatenate([np.asarray(m.ra, float) for m in metas])
    all_dec = np.concatenate([np.asarray(m.dec, float) for m in metas])
    x, y = w.all_world2pix(all_ra, all_dec, 0)
    if not (np.all(np.isfinite(x)) and np.all(np.isfinite(y))):
        raise ValueError(
            f'an exposure footprint does not project onto the tangent plane of '
            f'the field (tangent point {tuple(tangent_point)}); check the '
            f"field's tangent_point and its exposure selection")
    pad = padding_arcsec / pixel_scale_arcsec
    ix0, ix1 = int(np.floor(x.min() - pad)), int(np.ceil(x.max() + pad))
    iy0, iy1 = int(np.floor(y.min() - pad)), int(np.ceil(y.max() + pad))
    w.wcs.crpix = [1.0 - ix0, 1.0 - iy0]
    return w, (iy1 - iy0 + 1, ix1 - ix0 + 1)


def _grid_metas(field, stage, own_metas, filter_list, cache):
    """Every exposure the field's grid has to enclose: the metas already
    collected for ``filter_list`` plus those of the field's other filters.
    Only footprints are used; no map is built for the other filters here.
    """
    metas = [m for filt in filter_list for m in own_metas[filt]]
    for filt in field.filters:
        if filt not in filter_list:
            metas += _collect_metas(field, filt, stage, cache=cache)
    return metas


def _same_grid(header, wcs, shape):
    """Whether a map on disk is on exactly this grid."""
    try:
        if (int(header['NAXIS2']), int(header['NAXIS1'])) != tuple(shape):
            return False
        have = WCS(header)
        return bool(
            np.allclose(have.wcs.crval, wcs.wcs.crval, rtol=0, atol=1e-9)
            and np.allclose(have.wcs.crpix, wcs.wcs.crpix, rtol=0, atol=1e-6)
            and np.allclose(have.wcs.cdelt, wcs.wcs.cdelt, rtol=0, atol=1e-12)
            and list(have.wcs.ctype) == list(wcs.wcs.ctype))
    except (KeyError, ValueError):
        return False


def _coverage_hook(field, stage):
    """The field's own per-exposure footprint, if its instrument has one.

    ``field.expmap_coverage(path, wcs, shape)`` returns the map pixels one
    calibrated exposure covers (an image of 0 and 1), or ``None`` to use the
    ``S_REGION`` polygon. MIRI has one: its ``S_REGION`` outlines the whole
    array, coronagraph fields included (``miri/footprint.py``). The ``uncal``
    quick-look has no solved WCS and always uses ``S_REGION``.
    """
    if stage != 'canonical':
        return None
    return getattr(field, 'expmap_coverage', None)


def _accumulate_expmap(metas, wcs, shape, *, desc='', coverage=None):
    """Sum footprint masks × XPOSURE across all exposures into one map. A
    footprint is ``coverage(path, wcs, shape)`` where that gives one, else
    the ``S_REGION`` polygon."""
    expmap = np.zeros(shape, dtype=np.float32)
    for m in tqdm.tqdm(metas, desc=desc):
        own = coverage(m.path, wcs, shape) if coverage is not None else None
        if own is not None:
            expmap += np.asarray(own, dtype=np.float32) * m.xposure
            continue
        vertices = SkyCoord(ra=m.ra, dec=m.dec, unit='deg', frame='icrs')
        sky_reg = PolygonSkyRegion(vertices=vertices)
        pix_reg = sky_reg.to_pixel(wcs)
        mask = pix_reg.to_mask().to_image(shape)
        if mask is None:
            continue
        expmap += np.asarray(mask, dtype=np.float32) * m.xposure
    return expmap


def _write_fits(path, expmap, wcs, *, field_name, filter_name, stage, metas,
                footprint='sregion'):
    hdr = wcs.to_header()
    hdr['BUNIT'] = ('s', 'Pixel value is exposure time in seconds')
    hdr['EXTNAME'] = 'EXPMAP'
    hdr['FIELD'] = (field_name, 'Campfire field name')
    hdr['FILTER'] = (filter_name.upper(), 'Filter')
    hdr['STAGE'] = (stage, "Source stage: 'uncal' or 'canonical'")
    hdr['FOOTPRNT'] = (footprint, "Footprints: 'sregion' or 'pixels'")
    hdr['NEXP'] = (len(metas), 'Number of contributing exposures')
    hdr['TEXPTOT'] = (float(sum(m.xposure for m in metas)),
                      'Sum of XPOSURE across all exposures [s]')
    n_cov = int(np.count_nonzero(expmap > 0))
    hdr['AREA'] = (round(n_cov * proj_plane_pixel_area(wcs) * 3600.0, 6),
                   'Covered area [arcmin2] (nonzero pixels)')
    fits.writeto(path, expmap, header=hdr, overwrite=True)


def _render_expmap_figure(path, data, wcs, *, title, cbar_label,
                          vmin=None, vmax=None, dark=False,
                          tile_outlines=None):
    """Render one exposure map (per-filter or stacked layout) to ``path``.

    ``vmin``/``vmax`` default to the map's own nonzero min/max; the per-filter
    caller overrides both with values shared across all filters so the plots
    are identical apart from the data. ``title=None`` omits the title entirely
    — used by the deployable PNGs, where the web page already labels the plot.

    ``dark=True`` produces the deployable web plot on a dark plot well
    (matching CAMPFIRE's map + spectrum wells, which stay dark in both app
    themes); ``dark=False`` keeps the light local-diagnostic look. Zeros are
    masked so the off-footprint background renders via ``set_bad`` and stays
    distinct from the lowest exposure values. ``tile_outlines`` is an optional
    list of ``(name, [[ra, dec], ...])`` footprints drawn as thin polygons —
    used by the field layout plot. Returns ``False`` (writing nothing) when the
    map is all zero.
    """
    import matplotlib.pyplot as plt
    import matplotlib as mpl

    nonzero = data[data > 0]
    if nonzero.size == 0:
        log('  expmap is all zero; skipping plot')
        return False

    if vmin is None:
        vmin = max(float(nonzero.min()), 1.0)
    if vmax is None:
        vmax = float(nonzero.max())
    if vmax <= vmin:
        vmax = vmin * 10
    norm = mpl.colors.LogNorm(vmin=vmin, vmax=vmax)
    masked = np.ma.masked_where(data <= 0, data)

    bg = '#0d0b12' if dark else 'white'
    fg = '#c9c4d6' if dark else 'black'
    grid_c = '#4a4a5a' if dark else 'lightgray'
    tile_c = '#e6e1f0' if dark else '#333333'

    fig = plt.figure(figsize=(7.5, 6.5), dpi=200, constrained_layout=True)
    fig.patch.set_facecolor(bg)
    ax = fig.add_subplot(111, projection=wcs)
    ax.set_facecolor(bg)
    cmap = mpl.colormaps['magma'].copy()
    cmap.set_bad(bg if dark else 'w')
    # zorder behind the axes so the grid, in-pointing ticks, frame, and tile
    # outlines all render on top of the map rather than being covered by it.
    im = ax.imshow(masked, origin='lower', cmap=cmap, norm=norm,
                   interpolation='nearest', zorder=-1)
    # Force the main panel square regardless of field geometry so the deployed
    # web layout stays predictable. The WCS aspect stays equal (no stretching);
    # a non-square field simply pads with background above/below or left/right.
    ax.set_box_aspect(1)

    ax.coords[0].set_major_formatter('hh:mm:ss')
    ax.coords[1].set_major_formatter('dd:mm:ss')
    ax.coords[0].set_axislabel('RA', color=fg)
    ax.coords[1].set_axislabel('Dec', color=fg)
    ax.grid(color=grid_c, lw=0.4, alpha=0.6)
    # Tick direction 'in' on the main panel only — the colorbar keeps its
    # default outward ticks.
    for coord in ax.coords:
        coord.set_ticks(direction='in')
    if dark:
        for coord in ax.coords:
            coord.set_ticklabel(color=fg)
            coord.set_ticks(color=fg)
        ax.coords.frame.set_color(fg)

    if tile_outlines:
        import matplotlib.patheffects as path_effects

        # Stroke outlines/labels with the background colour so they stay
        # readable over both the bright (pale) and dark ends of the colormap.
        stroke = [path_effects.withStroke(linewidth=2.5, foreground=bg)]
        world = ax.get_transform('world')
        for name, corners in tile_outlines:
            ras = [c[0] for c in corners] + [corners[0][0]]
            decs = [c[1] for c in corners] + [corners[0][1]]
            ax.plot(ras, decs, transform=world, color=tile_c,
                    lw=1.5, path_effects=stroke)
            ax.text(float(np.mean([c[0] for c in corners])),
                    float(np.mean([c[1] for c in corners])),
                    name, transform=world, color=tile_c, fontsize=10,
                    fontweight='bold', ha='center', va='center',
                    path_effects=stroke)

    if title:
        ax.set_title(title, fontsize=10, color=fg)
    cbar = fig.colorbar(im, ax=ax, orientation='vertical',
                        shrink=0.85, pad=0.02)
    cbar.set_label(cbar_label, color=fg)
    if dark:
        cbar.ax.yaxis.set_tick_params(color=fg)
        cbar.outline.set_edgecolor(fg)
        plt.setp(plt.getp(cbar.ax, 'yticklabels'), color=fg)

    fig.savefig(path, facecolor=bg)
    plt.close(fig)
    return True


# The longest side, in pixels, of a depth image for the web.
_VIEW_MAX_PIX = 1024
# The PNG text chunk that places a depth image on the sky.
_VIEW_CHUNK = 'campfire'


def _view_grid(expmap, wcs, max_pix=_VIEW_MAX_PIX):
    """The map averaged over ``f`` x ``f`` blocks, and where that puts it.

    ``f`` is the smallest whole number that brings the longest side within
    ``max_pix``. The blocks are counted from the pixel of the tangent point
    (``CRPIX``), so the same sky falls in the same block when the window of
    the field's lattice grows. Returns ``(view, crpix, f)``: ``crpix`` is the
    tangent point in the view's pixels, FITS convention (1-based, counted
    from the southern row).
    """
    ny, nx = expmap.shape
    f = max(1, -(-max(ny, nx) // int(max_pix)))
    px = float(wcs.wcs.crpix[0]) - 1.0
    py = float(wcs.wcs.crpix[1]) - 1.0
    left = (-int(round(px))) % f
    bottom = (-int(round(py))) % f
    right = (-(nx + left)) % f
    top = (-(ny + bottom)) % f
    padded = np.pad(np.asarray(expmap, dtype=np.float64),
                    ((bottom, top), (left, right)))
    view = padded.reshape(padded.shape[0] // f, f,
                          padded.shape[1] // f, f).mean(axis=(1, 3))
    crpix = [(px + left + 0.5) / f + 0.5, (py + bottom + 0.5) / f + 0.5]
    return view, crpix, f


def _write_depth_png(path, expmap, wcs, *, field_name, filter_name):
    """Write one filter's depth image for the web (module docstring).

    Rows are stored north first, as an image is. Returns ``False`` (writing
    nothing) when the map is all zero.
    """
    from PIL import Image
    from PIL.PngImagePlugin import PngInfo

    if not np.any(expmap > 0):
        log('  expmap is all zero; skipping depth image')
        return False
    view, crpix, f = _view_grid(expmap, wcs)
    seconds = np.clip(np.rint(view), 0, 2 ** 24 - 1).astype(np.uint32)
    rgb = np.stack([seconds >> 16, (seconds >> 8) & 255, seconds & 255],
                   axis=-1).astype(np.uint8)
    scale = float(abs(wcs.wcs.cdelt[1])) * 3600.0 * f
    meta = PngInfo()
    meta.add_text(_VIEW_CHUNK, json.dumps({
        'version': 1,
        'field': field_name,
        'filter': filter_name,
        'unit': 's',
        'crval': [float(v) for v in wcs.wcs.crval],
        'crpix': [round(float(v), 6) for v in crpix],
        'scale_arcsec': round(scale, 9),
        'texp_max_s': int(seconds.max()),
    }, separators=(',', ':')))
    Image.fromarray(rgb[::-1], 'RGB').save(path, 'PNG', pnginfo=meta,
                                           optimize=True)
    return True


def _footprint_rings(covered, wcs):
    """The outline of the covered pixels, as rings of ``[ra, dec]``.

    Traced on the map's own pixels (so it holds for a footprint of pixels as
    for one of ``S_REGION`` polygons), then thinned: a vertex that moves the
    line by less than a pixel, or a two-thousandth of the map where that is
    more, is dropped, and so is a ring of under four pixels. A hole in the
    coverage is a ring of its own.
    """
    import contourpy
    from shapely.geometry import Polygon

    mask = np.pad(np.asarray(covered, dtype=np.float32), 1)
    if not mask.any():
        return []
    tol = max(1.0, max(mask.shape) / 2000.0)
    rings = []
    for line in contourpy.contour_generator(z=mask).lines(0.5):
        if len(line) < 4:
            continue
        poly = Polygon(line)
        if poly.area < 4.0:
            continue
        xy = np.asarray(poly.exterior.simplify(tol).coords) - 1.0   # undo the pad
        ra, dec = wcs.all_pix2world(xy[:, 0], xy[:, 1], 0)
        rings.append([[round(float(r), 6), round(float(d), 6)]
                      for r, d in zip(ra, dec)])
    return rings


def _write_region_file(path, per_filter_metas):
    """Write a single ds9 fk5 polygon region file with one color per filter."""
    lines = [
        '# Region file format: DS9 version 4.1',
        'global dashlist=8 3 width=1 font="helvetica 8 normal roman"',
        'fk5',
    ]
    for i, (filt, metas) in enumerate(per_filter_metas):
        color = _REG_COLORS[i % len(_REG_COLORS)]
        for m in metas:
            coords = ','.join(f'{r:.7f},{d:.7f}'
                              for r, d in zip(m.ra, m.dec))
            lines.append(
                f'polygon({coords}) # color={color} '
                f'text={{{filt}:{m.rootname}}}'
            )
    with open(path, 'w') as fh:
        fh.write('\n'.join(lines) + '\n')


def _load_metadata_cache(cache_path: str) -> Dict[str, dict]:
    """Load the on-disk metadata cache. Returns ``{}`` on any failure
    (missing file, corrupted JSON, version mismatch)."""
    try:
        with open(cache_path) as fh:
            data = json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    if data.get('version') != _CACHE_VERSION:
        return {}
    return data.get('entries', {})


def _save_metadata_cache(cache_path: str, entries: Dict[str, dict]) -> None:
    """Atomically write the metadata cache (write to .tmp then rename)."""
    tmp_path = cache_path + '.tmp'
    payload = {'version': _CACHE_VERSION, 'entries': entries}
    try:
        with open(tmp_path, 'w') as fh:
            json.dump(payload, fh)
        os.replace(tmp_path, cache_path)
    except OSError as e:
        log(f'  warning: failed to write expmap metadata cache ({e})')


def _meta_from_cache_entry(path, entry):
    return _ExposureMeta(
        path=path,
        rootname=entry['rootname'],
        xposure=float(entry['xposure']),
        ra=list(entry['ra']),
        dec=list(entry['dec']),
    )


def _cache_entry_from_meta(meta, stat_key):
    mtime_ns, size = stat_key
    return {
        'mtime_ns': int(mtime_ns),
        'size': int(size),
        'rootname': meta.rootname,
        'xposure': float(meta.xposure),
        'ra': list(meta.ra),
        'dec': list(meta.dec),
    }


def _read_metadata_safe(path):
    """``_read_metadata`` wrapped with the original error/missing-key logging.
    Returns ``None`` on either failure mode."""
    try:
        meta = _read_metadata(path)
    except Exception as e:
        log(f'  {os.path.basename(path)}: header read failed ({e}); skipping')
        return None
    if meta is None:
        log(f'  {os.path.basename(path)}: missing XPOSURE or S_REGION; skipping')
    return meta


def _collect_metas(field, filter_name, stage, *,
                   cache: Optional[Dict[str, dict]] = None,
                   n_threads: int = _DEFAULT_SCAN_THREADS):
    """Header-only pass across all matching files for one filter.

    When ``cache`` is supplied, files whose ``(mtime_ns, size)`` match a
    cached entry skip the FITS open entirely. Cache misses are scanned
    in parallel via a thread pool — header reads are I/O-bound and
    threads release the GIL during reads, so this gives near-linear
    speedup against IOPS-limited backends (network FS, slow disks).
    The cache is mutated in place; the caller is responsible for
    persisting it.
    """
    if stage == 'uncal':
        files = field.get_uncal_files(filter_name)
    elif stage == 'canonical':
        files = field.get_exposure_files(filter_name)
    else:
        raise ValueError(
            f"unknown stage {stage!r} (use 'uncal' or 'canonical')")

    metas: List[_ExposureMeta] = []
    misses: List[tuple] = []
    hits = 0
    for f in files:
        path = os.path.abspath(f)
        try:
            st = os.stat(path)
        except FileNotFoundError:
            log(f'  {os.path.basename(path)}: not found; skipping')
            continue
        stat_key = (st.st_mtime_ns, st.st_size)
        entry = cache.get(path) if cache is not None else None
        if (entry is not None
                and entry.get('mtime_ns') == stat_key[0]
                and entry.get('size') == stat_key[1]):
            metas.append(_meta_from_cache_entry(path, entry))
            hits += 1
        else:
            misses.append((path, stat_key))

    if not misses:
        return metas

    desc = f'[{filter_name}] scanning headers'
    if hits:
        desc += f' (cached {hits})'

    def _store(path, stat_key, meta):
        if meta is not None:
            metas.append(meta)
            if cache is not None:
                cache[path] = _cache_entry_from_meta(meta, stat_key)

    if n_threads <= 1 or len(misses) == 1:
        with tqdm.tqdm(total=len(misses), desc=desc,
                       unit='file', leave=False) as pbar:
            for path, stat_key in misses:
                _store(path, stat_key, _read_metadata_safe(path))
                pbar.update(1)
        return metas

    with concurrent.futures.ThreadPoolExecutor(
            max_workers=min(n_threads, len(misses))) as ex:
        futures = {ex.submit(_read_metadata_safe, path): (path, stat_key)
                   for path, stat_key in misses}
        with tqdm.tqdm(total=len(misses), desc=desc,
                       unit='file', leave=False) as pbar:
            for fut in concurrent.futures.as_completed(futures):
                path, stat_key = futures[fut]
                _store(path, stat_key, fut.result())
                pbar.update(1)
    return metas


def _expmap_stem(field_name, filter_name, stage):
    """Filename stem for a per-filter expmap.

    The ``canonical`` map is the fiducial, deployable coverage map and carries no
    stage decoration (``expmap_<field>_<filter>``) — to a user it is simply *the*
    exposure map, the default rather than one option among several. The ``uncal``
    map is a reducer-only quick-look and keeps an explicit ``_uncal`` suffix so it
    never collides with the fiducial map and the deploy step can pick up only the
    undecorated one.
    """
    stem = f'expmap_{field_name}_{filter_name}'
    if stage != 'canonical':
        stem += f'_{stage}'
    return stem


def _expmap_paths(base_dir, field_name, filter_name, stage):
    """Per-filter FITS + PDF + PNG paths.

    Expmaps live in the filter directory alongside the mosaics/exposures
    (``<base_dir>/<filter>/``) so the deployed FITS/PNG carry a real filter in
    the registry — same key shape as every other per-filter NIRCam product.
    ``base_dir`` is the per-field products dir.
    """
    base = os.path.join(base_dir, filter_name,
                        _expmap_stem(field_name, filter_name, stage))
    return base + '.fits', base + '.pdf', base + '.png'


def _nz_range(expmap):
    """Return (min, max) of strictly-positive pixels, or (None, None)."""
    nz = expmap[expmap > 0]
    if nz.size == 0:
        return None, None
    return float(nz.min()), float(nz.max())


def _accumulate_filter(args):
    """Parallel worker: build (or reuse) one filter's FITS and report
    nonzero pixel range.

    Returns ``(filter_name, metas, fits_path, nz_min, nz_max)``. Only
    the scalar range crosses the multiprocessing boundary — the full
    array stays on disk so pool workers don't pickle large buffers.
    """
    (field, filter_name, stage, wcs, shape, metas,
     out_dir, overwrite) = args

    fits_path, _, _ = _expmap_paths(out_dir, field.name, filter_name, stage)

    if not metas:
        log(f'[{filter_name}] no {stage} files found; skipping')
        return filter_name, [], None, None, None

    coverage = _coverage_hook(field, stage)
    footprint = 'pixels' if coverage is not None else 'sregion'

    if not overwrite and os.path.exists(fits_path):
        # Reused only when it is the map this run would build: on the current
        # grid, of the current exposures. A map on another grid would be drawn
        # and stacked against the wrong pixels; one from before exposures were
        # added or dropped would under- or over-state the depth.
        stale = None
        with fits.open(fits_path, memmap=False) as hdul:
            hdr = hdul['EXPMAP'].header
            if not _same_grid(hdr, wcs, shape):
                stale = 'it is on another grid'
            elif hdr.get('FOOTPRNT', 'sregion') != footprint:
                stale = 'its footprints are of another kind'
            elif hdr.get('NEXP') != len(metas):
                stale = (f"it holds {hdr.get('NEXP')} exposure(s), "
                         f'{len(metas)} are selected now')
            elif not np.isclose(float(hdr.get('TEXPTOT', np.nan)),
                                sum(m.xposure for m in metas),
                                rtol=1e-6, atol=1e-3):
                stale = 'the exposure times of its inputs changed'
            if stale is None:
                log(f'[{filter_name}] FITS up to date; loading nz-range '
                    f'for shared colorbar')
                nz_min, nz_max = _nz_range(hdul['EXPMAP'].data)
                return filter_name, metas, fits_path, nz_min, nz_max
        log(f'[{filter_name}] rebuilding {os.path.basename(fits_path)}: {stale}')

    expmap = _accumulate_expmap(metas, wcs, shape,
                                desc=f'[{filter_name}] stacking',
                                coverage=coverage)
    os.makedirs(os.path.dirname(fits_path), exist_ok=True)
    _write_fits(fits_path, expmap, wcs,
                field_name=field.name, filter_name=filter_name,
                stage=stage, metas=metas, footprint=footprint)
    log(f'[{filter_name}] wrote {os.path.basename(fits_path)}')
    nz_min, nz_max = _nz_range(expmap)
    return filter_name, metas, fits_path, nz_min, nz_max


def _render_filter_plots(field_name, filter_name, stage, metas, fits_path,
                         out_dir, wcs, vmin, vmax, tile_outlines=None):
    """Re-read the filter FITS; render the light PDF and write the depth image.

    The PDF is the local diagnostic and carries a title; the fiducial
    canonical stage is undecorated there too, so only the reducer-only
    ``uncal`` quick-look labels its stage. It shares the invocation-wide
    ``vmin``/``vmax`` so tabbing through filters shows the same colour scale,
    and has the ``tile_outlines`` (the footprints drawn on
    ``<field>_layout.png``) overlaid so a single filter's coverage can be read
    against the tile grid. The depth image is the web's, so only the
    canonical stage writes one.
    """
    _, pdf_path, png_path = _expmap_paths(out_dir, field_name, filter_name,
                                          stage)
    with fits.open(fits_path, memmap=False) as hdul:
        expmap = np.asarray(hdul['EXPMAP'].data, dtype=np.float32)
    title = f'{field_name} · {filter_name.upper()} · N={len(metas)}'
    if stage != 'canonical':
        title = f'{field_name} · {filter_name.upper()} · {stage} · N={len(metas)}'
    _render_expmap_figure(pdf_path, expmap, wcs, title=title,
                          cbar_label='Exposure time [s]',
                          vmin=vmin, vmax=vmax, dark=False,
                          tile_outlines=tile_outlines)
    wrote = os.path.basename(pdf_path)
    if stage == 'canonical' and _write_depth_png(
            png_path, expmap, wcs, field_name=field_name,
            filter_name=filter_name):
        wrote += f' + {os.path.basename(png_path)}'
    log(f'[{filter_name}] wrote {wrote}')
    return pdf_path


def _layout_paths(base_dir, field_name, stage):
    """Field layout plot (PNG) + coverage summary (JSON) at the products root.

    The fiducial ``canonical`` layout is undecorated (``<field>_layout.png``);
    the reducer-only ``uncal`` quick-look keeps a ``_uncal`` suffix so the two
    never collide and the deploy step picks up only the canonical one.
    """
    stem = f'{field_name}_layout'
    if stage != 'canonical':
        stem += f'_{stage}'
    base = os.path.join(base_dir, stem)
    return base + '.png', base + '.json'


def _collect_tile_outlines(field):
    """Tile footprints as ``[(name, corners), ...]`` for the plot overlays.

    Decorative and best-effort: a bad or missing ``[tiles]`` entry never blocks
    a plot, so a broken tile is logged and skipped rather than raised. Fields
    without a ``[tiles]`` block yield an empty list (coverage only).
    """
    tile_outlines = []
    for tname in (getattr(field, 'tiles', None) or {}):
        try:
            tile_outlines.append((tname, field.get_tile_corners(tname)))
        except Exception as e:  # noqa: BLE001 - decorative overlay, never fatal
            log(f'  expmap: skipping tile {tname} outline ({e})')
    return tile_outlines


def _render_layout(out_dir, field, stage, results, wcs, pixel_scale,
                   tile_outlines, texp_total, texp_range=None):
    """Stack every per-filter expmap into the field layout plot + JSON summary.

    The stack is the per-pixel sum of exposure across all filters (the
    "stacked exposure map"); the exact survey area is the area of its non-zero
    pixels. Writes ``<field>_layout.png`` (dark, with tile outlines + axes +
    colorbar so it stands alone as a cfpipe product) and ``<field>_layout.json``
    (coverage area and its outline, per-filter areas, filters, total exposure,
    and ``texp_range``, the per-filter maps' shared colour range) for the
    deploy/DB layer to surface on the web.
    """
    built = [(name, metas, fp)
             for name, metas, fp, *_ in results if fp and metas]
    if not built:
        return

    pix_area_deg2 = proj_plane_pixel_area(wcs)
    stack = None
    per_filter_area = {}
    for name, _metas, fp in built:
        with fits.open(fp, memmap=False) as hdul:
            arr = np.asarray(hdul['EXPMAP'].data, dtype=np.float64)
            area = hdul['EXPMAP'].header.get('AREA')
        if area is None:
            # Cached FITS written before the AREA card existed: recompute the
            # per-filter area from the array on the shared WCS rather than
            # reporting a spurious zero.
            area = int(np.count_nonzero(arr > 0)) * pix_area_deg2 * 3600.0
        per_filter_area[name] = float(area)
        stack = arr if stack is None else stack + arr

    n_cov = int(np.count_nonzero(stack > 0))
    area_deg2 = n_cov * pix_area_deg2
    area_arcmin2 = area_deg2 * 3600.0

    png_path, json_path = _layout_paths(out_dir, field.name, stage)
    filters = [name for name, _, _ in built]
    ok = _render_expmap_figure(
        png_path, stack, wcs, title=None,
        cbar_label='Total exposure [s]',
        dark=True, tile_outlines=tile_outlines,
    )

    summary = {
        'field': field.name,
        'stage': stage,
        'pixel_scale_arcsec': float(pixel_scale),
        # The grid of every map of this run (and, for the canonical maps, of
        # every map of the field at this scale, up to the window).
        'grid': {'crval': [float(v) for v in wcs.wcs.crval],
                 'crpix': [float(v) for v in wcs.wcs.crpix],
                 'naxis': [int(stack.shape[1]), int(stack.shape[0])]},
        'n_filters': len(filters),
        'filters': filters,
        'n_tiles': len(tile_outlines),
        'coverage_area_arcmin2': round(area_arcmin2, 6),
        'coverage_area_deg2': round(area_deg2, 8),
        'per_filter_area_arcmin2': {k: round(v, 6)
                                    for k, v in per_filter_area.items()},
        'texp_total_s': float(texp_total),
        # The per-filter maps' shared colour range (s), and the outline of the
        # covered area, for the web's coverage panel.
        'texp_range_s': ([float(texp_range[0]), float(texp_range[1])]
                         if texp_range and None not in texp_range else None),
        'footprint': _footprint_rings(stack > 0, wcs),
    }
    with open(json_path, 'w') as fh:
        json.dump(summary, fh, indent=2)
    log(f'wrote {os.path.basename(json_path)}'
        + (f' + {os.path.basename(png_path)}' if ok else '')
        + f' (area {area_arcmin2:.1f} arcmin², {len(filters)} filters)')


def run_expmap(
    field: Field,
    *,
    filters: Optional[List[str]] = None,
    stage: str = 'canonical',
    pixel_scale: float = 0.5,
    padding: float = 30.0,
    out_dir: Optional[str] = None,
    n_processes: int = 1,
    overwrite: bool = False,
):
    """Build per-filter exposure maps + a combined region file.

    Parameters
    ----------
    field
        Loaded ``Field`` with ``setup_workspace()`` already called.
    filters
        Filters to process. Defaults to ``field.filters``.
    stage
        ``'uncal'`` (raw, fast quick-look) or ``'canonical'`` (processed
        canonical exposures post-jhat).
    pixel_scale
        Output pixel scale in arcsec/pix. Coarse by design.
    padding
        Sky padding in arcsec around the union footprint.
    out_dir
        Base products directory. Per-filter FITS + PDFs land in
        ``<out_dir>/<filter>/``; the combined footprints ``.reg`` and the
        metadata cache land at its root. Defaults to ``field.products_dir``
        (``products/nircam/<field>/``).
    n_processes
        Per-filter parallelism (one filter per worker).
    overwrite
        Rebuild even when both the FITS and PDF already exist.
    """
    if stage not in ('uncal', 'canonical'):
        raise ValueError(
            f"stage must be 'uncal' or 'canonical', got {stage!r}")

    filter_list = list(filters) if filters else list(field.filters)
    if not filter_list:
        log('No filters specified or defined for field; nothing to do.')
        return

    if out_dir is None:
        out_dir = field.products_dir
    os.makedirs(out_dir, exist_ok=True)

    log(f'Expmap: field={field.name}, filters={filter_list}, '
        f'stage={stage}, pixel_scale={pixel_scale}"/pix, out_dir={out_dir}')

    cache_path = os.path.join(out_dir, _CACHE_FILENAME)
    cache = _load_metadata_cache(cache_path)
    if cache:
        log(f'Loaded metadata cache: {len(cache)} entries '
            f'({os.path.basename(cache_path)})')

    # Phase 1: scan headers for every filter. Per-filter scan is
    # internally thread-parallel; outer loop is sequential so the tqdm
    # bars don't fight each other.
    per_filter_metas = {}
    for filt in filter_list:
        metas = _collect_metas(field, filt, stage, cache=cache)
        per_filter_metas[filt] = metas
        log(f'[{filt}] {len(metas)} {stage} exposures')

    all_metas = [m for ms in per_filter_metas.values() for m in ms]
    if not all_metas:
        _save_metadata_cache(cache_path, cache)
        log('No exposures found across any filter; nothing to do.')
        return

    # Phase 2: the grid. For the canonical maps it is the field's (module
    # docstring): a fixed pixel lattice, windowed to enclose the exposures of
    # every filter of the field on this machine, so this run's maps are
    # registered with every other map of the field. The uncal quick-look keeps
    # a grid centered on the footprints of this run's filters.
    tangent_point = getattr(field, 'tangent_point', None)
    if stage == 'canonical' and tangent_point is not None:
        grid_metas = _grid_metas(field, stage, per_filter_metas,
                                 filter_list, cache)
        _save_metadata_cache(cache_path, cache)
        wcs, shape = _field_wcs(grid_metas, pixel_scale, padding, tangent_point)
        log(f"Field grid: {shape[1]}×{shape[0]} @ {pixel_scale}\"/pix on the "
            f"field's pixel lattice (tangent point "
            f"{float(tangent_point[0]):.6f}, {float(tangent_point[1]):.6f}); "
            f'window encloses {len(grid_metas)} exposure(s)')
    else:
        _save_metadata_cache(cache_path, cache)
        wcs, shape = _auto_wcs(all_metas, pixel_scale, padding)
        log(f'Shared WCS across {len(filter_list)} filters: '
            f'{shape[1]}×{shape[0]} @ {pixel_scale}"/pix')

    # Phase 3a: per-filter accumulation (parallelizable across filters).
    # Workers write FITS to disk and return only the nonzero pixel range
    # — avoids pickling large arrays back through the pool.
    work = [(field, f, stage, wcs, shape, per_filter_metas[f],
             out_dir, overwrite)
            for f in filter_list]

    if n_processes <= 1 or len(work) == 1:
        results = [_accumulate_filter(w) for w in work]
    else:
        ctx = mp.get_context('spawn')
        with ctx.Pool(processes=min(n_processes, len(work))) as pool:
            results = pool.map(_accumulate_filter, work)

    # Phase 3b: shared colorbar — vmin/vmax from the union of nonzero
    # pixels across every filter, so PDFs are visually identical apart
    # from the actual data.
    mins = [r[3] for r in results if r[3] is not None]
    maxes = [r[4] for r in results if r[4] is not None]
    if mins and maxes:
        global_vmin = max(min(mins), 1.0)
        global_vmax = max(maxes)
        if global_vmax <= global_vmin:
            global_vmax = global_vmin * 10
        log(f'Shared colorbar: vmin={global_vmin:.1f} s, '
            f'vmax={global_vmax:.1f} s '
            f'(LogNorm across {len(mins)} filters)')
    else:
        global_vmin = global_vmax = None

    # Tile footprints overlaid on every plot (per-filter maps + the layout),
    # matching how the layout draws them. Collected once, up front, so a
    # partial-filter rerun still shows tiles on the per-filter maps even though
    # it skips the full-field layout below.
    tile_outlines = _collect_tile_outlines(field)

    # Phase 3c: per-filter plots (light PDF) and depth images. Always regenerated
    # (cheap; the shared norm is invocation-dependent so a cached plot from a
    # prior run with a different filter set would not match the colorbar).
    for filter_name, metas, fits_path, _, _ in results:
        if fits_path is None or not metas:
            continue
        _render_filter_plots(field.name, filter_name, stage, metas, fits_path,
                             out_dir, wcs, global_vmin, global_vmax,
                             tile_outlines=tile_outlines)

    # Phase 3d: field layout — stack of every per-filter expmap with tile
    # outlines + the exact survey area (non-zero pixels of the stack). Only a
    # full-field run may (over)write the canonical layout + coverage area: a
    # filtered rerun stacks a subset and would publish an under-reported survey
    # area over the complete one, so partial runs skip the layout entirely.
    if set(filter_list) >= set(field.filters):
        _render_layout(out_dir, field, stage, results, wcs, pixel_scale,
                       tile_outlines, float(sum(m.xposure for m in all_metas)),
                       texp_range=(global_vmin, global_vmax))
    else:
        missing = sorted(set(field.filters) - set(filter_list))
        log(f'Partial filter run (field filters missing: {missing}); '
            f'skipping {field.name}_layout to preserve the full-field coverage.')

    reg_metas = [(name, metas)
                 for name, metas, *_ in results if metas]
    if reg_metas:
        # Fiducial canonical footprints are undecorated (footprints.reg); the
        # uncal quick-look keeps its stage suffix so the two don't overwrite.
        reg_name = 'footprints.reg' if stage == 'canonical' else f'footprints_{stage}.reg'
        reg_path = os.path.join(out_dir, reg_name)
        _write_region_file(reg_path, reg_metas)
        n_poly = sum(len(m) for _, m in reg_metas)
        log(f'wrote {os.path.basename(reg_path)} '
            f'({n_poly} polygons across {len(reg_metas)} filters)')
    else:
        log('No new exposures stacked; .reg file not written.')
