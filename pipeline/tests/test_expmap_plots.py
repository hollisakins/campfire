"""Tests for expmap plot outputs: the depth image for the web, the field layout
plot, per-filter ``AREA`` header, and the coverage/area JSON summary.

Pure numpy / matplotlib / astropy — no CRDS/jwst. Exercises the new plot and
survey-area code paths on synthetic exposure maps built from a couple of
overlapping S_REGION polygons, plus a ``Field`` loaded from an in-memory
``fields.toml`` for the tile-outline geometry.
"""

import json
import textwrap

import matplotlib

matplotlib.use('Agg')

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs.utils import proj_plane_pixel_area

from campfire_pipeline.imaging import expmap as em
from campfire_pipeline.nircam.field import Field


def _synthetic_expmap(pixel_scale=0.5, padding=15.0):
    """Real TAN WCS + expmap array from two overlapping polygons."""
    metas = [
        em._ExposureMeta(path='a.fits', rootname='a', xposure=1000.0,
                         ra=[150.00, 150.02, 150.02, 150.00],
                         dec=[2.00, 2.00, 2.02, 2.02]),
        em._ExposureMeta(path='b.fits', rootname='b', xposure=500.0,
                         ra=[150.01, 150.03, 150.03, 150.01],
                         dec=[2.005, 2.005, 2.025, 2.025]),
    ]
    wcs, shape = em._auto_wcs(metas, pixel_scale, padding)
    arr = em._accumulate_expmap(metas, wcs, shape)
    return metas, wcs, shape, arr


def test_expmap_paths_canonical_and_uncal():
    fits_p, pdf_p, png_p = em._expmap_paths('/base', 'cosmos', 'f444w',
                                            'canonical')
    # per-filter products live in the filter subdir <base>/<filter>/
    assert fits_p.endswith('/f444w/expmap_cosmos_f444w.fits')
    assert pdf_p.endswith('/f444w/expmap_cosmos_f444w.pdf')
    assert png_p.endswith('/f444w/expmap_cosmos_f444w.png')
    # uncal quick-look keeps the stage suffix so it never collides
    f2, _p2, png2 = em._expmap_paths('/base', 'cosmos', 'f444w', 'uncal')
    assert f2.endswith('expmap_cosmos_f444w_uncal.fits')
    assert png2.endswith('expmap_cosmos_f444w_uncal.png')


def test_layout_paths_canonical_and_uncal():
    png, js = em._layout_paths('/base', 'cosmos', 'canonical')
    assert png.endswith('/cosmos_layout.png')
    assert js.endswith('/cosmos_layout.json')
    png_u, _js_u = em._layout_paths('/base', 'cosmos', 'uncal')
    assert png_u.endswith('/cosmos_layout_uncal.png')


def test_write_fits_area_header(tmp_path):
    metas, wcs, _shape, arr = _synthetic_expmap()
    out = tmp_path / 'expmap.fits'
    em._write_fits(str(out), arr, wcs, field_name='cosmos',
                   filter_name='f444w', stage='canonical', metas=metas)
    with fits.open(out) as hdul:
        hdr = hdul['EXPMAP'].header
    assert hdr['BUNIT'] == 's'
    expect = int(np.count_nonzero(arr > 0)) * proj_plane_pixel_area(wcs) * 3600
    assert hdr['AREA'] == pytest.approx(expect, rel=1e-6)
    assert hdr['AREA'] > 0


@pytest.mark.parametrize('dark', [False, True])
def test_render_figure(tmp_path, dark):
    _metas, wcs, _shape, arr = _synthetic_expmap()
    out = tmp_path / ('dark.png' if dark else 'light.pdf')
    ok = em._render_expmap_figure(str(out), arr, wcs, title='t',
                                  cbar_label='Exposure time [s]', dark=dark)
    assert ok is True
    assert out.exists() and out.stat().st_size > 0


