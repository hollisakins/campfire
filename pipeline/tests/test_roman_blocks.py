"""Processing blocks (``imaging/blocks.py``): a cell cut from a block is the
cell drizzled by itself, whatever the block."""

import json
import os

import numpy as np
import pytest
from astropy.io import fits

from campfire_pipeline.imaging import blocks, skycells
from campfire_pipeline.imaging.exposure import open_detectors

from test_roman import tan_gwcs, write_exposure

REGION = '149p03'


def _chips(directory, n=7, seed=11):
    """*n* small exposures scattered about the region's tangent point, each
    rotated a little differently; opened as chips, in name order."""
    rng = np.random.default_rng(seed)
    ra0, dec0 = skycells.region_tangent_point(REGION)
    paths = []
    for i in range(n):
        crpix = (48.0 + rng.uniform(-30, 30), 48.0 + rng.uniform(-30, 30))
        sci = 1.0 + rng.normal(0, 0.05, (96, 96))
        paths.append(write_exposure(
            directory, i + 1, 'wfi07', sci, sigma=0.05,
            wcs=tan_gwcs(ra=ra0, dec=dec0, crpix=crpix, shape=(96, 96))))
    return open_detectors(sorted(paths))


# windows of the region grid around the tangent point (pixel 242499.5)
A = blocks.Window('a', 242430, 242440, 60, 70)
B = blocks.Window('b', 242490, 242440, 80, 70)      # to the right of A
C = blocks.Window('c', 242430, 242380, 60, 60)      # below A
PLANES = ('sci', 'err', 'wht', 'exptime', 'nexp')


def _same(one, other):
    for name in PLANES:
        a, b = getattr(one, name), getattr(other, name)
        assert np.array_equal(a, b, equal_nan=True), name
    assert [c.key for c in one.chips] == [c.key for c in other.chips]


def test_a_window_is_its_parent_less_an_integer():
    grid = skycells.region_grid(REGION)
    win = grid.window(4800 * 27, 4800 * 36, 5000, 5000)
    ra0, dec0 = skycells.region_tangent_point(REGION)
    ra = ra0 + np.array([-1.2, -1.19, -1.21])
    dec = dec0 + np.array([0.5, 0.51, 0.52])
    px, py = grid.world_to_pixel(ra, dec)
    wx, wy = win.world_to_pixel(ra, dec)
    assert np.array_equal(wx, px - 4800 * 27)
    assert np.array_equal(wy, py - 4800 * 36)
    back = win.pixel_to_world(wx, wy)
    assert np.allclose(back[0], ra, atol=1e-10)
    assert np.allclose(back[1], dec, atol=1e-10)
    with pytest.raises(ValueError, match='integers'):
        grid.window(0.5, 0, 10, 10)


def test_a_cell_grid_is_the_sky_maps_cell():
    name = f'{REGION}x27y36'
    grid = skycells.cell_grid(name)
    ref = skycells.skycell_wcs(name)
    assert list(grid.wcs.wcs.crpix) == list(ref.wcs.crpix)
    assert list(grid.wcs.wcs.crval) == list(ref.wcs.crval)
    assert grid.shape == (5000, 5000)
    corners = np.array(blocks.cell_sky_polygon(name, margin=0))
    assert np.abs(corners - np.array(skycells.skycell_corners(name))).max() < 1e-9
    win = blocks.cell_window(name)
    assert (win.x0, win.y0, win.nx, win.ny) == (4800 * 27, 4800 * 36, 5000, 5000)


def test_cells_group_into_aligned_blocks():
    names = skycells.expand_cells('x02-05y08-09', REGION) + ['261p72x04y08']
    got = blocks.group_cells(names, 4)
    assert got == [
        [f'{REGION}x02y08', f'{REGION}x02y09', f'{REGION}x03y08',
         f'{REGION}x03y09'],
        [f'{REGION}x04y08', f'{REGION}x04y09', f'{REGION}x05y08',
         f'{REGION}x05y09'],
        ['261p72x04y08'],
    ]
    assert [len(b) for b in blocks.group_cells(names, 1)] == [1] * 9
    assert blocks.block_bounds([A, B]) == (242430 - 16, 242440 - 16, 172, 102)


