"""A Roman field's align phase: detections on the shared exposures, the
field's own tie, and the combine applying it (roman/tie.py,
roman/steps/detect.py)."""

import os
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table

from campfire_pipeline.common import cfp
from campfire_pipeline.config import get_nircam_step_config, load_config
from campfire_pipeline.imaging import flags
from campfire_pipeline.nircam.align import tie as tie_mod
from campfire_pipeline.roman import tie
from campfire_pipeline.roman.field import RomanField
from campfire_pipeline.roman.steps import detect

VISITS = ('r0034201001001001001', 'r0034201002001001001')


def _fields_toml(enabled=True):
    return f"""
[deep]
tangent_point = [10.0, -45.0]

[deep.romanwfi]
filters = ["f087"]
files = ["r00342*"]

[deep.romanwfi.align]
enabled = {'true' if enabled else 'false'}
absolute = "deep_gaia.ecsv"
"""


@pytest.fixture(autouse=True)
def _placeholder_level2_files(monkeypatch):
    from campfire_pipeline.roman import disk_index

    def read(path):
        st = os.stat(path)
        return {'name': disk_index.l2_name(path), 'path': str(path),
                'size': 0, 'mtime_ns': st.st_mtime_ns,
                'file_date': '2026-12-01T00:00:00', 'cal_version': '',
                'crds_context': '', 'exposure_type': 'WFI_IMAGE',
                'footprint': ''}
    monkeypatch.setattr(disk_index, 'read_file', read)


def _field(tmp_path, enabled=True):
    p = tmp_path / 'fields.toml'
    p.write_text(_fields_toml(enabled))
    f = RomanField.load('deep', str(p))
    f.setup_workspace(str(tmp_path / 'root'))
    return f


def _exposure(field, visit, detector, n_sources=80, detections=True):
    """A canonical exposure in the shared tree, its (empty) Level 2 file, and
    with *detections* an ``ALGNCAT`` table as ``bkg`` stores it."""
    name = f'{visit}_0001_{detector}'
    raw = os.path.join(field.raw_root, '342', 'f087')
    os.makedirs(raw, exist_ok=True)
    open(os.path.join(raw, f'{name}_f087_cal.asdf'), 'w').close()
    path = field.exposure_path(name, 'f087')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    prim = fits.PrimaryHDU()
    prim.header.update(CFINSTR='romanwfi', FILTER='F087', EXPMID=61000.0)
    hdus = [prim, fits.ImageHDU(np.zeros((4, 4), np.float32), name='SCI')]
    if detections:
        rng = np.random.default_rng(len(name) + int(detector[-2:]))
        hdus.append(fits.BinTableHDU(Table(dict(
            x=rng.uniform(0, 4000, n_sources), y=rng.uniform(0, 4000, n_sources),
            ra=10.0 + rng.uniform(-0.01, 0.01, n_sources),
            dec=-45.0 + rng.uniform(-0.01, 0.01, n_sources),
            flux=np.full(n_sources, 100.0), fluxerr=np.ones(n_sources),
            mag=np.full(n_sources, 20.0), snr=np.full(n_sources, 100.0),
            npix=np.full(n_sources, 9))), name='ALGNCAT'))
        prim.header['CFP_SRC'] = 'n=80'
    fits.HDUList(hdus).writeto(path, overwrite=True)
    return path


def _units(keys, shift):
    t = Table(dict(
        unit=list(keys), ra_center=np.full(len(keys), 10.0),
        dec_center=np.full(len(keys), -45.0),
        dx_mas=[shift * i for i in range(len(keys))],
        dy_mas=np.zeros(len(keys)), xx=np.zeros(len(keys)),
        xy=np.zeros(len(keys)), yx=np.zeros(len(keys)), yy=np.zeros(len(keys))))
    t.meta.update(ra0=10.0, dec0=-45.0)
    return t