def test_render_figure_no_title(tmp_path):
    # Deployable PNGs (per-filter + layout) pass title=None — the web page
    # embedding them already labels the plot.
    _metas, wcs, _shape, arr = _synthetic_expmap()
    out = tmp_path / 'untitled.png'
    ok = em._render_expmap_figure(str(out), arr, wcs, title=None,
                                  cbar_label='Exposure time [s]', dark=True)
    assert ok is True
    assert out.exists() and out.stat().st_size > 0


def test_render_figure_square_inticks_and_zorder(tmp_path, monkeypatch):
    # Change set: the main panel is forced square (predictable web layout),
    # its ticks point inward, and the imshow sits behind the axes so the grid,
    # ticks, and tile outlines render on top of the map. Capture the figure
    # before it is closed and introspect it.
    import warnings

    import matplotlib.pyplot as plt

    captured = {}
    real_close = plt.close
    monkeypatch.setattr(plt, 'close', lambda fig: captured.setdefault('fig', fig))

    _metas, wcs, _shape, arr = _synthetic_expmap()
    out = tmp_path / 'sq.png'
    ok = em._render_expmap_figure(str(out), arr, wcs, title=None,
                                  cbar_label='Exposure time [s]', dark=True)
    assert ok is True

    fig = captured['fig']
    ax = fig.axes[0]                       # main panel; colorbar is a later axes
    assert ax.get_box_aspect() == 1.0      # forced square
    images = ax.get_images()
    assert images and all(im.get_zorder() < 0 for im in images)  # behind axes
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')    # .ticks accessor is deprecated
        # get_tick_out() is False for direction='in'; both RA and Dec.
        assert ax.coords[0].ticks.get_tick_out() is False
        assert ax.coords[1].ticks.get_tick_out() is False
    real_close(fig)


def _filter_fits(tmp_path, stage='canonical'):
    metas, wcs, _shape, arr = _synthetic_expmap()
    fdir = tmp_path / 'f444w'
    fdir.mkdir()
    fp, _pdf, png = em._expmap_paths(str(tmp_path), 'cosmos', 'f444w', stage)
    em._write_fits(fp, arr, wcs, field_name='cosmos',
                   filter_name='f444w', stage=stage, metas=metas)
    return metas, wcs, arr, fp, png


def test_render_filter_plots_forward_tiles(tmp_path, monkeypatch):
    # The per-filter PDF carries the tile outlines, matching the layout plot;
    # the web's image of the filter is the depth image, not a second figure.
    metas, wcs, _arr, fp, png = _filter_fits(tmp_path)

    calls = []

    def _fake_render(path, data, wcs_, *, title, cbar_label, vmin=None,
                     vmax=None, dark=False, tile_outlines=None):
        calls.append((dark, tile_outlines))
        return True

    monkeypatch.setattr(em, '_render_expmap_figure', _fake_render)
    tiles = [('A1', [[150.0, 2.0], [150.01, 2.0],
                     [150.01, 2.01], [150.0, 2.01]])]
    em._render_filter_plots('cosmos', 'f444w', 'canonical', metas, fp,
                            str(tmp_path), wcs, 1.0, 10.0, tile_outlines=tiles)

    assert calls == [(False, tiles)]
    assert _read_depth(png)[1]['filter'] == 'f444w'


def test_the_uncal_quick_look_writes_no_depth_image(tmp_path, monkeypatch):
    metas, wcs, _arr, fp, png = _filter_fits(tmp_path, stage='uncal')
    monkeypatch.setattr(em, '_render_expmap_figure', lambda *a, **k: True)
    em._render_filter_plots('cosmos', 'f444w', 'uncal', metas, fp,
                            str(tmp_path), wcs, 1.0, 10.0)
    assert not list(tmp_path.rglob('*.png'))


def _read_depth(path):
    """A depth image as the web reads it: seconds (south row first), its JSON."""
    from PIL import Image
    with Image.open(path) as im:
        meta = json.loads(im.text[em._VIEW_CHUNK])
        rgb = np.asarray(im.convert('RGB'), dtype=np.uint32)
    seconds = (rgb[..., 0] << 16) | (rgb[..., 1] << 8) | rgb[..., 2]
    return seconds[::-1], meta


