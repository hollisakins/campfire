"""An epoch tile with exactly the full-field mosaic's inputs is a symlink alias.

``resample_step(epoch=...)`` links such a tile to the full mosaic instead of
drizzling a second copy, refuses to alias a missing/stale full mosaic, and
removes the links before drizzling once the epoch's inputs differ (so the
drizzle can never write through them into the full mosaic).
"""

import json
import os
import types

import pytest

import campfire_pipeline.imaging.manifest as manifest_mod
import campfire_pipeline.imaging.steps.resample as resample_mod

FULL = 'mosaic_nircam_f444w_rxcj2211_30mas_main'
ALIAS = f'{FULL}_ep01'


class _Drizzled(Exception):
    pass


@pytest.fixture
def setup(tmp_path, monkeypatch):
    for suffix in ('_i2d.fits', '_sci.fits', '_thumb.png',
                   '_i2d_before_bkgsub.fits'):
        (tmp_path / f'{FULL}{suffix}').write_bytes(b'full')
    (tmp_path / f'{FULL}_manifest.json').write_text(json.dumps({
        'mosaic_name': FULL, 'tile': 'main', 'pixel_scale': '30mas',
        'inputs': [{'filename': 'a_cal.fits'}, {'filename': 'b_cal.fits'}],
    }))
    state = {'selected': ['/w/a_cal.fits', '/w/b_cal.fits'], 'stale': False}
    monkeypatch.setattr(resample_mod, 'select_overlapping_files',
                        lambda files, poly: state['selected'])
    monkeypatch.setattr(resample_mod, 'log', lambda msg: None)
    monkeypatch.setattr(manifest_mod, 'check_inputs_changed',
                        lambda *a, **k: (state['stale'], []))
    monkeypatch.setattr(manifest_mod, 'check_config_changed',
                        lambda *a, **k: False)

    def drizzle(*a, **k):
        # The epoch slot must hold no link into the full mosaic by now.
        assert not os.path.lexists(tmp_path / f'{ALIAS}_i2d.fits')
        raise _Drizzled
    monkeypatch.setattr(resample_mod, '_drizzle_tile_via_campfire', drizzle)

    field = types.SimpleNamespace(
        name='rxcj2211', tiles={'main': None},
        tile_pixel_scale=lambda tile: None,
        filter_dir=lambda f, work=False: str(tmp_path),
        get_tile_corners=lambda t: [(0, 0), (0, 1), (1, 1), (1, 0)],
        get_tile_wcs=lambda t, pixel_scale: (None, None, None, 0),
    )

    def run():
        resample_mod.resample_step('f444w', state['selected'], field,
                                   {'pixel_scale': '30mas'}, 'v1',
                                   epoch='ep01')
    return tmp_path, state, run


def test_identical_inputs_link_to_the_full_mosaic(setup):
    d, _, run = setup
    run()
    for suffix in ('_i2d.fits', '_sci.fits', '_thumb.png'):
        link = d / f'{ALIAS}{suffix}'
        assert link.is_symlink() and os.readlink(link) == f'{FULL}{suffix}'
    # reducer-side files and products the full mosaic lacks are not linked
    assert not os.path.lexists(d / f'{ALIAS}_i2d_before_bkgsub.fits')
    assert not os.path.lexists(d / f'{ALIAS}_err.fits')
    m = json.loads((d / f'{ALIAS}_manifest.json').read_text())
    assert (m['mosaic_name'], m['epoch'], m['alias_of']) == (ALIAS, 'ep01', FULL)
    assert m['inputs'] == [{'filename': 'a_cal.fits'}, {'filename': 'b_cal.fits'}]


def test_replaces_a_previously_drizzled_epoch_copy(setup):
    d, _, run = setup
    (d / f'{ALIAS}_i2d.fits').write_bytes(b'copy')
    (d / f'{ALIAS}_i2d_before_bkgsub.fits').write_bytes(b'copy')
    run()
    assert (d / f'{ALIAS}_i2d.fits').is_symlink()
    assert not os.path.lexists(d / f'{ALIAS}_i2d_before_bkgsub.fits')


def test_stale_full_mosaic_is_not_aliased(setup):
    d, state, run = setup
    state['stale'] = True
    run()
    assert not os.path.lexists(d / f'{ALIAS}_i2d.fits')
    assert not (d / f'{ALIAS}_manifest.json').exists()


def test_an_epoch_with_outlier_flags_of_its_own_is_drizzled(setup, monkeypatch):
    # the same exposures, compared with others: not the full mosaic's pixels
    tmp_path, state, run = setup
    run()
    assert os.path.islink(tmp_path / f'{ALIAS}_i2d.fits')
    monkeypatch.setattr(resample_mod, '_same_outlier_flags',
                        lambda *a: False)
    with pytest.raises(_Drizzled):
        run()
    assert not os.path.lexists(tmp_path / f'{ALIAS}_i2d.fits')


def test_partial_epoch_clears_links_then_drizzles(setup):
    d, state, run = setup
    run()
    assert (d / f'{ALIAS}_i2d.fits').is_symlink()
    state['selected'] = ['/w/a_cal.fits']
    with pytest.raises(_Drizzled):
        run()
    assert not (d / f'{ALIAS}_manifest.json').exists()
    assert (d / f'{FULL}_i2d.fits').read_bytes() == b'full'


def test_a_schema2_alias_manifest_names_its_own_files_and_epoch(setup):
    """Under manifest schema 2 the alias keeps the full mosaic's inputs and
    identity (they are one mosaic), and lists the epoch's own files (the
    links) with the epoch's definition."""
    d, _, run = setup
    full = json.loads((d / f'{FULL}_manifest.json').read_text())
    full.update({
        'schema': 2, 'instrument': 'nircam', 'identity': 'sha256:abc',
        'tile_def': {'pixel_scale': '30mas'},
        'outputs': [{'filename': f'{FULL}_i2d.fits', 'size': 4},
                    {'filename': f'{FULL}_sci.fits', 'size': 4},
                    {'filename': f'{FULL}_err.fits', 'size': 9}],   # not on disk
    })
    (d / f'{FULL}_manifest.json').write_text(json.dumps(full))
    resample_mod.resample_step(
        'f444w', ['/w/a_cal.fits', '/w/b_cal.fits'],
        types.SimpleNamespace(
            name='rxcj2211', tiles={'main': None},
            tile_pixel_scale=lambda tile: None,
            epochs={'ep01': {'files': ['jw01*']}},
            filter_dir=lambda f, work=False: str(d),
            get_tile_corners=lambda t: [(0, 0), (0, 1), (1, 1), (1, 0)],
            get_tile_wcs=lambda t, pixel_scale: (None, None, None, 0)),
        {'pixel_scale': '30mas'}, 'v1', epoch='ep01')
    m = json.loads((d / f'{ALIAS}_manifest.json').read_text())
    assert (m['schema'], m['alias_of'], m['epoch']) == (2, FULL, 'ep01')
    assert m['identity'] == 'sha256:abc' and m['inputs'] == full['inputs']
    assert m['outputs'] == [{'filename': f'{ALIAS}_i2d.fits', 'size': 4},
                            {'filename': f'{ALIAS}_sci.fits', 'size': 4}]
    assert m['tile_def'] == {'pixel_scale': '30mas',
                             'epoch': {'files': ['jw01*']}}
    # the full mosaic's own manifest is untouched
    assert json.loads((d / f'{FULL}_manifest.json').read_text()) == full