@pytest.fixture
def env(tmp_path, monkeypatch):
    f = _field(tmp_path)
    refcat = os.path.join(f.refcat_dir, 'deep_gaia.ecsv')
    with open(refcat, 'w') as fh:
        fh.write('catalog v1')
    e = SimpleNamespace(field=f, refcat=refcat, ties=0, seen=None, shift=3.0)
    e.paths = [_exposure(f, v, d) for v in VISITS for d in ('wfi01', 'wfi02')]

    def fake_tie_field(exposures, refcat, field_name='', config=None):
        e.ties += 1
        e.seen = exposures
        units = sorted({tie_mod.unit_key_of(x) for x in exposures})
        dets = sorted({(tie_mod.unit_key_of(x), x['detector'])
                       for x in exposures})
        detectors = Table(dict(unit=[u for u, _ in dets],
                               detector=[d for _, d in dets],
                               dx_mas=[0.5 if d == 'wfi02' else 0.0
                                       for _, d in dets],
                               dy_mas=np.zeros(len(dets))))
        return SimpleNamespace(units=_units(units, e.shift), detectors=detectors,
                               stats={'n_units': len(units)})

    monkeypatch.setattr(tie_mod, 'tie_field', fake_tie_field)
    import campfire_pipeline.nircam.refcat.io as refio
    monkeypatch.setattr(refio, 'read_refcat', lambda path: Table())
    return e


def _tie(env, **kw):
    cfg = get_nircam_step_config('align', load_config(), env.field)
    return tie.tie_filter(env.field, cfg, 'f087', env.refcat, 1, **kw)


def test_the_tie_reads_the_stored_detections_and_writes_a_map_per_exposure(env):
    table = _tie(env)
    # one unit per visit, one detector per Roman detector name
    assert sorted({x['visit'] for x in env.seen}) == list(VISITS)
    assert sorted({x['detector'] for x in env.seen}) == ['wfi01', 'wfi02']
    maps = env.field.tie_maps('f087')
    assert sorted(maps) == sorted(os.path.basename(p) for p in env.paths)
    # the visit's map, plus the detector's own shift
    second = f'{VISITS[1]}_0001_wfi02.fits'
    assert maps[second]['dx'] == pytest.approx(3.0 + 0.5)
    assert maps[f'{VISITS[0]}_0001_wfi01.fits']['dx'] == pytest.approx(0.0)
    assert table.meta['n_exposures'] == 4
    # nothing written to the shared exposures
    for p in env.paths:
        assert 'TIERA0' not in fits.getheader(p)
        assert cfp.step_value(p, 'CFP_ALGN', keyset=cfp.ROMANWFI) is None


def test_the_tie_is_redone_only_when_what_it_depends_on_changed(env):
    _tie(env)
    assert _tie(env) is None and env.ties == 1
    _tie(env, force=True)
    assert env.ties == 2
    # an exposure made again (re-ingested, detected again)
    os.utime(env.paths[0], ns=(1, 1))
    _tie(env)
    assert env.ties == 3
    # a setting of the tie
    cfg = get_nircam_step_config('align', load_config(), env.field)
    cfg['tie'] = dict(cfg['tie'], sig_catalog=5.0)
    tie.tie_filter(env.field, cfg, 'f087', env.refcat, 1)
    assert env.ties == 4


def test_a_visit_that_moved_less_than_the_tolerance_keeps_its_map(env):
    _tie(env)
    work = env.field.filter_dir('f087', work=True)
    env.field.prepare_flags('f087', exclude_not_aligned=True)
    flag = flags.flag_path(work, env.paths[-1])
    before = os.path.getmtime(flag)
    second = f'{VISITS[1]}_0001_wfi02.fits'
    # 0.05 mas: under the 0.1 mas tolerance, the previous map is kept exactly
    env.shift = 3.05
    table = _tie(env, force=True)
    assert table.meta['n_moved'] == 0
    assert env.field.tie_maps('f087')[second]['dx'] == 3.5
    assert not flags.ensure(work, env.paths[-1], wcs_map=env.field.tie_maps(
        'f087')[os.path.basename(env.paths[-1])])
    assert os.path.getmtime(flag) == before
    # 2 mas: the visit takes its new map, the first (unmoved) keeps its own
    env.shift = 5.0
    table = _tie(env, force=True)
    assert table.meta['n_moved'] == 1
    assert env.field.tie_maps('f087')[second]['dx'] == pytest.approx(5.5)


