"""Two sources with the same light in one MSA shutter: which is extracted (#835).

``MetaFile.duplicate_sources`` names the ones that are not, stages 2a / 3 retire
what an earlier version made of them, and ``scripts/list_duplicate_sources.py``
lists those still deployed. Synthetic tables only; no JWST stack.
"""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table

from campfire_pipeline.nirspec import nodata, stage2, stage3
from campfire_pipeline.nirspec.metafile import MetaFile

ARCSEC = 1 / 3600
RATE = 'jw00001001001_03101_00001_nrs1_rate.fits'


def _row(sid, x=0.5, y=0.5, primary='N', col=48, dither=1, meta=1, slit=282, fixed='NONE'):
    return dict(slitlet_id=slit, msa_metadata_id=meta, shutter_quadrant=3, shutter_row=270,
                shutter_column=col, source_id=sid, background='N', shutter_state='OPEN',
                estimated_source_in_shutter_x=x, estimated_source_in_shutter_y=y,
                dither_point_index=dither, primary_source=primary, fixed_slit=fixed)


def _hdul(rows, dec_offsets):
    """MSA metafile of *rows*; ``dec_offsets`` is ``{source: arcsec north}``."""
    sources = Table(rows=[dict(source_id=s, ra=34.0, dec=-5.0 + d * ARCSEC, stellarity=0.0)
                          for s, d in dec_offsets.items()])
    return fits.HDUList([
        fits.PrimaryHDU(), fits.ImageHDU(name='SHUTTER_IMAGE'),
        fits.BinTableHDU(Table(rows=rows), name='SHUTTER_INFO'),
        fits.BinTableHDU(sources, name='SOURCE_INFO')])


def _metafile(rows, meta=1, **dec_offsets):
    offsets = {int(k[1:]): v for k, v in dec_offsets.items()}
    return MetaFile(_hdul(rows, offsets), 'jw00001001001_01_msa.fits', meta)


def _extracted(mf):
    return [int(s) for s in mf.unique_source_ids]


def test_the_apt_primary_is_kept_in_a_shared_shutter():
    # ember_uds_p3 93768 (at the shutter's edge) and 93805 (its APT primary)
    mf = _metafile([_row(93768, 0.03, 0.47), _row(93805, 0.66, 0.60, 'Y')], s93768=0, s93805=0.19)
    assert mf.duplicate_sources == {93768: 93805}
    assert _extracted(mf) == [93805]


@pytest.mark.parametrize('x, kept', [((0.1, 0.6), 8), ((0.6, 0.1), 7), ((0.3, 0.3), 7)])
def test_without_a_primary_the_source_nearer_the_center_is_kept(x, kept):
    mf = _metafile([_row(7, x[0]), _row(8, x[1])], s7=0, s8=0.2)
    assert _extracted(mf) == [kept]


def test_sources_in_different_shutters_of_a_slitlet_are_all_extracted():
    mf = _metafile([_row(7, primary='Y'), _row(8, col=49)], s7=0, s8=0.5)
    assert mf.duplicate_sources == {}
    assert _extracted(mf) == [7, 8]


@pytest.mark.parametrize('y, dropped', [(0.86, {8: 7}), (0.90, {})])
def test_sources_farther_apart_along_the_slit_are_both_extracted(y, dropped):
    # 0.19" and 0.21", in units of the 0.529" shutter pitch; 0.24" across changes nothing
    mf = _metafile([_row(7, 0.05, 0.5, 'Y'), _row(8, 0.95, y)], s7=0, s8=0.3)
    assert mf.duplicate_sources == dropped


def test_one_shared_dither_is_enough():
    # at dither 2 the neighbour is behind a bar: no position, whatever its row says
    rows = [_row(7, primary='Y'), _row(7, primary='Y', col=47, dither=2),
            _row(8, 0.99), _row(8, np.nan, np.nan, col=47, dither=2)]
    assert _metafile(rows, s7=0, s8=0.25).duplicate_sources == {8: 7}


def test_a_row_without_a_position_shares_nothing():
    # some plans write the dither's source ID on every row of the slitlet
    rows = [_row(7, primary='Y'), _row(7, np.nan, np.nan, col=49), _row(8, col=49)]
    assert _metafile(rows, s7=0, s8=0.5).duplicate_sources == {}