def test_a_depth_image_is_the_map_with_its_place_on_the_sky(tmp_path):
    _metas, wcs, _shape, arr = _synthetic_expmap()
    out = tmp_path / 'depth.png'
    assert em._write_depth_png(str(out), arr, wcs, field_name='cosmos',
                               filter_name='f444w')
    seconds, meta = _read_depth(out)
    # small enough to be stored pixel for pixel, in whole seconds
    assert seconds.shape == arr.shape
    assert np.array_equal(seconds, np.rint(arr).astype(np.uint32))
    assert meta['unit'] == 's' and meta['texp_max_s'] == 1500
    assert meta['crval'] == pytest.approx(list(wcs.wcs.crval))
    assert meta['crpix'] == pytest.approx(list(wcs.wcs.crpix))
    assert meta['scale_arcsec'] == pytest.approx(0.5)


def test_a_large_map_is_averaged_over_blocks_counted_from_the_tangent_point():
    _metas, wcs, _shape, arr = _synthetic_expmap()
    wcs = wcs.deepcopy()
    wcs.wcs.crpix = [41.0, 57.0]        # a field's lattice: a whole pixel
    view, crpix, f = em._view_grid(arr, wcs, max_pix=64)
    assert f == -(-max(arr.shape) // 64) and max(view.shape) <= 64 + 1
    # the exposure time summed over the sky is kept
    assert view.sum() * f * f == pytest.approx(arr.sum())
    # the tangent point's pixel is the first of a block, in x and in y
    for c in crpix:
        assert ((c - 0.5) * f) % f == pytest.approx(0.5)
    # the same sky lands in the same blocks when the window grows
    grown = np.pad(arr, ((3, 0), (5, 0)))
    wider = wcs.deepcopy()
    wider.wcs.crpix = [wcs.wcs.crpix[0] + 5, wcs.wcs.crpix[1] + 3]
    view2, crpix2, f2 = em._view_grid(grown, wider,
                                      max_pix=-(-max(grown.shape) // f))
    assert f2 == f
    dy = int(round(crpix2[1] - crpix[1]))
    dx = int(round(crpix2[0] - crpix[0]))
    assert crpix2[1] - crpix[1] == pytest.approx(dy)
    assert crpix2[0] - crpix[0] == pytest.approx(dx)
    assert np.allclose(view2[dy:dy + view.shape[0], dx:dx + view.shape[1]], view)


def test_an_empty_map_has_no_depth_image(tmp_path):
    _metas, wcs, shape, _arr = _synthetic_expmap()
    out = tmp_path / 'zero.png'
    assert em._write_depth_png(str(out), np.zeros(shape, np.float32), wcs,
                               field_name='cosmos', filter_name='f444w') is False
    assert not out.exists()


def test_the_footprint_outlines_the_covered_pixels():
    from shapely.geometry import Point, Polygon

    _metas, wcs, _shape, arr = _synthetic_expmap()
    rings = em._footprint_rings(arr > 0, wcs)
    assert len(rings) == 1                      # two overlapping squares, no hole
    outline = Polygon(rings[0])
    pix_deg2 = proj_plane_pixel_area(wcs)
    cosd = np.cos(np.deg2rad(2.01))
    assert outline.area * cosd == pytest.approx(
        np.count_nonzero(arr > 0) * pix_deg2, rel=0.02)
    assert outline.contains(Point(150.015, 2.012))      # in both exposures
    assert not outline.contains(Point(150.028, 2.001))  # in neither
    assert em._footprint_rings(np.zeros((8, 8), bool), wcs) == []


def test_run_expmap_passes_tiles_to_filter_plots(tmp_path, monkeypatch):
    # End-to-end: the field's tile (A1) flows through _collect_tile_outlines
    # into every per-filter render, even though this stubs out the heavy work.
    metas, wcs, shape, _arr = _synthetic_expmap()

    ff = tmp_path / 'fields.toml'
    ff.write_text(textwrap.dedent(_FIELDS_TOML))    # cosmos has tile A1
    field = Field.load('cosmos', fields_file=str(ff))

    monkeypatch.setattr(em, '_load_metadata_cache', lambda *a, **k: {})
    monkeypatch.setattr(em, '_save_metadata_cache', lambda *a, **k: None)
    monkeypatch.setattr(em, '_collect_metas',
                        lambda field, filt, stage, cache=None: [metas[0]])
    monkeypatch.setattr(em, '_auto_wcs', lambda ms, ps, pad: (wcs, shape))
    monkeypatch.setattr(em, '_accumulate_filter',
                        lambda w: (w[1], w[5], f'/fake/{w[1]}.fits', 1.0, 10.0))
    monkeypatch.setattr(em, '_render_layout', lambda *a, **k: None)
    monkeypatch.setattr(em, '_write_region_file', lambda *a, **k: None)

    captured = []
    monkeypatch.setattr(em, '_render_filter_plots',
                        lambda *a, **k: captured.append(k.get('tile_outlines')))

    em.run_expmap(field, filters=['f200w', 'f444w'], out_dir=str(tmp_path))

    assert captured                                 # per-filter plots rendered
    for tiles in captured:
        assert [name for name, _ in tiles] == ['A1']


def test_render_figure_all_zero_writes_nothing(tmp_path):
    _metas, wcs, shape, _arr = _synthetic_expmap()
    out = tmp_path / 'zero.png'
    ok = em._render_expmap_figure(str(out), np.zeros(shape, np.float32), wcs,
                                  title='t', cbar_label='c', dark=True)
    assert ok is False
    assert not out.exists()


_FIELDS_TOML = """
config_version = 2

[cosmos.nircam]
filters = ["f200w", "f444w"]
files = ["jw01727*"]

[cosmos.tiling.main]
tangent_point = [150.02, 2.01]

[cosmos.tiling.main.tiles.A1.30mas]
crpix = [500, 500]
naxis = [1000, 1000]
"""


def test_render_layout_stack_and_area(tmp_path):
    metas, wcs, _shape, arr = _synthetic_expmap()
    # two per-filter FITS on the shared WCS (as run_expmap writes them)
    results = []
    for filt in ('f200w', 'f444w'):
        fdir = tmp_path / filt
        fdir.mkdir()
        fp = fdir / f'expmap_cosmos_{filt}.fits'
        em._write_fits(str(fp), arr, wcs, field_name='cosmos',
                       filter_name=filt, stage='canonical', metas=metas)
        results.append((filt, metas, str(fp), None, None))

    ff = tmp_path / 'fields.toml'
    ff.write_text(textwrap.dedent(_FIELDS_TOML))
    field = Field.load('cosmos', fields_file=str(ff))
    tile_outlines = [(t, field.get_tile_corners(t)) for t in field.tiles]
    assert len(tile_outlines) == 1  # A1

    em._render_layout(str(tmp_path), field, 'canonical', results, wcs,
                      0.5, tile_outlines, texp_total=3000.0,
                      texp_range=(500.0, 1500.0))

    png = tmp_path / 'cosmos_layout.png'
    js = tmp_path / 'cosmos_layout.json'
    assert png.exists() and png.stat().st_size > 0

    summary = json.loads(js.read_text())
    assert summary['field'] == 'cosmos'
    assert summary['stage'] == 'canonical'
    assert summary['n_filters'] == 2
    assert sorted(summary['filters']) == ['f200w', 'f444w']
    assert summary['n_tiles'] == 1
    assert summary['texp_total_s'] == 3000.0
    # Footprint (non-zero area) of the summed stack == one filter's footprint,
    # since both filters share the same polygons.
    single = int(np.count_nonzero(arr > 0))
    expect = single * proj_plane_pixel_area(wcs) * 3600
    assert summary['coverage_area_arcmin2'] == pytest.approx(expect, rel=1e-6)
    # what the web's coverage panel draws with
    assert summary['texp_range_s'] == [500.0, 1500.0]
    assert summary['footprint'] == em._footprint_rings(arr > 0, wcs)
    assert len(summary['footprint']) == 1


def test_render_layout_backfills_area_when_header_missing(tmp_path):
    # A cached FITS from before the AREA card existed must not report a
    # spurious zero per-filter area — it's recomputed from the array.
    metas, wcs, _shape, arr = _synthetic_expmap()
    results = []
    for filt in ('f200w', 'f444w'):
        fdir = tmp_path / filt
        fdir.mkdir()
        fp = fdir / f'expmap_cosmos_{filt}.fits'
        em._write_fits(str(fp), arr, wcs, field_name='cosmos',
                       filter_name=filt, stage='canonical', metas=metas)
        with fits.open(fp, mode='update') as hdul:
            del hdul['EXPMAP'].header['AREA']       # simulate a pre-AREA FITS
        results.append((filt, metas, str(fp), None, None))

    ff = tmp_path / 'fields.toml'
    ff.write_text(textwrap.dedent(_FIELDS_TOML))
    field = Field.load('cosmos', fields_file=str(ff))
    tile_outlines = [(t, field.get_tile_corners(t)) for t in field.tiles]

    em._render_layout(str(tmp_path), field, 'canonical', results, wcs,
                      0.5, tile_outlines, texp_total=3000.0)

    summary = json.loads((tmp_path / 'cosmos_layout.json').read_text())
    single = int(np.count_nonzero(arr > 0))
    expect = single * proj_plane_pixel_area(wcs) * 3600
    for filt in ('f200w', 'f444w'):
        area = summary['per_filter_area_arcmin2'][filt]
        assert area > 0
        assert area == pytest.approx(expect, rel=1e-6)


def test_run_expmap_skips_layout_on_partial_filter_run(tmp_path, monkeypatch):
    # A filtered rerun must not overwrite the full-field layout/coverage; a
    # full run (covering every field filter) still writes it.
    metas, wcs, shape, _arr = _synthetic_expmap()

    ff = tmp_path / 'fields.toml'
    ff.write_text(textwrap.dedent(_FIELDS_TOML))    # cosmos: [f200w, f444w]
    field = Field.load('cosmos', fields_file=str(ff))

    monkeypatch.setattr(em, '_load_metadata_cache', lambda *a, **k: {})
    monkeypatch.setattr(em, '_save_metadata_cache', lambda *a, **k: None)
    monkeypatch.setattr(em, '_collect_metas',
                        lambda field, filt, stage, cache=None: [metas[0]])
    monkeypatch.setattr(em, '_auto_wcs', lambda ms, ps, pad: (wcs, shape))
    monkeypatch.setattr(em, '_accumulate_filter',
                        lambda w: (w[1], w[5], f'/fake/{w[1]}.fits', 1.0, 10.0))
    monkeypatch.setattr(em, '_render_filter_plots', lambda *a, **k: None)
    monkeypatch.setattr(em, '_write_region_file', lambda *a, **k: None)

    calls = []
    monkeypatch.setattr(em, '_render_layout',
                        lambda *a, **k: calls.append(a))

    em.run_expmap(field, filters=['f444w'], out_dir=str(tmp_path))
    assert calls == []                              # partial → skipped

    em.run_expmap(field, filters=['f200w', 'f444w'], out_dir=str(tmp_path))
    assert len(calls) == 1                          # full → rendered


def test_render_layout_no_built_results_noop(tmp_path):
    _metas, wcs, _shape, _arr = _synthetic_expmap()
    # results with empty metas / no FITS path → nothing written
    em._render_layout(str(tmp_path), _DummyField(), 'canonical',
                      [('f444w', [], None, None, None)], wcs, 0.5, [], 0.0)
    assert not list(tmp_path.glob('*_layout.*'))


class _DummyField:
    name = 'cosmos'
