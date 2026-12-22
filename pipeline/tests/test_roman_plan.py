"""roman/plan.py: a region field's covered cells, blocks and their exposures,
from the Level 2 index alone."""

import os

import numpy as np
import pytest

from campfire_pipeline.imaging import blocks, skycells
from campfire_pipeline.roman import plan
from campfire_pipeline.roman.field import RomanField

from test_roman_refcat import _square, sky  # noqa: F401

REGION = skycells.region_at(10.0, -45.0)
TOML = f"""
config_version = 2

[wide.tiling.cells]
skymap = "roman"
region = "{REGION}"

[wide.romanwfi]
filters = ["f087"]
files = ["r00342*", "r00343*"]
"""


def _field(tmp_path):
    p = tmp_path / 'fields.toml'
    p.write_text(TOML)
    f = RomanField.load('wide', str(p))
    f.setup_workspace(str(tmp_path / 'root'))
    return f


def _level2(field, sky, n, ra, dec, pid=342):
    name = f'r00{pid}01{n:03d}001001001_0001_wfi01'
    raw = os.path.join(field.raw_root, str(pid), 'f087')
    os.makedirs(raw, exist_ok=True)
    path = os.path.join(raw, f'{name}_f087_cal.asdf')
    open(path, 'w').close()
    sky[f'{name}_f087'] = (ra, dec)
    return path


def _at(ix, iy, dx=2500.0, dy=2500.0):
    """Sky position of pixel ``(dx, dy)`` of cell ``x<ix>y<iy>``."""
    grid = skycells.cell_grid(f'{REGION}x{ix:02d}y{iy:02d}')
    ra, dec = grid.pixel_to_world(np.array([dx]), np.array([dy]))
    return float(ra[0]), float(dec[0])


@pytest.fixture
def centre():
    """A cell well inside the region."""
    ra0, dec0 = skycells.region_tangent_point(REGION)
    x, y = skycells.region_grid(REGION).world_to_pixel(
        np.array([ra0]), np.array([dec0]))
    return int(x[0]) // skycells.STEP, int(y[0]) // skycells.STEP


def test_cells_take_the_inputs_the_resample_would(tmp_path, sky, centre):
    ix, iy = centre
    field = _field(tmp_path)
    # a detector-sized square (0.12 deg is 7850 pixels) about a cell's middle
    a = _level2(field, sky, 1, *_at(ix, iy))
    cover = plan.cell_coverage(field, 'f087')
    assert cover and all(v == [a] for v in cover.values())
    assert f'{REGION}x{ix:02d}y{iy:02d}' in cover
    # every covered cell, and no other near it, is what the tile selection
    # gives the exposure to
    for x in range(ix - 3, ix + 4):
        for y in range(iy - 3, iy + 4):
            name = f'{REGION}x{x:02d}y{y:02d}'
            poly = blocks.cell_sky_polygon(name)
            from shapely.geometry import Polygon
            from campfire_pipeline.roman import download
            ra0, dec0 = skycells.region_tangent_point(REGION)
            cell = Polygon(download._project(poly, ra0, dec0))
            foot = Polygon(download._project(download.footprint(
                _square(*sky[next(iter(sky))])), ra0, dec0))
            assert (name in cover) == cell.intersects(foot), name