def test_a_new_exposure_moves_only_its_own_visit(env):
    _tie(env)
    _exposure(env.field, VISITS[1], 'wfi03')
    env.field._l2_rows = None                  # a new run sees the new file
    env.field.__dict__.pop('_l2_memo', None)
    table = _tie(env)
    assert table.meta['n_moved'] == 1
    maps = env.field.tie_maps('f087')
    assert f'{VISITS[1]}_0001_wfi03.fits' in maps


def test_an_exposure_without_detections_is_left_out(env):
    lonely = _exposure(env.field, VISITS[1], 'wfi03', detections=False)
    _tie(env)
    assert os.path.basename(lonely) not in env.field.tie_maps('f087')
    assert len(env.seen) == 4


def test_the_combine_applies_the_field_tie_and_leaves_out_the_rest(env):
    lonely = _exposure(env.field, VISITS[1], 'wfi03', detections=False)
    _tie(env)
    work = env.field.filter_dir('f087', work=True)
    kept = env.field.prepare_flags('f087', exclude_not_aligned=True)
    assert lonely not in kept and len(kept) == 4
    assert not os.path.exists(flags.flag_path(work, lonely))
    second = env.field.exposure_path(f'{VISITS[1]}_0001_wfi02', 'f087')
    m = flags.read_map(work, second)
    assert m['dx'] == pytest.approx(3.5)
    assert env.field.has_alignment(second, fits.getheader(second))
    assert not env.field.has_alignment(lonely, fits.getheader(lonely))
    # --include-unaligned: every exposure, the tied ones still on their maps
    kept = env.field.prepare_flags('f087', exclude_not_aligned=False)
    assert lonely in kept
    assert flags.read_map(work, second)['dx'] == pytest.approx(3.5)
    assert flags.read_map(work, lonely) is None


def test_include_unaligned_keeps_the_maps_when_align_is_enabled_globally(env):
    from campfire_pipeline.roman import orchestrate as ro
    _tie(env)
    env.field.step_overrides.pop('align', None)       # no field override
    cfg = load_config()
    cfg['romanwfi']['align']['enabled'] = True
    assert ro.align_enabled(env.field, cfg)
    env.field.prepare_flags('f087', exclude_not_aligned=False)
    second = env.field.exposure_path(f'{VISITS[1]}_0001_wfi02', 'f087')
    work = env.field.filter_dir('f087', work=True)
    assert flags.read_map(work, second)['dx'] == pytest.approx(3.5)


def test_a_tie_with_nothing_to_tie_removes_the_previous_maps(env, monkeypatch):
    from campfire_pipeline.nircam import orchestrate as nircam_orch
    _tie(env)
    assert env.field.tie_maps('f087')
    monkeypatch.setattr(nircam_orch, '_read_tie_exposures',
                        lambda paths, snr_min, n: [])
    _tie(env)
    assert env.field.tie_maps('f087') == {}
    assert env.field.prepare_flags('f087', exclude_not_aligned=True) == []


def test_an_exposure_with_no_source_above_snr_min_is_left_out(env, monkeypatch):
    from campfire_pipeline.nircam import orchestrate as nircam_orch
    real = nircam_orch._read_tie_exposures

    def none_bright(paths, snr_min, n):
        out = real(paths, snr_min, n)
        return [(p, {k: (v[:0] if VISITS[1] in p and hasattr(v, '__len__')
                         and not isinstance(v, str) else v)
                     for k, v in e.items()}) for p, e in out]
    monkeypatch.setattr(nircam_orch, '_read_tie_exposures', none_bright)
    _tie(env)
    maps = env.field.tie_maps('f087')
    assert len(maps) == 2 and all(VISITS[0] in n for n in maps)


