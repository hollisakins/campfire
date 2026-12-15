"""Exposure digests kept between runs (``manifest.use_digest_cache``): a
block job does not read every exposure it compares to make its flag files
when another job, or an earlier run, has."""

import os

import numpy as np
import pytest

from campfire_pipeline.imaging import flags, manifest, skycells
from campfire_pipeline.nircam import orchestrate

from test_roman import tan_gwcs, write_exposure

REGION = '149p03'


def _exposures(directory, n=3, seed=5):
    os.makedirs(directory, exist_ok=True)
    rng = np.random.default_rng(seed)
    ra0, dec0 = skycells.region_tangent_point(REGION)
    return sorted(
        write_exposure(directory, i + 1, 'wfi07',
                       1.0 + rng.normal(0, 0.02, (96, 96)), sigma=0.02,
                       wcs=tan_gwcs(ra=ra0, dec=dec0, crpix=(48.0, 48.0),
                                    shape=(96, 96)))
        for i in range(n))


def _forget():
    manifest._HASH_MEMO.clear()
    flags._CONTENT_MEMO.clear()


@pytest.fixture
def cache(tmp_path):
    _forget()
    yield manifest.use_digest_cache(str(tmp_path / 'digests'))
    manifest.use_digest_cache(None)
    _forget()


def test_a_saved_digest_spares_the_read(tmp_path, cache, monkeypatch):
    paths = _exposures(tmp_path / 'exp')
    first = tmp_path / 'block-a'
    for p in paths:
        assert flags.ensure(str(first), p)
    ids = [flags.read_header(str(first), p)['CANID'] for p in paths]
    hashes = [manifest.compute_file_hash(p) for p in paths]
    assert len(set(ids)) == len(paths)

    # another job (nothing in memory), another block's flag files, and the
    # mosaic manifests' hashes: no exposure is opened
    _forget()
    def closed(*args, **kwargs):
        raise AssertionError('an exposure was read')
    monkeypatch.setattr(manifest, '_compute_file_hash', closed)
    real_open = flags.fits.open
    monkeypatch.setattr(flags.fits, 'open', lambda path, *a, **k: closed()
                        if str(path) in paths else real_open(path, *a, **k))
    second = tmp_path / 'block-b'
    for p in paths:
        assert flags.ensure(str(second), p)
    assert [flags.read_header(str(second), p)['CANID'] for p in paths] == ids
    assert [manifest.compute_file_hash(p) for p in paths] == hashes


def test_a_rewritten_exposure_is_read_again(tmp_path, cache):
    path, = _exposures(tmp_path / 'exp', n=1)
    before = flags._content_id(path)
    _exposures(tmp_path / 'exp', n=1, seed=6)          # other pixels
    _forget()
    after = flags._content_id(path)
    assert after != before
    assert manifest.saved_digests(path)[flags._CONTENT_DIGEST] == after


def test_digests_from_worker_processes_are_the_same(tmp_path, cache):
    paths = _exposures(tmp_path / 'exp', n=4)
    assert flags.warm_digests(paths, processes=2) == 4
    made = [(manifest._HASH_MEMO[manifest._hash_key(p)],
             flags._CONTENT_MEMO[manifest._hash_key(p)]) for p in paths]
    assert flags.warm_digests(paths, processes=2) == 0
    manifest.use_digest_cache(None)
    _forget()
    assert made == [(manifest.compute_file_hash(p), flags._content_id(p))
                    for p in paths]
    # without a cache the workers' digests still reach this process
    _forget()
    assert flags.warm_digests(paths, processes=2, content=False) == 4
    assert [manifest._HASH_MEMO[manifest._hash_key(p)]
            for p in paths] == [m[0] for m in made]


def test_a_flag_files_header_is_read_once_per_version(tmp_path, monkeypatch):
    path, = _exposures(tmp_path / 'exp', n=1)
    work = str(tmp_path / 'work')
    flags.ensure(work, path)
    reads = []
    real = flags.fits.getheader
    monkeypatch.setattr(flags.fits, 'getheader',
                        lambda *a, **k: reads.append(a) or real(*a, **k))
    first = flags.read_header(work, path)
    first['CFP_OUT'] = 'not written'                   # a copy, not the memo
    assert 'CFP_OUT' not in flags.read_header(work, path)
    assert len(reads) == 1
    flags.set_plane(work, path, 'OUT', np.zeros((96, 96), np.uint32), 'now')
    assert 'CFP_OUT' in flags.read_header(work, path)
    os.remove(flags.flag_path(work, path))
    assert flags.read_header(work, path) is None


def test_a_disabled_bad_pixel_step_lists_no_exposures(monkeypatch):
    class Field:
        def get_exposure_files(self, *args, **kwargs):
            raise AssertionError('the exposures were listed')
    monkeypatch.setattr(orchestrate, 'get_nircam_step_config',
                        lambda name, config, field: {'enabled': False})
    orchestrate._run_bad_pixel(Field(), {}, 'f184', 8, False, None,
                               tiles=['a'])
