"""MSA shutter positions: moved into the frame of the field's NIRCam mosaics, or,
when that cannot be done, left as the database has them (#811)."""

from __future__ import annotations

import copy

import numpy as np
import pytest
from astropy.table import Table

from campfire.deploy import deploy as dmod
from campfire.deploy.astrometry import settle_shutter_positions
from campfire.deploy.supabase import keep_deployed_shutters

from .fakes import FakePostgrest

OBS = 'demo_p1'
RA0, DEC0 = 214.9, 52.8     # EGS, where a fit in RA and Dec themselves loses precision

FIELDS = """
config_version = 2

[cosmos.nircam.align]
absolute = "gaia.ecsv"
reference = "f444w.ecsv"

[nircam_without_catalog.nircam]
filters = ["f444w"]

[nirspec_only.tiling]
"""


def _offset(ra, dec):
    """The planning catalog's error, in arcsec: a shift, and a gradient of
    20 mas per arcminute."""
    return 0.12 + 0.02 * (ra - RA0) * 60, -0.07 + 0.02 * (dec - DEC0) * 60


@pytest.fixture()
def field(tmp_path, monkeypatch):
    """A campfire root with fields.toml, an align catalog of 300 sources, and
    an observation planned with 200 of them."""
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    (tmp_path / 'config').mkdir()
    (tmp_path / 'config' / 'fields.toml').write_text(FIELDS)

    x, y = np.meshgrid(np.linspace(-1.4, 1.4, 20), np.linspace(-1.4, 1.4, 15))
    order = np.random.default_rng(1).permutation(300)
    msa_ra, msa_dec = RA0 + x.ravel()[order] / 60, DEC0 + y.ravel()[order] / 60
    dra, ddec = _offset(msa_ra, msa_dec)
    cats = tmp_path / 'reference' / 'nircam' / 'cosmos' / 'astrom_cats'
    cats.mkdir(parents=True)
    Table({'RA': msa_ra + dra / 3600,
           'DEC': msa_dec + ddec / 3600}).write(cats / 'f444w.ecsv')

    obs_dir = tmp_path / 'products' / 'nirspec' / OBS
    obs_dir.mkdir(parents=True)
    rows = [f'{i},{r},{d}' for i, (r, d) in enumerate(zip(msa_ra[:200], msa_dec[:200]))]
    (obs_dir / f'{OBS}_msacat.csv').write_text(
        '\n'.join(['ID,RA,DEC', f'0,{RA0},{DEC0}', *rows]) + '\n')
    return obs_dir


def _shutters(n=12):
    rng = np.random.default_rng(2)
    return [{'target_name': f'{OBS}_{i}', 'observation': OBS, 'aperture_name': 'MSA',
             'ra': RA0 + x / 60, 'dec': DEC0 + y / 60}
            for i, (x, y) in enumerate(rng.uniform(-1.2, 1.2, (n, 2)))]


def _settle(shutters, obs_dir, field_name='cosmos', **kw):
    return settle_shutter_positions(shutters, obs_dir, OBS, field_name, **kw)


# ---------------------------------------------------------------------------
# The correction
# ---------------------------------------------------------------------------

def test_shutters_move_into_the_frame_of_the_align_catalog(field):
    raw, shutters = _shutters(), _shutters()
    positions = _settle(shutters, field)
    assert positions.failure == ''
    assert positions.note == 'positions corrected to f444w.ecsv (200 matches)'
    for before, after in zip(raw, shutters):
        dra, ddec = _offset(before['ra'], before['dec'])
        assert (after['ra'] - before['ra']) * 3600 == pytest.approx(dra, abs=1e-4)
        assert (after['dec'] - before['dec']) * 3600 == pytest.approx(ddec, abs=1e-4)


def test_an_external_align_catalog_is_read_with_its_own_column_names(field):
    cats = field.parents[2] / 'reference' / 'nircam' / 'cosmos' / 'astrom_cats'
    cat = Table.read(cats / 'f444w.ecsv')
    cat.rename_columns(['RA', 'DEC'], ['ra', 'dec'])
    cat['ra'].unit = cat['dec'].unit = 'deg'
    cat.add_row([np.nan, np.nan])
    cat.write(cats / 'f444w.ecsv', overwrite=True)
    assert '(200 matches)' in _settle(_shutters(), field).note


@pytest.mark.parametrize('name', ['nirspec_only', 'nircam_without_catalog', 'not_in_the_file'])
def test_a_field_without_a_nircam_catalog_keeps_raw_positions(field, name):
    shutters = _shutters()
    positions = _settle(shutters, field, name)
    assert positions.note == f'raw MSA positions (no NIRCam align catalog for {name})'
    assert positions.failure == '' and shutters == _shutters()


def test_apertures_that_are_not_msa_shutters_need_no_planning_catalog(field):
    (field / f'{OBS}_msacat.csv').unlink()
    slits = [{**s, 'aperture_name': 'S200A1'} for s in _shutters()]
    positions = _settle(slits, field)
    assert 'no MSA shutters' in positions.note and positions.failure == ''


