"""Tests for the check of align's stretch limit on real exposures
(pipeline/scripts/check_align_stretch.py)."""

import importlib.util
import pathlib

import numpy as np
import pytest
from astropy.table import Table

from _align_gwcs import HAVE_PERSISTABLE_WCS, build_canonical, make_persistable_wcs
from campfire_pipeline.imaging.align import apply, solve
from campfire_pipeline.imaging.association import ExposureMember

pytestmark = pytest.mark.skipif(
    not HAVE_PERSISTABLE_WCS, reason="jwst persistable-gwcs builder unavailable")

_SCRIPT = pathlib.Path(__file__).parents[1] / 'scripts' / 'check_align_stretch.py'
_WCSINFO = {'v2_ref': 120.0, 'v3_ref': 500.0, 'roll_ref': 30.0}


@pytest.fixture(scope='module')
def check():
    spec = importlib.util.spec_from_file_location('check_align_stretch', _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _visit(check, n_catalog, n_exp=3):
    """A visit whose exposures share 45 sources, *n_catalog* of them in the
    catalog. The files do not exist: anything that opens one fails."""
    rng = np.random.default_rng(1)
    x, y = rng.uniform(80, 940, 45), rng.uniform(80, 1960, 45)
    ra, dec = make_persistable_wcs()(x, y)
    refcat = Table({
        'RA': np.concatenate([ra[:n_catalog], 80 + rng.uniform(-.03, .03, 12)]),
        'DEC': np.concatenate([dec[:n_catalog], -30 + rng.uniform(-.02, .02, 12)]),
        'mag': np.full(n_catalog + 12, 20.0)})
    pointed = make_persistable_wcs(ra_ref=80 + 0.2 / 3600)
    pools, detectors, shapes = [], {}, {}
    for e in range(n_exp):
        key = f'jw01234001001_02101_{e + 1:05d}'
        path = f'/nowhere/{key}_nrca1.fits'
        pools.append((key, [ExposureMember(path, 'f200w', f'{key}_nrca1', 'nrca1')]))
        detectors[key] = [solve.DetectorInput('nrca1', pointed, _WCSINFO, Table({
            'x': x + rng.normal(0, .1, 45), 'y': y + rng.normal(0, .1, 45),
            'flux': np.linspace(9, 1, 45)}))]
        shapes[path] = (2048, 1024)
    config = {'visit_fitgeom': 'general', 'visit_fine_fitgeom': 'none',
              'exposure_fits': False, 'slope_nsteps': 20,
              'tie': {'unit': 'visit'}}
    return check.Visit('jw01234001001', pools, detectors, shapes, refcat, config)


def test_a_visit_is_solved_from_memory_and_from_its_file(check, tmp_path):
    visit = _visit(check, n_catalog=2)      # the same two stars in every dither
    old, _, _ = check.solve_visit(visit, limit=np.inf)
    assert all(wcs is not None for _, wcs in old.values())
    before = check._grid_sky(visit.detectors[visit.pools[0][0]][0].wcs, (2048, 1024))
    assert all(check.compare_sky(before, check._grid_sky(wcs, (2048, 1024)))[0]
               > solve._MAX_STRETCH for _, wcs in old.values())
    new, stretches, _ = check.solve_visit(visit)
    assert max(stretches) > solve._MAX_STRETCH
    assert [value for value, _ in new.values()] == [apply.NOT_ALIGNED_SENTINEL] * 3

    path = tmp_path / 'visit.asdf'
    check.save_visit(check.dataclasses.replace(visit, refcat=check._around(visit)),
                     path)
    again, _, _ = check.solve_visit(check.load_visit(path), limit=np.inf)
    assert check._same_solution(visit, old, again)
    assert not check._same_solution(visit, new, again)


def test_a_healthy_visit_is_the_same_with_the_limit(check):
    visit = _visit(check, n_catalog=30)
    old, _, _ = check.solve_visit(visit, limit=np.inf)
    new, stretches, _ = check.solve_visit(visit)
    assert all(wcs is not None for _, wcs in new.values())
    assert 0 < max(stretches) < 1e-3
    assert check._same_solution(visit, old, new)


def test_the_audit_measures_the_fit_and_not_the_visit_tie(check, tmp_path):
    path = str(tmp_path / 'jw01234001001_02101_00001_nrca1.fits')
    build_canonical(path, np.zeros((2048, 1024)))
    assert check.measure(path)['status'] == 'not run'
    model_io = apply.model_io(path)
    apply._write_solution(path, make_persistable_wcs(scale=1.0005e-5),
                          'dof=coarse res=0.01 n=9 rc=abc', *model_io)
    apply.apply_tie_map(path, dict(ra0=80.0, dec0=-30.0, rac=80.0, decc=-30.0, dx=5.0,
                                   dy=-3.0, xx=60.0, xy=0.0, yx=0.0, yy=0.0), 'abc')
    row = check.measure(path)           # the tie alone stretches by 1e-3
    assert (row['status'], row['tied'], row['refcat']) == ('aligned', True, 'abc')
    assert row['stretch'] == pytest.approx(5e-4, rel=0.01)


def test_count_matches_tells_real_ones_from_chance(check):
    rng = np.random.default_rng(0)
    refcat = Table({'RA': 80 + rng.uniform(-.02, .02, 60),
                    'DEC': -30 + rng.uniform(-.02, .02, 60)})
    # 20 of them seen twice, 1" off along RA
    ra = np.tile(refcat['RA'][:20] - 1 / 3600 / np.cos(np.radians(30)), 2)
    dec = np.tile(refcat['DEC'][:20], 2)
    n, chance = check.count_matches(ra, dec, refcat, 1.0, 0.0)
    assert n == 20 and chance < 2
    assert check.count_matches(ra, dec, refcat, 0.0, 0.0)[0] < 5


def test_open_field_reads_either_fields_file_and_creates_nothing(
        check, tmp_path, monkeypatch):
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    (tmp_path / 'config').mkdir()
    (tmp_path / 'products/nircam/nep/f200w').mkdir(parents=True)
    fields = tmp_path / 'config' / 'fields.toml'
    before = sorted(tmp_path.rglob('*'))
    keys = 'skip = ["jw05105014011*"]\n[nep{}.align]\nabsolute = "ls.ecsv"\n'
    for text in ('[nep]\n' + keys.format(''),
                 'config_version = 2\n[nep.nircam]\n' + keys.format('.nircam')):
        fields.write_text(text)
        field, settings = check.open_field('nep')
        assert field.filters == ['f200w']
        assert field.skip == ['jw05105014011*']
        assert settings['absolute'] == 'ls.ecsv'
        assert settings['visit_fitgeom'] == 'general'
        fields.unlink()
    assert sorted(tmp_path.rglob('*')) == before


def test_sample_takes_the_visits_with_the_fewest_matches(check):
    rows = [dict(visit=f'v{i:02d}', status='aligned', n_matched=i) for i in range(20)]
    sample = check.choose_sample(rows, {'v00'}, 6)
    assert sample[:3] == ['v01', 'v02', 'v03']
    assert len(set(sample)) == 6 and 'v00' not in sample
