"""``cfpipe romanwfi refcat``: a field's catalog of Gaia stars, over the
footprints of its Level 2 files (``roman/refcat.py``)."""

import os

import numpy as np
import pytest
from astropy.table import Table

from campfire_pipeline.config import get_step_config, load_config
from campfire_pipeline.roman import align, refcat
from campfire_pipeline.roman.field import RomanField

TOML = """
config_version = 2

[wide.romanwfi]
filters = ["f087"]
files = ["r00342*"]

[wide.tiling.main]
tangent_point = [10.0, -45.0]
"""


def _square(ra, dec, half=0.06):
    d = half / np.cos(np.radians(dec))
    return (f'POLYGON ICRS {ra - d} {dec - half} {ra + d} {dec - half} '
            f'{ra + d} {dec + half} {ra - d} {dec + half}')


@pytest.fixture
def sky(monkeypatch):
    """Where each placeholder Level 2 file is: ``{name: (ra, dec)}``."""
    from campfire_pipeline.roman import disk_index
    where = {}

    def read(path):
        name = disk_index.l2_name(path)
        return {'name': name, 'path': str(path), 'size': 0,
                'mtime_ns': os.stat(path).st_mtime_ns,
                'file_date': '2026-12-01T00:00:00', 'cal_version': '',
                'crds_context': '', 'exposure_type': 'WFI_IMAGE',
                'footprint': _square(*where[name])}
    monkeypatch.setattr(disk_index, 'read_file', read)
    return where


def _field(tmp_path):
    p = tmp_path / 'fields.toml'
    p.write_text(TOML)
    f = RomanField.load('wide', str(p))
    f.setup_workspace(str(tmp_path / 'root'))
    return f


def _level2(field, sky, n, ra, dec):
    name = f'r0034201{n:03d}001001001_0001_wfi01'
    raw = os.path.join(field.raw_root, '342', 'f087')
    os.makedirs(raw, exist_ok=True)
    open(os.path.join(raw, f'{name}_f087_cal.asdf'), 'w').close()
    sky[f'{name}_f087'] = (ra, dec)
    return name


class _Gaia:
    def __init__(self):
        self.calls = []

    def __call__(self, center, radius, mag_band='G', mag_max=None):
        self.calls.append((center, radius, mag_max))
        # the same four stars from every cone, so cones overlap
        return Table(dict(source_id=np.arange(4) + 100,
                          RA=np.full(4, 10.0), DEC=np.full(4, -45.0),
                          ref_epoch=np.full(4, 2017.5), pmra=np.zeros(4),
                          pmdec=np.zeros(4), mag=np.full(4, 18.0),
                          mag_err=np.full(4, 0.01)))


def test_cones_hold_every_corner_with_a_margin():
    one = refcat._unit([10.0, 10.3, 10.3, 10.0], [-45.0, -45.0, -44.8, -44.8])
    cones = refcat.cover(one)
    assert len(cones) == 1 and cones[0][2] < 0.25
    rng = np.random.default_rng(2)
    wide = refcat._unit(rng.uniform(358.0, 363.0, 400) % 360.0,
                        rng.uniform(70.0, 73.0, 400))          # across RA = 0
    cones = refcat.cover(wide)
    assert len(cones) > 3 and all(c[2] <= refcat.MAX_RADIUS for c in cones)
    centres = refcat._unit([c[0] for c in cones], [c[1] for c in cones])
    sep = np.degrees(np.arccos(np.clip(wide @ centres.T, -1, 1))).min(axis=1)
    assert sep.max() <= refcat.MAX_RADIUS - refcat.MARGIN + 1e-9


def test_the_catalog_follows_the_level2_files(tmp_path, sky):
    field = _field(tmp_path)
    _level2(field, sky, 1, 10.0, -45.0)
    _level2(field, sky, 2, 10.2, -45.1)
    cfg = get_step_config('align', load_config(), field)
    gaia = _Gaia()
    path = refcat.build(field, cfg, query=gaia)
    assert os.path.basename(path) == 'wide_gaia_dr4.ecsv'
    assert len(gaia.calls) == 1 and gaia.calls[0][2] == 20.5
    meta = Table.read(path, format='ascii.ecsv').meta
    assert meta['params']['n_level2'] == 2 and len(meta['params']['cones']) == 1
    refcat.check_coverage(field, path, ['f087'])

    refcat.build(field, cfg, query=gaia)                 # covered: no query
    assert len(gaia.calls) == 1

    # a file far away: align refuses the catalog, the step queries again
    _level2(field, sky, 3, 14.0, -43.0)
    field = _field(tmp_path)
    with pytest.raises(ValueError, match='does not cover 1 exposure'):
        refcat.check_coverage(field, path, ['f087'])
    refcat.build(field, cfg, query=gaia)
    cones = refcat.cones_of(path)
    assert len(cones) > 1 and len(gaia.calls) == 1 + len(cones)
    assert len(Table.read(path, format='ascii.ecsv')) == 4       # deduplicated
    refcat.check_coverage(field, path, ['f087'])


def test_a_catalog_made_elsewhere_is_left_alone(tmp_path, sky):
    field = _field(tmp_path)
    _level2(field, sky, 1, 10.0, -45.0)
    field.step_overrides['align'] = {'absolute': 'mine.ecsv'}
    cfg = get_step_config('align', load_config(), field)
    path = refcat.catalog_path(field, cfg)
    assert os.path.basename(path) == 'mine.ecsv'
    Table(dict(RA=[10.0], DEC=[-45.0], mag=[18.0], mag_err=[0.01])).write(
        path, format='ascii.ecsv')
    refcat.check_coverage(field, path, ['f087'])          # not checked
    with pytest.raises(ValueError, match='not made by'):
        refcat.build(field, cfg, query=_Gaia())
    refcat.build(field, cfg, query=_Gaia(), overwrite=True)
    assert refcat.cones_of(path) is not None


def test_align_asks_for_the_catalog(tmp_path, sky):
    from campfire_pipeline.roman import orchestrate
    field = _field(tmp_path)
    _level2(field, sky, 1, 10.0, -45.0)
    with pytest.raises(FileNotFoundError, match='cfpipe romanwfi refcat --field wide'):
        orchestrate.run_align(field, load_config(), filters=['f087'])
    cfg = get_step_config('align', load_config(), field)
    refcat.build(field, cfg, query=_Gaia())
    align._CATALOGS.clear()
    orchestrate.run_align(field, load_config(), filters=['f087'])   # no exposures yet