def test_a_cell_is_the_same_from_any_block(tmp_path):
    chips = _chips(tmp_path)
    grid = skycells.region_grid(REGION)
    alone, = blocks.drizzle_block(chips, grid, [A])
    assert np.isfinite(alone.sci).sum() > 2000 and len(alone.chips) >= 3
    with_b = blocks.drizzle_block(chips, grid, [A, B])
    with_c = blocks.drizzle_block(chips, grid, [C, B, A])
    _same(alone, with_b[0])
    _same(alone, with_c[2])
    _same(with_b[1], with_c[1])
    # neighbours' shared pixels are the same pixels
    b_alone, = blocks.drizzle_block(chips, grid, [B])
    assert np.array_equal(with_b[1].sci, b_alone.sci, equal_nan=True)


def _segments_seen(monkeypatch):
    """The names of the shared-memory segments this process creates or opens
    from here on: every one a block makes, since the block opens its workers'
    segments to read and to release them. Looking at ``/dev/shm`` as a whole
    would also see the segments of tests running in other processes."""
    from multiprocessing import shared_memory
    names = set()

    class Recorded(shared_memory.SharedMemory):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            names.add(self.name)

    monkeypatch.setattr(shared_memory, 'SharedMemory', Recorded)
    return names


def _still_there(names):
    from multiprocessing import shared_memory
    left = set()
    for name in names:
        try:
            shm = shared_memory.SharedMemory(name=name)
        except FileNotFoundError:
            continue
        shm.close()
        left.add(name)
    return left


@pytest.mark.parametrize('pixfrac', [1.0, 0.8])
def test_a_block_on_worker_processes_is_the_same_block(tmp_path, pixfrac,
                                                       monkeypatch):
    """Inputs prepared in batches on worker processes and added row by row
    of cells give every plane of every cell bit for bit, and the same
    inputs in the same order; nothing is left in shared memory."""
    chips = _chips(tmp_path, n=9)
    grid = skycells.region_grid(REGION)
    windows = [C, B, A]                  # two rows: C below, A and B above
    serial = blocks.drizzle_block(chips, grid, windows, pixfrac=pixfrac)
    assert sum(len(cell.chips) for cell in serial) >= 9
    segments = _segments_seen(monkeypatch)
    shared = blocks.drizzle_block(chips, grid, windows, pixfrac=pixfrac,
                                  processes=2)
    for one, other in zip(serial, shared):
        assert one.window == other.window
        _same(one, other)
    assert segments and not _still_there(segments)


def test_a_failed_input_leaves_no_shared_memory(tmp_path, monkeypatch):
    """A worker that cannot read an input fails the block, and the inputs
    already prepared are released."""
    chips = _chips(tmp_path, n=9)
    os.remove(chips[5].path)
    segments = _segments_seen(monkeypatch)
    with pytest.raises(FileNotFoundError):
        blocks.drizzle_block(chips, skycells.region_grid(REGION), [C, B, A],
                             processes=2)
    assert not _still_there(segments)


def _bowed_gwcs(ra, dec, crpix, bow=3.0, n=96):
    """`tan_gwcs` with edges bowed by *bow* pixels, as distortion does."""
    import astropy.units as u
    import gwcs
    from astropy import coordinates as coord
    from astropy.modeling import models
    from gwcs import coordinate_frames as cf
    from campfire_pipeline.roman import constants
    scale = constants.PIXEL_SCALE_ARCSEC / 3600.0
    a = bow / (n / 2) ** 2
    px = models.Polynomial2D(2, c0_0=0, c1_0=1, c0_2=a)     # x + a y^2
    py = models.Polynomial2D(2, c0_0=0, c0_1=1, c2_0=-a)    # y - a x^2
    transform = ((models.Shift(-crpix[0]) & models.Shift(-crpix[1]))
                 | models.Mapping((0, 1, 0, 1)) | (px & py)
                 | (models.Scale(-scale) & models.Scale(scale))
                 | models.Pix2Sky_TAN()
                 | models.RotateNative2Celestial(ra, dec, 180.0))
    det = cf.Frame2D(name='detector', axes_order=(0, 1), unit=(u.pix, u.pix))
    world = cf.CelestialFrame(reference_frame=coord.ICRS(), name='world',
                              unit=(u.deg, u.deg))
    wcs = gwcs.WCS([(det, transform), (world, None)])
    wcs.bounding_box = ((-0.5, n - 0.5), (-0.5, n - 0.5))
    return wcs