def test_blocks_hold_their_inputs_and_what_they_are_compared_with(
        tmp_path, sky, centre):
    ix, iy = centre
    bx, by = 4 * (ix // 4), 4 * (iy // 4)             # a block's first cell
    field = _field(tmp_path)
    here = _level2(field, sky, 1, *_at(bx + 1, by + 1))
    # overlaps it, mostly in the next block
    beside = _level2(field, sky, 2, *_at(bx + 3, by + 1))
    # overlaps `beside` only, and lies in the next block
    far = _level2(field, sky, 3, *_at(bx + 4, by + 1, dx=4900.0))
    # another program on the first: not compared with it
    other = _level2(field, sky, 4, *_at(bx + 1, by + 1), pid=343)

    found = plan.field_blocks(field, 'f087', block_cells=4)
    by_name = {b.name: b for b in found}
    first = next(b for b in found
                 if f'{REGION}x{bx + 1:02d}y{by + 1:02d}' in b.cells)
    assert set(first.inputs) == {here, beside, other}
    # `far` is not an input, but `beside` is compared with it
    assert set(first.compared) == {here, beside, far, other}
    assert all(set(b.inputs) <= set(b.compared) for b in found)
    assert first.name == plan.block_name(first.cells)
    assert first.name in by_name and first.name.startswith(REGION + 'x')
    assert skycells.expand_cells(first.tiles[0], REGION) == [first.cells[0]]
    # every covered cell is in exactly one block
    cells = [c for b in found for c in b.cells]
    assert sorted(cells) == sorted(plan.cell_coverage(field, 'f087'))
    # with programs compared, the two on one spot are
    mixed = plan.field_blocks(field, 'f087', block_cells=4, compare='all')
    assert all(set(b.inputs) <= set(b.compared) for b in mixed)
    # a block is the same whatever else is asked for
    only = plan.field_blocks(field, 'f087', block_cells=4, tiles=first.cells)
    assert len(only) == 1 and only[0] == first


def test_a_field_without_a_region_has_no_cells(tmp_path, sky):
    from test_roman_refcat import _field as plain
    with pytest.raises(ValueError, match='no region'):
        plan.cell_coverage(plain(tmp_path), 'f087')


def _canonical(field, l2):
    path = field.exposure_path(l2)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, 'w').close()
    return path