def test_a_field_mask_goes_to_its_flag_files_not_the_exposure(env):
    from astropy.wcs import WCS
    _tie(env)
    path = env.paths[0]
    w = WCS(naxis=2)
    w.wcs.ctype = ['RA---TAN', 'DEC--TAN']
    w.wcs.crval, w.wcs.crpix, w.wcs.cdelt = [10.0, -45.0], [2.5, 2.5], [-3e-5, 3e-5]
    with fits.open(path, mode='update') as hdul:
        hdul['SCI'].header.update(w.to_header())
    before = os.path.getmtime(path)
    reg = os.path.join(env.field.mask_dir, 'f087',
                       os.path.basename(path).replace('.fits', '.reg'))
    os.makedirs(os.path.dirname(reg), exist_ok=True)
    with open(reg, 'w') as fh:
        fh.write('image\nbox(1.5,1.5,2,2,0)\n')
    work = env.field.filter_dir('f087', work=True)
    env.field.prepare_flags('f087', exclude_not_aligned=True)
    m = flags.read_plane(work, path, flags.MASK_PLANE)
    assert m is not None and m.sum() == 4 and m[0, 0] == 1 and m[3, 3] == 0
    dq = flags.fused_dq(path, np.zeros((4, 4), np.uint32), work)
    assert dq[0, 0] & 1 and not dq[3, 3]
    assert os.path.getmtime(path) == before          # the exposure untouched
    assert 'CFP_MASK' not in fits.getheader(path)
    # current: left alone; removed: the plane goes
    flag = flags.flag_path(work, path)
    t = os.path.getmtime(flag)
    env.field.prepare_flags('f087', exclude_not_aligned=True)
    assert os.path.getmtime(flag) == t
    os.remove(reg)
    env.field.prepare_flags('f087', exclude_not_aligned=True)
    assert flags.read_plane(work, path, flags.MASK_PLANE) is None
    # the NIRCam step that writes masks to the exposure does not run
    from campfire_pipeline.nircam import orchestrate as nircam_orch
    nircam_orch._run_per_exposure('apply_mask', env.field, load_config(),
                                  'f087', 1, True, None)
    assert os.path.getmtime(path) == before


def test_a_field_without_align_drizzles_on_the_level2_wcs(tmp_path):
    f = _field(tmp_path, enabled=False)
    path = _exposure(f, VISITS[0], 'wfi01')
    kept = f.prepare_flags('f087')
    assert kept == [path]
    assert flags.read_map(f.filter_dir('f087', work=True), path) is None


# --- detection -----------------------------------------------------------------

def test_detection_settings_and_their_fingerprint():
    cfg = load_config()['romanwfi']['detect']
    s087, s158 = detect.settings(cfg, 'f087'), detect.settings(cfg, 'F158')
    assert s087['fwhm'] == 1.2 and s158['fwhm'] == 1.6
    assert s087['minarea'] == 5 and 'fwhm_by_filter' not in s087
    assert detect.fingerprint(s087) != detect.fingerprint(s158)
    assert detect.fingerprint(s087) == detect.fingerprint(dict(s087))


def test_a_field_cannot_override_detection(tmp_path):
    p = tmp_path / 'fields.toml'
    p.write_text(_fields_toml() + '\n[deep.romanwfi.detect]\nminarea = 9\n')
    with pytest.raises(ValueError, match='detect'):
        RomanField.load('deep', str(p))


def test_the_exposures_go_to_scratch_when_it_is_set(tmp_path, monkeypatch):
    """$CAMPFIRE_SCRATCH takes the shared exposures (remade from Level 2 if
    purged); the Level 2 files, flags and mosaics stay under $CAMPFIRE_ROOT."""
    from campfire_layout import tree_class
    f = _field(tmp_path)
    cache = tmp_path / 'scratch'
    monkeypatch.setenv('CAMPFIRE_SCRATCH', str(cache))
    path = _exposure(f, VISITS[0], 'wfi01')
    assert path.startswith(str(cache / 'products' / 'romanwfi' / 'exposures'))
    assert f.raw_root.startswith(str(tmp_path / 'root'))
    assert f.get_exposure_files('f087') == [path]
    assert f.filter_dir('f087', work=True).startswith(str(tmp_path / 'root'))
    assert f.filter_dir('f087').startswith(str(tmp_path / 'root'))
    assert tree_class(os.path.relpath(path, cache)) == 'regenerable'
    monkeypatch.delenv('CAMPFIRE_SCRATCH')
    assert f.exposure_path(path, 'f087').startswith(str(tmp_path / 'root'))