def test_distorted_inputs_need_their_edges_left_out(tmp_path):
    """The drizzle clips an input to the array along straight chords; a
    bowed edge then loses a sliver that depends on the array."""
    rng = np.random.default_rng(5)
    ra0, dec0 = skycells.region_tangent_point(REGION)
    paths = []
    for i in range(6):
        crpix = (48.0 + rng.uniform(-40, 40), 48.0 + rng.uniform(-40, 40))
        paths.append(write_exposure(
            tmp_path, i + 1, 'wfi07', 1.0 + rng.normal(0, 0.05, (96, 96)),
            sigma=0.05, wcs=_bowed_gwcs(ra0, dec0, crpix)))
    chips = open_detectors(sorted(paths))
    grid = skycells.region_grid(REGION)
    alone, = blocks.drizzle_block(chips, grid, [A])
    _same(alone, blocks.drizzle_block(chips, grid, [C, B, A])[2])
    bare, = blocks.drizzle_block(chips, grid, [A], edge=0)
    cut = blocks.drizzle_block(chips, grid, [C, B, A], edge=0)[2]
    assert not np.array_equal(bare.wht, cut.wht)


def test_a_smaller_pixfrac_agrees_to_rounding(tmp_path):
    chips = _chips(tmp_path)
    grid = skycells.region_grid(REGION)
    alone, = blocks.drizzle_block(chips, grid, [A], pixfrac=0.8)
    cut = blocks.drizzle_block(chips, grid, [C, B, A], pixfrac=0.8)[2]
    for name in ('sci', 'err', 'wht'):
        assert np.allclose(getattr(alone, name), getattr(cut, name),
                           rtol=1e-5, atol=0, equal_nan=True), name
    assert np.array_equal(alone.nexp, cut.nexp)


def test_a_block_cell_is_the_tile_drizzle_inside_its_edge(tmp_path):
    """The tile drizzle loses weight on its outer pixels (an input pixel
    across the array edge is dropped); inside them the two are one."""
    from campfire_pipeline.imaging.drizzle import drizzle_tile
    chips = _chips(tmp_path)
    grid = skycells.region_grid(REGION)
    cell, = blocks.drizzle_block(chips, grid, [A])
    out = str(tmp_path / 'tile_i2d.fits')
    drizzle_tile([c.path for c in chips], out,
                 crpix=(grid.crpix[0] - A.x0, grid.crpix[1] - A.y0),
                 crval=grid.crval, shape=(A.nx, A.ny), rotation=0.0,
                 pixel_scale=0.055, write_context=False)
    # the tile drizzle uses every input pixel: compare with no edge left out
    cell, = blocks.drizzle_block(chips, grid, [A], edge=0)
    inner = (slice(4, -4), slice(4, -4))
    with fits.open(out) as hdul:
        for ext, plane in (('SCI', cell.sci), ('ERR', cell.err),
                           ('WHT', cell.wht)):
            assert np.allclose(hdul[ext].data[inner], plane[inner],
                               rtol=1e-5, atol=0, equal_nan=True), ext
        # and the tile's edge has less weight than the cell's
        assert hdul['WHT'].data[0].sum() < cell.wht[0].sum()


