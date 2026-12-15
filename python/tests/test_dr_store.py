"""The release store: fetching and verifying the bundle, building the store
from the release's own tables, rebuilding it offline
(python/dr-format-v1.md "Local store")."""
from __future__ import annotations

import json
import sqlite3

import pytest

from campfire.dr_store import (
    STORE_LAYOUT, ReleaseStore, ReleaseStoreOutdated, SignedOutSession, bundle_path, check_data_model,
    load_release, open_store, read_release_json, release_dir, site_url, storage_key_of,
)
from campfire.exceptions import DRLoadError

from .release_tree import TAG, FakeServer, golden_members, pull, with_record

SPEC = 'ceers2_prism_clear_80041'
SPEC_KEY = 'data/products/nirspec/ceers2/ceers2_prism_clear_80041_spec.fits'


def test_release_dir_refuses_a_tag_that_is_not_a_name(tmp_path):
    with pytest.raises(DRLoadError):
        release_dir(tmp_path, '../x')
    assert release_dir(tmp_path, 'DR2026.1') == tmp_path / 'dr' / 'DR2026.1'


def test_the_site_of_a_base_url_and_the_key_of_a_file():
    assert site_url('https://campfire-jwst.org/api/v1') == 'https://campfire-jwst.org'
    assert site_url('http://127.0.0.1:3002/api/v1/') == 'http://127.0.0.1:3002'
    assert storage_key_of('nirspec/ceers2/ceers2_prism_clear_80041_spec.fits') == SPEC_KEY


def test_a_signed_out_session_sends_no_credentials():
    s = SignedOutSession(base_url='https://campfire.example/api/v1')
    assert 'Authorization' not in s.session.headers and s.base_url == 'https://campfire.example/api/v1'


def test_loads_the_bundle_into_a_store_of_the_release_s_tables(tmp_path):
    server, rep = pull(tmp_path)
    assert rep.rebuilt and rep.fetched == ['bundle'] and rep.kept == []
    assert rep.counts['objects'] == 3 and rep.counts['spectra'] == 4 and rep.counts['lines'] == 40
    assert rep.counts['files'] == 18 and not {'catalog_matches', 'photometry'} & set(rep.counts)
    root = tmp_path / 'dr' / TAG
    assert bundle_path(root, TAG).read_bytes() == server.bundle and (root / 'products').is_dir()
    rj = read_release_json(root)
    assert rj['tag'] == TAG and rj['doi'] == '10.5281/zenodo.42' and rj['data_model'] == 'spectroscopy/1'
    assert rj['bundle']['sha256'] == 'sha256:' + server.sha and rj['store_layout'] == STORE_LAYOUT
    assert rj['held_programs'] == ['castellano3073', 'ceers', 'go_1871']

    store = open_store(root)
    try:
        assert isinstance(store, ReleaseStore) and store.get_meta('release_tag') == TAG
        # the release's own columns, beside the mirror's
        cols = {c for c, _ in store._cols['objects']}
        assert {'redshift_auto_spectrum_id', 'reviewed_spectrum_ids', 'member_target_names'} <= cols
        # a release carries no photometry: no cross-match or band table, no photometry column
        assert not {'photo_z', 'photo_z_err_lo', 'photo_z_err_hi', 'has_photometry'} & cols
        assert not {'catalog_matches', 'photometry'} & set(store._cols) and not store._conn.execute(
            "SELECT name FROM sqlite_master WHERE name IN ('catalog_matches', 'photometry')").fetchall()
        o = store.get_object('J123646.96+621656.9')
        assert o['object_id'] == 74 and o['n_spectra'] == 2 and o['gratings'] == ['G235H', 'G395H']
        assert o['member_target_names'] == ['go1871_1032'] and o['is_active'] is True
        assert [s['spectrum_name'] for s in o['spectra']] == ['go1871_g235h_f170lp_1032', 'go1871_g395h_f290lp_1032']
        # a spectrum's file: the hash of the bytes a reader downloads (the stamped copy)
        s = store.get_spectrum(SPEC)
        assert s['spectrum_id'] == 24791 and s['fits_path'] == SPEC_KEY and s['local_path'] is None
        assert s['file_hash'].startswith('sha256:') and s['file_hash'] != s['science_hash']
        m = dict(store._conn.execute("SELECT * FROM release_manifest WHERE storage_key = ?", (SPEC_KEY,)).fetchone())
        assert m['byte_state'] == 'stamped' and m['stamped_hash'] == s['file_hash']
        # the frozen (unstamped) bytes' hash, from the spectra table
        assert m['content_hash'] == 'sha256:b71bf237ef4b24da38bf916378d98ec1acd9225839b12010d767622d8f942559'
        assert m['archive_key'].startswith('public/') and m['url'] == f"https://download.campfire-jwst.org/{m['archive_key']}"
        assert store.get_photometry_for_object('J001359.80-302055.3') is None
        # a sort by a column the release does not have falls back to the name
        assert [o['object_name'] for o in store.query_objects(sort='photo_z')] == \
            [o['object_name'] for o in store.query_objects()]
        # line fits carry their spectrum's field; stale fits are marked
        fits = {f['spectrum_name']: f for f in store.query_line_fits()}
        assert fits[SPEC]['field'] == 'egs' and fits[SPEC]['stale_spectrum'] is True
        assert 'NIV1486' in fits[SPEC]['lines'] and store.query_line_fits(exclude_stale=True) == []
        # the byte pull's addresses
        assert store.file_urls([SPEC_KEY, 'data/products/nope']) == {SPEC_KEY: m['url']}
        # the tables only a release has are there too
        assert store._conn.execute("SELECT count(*) FROM shutters").fetchone()[0] == 18
    finally:
        store.close()