def test_a_source_with_its_own_shutter_in_another_mask_is_extracted_there():
    rows = [_row(7, primary='Y'), _row(8), _row(8, primary='Y', meta=2)]
    assert _extracted(_metafile(rows, meta=1, s7=0, s8=0.2)) == [7]
    assert _extracted(_metafile(rows, meta=2, s7=0, s8=0.2)) == [8]


@pytest.mark.parametrize('meta', [1, 2])
def test_a_primary_that_changes_between_configs_does_not_split_the_shutter(meta):
    # RUBIES: 7 is the prism's primary and 8 the grating's, in the same shutters
    rows = [_row(7, 0.2, 0.52, 'Y'), _row(8, 0.83, 0.89),
            _row(7, 0.2, 0.52, meta=2), _row(8, 0.83, 0.89, 'Y', meta=2)]
    assert _metafile(rows, meta=meta, s7=0, s8=0.26).duplicate_sources == {8: 7}


def test_being_the_primary_elsewhere_does_not_count():
    # 7 is nearer the center and has its own shutter in config 2; 8 is the primary here
    rows = [_row(7), _row(8, 0.1, primary='Y'), _row(7, primary='Y', meta=2)]
    assert _metafile(rows, s7=0, s8=0.2).duplicate_sources == {7: 8}


def test_a_source_is_dropped_only_for_one_that_is_extracted():
    # 8 shares with 7 and with 9, which do not share with each other
    rows = [_row(7, primary='Y'), _row(8), _row(8, col=47, dither=2), _row(9, 0.1, col=47, dither=2)]
    mf = _metafile(rows, s7=0, s8=0.2, s9=0.4)
    assert mf.duplicate_sources == {8: 7}
    assert _extracted(mf) == [7, 9]


def test_one_source_under_two_ids_keeps_the_lowest():
    # in different shutters, and the higher ID is the primary: a visit where the
    # other one is must not split the source
    mf = _metafile([_row(7), _row(8, primary='Y', col=49)], s7=0, s8=0.05)
    assert mf.duplicate_sources == {8: 7}


def test_the_kept_id_of_one_source_inherits_its_primary():
    # 7 and 8 are one source, whose primary rows carry 8; 9 is nearer the center
    mf = _metafile([_row(7, 0.1), _row(8, 0.1, primary='Y'), _row(9, 0.5)], s7=0, s8=0.05, s9=0.2)
    assert mf.duplicate_sources == {8: 7, 9: 7}


def test_the_kept_id_is_followed_to_the_source_that_is_extracted():
    mf = _metafile([_row(7, 0.1), _row(8, 0.1), _row(9, primary='Y')], s7=0, s8=0.05, s9=0.2)
    assert mf.duplicate_sources == {7: 9, 8: 9}


def test_sources_in_one_fixed_slit_are_all_extracted():
    rows = [_row(7, primary='Y', fixed='S200A1'), _row(8, fixed='S200A1')]
    assert _extracted(_metafile(rows, s7=0, s8=1.5)) == [7, 8]


# --- products an earlier version made ---------------------------------------------

@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """Canonicals and finals of 7 (kept) and 8 (its duplicate)."""
    monkeypatch.chdir(tmp_path)
    header = fits.Header({'GRATING': 'PRISM', 'FILTER': 'CLEAR'})
    for name in (RATE, RATE.replace('_rate', '_7'), RATE.replace('_rate', '_8')):
        fits.PrimaryHDU(header=header).writeto(name)
    for sid in (7, 8):
        Path(f'obs_prism_clear_{sid}_spec.fits').touch()
    return tmp_path


def _pair():
    return _metafile([_row(7, primary='Y'), _row(8)], s7=0, s8=0.2)


def _run_stage3(workspace, overwrite):
    obs = SimpleNamespace(name='obs', workspace_dir=str(workspace), directories_setup=True,
                          discover_files=lambda **kw: [], mode_matches=lambda g, f: True)
    stage3.run_stage3(obs, {}, {}, source_ids='all', overwrite=overwrite)
    return sorted(p.name for p in workspace.glob('obs_*'))