def test_a_cell_is_written_without_a_context_image(tmp_path):
    chips = _chips(tmp_path)
    cell, = blocks.drizzle_block(chips, skycells.region_grid(REGION), [A])
    out = str(tmp_path / 'cell_i2d.fits')
    blocks.write_cell(cell, out, reduction_version='v', pixfrac=1.0,
                      kernel='square', weight_type='ivm')
    with fits.open(out) as hdul:
        assert hdul[0].header['CFNOCTX'] is True
        assert hdul[0].header['NDRIZ'] == len(cell.chips)
        assert hdul['SCI'].header['CRPIX1'] == 242499.5 - A.x0 + 1
        assert len(hdul['INPUTS'].data) == len(cell.chips)
        assert np.array_equal(hdul['SCI'].data, cell.sci, equal_nan=True)
        assert np.array_equal(hdul['NEXP'].data, cell.nexp)


# --- through the resample step ------------------------------------------------

from test_roman import fields_file  # noqa: E402,F401  (fixture)

CELLS = {f'{REGION}x50y50': A, f'{REGION}x51y50': B}


def _resample(tmp_path, monkeypatch, fields_file, out, block_cells, chips,
              **extra):
    from campfire_pipeline.imaging.steps import resample
    from campfire_pipeline.roman.field import RomanField
    f = RomanField.load('deep', fields_file)
    out.mkdir(exist_ok=True)
    monkeypatch.setattr(f, 'filter_dir', lambda *a, **k: str(out))
    from campfire_pipeline.imaging import flags
    for c in chips:                 # as the combine prepares them
        flags.ensure(str(out), c.path)
    # small windows in place of the 5000-pixel cells
    monkeypatch.setattr(blocks, 'cell_window', lambda name: blocks.Window(
        name, *[getattr(CELLS[name], k) for k in ('x0', 'y0', 'nx', 'ny')]))
    grid = skycells.region_grid(REGION)

    def outline(name, margin=blocks.SELECT_MARGIN):
        w = CELLS[name]
        xs = np.array([w.x0 - margin, w.x0 + w.nx + margin] * 2)[[0, 1, 1, 0]]
        ys = np.array([w.y0 - margin, w.y0 + w.ny + margin]).repeat(2)
        return list(zip(*grid.pixel_to_world(xs - 0.5, ys - 0.5)))

    monkeypatch.setattr(blocks, 'cell_sky_polygon', outline)
    # the cells here are far smaller than the floor's boxes
    epoch = extra.pop('epoch', None)
    cfg = {'background_subtract': False, 'plot': False,
           'block_cells': block_cells, 'pixel_scale': '60mas',
           'min_sky_boxes': 0, **extra}
    resample.resample_step('f087', [c.path for c in chips], f, cfg, 'v',
                           tiles=list(CELLS), epoch=epoch)
    tag = f'_{epoch}' if epoch else ''
    return {name: str(out / f'mosaic_nircam_f087_deep_55mas_{name}{tag}')
            for name in CELLS}