def test_skip_astrometry_writes_raw_positions(field):
    shutters = _shutters()
    positions = _settle(shutters, field, skip=True)
    assert positions.note == 'raw MSA positions (--skip-astrometry)'
    assert positions.failure == '' and shutters == _shutters()


def _no_msacat(obs_dir, cats):
    (obs_dir / f'{OBS}_msacat.csv').unlink()


def _bad_msacat(obs_dir, cats):
    (obs_dir / f'{OBS}_msacat.csv').write_text('id,x\n1,2\n3,4\n')


def _no_catalog(obs_dir, cats):
    (cats / 'f444w.ecsv').unlink()


def _other_sky(obs_dir, cats):
    Table({'RA': [10.0] * 9, 'DEC': [5.0] * 9}).write(cats / 'f444w.ecsv', overwrite=True)


def _empty_catalog(obs_dir, cats):
    Table({'RA': np.zeros(0), 'DEC': np.zeros(0)}).write(cats / 'f444w.ecsv', overwrite=True)


def _version_1(obs_dir, cats):
    (obs_dir.parents[2] / 'config' / 'fields.toml').write_text('[cosmos]\n')


@pytest.mark.parametrize('breakage, reason', [
    (_no_msacat, f'no {OBS}_msacat.csv on this machine'),
    (_bad_msacat, f'could not read {OBS}_msacat.csv'),
    (_no_catalog, 'align catalog f444w.ecsv is not on this machine'),
    (_empty_catalog, 'align catalog f444w.ecsv is empty'),
    (_other_sky, 'only 0 of 200 planning sources match'),
    (_version_1, 'could not read fields.toml'),
])
def test_a_correction_that_cannot_be_made_says_why(field, breakage, reason):
    breakage(field, field.parents[2] / 'reference' / 'nircam' / 'cosmos' / 'astrom_cats')
    shutters = _shutters()
    assert reason in _settle(shutters, field).failure
    assert shutters == _shutters()


# ---------------------------------------------------------------------------
# What is written
# ---------------------------------------------------------------------------

def _deployed(names, obs=OBS, start=1):
    return [{'shutter_id': start + i, 'observation': obs, 'target_name': n, 'ra': 1.0, 'dec': 2.0}
            for i, n in enumerate(names)]


def test_after_a_failure_the_deployed_rows_stay():
    """Rows of a target that is gone from the reduction are deleted; a new
    target gets none, since its raw positions would not match the others."""
    other = _deployed([f'{OBS}_9'], obs='other_p1')
    # more rows than one response holds
    db = FakePostgrest({'shutters': _deployed([f'{OBS}_0'] * 1100 + [f'{OBS}_1', f'{OBS}_9'])
                        + [{**r, 'shutter_id': 5000} for r in other]}, max_rows=1000)
    before = copy.deepcopy(db.tables['shutters'])
    n, words = dmod._write_shutters(db, OBS, _shutters(3), '', 'no fit')
    assert n == 0
    assert words == ('1,101 MSA shutters kept as deployed (not corrected: no fit), '
                     '1 new source(s) without shutters')
    assert db.tables['shutters'] == before[:1101] + before[1102:]


def test_a_first_deploy_writes_raw_positions_after_a_failure():
    db = FakePostgrest({'shutters': []})
    n, words = dmod._write_shutters(db, OBS, _shutters(3), '', 'no fit')
    assert n == len(db.tables['shutters']) == 3
    assert words == '3 MSA shutters, raw MSA positions (not corrected: no fit)'


def test_nothing_is_deleted_when_no_deployed_target_is_left():
    db = FakePostgrest({'shutters': _deployed([f'{OBS}_90'])})
    assert keep_deployed_shutters(db, OBS, {f'{OBS}_1'}) == (0, 1)
    assert len(db.tables['shutters']) == 1


def test_corrected_positions_replace_the_deployed_rows():
    db = FakePostgrest({'shutters': _deployed([f'{OBS}_0', f'{OBS}_9'])})
    n, words = dmod._write_shutters(db, OBS, _shutters(3), 'corrected', '')
    assert (n, words) == (3, '3 MSA shutters, corrected')
    assert [r['target_name'] for r in db.tables['shutters']] == [f'{OBS}_{i}' for i in range(3)]


def test_the_shutters_command_says_what_a_dry_run_would_do(field, monkeypatch, capsys):
    monkeypatch.setattr(dmod, 'discover_shutters_ecsv', lambda d, o: d / 'shutters.ecsv')
    monkeypatch.setattr(dmod, 'load_shutters_ecsv', lambda p: _shutters())
    monkeypatch.setattr(dmod, 'resolve_field', lambda o: 'cosmos')
    monkeypatch.setattr(dmod, 'get_supabase_client', lambda c: pytest.fail('dry run'))
    dmod.deploy_shutters(OBS, {}, dry_run=True)
    assert 'Would insert 12 rows, positions corrected to f444w.ecsv' in capsys.readouterr().out
    (field / f'{OBS}_msacat.csv').unlink()
    dmod.deploy_shutters(OBS, {}, dry_run=True)
    out = capsys.readouterr().out
    assert 'Shutter positions not corrected: no demo_p1_msacat.csv' in out
    assert "Would keep the shutters 'demo_p1' already has" in out