def test_a_rerun_removes_what_was_made_of_a_duplicate(workspace):
    stage2._retire_duplicates(_pair(), RATE, 'all', overwrite=True)
    assert not Path(RATE.replace('_rate', '_8')).exists()
    assert Path(RATE.replace('_rate', '_7')).exists()
    assert nodata.duplicate_source_ids(str(workspace)) == [8]
    assert _run_stage3(workspace, overwrite=False) == [
        'obs_prism_clear_7_spec.fits', 'obs_prism_clear_8_spec.fits']
    assert _run_stage3(workspace, overwrite=True) == ['obs_prism_clear_7_spec.fits']


@pytest.mark.parametrize('source_ids, overwrite', [('all', False), ([7], True)])
def test_a_duplicate_is_left_alone_unless_asked(workspace, source_ids, overwrite, capsys):
    stage2._retire_duplicates(_pair(), RATE, source_ids, overwrite)
    assert Path(RATE.replace('_rate', '_8')).exists()
    assert nodata.duplicate_source_ids(str(workspace)) == []
    assert ('--overwrite removes it' in capsys.readouterr().out) == (source_ids == 'all')


def test_a_run_on_all_sources_keeps_other_nodata_finals(workspace):
    nodata.mark_all_shutters_stuck(RATE.replace('_rate.fits', '_8'))
    assert 'obs_prism_clear_8_spec.fits' in _run_stage3(workspace, overwrite=True)


# --- scripts/list_duplicate_sources.py --------------------------------------------

@pytest.fixture(scope='module')
def script():
    path = Path(__file__).parents[2] / 'scripts/list_duplicate_sources.py'
    spec = importlib.util.spec_from_file_location('list_duplicate_sources', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Client:
    """The reads the script makes, from ``{table: rows}``."""

    def __init__(self, tables):
        self.tables = tables

    def table(self, name):
        self.rows = self.tables[name]
        return self

    def select(self, columns):
        return self

    def in_(self, key, values):
        self.rows = [r for r in self.rows if r[key] in values]
        return self

    def execute(self):
        return SimpleNamespace(data=self.rows)


def test_the_listing(script, tmp_path):
    # 8 shares with 7 in both masks; 9 only in the first
    rows = [_row(7, primary='Y', y=0.4), _row(8, y=0.7), _row(9, primary='Y', col=60),
            _row(10, col=60)]
    _hdul(rows, {7: 0, 8: 0.16, 9: 3, 10: 3.2}).writeto(tmp_path / 'jw00001001001_01_msa.fits')
    _hdul([_row(10, primary='Y')], {10: 3.2}).writeto(tmp_path / 'jw00001002001_01_msa.fits')
    found = script.find_duplicates(tmp_path)
    assert {s: (r['kept'], r['partly']) for s, r in found.items()} == {8: (7, False), 10: (9, True)}
    assert found[8]['separation'] == pytest.approx(0.16, abs=1e-3)
    assert found[8]['along'] == pytest.approx(0.3 * 0.529, abs=1e-6)

    client = _Client({
        'targets': [dict(target_name='obs_8', object_id=1), dict(target_name='obs_10', object_id=2)],
        'spectra': [dict(target_name='obs_8', grating='PRISM', redshift_auto=10.14)],
        'objects': [dict(object_id=i, object_name=f'J{i}', n_targets=1, redshift_quality=3,
                         redshift_inspected=5.7) for i in (1, 2)]})
    listed = script.deployed_rows(client, {'obs': found})
    assert [(r['dropped'], r['object_goes']) for r in listed] == [(8, True), (10, False)]
    text = '\n'.join(script.report(listed))
    assert 'auto z 10.140; J1  [object goes, INSPECTED z=5.700]' in text
    assert '--stage2a --stage3 --summary --overwrite --source-ids 8\n' in text
    assert '--zfit --summary --overwrite --source-ids 10' in text
    assert 'would go with them: 1, of which inspected: 1.' in text


def test_an_inspection_without_a_redshift_is_named_as_one(script):
    row = dict(observation='obs', dropped=8, kept=7, separation=0.2, along=0.1, partly=False,
               gratings='PRISM', redshift_auto='-', object='J1', object_goes=True,
               redshift_inspected=np.nan, quality=1)
    assert 'INSPECTED without a redshift' in '\n'.join(script.report([row]))


def test_an_observation_without_metafiles_is_not_checked(script, tmp_path):
    assert script.find_duplicates(tmp_path) is None