def test_a_block_view_holds_the_blocks_exposures_alone(tmp_path, sky, centre):
    ix, iy = centre
    bx, by = 4 * (ix // 4), 4 * (iy // 4)
    field = _field(tmp_path)
    here = _level2(field, sky, 1, *_at(bx + 1, by + 1))
    beside = _level2(field, sky, 2, *_at(bx + 3, by + 1))
    far = _level2(field, sky, 3, *_at(bx + 4, by + 1, dx=4900.0))
    away = _level2(field, sky, 4, *_at(bx + 9, by + 9))
    for p in (here, beside, far, away):
        _canonical(field, p)
    found = plan.field_blocks(field, 'f087', block_cells=4)
    block = next(b for b in found
                 if f'{REGION}x{bx + 1:02d}y{by + 1:02d}' in b.cells)
    view = field.block_view(block)
    assert view.get_l2_files('f087') == sorted([here, beside, far])
    assert view.get_l2_files('f087', tiles=block.cells) == sorted([here, beside])
    assert view.get_exposure_files('f087') == sorted(
        field.exposure_path(p) for p in (here, beside, far))
    assert view.get_exposure_files('f087', tiles=block.cells) == sorted(
        field.exposure_path(p) for p in (here, beside))
    # the field itself is untouched, and the view's flag files are its own
    assert len(field.get_l2_files('f087')) == 4
    work = field.filter_dir('f087', work=True)
    assert view.filter_dir('f087', work=True) == os.path.join(
        work, 'blocks', block.name)
    assert view.filter_dir('f087') == field.filter_dir('f087')
    other = next(b for b in found if b is not block)
    assert field.block_view(other).filter_dir('f087', work=True) \
        != view.filter_dir('f087', work=True)


def test_a_block_job_stops_when_an_exposure_it_needs_is_missing(
        tmp_path, sky, centre):
    from campfire_pipeline.config import load_config
    from campfire_pipeline.roman import orchestrate
    ix, iy = centre
    field = _field(tmp_path)
    a = _level2(field, sky, 1, *_at(ix, iy))
    b = _level2(field, sky, 2, *_at(ix, iy, dx=3000.0))
    _canonical(field, a)
    config = load_config()
    block = plan.config_blocks(field, config, 'f087')[0]
    assert plan.missing_exposures(field, block) == [b]
    short = block.name[len(REGION):]
    assert plan.find_block(field, config, 'f087', short) == block
    with pytest.raises(RuntimeError, match='1 of its 2 exposure'):
        orchestrate.run_block(field, config, 'f087', short)
    _canonical(field, b)
    with pytest.raises(RuntimeError, match='not in the field\'s map table'):
        orchestrate.run_block(field, config, 'f087', short)
    with pytest.raises(ValueError, match='no block'):
        plan.find_block(field, config, 'f087', 'x00y00')


def test_shards_share_no_exposure_and_hold_them_all(tmp_path, sky, centre):
    from campfire_pipeline.config import load_config
    from campfire_pipeline.imaging.status import StepStatus
    from campfire_pipeline.common import cfp
    from campfire_pipeline.roman import orchestrate
    ix, iy = centre
    field = _field(tmp_path)
    files = [_level2(field, sky, n, *_at(ix, iy, dx=100.0 * n))
             for n in range(1, 8)]
    status = StepStatus(keys=cfp.ROMANWFI.keys)
    config = load_config()
    parts = [set(orchestrate._process_plan(field, config, 'f087', status,
                                           False, shard=(k, 3))[0])
             for k in (1, 2, 3)]
    assert sorted(len(p) for p in parts) == [2, 2, 3]
    assert set.union(*parts) == set(files)
    assert not (parts[0] & parts[1] or parts[1] & parts[2] or parts[0] & parts[2])


def test_a_combine_shard_takes_every_nth_block_and_skips_the_current(
        tmp_path, sky, centre, monkeypatch):
    from campfire_pipeline.config import load_config
    from campfire_pipeline.roman import orchestrate
    ix, iy = centre
    field = _field(tmp_path)
    # five blocks of four cells across
    for n in range(5):
        _level2(field, sky, n + 1, *_at(4 * (ix // 4) + 4 * (n - 2), iy))
    config = load_config()
    blocks = plan.config_blocks(field, config, 'f087')
    assert len(blocks) >= 5
    ran = []
    monkeypatch.setattr(orchestrate, 'run_block',
                        lambda f, c, filt, name, **kw: ran.append(name))
    monkeypatch.setattr(plan, 'current_cells', lambda *a: set())
    for k in (1, 2, 3):
        orchestrate.run_combine_shard(field, config, (k, 3),
                                      filters=['f087'])
    assert sorted(ran) == sorted(b.name for b in blocks)      # each once
    assert ran[:len(blocks[0::3])] == [b.name for b in blocks[0::3]]

    # a block whose cells are all current is not run again, unless forced
    done = set(blocks[0].cells)
    monkeypatch.setattr(plan, 'current_cells', lambda *a: done)
    ran.clear()
    orchestrate.run_combine_shard(field, config, (1, 3), filters=['f087'])
    assert blocks[0].name not in ran and ran == [b.name for b in blocks[3::3]]
    ran.clear()
    orchestrate.run_combine_shard(field, config, (1, 3), filters=['f087'],
                                  overwrite=True)
    assert ran[0] == blocks[0].name
    with pytest.raises(ValueError, match='no --tiles or --epoch'):
        orchestrate.run_combine_shard(field, config, (1, 3), epoch='e1')

    # status lists the blocks in the order the shards count them
    lines = plan.block_report(field, config, 'f087')
    listed = [ln.split()[1].rstrip(':') for ln in lines[1:-1]]
    assert listed == [b.name for b in blocks]
    assert 'all current' in lines[1] and 'to combine' in lines[-1]


def test_a_cells_token_follows_what_it_is_made_from(tmp_path, sky, centre):
    import json
    from campfire_pipeline.config import load_config
    from campfire_pipeline.roman import orchestrate
    ix, iy = centre
    bx, by = 4 * (ix // 4), 4 * (iy // 4)
    field = _field(tmp_path)
    here = _level2(field, sky, 1, *_at(bx + 1, by + 1))
    beside = _level2(field, sky, 2, *_at(bx + 3, by + 1))
    far = _level2(field, sky, 3, *_at(bx + 4, by + 1, dx=4900.0))
    config = load_config()
    config['romanwfi']['align']['enabled'] = False
    first = plan.cell_tokens(field, config, 'f087')
    assert set(first) == set(plan.cell_coverage(field, 'f087'))
    assert plan.cell_tokens(field, config, 'f087') == first       # stable
    # a block's view gives its cells the same tokens
    block = next(b for b in plan.config_blocks(field, config, 'f087')
                 if f'{REGION}x{bx + 1:02d}y{by + 1:02d}' in b.cells)
    scoped = plan.cell_tokens(field.block_view(block), config, 'f087')
    assert {c: scoped[c] for c in block.cells} == {
        c: first[c] for c in block.cells}

    only_here = [c for c, v in plan.cell_coverage(field, 'f087').items()
                 if v == [here]]
    on_beside = [c for c, v in plan.cell_coverage(field, 'f087').items()
                 if beside in v]
    assert only_here and on_beside

    def changed(tokens):
        return {c for c in first if tokens.get(c) != first[c]}

    # a mask on `far`: the cells of `beside`, which is compared with it,
    # and no cell of `here` alone
    reg = os.path.join(field.mask_dir, 'f087',
                       os.path.basename(field.exposure_path(far))
                       .replace('.fits', '.reg'))
    os.makedirs(os.path.dirname(reg), exist_ok=True)
    with open(reg, 'w') as fh:
        fh.write('image\ncircle(10,10,5)\n')
    moved = changed(plan.cell_tokens(field, config, 'f087'))
    assert set(on_beside) <= moved and not (set(only_here) & moved)
    os.remove(reg)
    # the resample's settings: every cell
    other = json.loads(json.dumps(config))
    other['romanwfi']['resample']['pixfrac'] = 0.8
    assert changed(plan.cell_tokens(field, other, 'f087')) == set(first)
    # a replaced Level 2 file: its cells and those compared with it
    sky_name = os.path.basename(here).removesuffix('_cal.asdf')
    from campfire_pipeline.roman import disk_index
    real = disk_index.read_file

    def newer(path):
        row = real(path)
        if disk_index.l2_name(path) == sky_name:
            row['file_date'] = '2027-01-01T00:00:00'
        return row
    import pytest as _pytest
    mp = _pytest.MonkeyPatch()
    mp.setattr(disk_index, 'read_file', newer)
    try:
        os.utime(here, ns=(1, 1))                  # the index reads it again
        again = _field(tmp_path)
        moved = changed(plan.cell_tokens(again, config, 'f087'))
    finally:
        mp.undo()
    assert set(only_here) <= moved


def test_current_cells_need_the_token_and_the_science_file(tmp_path, sky,
                                                           centre):
    import json
    from campfire_pipeline.config import load_config
    ix, iy = centre
    field = _field(tmp_path)
    _level2(field, sky, 1, *_at(ix, iy))
    config = load_config()
    config['romanwfi']['align']['enabled'] = False
    tokens = plan.cell_tokens(field, config, 'f087')
    assert plan.current_cells(field, config, 'f087') == set()
    cell = sorted(tokens)[0]
    manifest, sci = plan.cell_manifest_path(field, config, 'f087', cell)
    os.makedirs(os.path.dirname(manifest), exist_ok=True)
    files = [sci.replace('_sci.fits', x)
             for x in ('_sci.fits', '_err.fits', '_wht.fits')]

    def write(token, listed):
        with open(manifest, 'w') as fh:
            json.dump({'schema': 2, 'inputs': [], 'plan_token': token,
                       'outputs': [{'filename': os.path.basename(f),
                                    'size': os.path.getsize(f)}
                                   for f in listed]}, fh)

    for f in files:
        with open(f, 'w') as fh:
            fh.write('pixels')
    # a build that was interrupted: the manifest of the new build lists no
    # files, whatever an earlier build left on disk
    write(tokens[cell], [])
    assert plan.current_cells(field, config, 'f087') == set()
    write(tokens[cell], files[:1])               # stopped during the split
    assert plan.current_cells(field, config, 'f087') == set()
    write(tokens[cell], files)
    assert plan.current_cells(field, config, 'f087') == {cell}
    with open(files[2], 'w') as fh:              # not the file recorded
        fh.write('other pixels')
    assert plan.current_cells(field, config, 'f087') == set()
    os.remove(files[2])
    assert plan.current_cells(field, config, 'f087') == set()
    with open(files[2], 'w') as fh:
        fh.write('pixels')
    write('other', files)
    assert plan.current_cells(field, config, 'f087') == set()
    # left without files for too little sky: current, and named as empty,
    # while its token holds
    for f in files:
        os.remove(f)
    for token in (tokens[cell], 'other'):
        with open(manifest, 'w') as fh:
            json.dump({'schema': 2, 'inputs': [], 'plan_token': token,
                       'outputs': [], 'empty': {'sky_boxes': 0}}, fh)
        held = token == tokens[cell]
        assert plan.current_cells(field, config, 'f087') == (
            {cell} if held else set())
        assert plan.empty_cells(field, config, 'f087') == (
            {cell} if held else set())


def test_a_region_fields_tiles_default_to_its_covered_cells(tmp_path, sky,
                                                            centre):
    from campfire_pipeline.roman import orchestrate
    from test_roman_refcat import _field as plain
    ix, iy = centre
    field = _field(tmp_path)
    _level2(field, sky, 1, *_at(ix, iy))
    cells = list(plan.cell_coverage(field, 'f087'))
    assert orchestrate.default_tiles(field, 'f087', None) == cells
    assert orchestrate.default_tiles(field, 'f087', ['x']) == ['x']
    # a field of its own tiles keeps them
    assert orchestrate.default_tiles(plain(tmp_path), 'f087', None) is None


def test_a_block_job_holds_what_it_compares_to_the_config(tmp_path, sky,
                                                          centre):
    """The outlier pass reads the exposures a block's inputs are compared
    with, so they must be of the current process config as the inputs are."""
    from campfire_pipeline.config import load_config
    from campfire_pipeline.imaging import orchestrate as shared
    from campfire_pipeline.roman import orchestrate
    ix, iy = centre
    bx, by = 4 * (ix // 4), 4 * (iy // 4)
    field = _field(tmp_path)
    here = _level2(field, sky, 1, *_at(bx + 1, by + 1))
    beside = _level2(field, sky, 2, *_at(bx + 3, by + 1))
    far = _level2(field, sky, 3, *_at(bx + 4, by + 1, dx=4900.0))
    from astropy.io import fits
    for p in (here, beside, far):
        path = field.exposure_path(p)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fits.PrimaryHDU().writeto(path)
    config = load_config()
    config['romanwfi']['align']['enabled'] = False
    block = next(b for b in plan.config_blocks(field, config, 'f087')
                 if f'{REGION}x{bx + 1:02d}y{by + 1:02d}' in b.cells)
    assert far in block.compared and far not in block.inputs
    seen = []
    real = shared.check_combine_config

    def check(view, filters, *args, tiles=None, **kwargs):
        seen.append(sorted(os.path.basename(p) for f in filters
                           for p in view.get_exposure_files(f, tiles=tiles)))
        return real(view, filters, *args, tiles=tiles, **kwargs)
    import pytest as _pytest
    mp = _pytest.MonkeyPatch()
    mp.setattr(shared, 'check_combine_config', check)
    try:
        # these bare files cannot be combined; the checks come first
        with pytest.raises(Exception):
            orchestrate.run_block(field, config, 'f087',
                                  block.name[len(REGION):])
    finally:
        mp.undo()
    # the first check is the block's, over all three; the combine's own is
    # over the inputs
    assert len(seen) == 2 and len(seen[1]) == 2
    assert seen[0] == sorted(os.path.basename(field.exposure_path(p))
                             for p in (here, beside, far))


def test_a_cell_gets_its_token_only_with_its_blocks_exposures(tmp_path, sky,
                                                              centre):
    """A plain combine after a scratch purge and a partial process builds a
    cell from what it finds: with no token, the planner keeps listing it."""
    from astropy.io import fits
    from campfire_pipeline.config import load_config
    ix, iy = centre
    field = _field(tmp_path)
    here = _level2(field, sky, 1, *_at(ix, iy))
    beside = _level2(field, sky, 2, *_at(ix, iy, dx=4000.0))
    config = load_config()
    config['romanwfi']['align']['enabled'] = False
    field._align_enabled = False
    tokens = plan.cell_tokens(field, config, 'f087')
    cell = f'{REGION}x{ix:02d}y{iy:02d}'
    assert cell in tokens

    def token():
        return field.plan_tokens(config, 'f087')(cell)

    path = field.exposure_path(here)            # one of two processed
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fits.PrimaryHDU().writeto(path)
    assert token() is None
    fits.PrimaryHDU().writeto(field.exposure_path(beside))
    assert token() == tokens[cell]
    # aligning, an exposure the map table does not list holds it back too
    field._align_enabled = True
    assert token() is None
    # a block job has checked its exposures itself
    block = next(b for b in plan.config_blocks(field, config, 'f087')
                 if cell in b.cells)
    assert field.block_view(block).plan_tokens(config, 'f087')(cell) == \
        tokens[cell]