def test_resample_builds_cells_in_blocks(tmp_path, monkeypatch, fields_file,
                                         capsys):
    chips = _chips(tmp_path)
    one = _resample(tmp_path, monkeypatch, fields_file, tmp_path / 'one', 4,
                    chips)
    assert 'block 1/1' in capsys.readouterr().out
    each = _resample(tmp_path, monkeypatch, fields_file, tmp_path / 'each', 1,
                     chips)
    assert 'block 2/2' in capsys.readouterr().out
    for name in CELLS:
        for suffix in ('_sci.fits', '_err.fits', '_wht.fits', '_exp.fits'):
            a = fits.getdata(one[name] + suffix)
            b = fits.getdata(each[name] + suffix)
            assert np.array_equal(a, b, equal_nan=True), (name, suffix)
        assert fits.getdata(one[name] + '_sci.fits').shape == (
            CELLS[name].ny, CELLS[name].nx)
        with open(one[name] + '_manifest.json') as fp:
            manifest = json.load(fp)
        assert manifest['tile'] == name and len(manifest['inputs']) >= 3
    # a cell keeps its separate files alone
    for name in CELLS:
        assert not os.path.exists(one[name] + '_i2d.fits')
        assert not os.path.exists(one[name] + '_i2d_before_bkgsub.fits')
        with open(one[name] + '_manifest.json') as fp:
            names = [o['filename'] for o in json.load(fp)['outputs']]
        assert not any(n.endswith('_i2d.fits') for n in names)
        assert any(n.endswith('_sci.fits') for n in names)
    # nothing changed: nothing is drizzled again
    _resample(tmp_path, monkeypatch, fields_file, tmp_path / 'one', 4, chips)
    text = capsys.readouterr().out
    assert 'up-to-date' in text and 'block' not in text
    # a cell without its science file is built again
    first = next(iter(CELLS))
    os.remove(one[first] + '_sci.fits')
    _resample(tmp_path, monkeypatch, fields_file, tmp_path / 'one', 4, chips)
    assert 'block 1/1' in capsys.readouterr().out
    assert os.path.exists(one[first] + '_sci.fits')
    # asked for, the i2d stays, with the same planes
    kept = _resample(tmp_path, monkeypatch, fields_file, tmp_path / 'kept', 4,
                     chips, keep_i2d=True)
    for name in CELLS:
        assert np.array_equal(
            fits.getdata(kept[name] + '_i2d.fits', extname='SCI'),
            fits.getdata(one[name] + '_sci.fits'), equal_nan=True)
    # a build interrupted after its manifest was written: the manifest
    # lists no files yet, and the separate files are an earlier build's.
    # The next run writes them again from the i2d and records them.
    with open(kept[first] + '_manifest.json') as fp:
        manifest = json.load(fp)
    assert manifest['outputs']
    manifest['outputs'] = []
    with open(kept[first] + '_manifest.json', 'w') as fp:
        json.dump(manifest, fp)
    good = fits.getdata(kept[first] + '_sci.fits')
    fits.writeto(kept[first] + '_sci.fits', np.zeros_like(good),
                 overwrite=True)
    capsys.readouterr()
    _resample(tmp_path, monkeypatch, fields_file, tmp_path / 'kept', 4,
              chips, keep_i2d=True)
    text = capsys.readouterr().out
    assert 'was not finished' in text and 'block' not in text
    assert np.array_equal(fits.getdata(kept[first] + '_sci.fits'), good,
                          equal_nan=True)
    with open(kept[first] + '_manifest.json') as fp:
        assert json.load(fp)['outputs']


def test_sky_boxes_tell_stray_pixels_from_an_edge_cell():
    from campfire_pipeline.imaging.bkgsub import sky_boxes
    rng = np.random.default_rng(3)
    # NEP F129 x64y66: a handful of stray pixels on an empty cell
    sci = np.full((1000, 1000), np.nan, np.float32)
    wht = np.zeros_like(sci)
    ys, xs = rng.integers(0, 1000, 21), rng.integers(0, 1000, 21)
    sci[ys, xs], wht[ys, xs] = 1.0, 1.0
    assert sky_boxes(sci, wht, box=100) == (0, 21)
    # an edge cell, 40% of it empty: every covered box counts
    sci[:, :600], wht[:, :600] = 1.0, 1.0
    assert sky_boxes(sci, wht, box=100)[0] == 60
    # zero SCI and zero weight are not sky; a box at 10% is
    sci[:, :600] = 0.0
    sci[:10, :600] = 1.0
    assert sky_boxes(sci, wht, box=100)[0] == 6
    sci[:10, :600], wht[:10, :600] = 1.0, 0.0
    assert sky_boxes(sci, wht, box=100)[0] == 0
    # a grid that does not divide the image
    assert sky_boxes(np.ones((150, 250)), box=100)[0] == 6