def test_the_bundle_is_found_through_the_files_route_or_the_bundle_route(tmp_path):
    server, rep = pull(tmp_path / 'new', FakeServer())
    assert rep.fetched == ['bundle'] and not any('/api/dr/bundle' in c for c in server.calls)
    server, rep = pull(tmp_path / 'old', FakeServer(old_server=True))
    assert rep.fetched == ['bundle'] and any('/api/dr/bundle' in c for c in server.calls)
    # an admin reading a release before its publication (the shadow run): the
    # files route names its bundle to them, so it is pulled like a published one
    server, rep = pull(tmp_path / 'shadow', FakeServer(state='exported'))
    assert rep.rebuilt and read_release_json(tmp_path / 'shadow' / 'dr' / TAG)['state'] == 'exported'


def test_a_second_load_fetches_nothing_and_keeps_the_store(tmp_path):
    server, _ = pull(tmp_path)
    db = tmp_path / 'dr' / TAG / 'meta' / 'campfire.db'
    before = db.stat().st_mtime_ns
    server.fetches.clear()
    _, rep = pull(tmp_path, server)
    assert server.fetches == [] and rep.fetched == [] and rep.kept == ['bundle']
    assert rep.rebuilt is False and rep.counts['spectra'] == 4
    assert db.stat().st_mtime_ns == before


def test_a_kept_bundle_that_is_no_longer_the_served_one_is_fetched_and_the_store_rebuilt(tmp_path):
    server, _ = pull(tmp_path)
    server.set_bundle(with_record(golden_members(), authors=[{'name': 'Ada Lovelace'}]))
    server.fetches.clear()
    _, rep = pull(tmp_path, server)
    assert server.fetches == [server.location] and rep.rebuilt is True


@pytest.mark.parametrize('old_server', [False, True])
def test_a_bundle_that_does_not_verify_is_refused_and_leaves_nothing(tmp_path, old_server):
    server = FakeServer(old_server=old_server)
    server.tamper()           # not the bytes the server names (full sha256, or the key's prefix)
    with pytest.raises(DRLoadError, match='does not match the hash the server gives for it'):
        pull(tmp_path, server)
    root = tmp_path / 'dr' / TAG
    assert not (root / 'meta' / 'campfire.db').exists() and not bundle_path(root, TAG).exists()
    assert not list(root.rglob('*.part'))
    # a member that is not the bytes SHA256SUMS names
    members = golden_members()
    members['tables/objects.ecsv'] += b'\n'
    server = FakeServer(members)
    with pytest.raises(DRLoadError, match='tables/objects.ecsv does not match SHA256SUMS'):
        pull(tmp_path, server)


def test_a_data_model_the_client_does_not_read_is_refused_with_both_names(tmp_path):
    server = FakeServer(with_record(golden_members(), data_model='spectroscopy/2',
                                    install='pip install campfire-jwst==9.0.0'))
    with pytest.raises(DRLoadError, match=r'data model spectroscopy/2; this client reads imaging-field/1, '
                                          r'spectroscopy/1 \(pip install campfire-jwst==9.0.0\)'):
        pull(tmp_path, server)
    assert not (tmp_path / 'dr' / TAG / 'meta' / 'campfire.db').exists()
    assert check_data_model('spectroscopy/1', TAG) == 'spectroscopy/1'


