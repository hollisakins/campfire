"""``cfpipe nirspec clean-version-string``: header rewrite + line-fit resync."""
import numpy as np
import pytest
from astropy.io import fits

from campfire_pipeline.metadata.science_hash import science_hash
from campfire_pipeline.common import clean_version as cv
from campfire_pipeline.nirspec.linefit_stage import _sha256


@pytest.fixture(autouse=True)
def _tag_exists(monkeypatch):
    monkeypatch.setattr(cv, '_tag_exists', lambda to: True)


def _spec(path, ver):
    h = fits.PrimaryHDU()
    h.header['CMPFRVER'] = ver
    fits.HDUList([h, fits.ImageHDU(np.arange(4.0), name='SCI')]).writeto(path)


def _lines(path, spec):
    h = fits.PrimaryHDU()
    h.header['CMPFRVER'] = '1.0.5.dev3+gabc'
    h.header['SPECFILE'] = spec.name
    h.header['SPECHASH'] = _sha256(spec)
    h.header['SCIHASH'] = science_hash(spec)
    h.writeto(path)


def test_rewrites_and_keeps_lines_in_sync(tmp_path):
    spec, lines = tmp_path / 'a_spec.fits', tmp_path / 'a_lines.fits'
    _spec(spec, '1.0.5.dev3+gabc')
    _lines(lines, spec)
    rep = cv.clean_nirspec_obs(tmp_path, '1.0.5', dry_run=False)
    assert rep.n_changed == 2 and rep.lines_rehashed == 1
    assert fits.getheader(spec)['CMPFRVER'] == '1.0.5'
    h = fits.getheader(lines)
    assert h['CMPFRVER'] == '1.0.5'
    assert h['SPECHASH'] == _sha256(spec) and h['SCIHASH'] == science_hash(spec)


def test_dry_run_changes_nothing(tmp_path):
    spec = tmp_path / 'a_spec.fits'
    _spec(spec, '1.0.5.dev3+gabc')
    rep = cv.clean_nirspec_obs(tmp_path, '1.0.5')
    assert rep.n_changed == 1
    assert fits.getheader(spec)['CMPFRVER'] == '1.0.5.dev3+gabc'


@pytest.mark.parametrize('old,why', [
    ('1.0.4', 'different release'),
    ('1.0.7.dev1+gabc', 'built from a later release'),   # built from 1.0.6
    ('1.0.6+d20260504', 'built from a later release'),   # dirty at 1.0.6
    ('experimental-tweak', 'not PEP 440'),
])
def test_skips(tmp_path, old, why):
    spec = tmp_path / 'a_spec.fits'
    _spec(spec, old)
    rep = cv.clean_nirspec_obs(tmp_path, '1.0.5', dry_run=False)
    assert rep.n_changed == 0 and any(why in k for k in rep.skipped)
    assert fits.getheader(spec)['CMPFRVER'] == old


@pytest.mark.parametrize('old,to', [
    ('1.0.5.dev14+gf60c888', '1.0.4'),        # #748: the release it was built from
    ('1.0.5.dev14+gf60c888', '1.0.5'),        # the next release
    ('1.0.5.dev3+gabc.d20260504', '1.0.4'),   # dirty
    ('1.0.4+d20260504', '1.0.4'),             # dirty at the tag
    ('1.0.4+gabc.unresolved', '1.0.4'),
    ('0.0.0.dev0+gabc', '1.0.4'),             # no tag yet
])
def test_relabels_to_release_built_from_or_later(tmp_path, old, to):
    spec = tmp_path / 'a_spec.fits'
    _spec(spec, old)
    rep = cv.clean_nirspec_obs(tmp_path, to, dry_run=False)
    assert rep.n_changed == 1 and not rep.skipped
    assert fits.getheader(spec)['CMPFRVER'] == to


def test_target_must_be_release():
    with pytest.raises(ValueError):
        cv.validate_target('1.0.5.dev1')


def test_target_needs_tag(monkeypatch):
    monkeypatch.setattr(cv, '_tag_exists', lambda to: False)
    with pytest.raises(ValueError, match='no git tag'):
        cv.validate_target('9.9.9')


def test_nircam_filter_dir(tmp_path):
    import json
    for name, ver in [('exp_cal.fits', '1.0.5.dev3+gabc'), ('mosaic_x_i2d.fits', '1.0.5.dev3+gabc'),
                      ('other.fits', None)]:
        h = fits.PrimaryHDU()
        if ver:
            h.header['CMPFRVER'] = ver
        h.writeto(tmp_path / name)
    man = tmp_path / 'mosaic_x_manifest.json'
    man.write_text(json.dumps({'pipeline_version': '1.0.5.dev3+gabc', 'inputs': []}))
    rep = cv.clean_nircam_filter_dir(tmp_path, '1.0.5')
    assert rep.n_changed == 3 and fits.getheader(tmp_path / 'exp_cal.fits')['CMPFRVER'].endswith('gabc')
    cv.clean_nircam_filter_dir(tmp_path, '1.0.5', dry_run=False)
    assert fits.getheader(tmp_path / 'exp_cal.fits')['CMPFRVER'] == '1.0.5'
    assert 'HISTORY' not in fits.getheader(tmp_path / 'mosaic_x_i2d.fits')
    assert json.loads(man.read_text())['pipeline_version'] == '1.0.5'
    assert 'CMPFRVER' not in fits.getheader(tmp_path / 'other.fits')