def test_a_cell_with_too_little_sky_is_left_without_files(
        tmp_path, monkeypatch, fields_file, capsys):
    from campfire_pipeline.imaging.bkgsub import sky_boxes
    chips = _chips(tmp_path)
    full = _resample(tmp_path, monkeypatch, fields_file, tmp_path / 'full', 4,
                     chips)
    counts = {name: sky_boxes(fits.getdata(full[name] + '_sci.fits'),
                              fits.getdata(full[name] + '_wht.fits'),
                              box=10)[0] for name in CELLS}
    kept, empty = sorted(CELLS, key=counts.get, reverse=True)
    assert counts[kept] > counts[empty] > 0
    floor = counts[kept]
    out = _resample(tmp_path, monkeypatch, fields_file, tmp_path / 'floor', 4,
                    chips, min_sky_boxes=floor, ring_clip_box_size=10)
    assert 'fewer than min_sky_boxes' in capsys.readouterr().out
    assert os.path.exists(out[kept] + '_sci.fits')
    with open(out[empty] + '_manifest.json') as fp:
        manifest = json.load(fp)
    assert manifest['outputs'] == []
    assert manifest['empty']['sky_boxes'] == counts[empty]
    assert manifest['empty']['min_sky_boxes'] == floor
    assert not [n for n in os.listdir(tmp_path / 'floor')
                if n.startswith(os.path.basename(out[empty]))
                and not n.endswith('_manifest.json')]
    # the next run finds it done: nothing is drizzled or finished again
    _resample(tmp_path, monkeypatch, fields_file, tmp_path / 'floor', 4,
              chips, min_sky_boxes=floor, ring_clip_box_size=10)
    text = capsys.readouterr().out
    assert 'up-to-date' in text and 'block' not in text
    assert 'fewer than' not in text


def test_a_cell_that_cannot_be_finished_leaves_the_others_finished(
        tmp_path, monkeypatch, fields_file, capsys):
    import shutil
    from campfire_pipeline.imaging import bkgsub
    chips = _chips(tmp_path)
    bad = sorted(CELLS)[0]

    class Background:
        def __init__(self, **kwargs):
            pass

        def call(self, path):
            if bad in path:
                raise ValueError('All boxes contain fewer than 1000 unmasked '
                                 'or finite pixels')
            self.outfile = path.replace('.fits', '_bkgsub.fits')
            shutil.copy(path, self.outfile)
            return self.outfile

    monkeypatch.setattr(bkgsub, 'SubtractBackground', Background)
    with pytest.raises(RuntimeError, match=f'1 cell.*{bad}'):
        _resample(tmp_path, monkeypatch, fields_file, tmp_path / 'one', 4,
                  chips, background_subtract=True)
    assert 'finishing the block' in capsys.readouterr().out
    out = {name: str(tmp_path / 'one' / f'mosaic_nircam_f087_deep_55mas_{name}')
           for name in CELLS}
    for name in CELLS:
        with open(out[name] + '_manifest.json') as fp:
            outputs = json.load(fp)['outputs']
        assert bool(outputs) == (name != bad)
        assert os.path.exists(out[name] + '_sci.fits') == (name != bad)



def test_a_cell_missing_a_kept_plane_is_drizzled_again(
        tmp_path, monkeypatch, fields_file, capsys):
    chips = _chips(tmp_path)
    out = _resample(tmp_path, monkeypatch, fields_file, tmp_path / 'one', 4,
                    chips)
    first = sorted(CELLS)[0]
    good = fits.getdata(out[first] + '_wht.fits')
    os.remove(out[first] + '_wht.fits')
    capsys.readouterr()
    _resample(tmp_path, monkeypatch, fields_file, tmp_path / 'one', 4, chips)
    assert 'block 1/1' in capsys.readouterr().out
    assert np.array_equal(fits.getdata(out[first] + '_wht.fits'), good,
                          equal_nan=True)


def test_an_epoch_of_every_input_links_to_a_cell_without_its_i2d(
        tmp_path, monkeypatch, fields_file, capsys):
    chips = _chips(tmp_path)
    full = _resample(tmp_path, monkeypatch, fields_file, tmp_path / 'one', 4,
                     chips)
    assert not os.path.exists(full[sorted(CELLS)[0]] + '_i2d.fits')
    capsys.readouterr()
    linked = _resample(tmp_path, monkeypatch, fields_file, tmp_path / 'one',
                       4, chips, epoch='all')
    text = capsys.readouterr().out
    assert 'linked to' in text and 'block' not in text
    for name in CELLS:
        assert os.path.islink(linked[name] + '_sci.fits')
        assert os.path.realpath(linked[name] + '_sci.fits') == \
            os.path.realpath(full[name] + '_sci.fits')