def test_an_unknown_format_version_is_refused_before_anything_is_written(tmp_path):
    server = FakeServer()
    answer = server.files_answer()
    server.files_answer = lambda: {**answer, 'format_version': 2}
    with pytest.raises(DRLoadError, match='format version 2'):
        pull(tmp_path, server)
    assert not (tmp_path / 'dr').exists()


def test_a_release_with_no_bundle_is_refused(tmp_path):
    server = FakeServer()
    server.bundle = None
    with pytest.raises(DRLoadError, match='has no bundle yet'):
        load_release(server, TAG, data_dir=tmp_path, fetch=server.fetch)
    server.old_server = True
    with pytest.raises(DRLoadError, match='no bundle you may read'):
        load_release(server, TAG, data_dir=tmp_path, fetch=server.fetch)
    with pytest.raises(DRLoadError, match='not available to you'):
        load_release(server, 'other-v1', data_dir=tmp_path, fetch=server.fetch)


def test_a_store_of_another_layout_is_rebuilt_offline_and_keeps_what_is_on_disk(tmp_path):
    pull(tmp_path)
    root = tmp_path / 'dr' / TAG
    store = open_store(root)
    store.mark_object_synced(SPEC_KEY, 'nirspec/ceers2/ceers2_prism_clear_80041_spec.fits', 'sha256:abc', 101, 1.5)
    store.close()
    # a store built by another client: its layout no longer matches
    conn = sqlite3.connect(str(root / 'meta' / 'campfire.db'))
    conn.execute("UPDATE _meta SET value = '0' WHERE key = 'release_store_layout'")
    conn.commit()
    conn.close()
    with pytest.raises(ReleaseStoreOutdated):
        ReleaseStore(root / 'meta' / 'campfire.db')
    store = open_store(root)             # no session: nothing but the kept bundle
    try:
        assert store.get_meta('release_store_layout') == str(STORE_LAYOUT)
        assert store.find_local_path(SPEC) == 'nirspec/ceers2/ceers2_prism_clear_80041_spec.fits'
        row = store._conn.execute("SELECT local_file_hash, local_file_size FROM storage_objects "
                                  "WHERE storage_key = ?", (SPEC_KEY,)).fetchone()
        assert tuple(row) == ('sha256:abc', 101) and len(store.query_objects()) == 3
    finally:
        store.close()


def test_a_store_of_the_export_files_layout_is_rebuilt_from_the_kept_bundle(tmp_path):
    from campfire.db.store import LocalStore
    pull(tmp_path)
    root = tmp_path / 'dr' / TAG
    db = root / 'meta' / 'campfire.db'
    db.unlink()
    LocalStore(db).close()               # what an older client left: a mirror-shaped store
    store = open_store(root)
    try:
        assert len(store.query_spectra()) == 4
    finally:
        store.close()
    # without the kept bundle there is nothing to rebuild it from
    db.unlink()
    LocalStore(db).close()
    bundle_path(root, TAG).unlink()
    rj = read_release_json(root)
    rj.pop('bundle')
    (root / 'release.json').write_text(json.dumps(rj))
    with pytest.raises(DRLoadError, match='run `campfire pull spec --dr nirspec-v0.1` once'):
        open_store(root)


def test_a_kept_bundle_that_changed_on_disk_is_refused_at_a_rebuild(tmp_path):
    pull(tmp_path)
    root = tmp_path / 'dr' / TAG
    (root / 'meta' / 'campfire.db').unlink()
    bundle_path(root, TAG).write_bytes(b'garbage')
    with pytest.raises(DRLoadError, match='not the one it was loaded from'):
        open_store(root)


def test_a_failed_rebuild_leaves_the_previous_store(tmp_path, monkeypatch):
    server, _ = pull(tmp_path)
    root = tmp_path / 'dr' / TAG
    server.set_bundle(with_record(golden_members(), authors=[{'name': 'Ada Lovelace'}]))
    import campfire.dr_store as m

    def boom(self, record):
        raise RuntimeError('load failed')
    monkeypatch.setattr(m.ReleaseStore, '_derive', boom)
    with pytest.raises(RuntimeError):
        pull(tmp_path, server)
    monkeypatch.undo()
    store = open_store(root)
    try:
        assert store.get_meta('release_tag') == TAG and store.get_object('J001359.80-302055.3') is not None
    finally:
        store.close()
    assert not [p for p in (root / 'meta').iterdir() if p.name.startswith('campfire-db-')]


def test_a_load_keeps_the_authors_and_writes_the_citation_readme(tmp_path):
    server = FakeServer(authors=[{'name': 'Ada Lovelace'}, {'name': 'Grace Hopper'}])
    pull(tmp_path, server)
    root = release_dir(tmp_path, TAG)
    rj = read_release_json(root)
    assert rj['authors'] == [{'name': 'Ada Lovelace'}, {'name': 'Grace Hopper'}]
    assert rj['version_label'] == 'v0.1' and rj['scope'] == 'nirspec'
    text = (root / 'README.md').read_text()
    assert text.startswith('# CAMPFIRE NIRSpec release v0.1')
    assert 'Ada Lovelace, Grace Hopper (December 2026). CAMPFIRE NIRSpec release v0.1. doi:10.5281/zenodo.42' in text
    assert 'Programs held in this copy: castellano3073, ceers, go_1871.' in text and f'Campfire(dr={TAG!r})' in text


def test_the_bundle_s_authors_stand_when_the_route_gives_none(tmp_path):
    server = FakeServer(with_record(golden_members(), authors=[{'name': 'Bundle Author'}]), authors=None)
    pull(tmp_path, server)
    assert read_release_json(release_dir(tmp_path, TAG))['authors'] == [{'name': 'Bundle Author'}]


def _imaging_store(tmp_path):
    """The store of the golden field release (its mosaics are stored gzipped)."""
    from pathlib import Path
    g = Path(__file__).parent / 'data' / 'golden' / 'imaging-field'
    members = {str(p.relative_to(g)): p.read_bytes() for p in sorted(g.rglob('*')) if p.is_file()}
    store, _ = ReleaseStore.build(tmp_path / 'img.db', members, tag='a2744-v0.1', bundle_sha256='sha256:x')
    return store


class _GzSession:
    def __init__(self, plain: bytes):
        import gzip
        self.body = gzip.compress(plain, mtime=0)

    def get(self, url, stream=True, timeout=None):
        body = self.body

        class R:
            def raise_for_status(self):
                pass

            def iter_content(self, chunk_size=65536):
                yield from (body[i:i + chunk_size] for i in range(0, len(body), chunk_size))
        return R()


MOSAIC = 'data/products/nircam/a2744/f200w/mosaic_nircam_f200w_a2744_30mas_full_sci.fits.gz'


def test_a_gzipped_file_is_verified_against_its_frozen_decompressed_hash(tmp_path):
    import hashlib

    from campfire.exceptions import DownloadError
    from campfire.sync import _download_and_verify_key
    store = _imaging_store(tmp_path)
    try:
        row = dict(store._conn.execute("SELECT storage_key, content_hash FROM storage_objects WHERE storage_key = ?",
                                       (MOSAIC,)).fetchone())
        frozen = store._conn.execute("SELECT decompressed_sha256, sha256 FROM files WHERE path = ?",
                                     (MOSAIC.removeprefix('data/products/'),)).fetchone()
    finally:
        store.close()
    # the store carries the frozen hash of the decompressed file, not the download checksum
    assert row['content_hash'] == f'sha256:{frozen[0]}' and frozen[0] != frozen[1]
    # a download whose decompressed bytes are not those is refused, and nothing lands
    products = tmp_path / 'products'
    with pytest.raises(DownloadError, match='Hash mismatch'):
        _download_and_verify_key(row, 'https://x/y.gz', products, _GzSession(b'tampered mosaic'))
    assert not [p for p in products.rglob('*') if p.is_file()]
    # the check is on what lands (the decompressed bytes)
    plain = b'SIMPLE  = T'
    ok = dict(row, content_hash='sha256:' + hashlib.sha256(plain).hexdigest())
    res = _download_and_verify_key(ok, 'https://x/y.gz', products, _GzSession(plain))
    assert (products / res['local_path']).read_bytes() == plain and not res['local_path'].endswith('.gz')


@pytest.mark.parametrize('damage', ['corrupt', 'truncated'])
def test_a_damaged_gzip_stream_is_a_download_error_and_leaves_nothing(tmp_path, damage):
    """A corrupt or cut-short gzip stream is refused as a failed download, with
    no hash to check it against too, and no partial file is left behind."""
    from campfire.exceptions import DownloadError
    from campfire.sync import _download_and_verify_key
    session = _GzSession(b'SIMPLE  = T' * 500)
    session.body = (session.body[:10] + b'\xff' * 40 + session.body[50:] if damage == 'corrupt'
                    else session.body[:len(session.body) // 2])
    products = tmp_path / 'products'
    with pytest.raises(DownloadError, match='Failed to download'):
        _download_and_verify_key({'storage_key': MOSAIC, 'content_hash': None}, 'https://x/y.gz', products, session)
    assert not [p for p in products.rglob('*') if p.is_file()]
