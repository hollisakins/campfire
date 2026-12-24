"""The proprietary part of a pulled release (campfire.dr_member): a member's
programs frozen with the release, from its snapshot as that account reads it,
kept beside the bundle and read with the release."""
from __future__ import annotations

import json
import sqlite3
from unittest.mock import patch

import pytest
from click.testing import CliRunner

import campfire.cli as main_cli
from campfire import Campfire
from campfire.dr_member import fetch_part, part_dir, part_rows, read_fetched, read_part
from campfire.dr_store import FULL_DB, ReleaseFiles, open_store, read_release_json, release_dir
from campfire.exceptions import DRLoadError

from .release_tree import TAG, FakeServer, pull

PUBLIC = ['castellano3073', 'ceers', 'go_1871']
SHARED = 'J141855.81+524529.1'       # object 48: in the release (ceers) and in the member's program
NEW = 'J141900.00+524600.0'
SPEC = 'ember_p1_g395m_f290lp_1'
KEY = f'data/products/nirspec/ember_p1/{SPEC}_spec.fits'


def snapshot(with_public: bool = True) -> dict:
    """The snapshot of the release as a member of EMBER reads it: EMBER's rows
    (proprietary at the freeze), and a public program's spectrum."""
    snap = {
        'programs': [{'program_slug': 'ember', 'program_name': 'EMBER', 'pi_name': 'A. Author', 'cycle': 4,
                      'description': None, 'is_public': False, 'config': None}],
        'observations': [{'observation': 'ember_p1', 'program_slug': 'ember', 'field': 'egs', 'jwst_program_id': 9999,
                          'gratings': [], 'pointings': [{'msametid': 7, 'msametfl': 'jw09999_msa.fits', 'ra_center': 214.9,
                                                         'dec_center': 52.8, 'pa_aper': 120.0,
                                                         'footprint': [[[1, 2], [3, 4], [5, 6], [7, 8]]]}]}],
        'targets': [{'target_id': 9001, 'target_name': 'ember_p1_1', 'object_id': 48, 'field': 'egs',
                     'program_slug': 'ember', 'observation': 'ember_p1'},
                    {'target_id': 9002, 'target_name': 'ember_p1_2', 'object_id': 900, 'field': 'egs',
                     'program_slug': 'ember', 'observation': 'ember_p1'}],
        'objects': [{'object_id': 48, 'object_name': SHARED, 'field': 'egs', 'ra': 214.732525, 'dec': 52.75809,
                     'programs': ['ceers', 'ember'], 'evidence_programs': ['ceers', 'ember'], 'gratings': ['G395M', 'PRISM'],
                     'observations': ['ceers2', 'ember_p1'], 'n_targets': 2, 'n_spectra': 2, 'redshift': 11.745,
                     'redshift_quality': 4, 'is_active': True, 'search_text': 'x',
                     # a live column a snapshot does not carry: never written to a store of the release
                     'photo_z': 11.2, 'has_photometry': True},
                    {'object_id': 900, 'object_name': NEW, 'field': 'egs', 'ra': 214.75, 'dec': 52.766,
                     'programs': ['ember'], 'evidence_programs': ['ember'], 'gratings': ['PRISM'], 'n_targets': 1,
                     'n_spectra': 1, 'redshift': 3.1, 'redshift_quality': 3, 'is_active': True}],
        'spectra': [{'spectrum_id': 990001, 'spectrum_name': SPEC, 'target_name': 'ember_p1_1', 'program_slug': 'ember',
                     'observation': 'ember_p1', 'grating': 'G395M', 'filter': 'F290LP', 'signal_to_noise': 9.0,
                     'cfpipe_version': '0.7.0', 'crds_context': 'jwst_1535.pmap', 'do_not_use': False,
                     'thumbnail_svg_fnu': '<svg/>', 'deploy_status': 'published'},
                    {'spectrum_id': 990002, 'spectrum_name': 'ember_p1_prism_clear_2', 'target_name': 'ember_p1_2',
                     'program_slug': 'ember', 'observation': 'ember_p1', 'grating': 'PRISM', 'filter': 'CLEAR',
                     'cfpipe_version': '0.7.1', 'crds_context': 'jwst_1535.pmap', 'do_not_use': False}],
        'line_fits': [{'spectrum_id': 990001, 'fit_object_name': SHARED, 'z_quality': 4, 'z_used': 11.7,
                       'stale_redshift': False, 'stale_spectrum': False, 'grating': 'STALE COPY'}],
        'lines': [{'spectrum_id': 990001, 'line': 'Halpha', 'object_id': 48, 'flux': 1e-18, 'flux_err': 1e-19, 'snr': 10}],
        'manifest': [{'storage_key': KEY, 'component': 'nirspec', 'program_slug': 'ember', 'field': None,
                      'product_type': 'nirspec_spec', 'spectrum_name': SPEC, 'content_hash': 'sha256:' + '1' * 64,
                      'science_hash': 'sha256:' + '2' * 64, 'size_bytes': 100, 'archive_key': 'archive/1/x',
                      'byte_state': 'copied', 'stamped_hash': None}],
        'shutters': [{'shutter_id': 77001, 'target_name': 'ember_p1_1', 'observation': 'ember_p1', 'field': 'egs'}],
    }
    if with_public:
        # a public program's row the member also reads: never part of the member's part
        snap['spectra'].append({'spectrum_id': 24791, 'spectrum_name': 'ceers2_prism_clear_80041',
                                'target_name': 'ceers2_80041', 'program_slug': 'ceers', 'observation': 'ceers2'})
    return snap


def member_server(**kw) -> FakeServer:
    server = FakeServer(authors=[{'name': 'Ada Lovelace'}], **kw)
    server.snapshot = snapshot()
    return server


def _counts(db, table):
    conn = sqlite3.connect(str(db))
    try:
        return dict(conn.execute(f'SELECT release_part, count(*) FROM "{table}" GROUP BY 1').fetchall())
    finally:
        conn.close()


def test_a_member_s_pull_keeps_the_part_and_builds_the_store_of_both(tmp_path):
    server, rep = pull(tmp_path, member_server())
    root = release_dir(tmp_path, TAG)
    assert rep.part['programs'] == ['ember']
    assert rep.part['counts']['objects'] == 2 and rep.part['counts']['spectra'] == 2
    rec = read_fetched(root)
    assert rec['programs'] == ['ember'] and rec['files']['spectra']['rows'] == 2 and rec['release_frozen_at']
    # only the member's programs were asked for, never the public ones
    asked = [c for c in server.calls if '/snapshot/' in c]
    assert asked and all('ceers' not in c for c in asked)
    # the release's own store is the release alone
    assert open_store(root, public_only=True).query_spectra() and len(open_store(root, public_only=True).query_spectra()) == 4
    db = root / 'meta' / FULL_DB
    assert _counts(db, 'spectra') == {'public': 4, 'proprietary': 2}
    # the shared object takes the snapshot's row (its aggregates cover the member's spectrum)
    assert _counts(db, 'objects') == {'public': 2, 'proprietary': 2}
    assert _counts(db, 'files')['proprietary'] == 1 and _counts(db, 'programs')['proprietary'] == 1
    # a release and its proprietary data carry no photometry: none is asked for, and the
    # store of both has no cross-match or band table and no photometry column on its objects
    assert not [c for c in server.calls if '/snapshot/catalog_matches' in c or '/snapshot/photometry' in c]
    assert not {'catalog_matches', 'photometry'} & set(rec['files'])
    conn = sqlite3.connect(str(db))
    try:
        assert not conn.execute("SELECT name FROM sqlite_master WHERE name IN ('catalog_matches', 'photometry')").fetchall()
        assert not {'photo_z', 'has_photometry'} & {r[1] for r in conn.execute('PRAGMA table_info(objects)')}
    finally:
        conn.close()


def test_the_member_s_rows_are_the_release_s_tables(tmp_path):
    pull(tmp_path, member_server())
    store = open_store(release_dir(tmp_path, TAG))
    try:
        s = store.get_spectrum(SPEC)
        # the object and field from its target; the file from the part's manifest (dr_bundle.file_rows)
        assert s['object_id'] == 48 and s['object_name'] == SHARED and s['field'] == 'egs'
        assert s['release_part'] == 'proprietary' and s['fits_path'] == KEY and s['file_hash'] == 'sha256:' + '1' * 64
        assert 'thumbnail_svg_fnu' not in s
        fit = {f['spectrum_name']: f for f in store.query_line_fits()}[SPEC]
        # target, grating, program and observation of the spectrum, not the fit's own copies
        assert fit['grating'] == 'G395M' and fit['target_name'] == 'ember_p1_1' and fit['field'] == 'egs'
        assert fit['lines']['Halpha']['flux'] == 1e-18
        line = dict(store._conn.execute("SELECT * FROM lines WHERE spectrum_id = 990001").fetchone())
        assert line['spectrum_name'] == SPEC and line['fit_object_name'] == SHARED
        o = store.get_object(SHARED)
        assert o['release_part'] == 'proprietary' and o['n_spectra'] == 2
        assert sorted(x['spectrum_name'] for x in o['spectra']) == ['ceers2_prism_clear_80041', SPEC]
        assert o['member_target_names'] == ['ceers2_80041', 'ember_p1_1']
        assert store.get_photometry_for_object(NEW) is None and 'photo_z' not in o
        point = dict(store._conn.execute("SELECT * FROM pointings WHERE observation = 'ember_p1'").fetchone())
        # read at the model's sources: msametid is the msa_metadata_id
        assert point['msa_metadata_id'] == 7 and point['pointing_id'] == 1 and point['ra'] == 214.9
        prog = dict(store._conn.execute("SELECT * FROM programs WHERE program_slug = 'ember'").fetchone())
        assert prog['program_name'] == 'EMBER' and json.loads(prog['jwst_program_ids']) == [9999]
        assert store.part_programs() == ['ember']
    finally:
        store.close()


def test_a_member_with_no_proprietary_program_gets_the_release_alone(tmp_path):
    server = FakeServer()
    server.snapshot = {k: [r for r in v if r.get('program_slug') in (None, *PUBLIC)] for k, v in snapshot().items()}
    _, rep = pull(tmp_path, server)
    root = release_dir(tmp_path, TAG)
    assert rep.part is None and not part_dir(root).exists() and not (root / 'meta' / FULL_DB).exists()
    assert [c for c in server.calls if '/snapshot/' in c] == []         # the summary said it all
    # a release without a snapshot: the same
    _, rep = pull(tmp_path / 'b', FakeServer())
    assert rep.part is None


def test_signed_out_nothing_proprietary_is_asked_and_a_kept_part_stays(tmp_path, monkeypatch):
    pull(tmp_path, member_server())
    root = release_dir(tmp_path, TAG)
    before = read_fetched(root)
    import campfire.dr_store as m
    server = member_server()
    monkeypatch.setattr(m, 'SignedOutSession', FakeServer)       # this session counts as signed out
    _, rep = pull(tmp_path, server)
    assert rep.part is None and not any('/snapshot' in c for c in server.calls)
    assert read_fetched(root) == before
    # with proprietary=False (--public-only) the same
    monkeypatch.undo()
    server = member_server()
    from campfire.dr_store import load_release
    rep = load_release(server, TAG, data_dir=tmp_path, fetch=server.fetch, proprietary=False)
    assert rep.part is None and not any('/snapshot' in c for c in server.calls)


def test_campfire_reads_both_parts_or_the_release_alone(tmp_path):
    pull(tmp_path, member_server())
    with patch('requests.Session.request', side_effect=AssertionError('network')):
        both = Campfire(dr=TAG, data_dir=tmp_path)
        spec = both.query_spectra()
        assert len(spec) == 6 and sorted(set(spec['release_part'])) == ['proprietary', 'public']
        assert len(both.query_objects()) == 4
        alone = Campfire(dr=TAG, data_dir=tmp_path, public_only=True)
        assert len(alone.query_spectra()) == 4 and 'release_part' not in alone.query_spectra().colnames
        # line fits say which they are from too, in both shapes
        for wide in (True, False):
            lines = both.query_lines(wide=wide, exclude_stale=False)
            assert sorted(set(lines['release_part'])) == ['proprietary', 'public']
            assert 'release_part' not in alone.query_lines(wide=wide, exclude_stale=False).colnames


def test_an_answer_that_is_not_a_summary_keeps_the_pulled_data(tmp_path):
    """Only a 404 or a real summary says "nothing for this caller": a 200
    without the programs list must not remove what was pulled."""
    from campfire.dr_member import fetch_part, part_dir
    from campfire.dr_store import DRLoadError
    kept = part_dir(tmp_path)
    kept.mkdir(parents=True)
    (kept / 'fetched.json').write_text('{}')

    class R:
        status_code = 200

        def __init__(self, body):
            self._body = body

        def json(self):
            return self._body

    class S:
        def __init__(self, *bodies):
            self.bodies = list(bodies)

        def get(self, path, params=None, timeout=None):
            return R(self.bodies.pop(0))

    for body in ({}, {'totals': {}}, []):
        with pytest.raises(DRLoadError, match='unexpected answer'):
            fetch_part(S(body), TAG, tmp_path, [])
        assert (kept / 'fetched.json').exists()
    # a page without its rows is not "no more rows"
    with pytest.raises(DRLoadError, match='unexpected answer'):
        fetch_part(S({'programs': [{'slug': 'prop'}]}, {'next': None}), TAG, tmp_path, [])
    assert (kept / 'fetched.json').exists()


def test_cite_names_the_proprietary_programs_on_their_own_line(tmp_path, monkeypatch):
    pull(tmp_path, member_server())
    head = 'Ada Lovelace (December 2026). CAMPFIRE NIRSpec release v0.1. doi:10.5281/zenodo.42'
    both = Campfire(dr=TAG, data_dir=tmp_path)
    assert both.cite() == (head + '\nAdditional proprietary data included: EMBER v0.1 '
                                  '(cfpipe 0.7.0 and 0.7.1, CRDS context jwst_1535.pmap).')
    assert both.cite(['ceers']) == head
    assert Campfire(dr=TAG, data_dir=tmp_path, public_only=True).cite() == head
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    res = CliRunner().invoke(main_cli.cli, ['cite', TAG])
    assert res.exit_code == 0 and res.output.strip().endswith('EMBER v0.1 (cfpipe 0.7.0 and 0.7.1, CRDS context jwst_1535.pmap).')


def test_both_stores_rebuild_offline_from_the_kept_files(tmp_path):
    pull(tmp_path, member_server())
    root = release_dir(tmp_path, TAG)
    for name in ('campfire.db', FULL_DB):
        c = sqlite3.connect(str(root / 'meta' / name))
        c.execute("UPDATE _meta SET value = '0' WHERE key = 'release_store_layout'")
        c.commit()
        c.close()
    with patch('requests.Session.request', side_effect=AssertionError('network')):
        assert len(Campfire(dr=TAG, data_dir=tmp_path).query_spectra()) == 6
        assert len(Campfire(dr=TAG, data_dir=tmp_path, public_only=True).query_spectra()) == 4
    # a kept file that is not the one fetched is refused, not read
    f = part_dir(root) / 'spectra.jsonl.gz'
    f.write_bytes(f.read_bytes() + b'x')
    (root / 'meta' / FULL_DB).unlink()
    with pytest.raises(DRLoadError, match='not the file this machine fetched'):
        open_store(root)


def test_signed_in_every_file_goes_through_the_release_aware_presign(tmp_path):
    # a release's data needs an account: signed in, the public release's files
    # and the proprietary data both come presigned (fetched with no credential)
    pull(tmp_path, member_server())
    store = open_store(release_dir(tmp_path, TAG))
    asked = []

    class Api:
        def presign_keys(self, keys, dr=None):
            asked.append((list(keys), dr))
            return {k: f'https://signed/{k}' for k in keys}
    try:
        public_key = store._conn.execute("SELECT storage_key FROM release_manifest WHERE url IS NOT NULL").fetchone()[0]
        urls = ReleaseFiles(store, api=Api()).presign_keys([public_key, KEY], dr=TAG)
        assert urls == {public_key: f'https://signed/{public_key}', KEY: f'https://signed/{KEY}'}
        assert asked == [([public_key, KEY], TAG)]
        # signed out (where the server serves a release's data signed out): the release's own addresses only
        public = ReleaseFiles(store).presign_keys([public_key, KEY], dr=TAG)
        assert list(public) == [public_key] and public[public_key].startswith('https://download.campfire-jwst.org/public/')
    finally:
        store.close()


def test_the_cli_names_the_two_parts(tmp_path, monkeypatch):
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    server = member_server()
    with patch('campfire.cli._reader_session', return_value=server), \
            patch('campfire.dr_store._default_fetch', side_effect=server.fetch):
        res = CliRunner().invoke(main_cli.cli, ['pull', 'spec', '--dr', TAG])
        assert res.exit_code == 0, res.output
        assert ('  Proprietary data included: ember (2 objects, 2 spectra). Not part of the public release.'
                in res.output)
        # said before the proprietary data is fetched, once
        assert res.output.count(f'  Fetching proprietary data for release {TAG} (1 program)...\n') == 1
        assert res.output.index('Fetching proprietary data') < res.output.index('Proprietary data included')
        assert f'Release {TAG}: 4 observation(s)' in res.output and 'ember_p1' in res.output
        res = CliRunner().invoke(main_cli.cli, ['pull', 'spec', '--dr', TAG, '--public-only'])
        assert res.exit_code == 0 and 'proprietary' not in res.output and 'ember_p1' not in res.output
        assert f'Release {TAG}: 3 observation(s)' in res.output
    res = CliRunner().invoke(main_cli.cli, ['pull', 'spec', '--public-only', '--obs', 'x'])
    assert res.exit_code == 2 and '--public-only can only be used with --dr' in res.output


def test_the_progress_line_counts_the_programs_and_is_said_only_when_there_is_proprietary_data(tmp_path):
    said = []
    server = member_server()
    server.snapshot['programs'].append({'program_slug': 'spurs', 'program_name': 'SPURS', 'is_public': False})
    server.snapshot['spectra'].append({'spectrum_id': 990003, 'spectrum_name': 'spurs_p1_prism_clear_3',
                                       'target_name': 'spurs_p1_3', 'program_slug': 'spurs', 'observation': 'spurs_p1'})
    fetch_part(server, TAG, tmp_path, PUBLIC, log=said.append)
    assert said == [f'  Fetching proprietary data for release {TAG} (2 programs)...']
    # an account with nothing proprietary in the release, or a release without any: nothing said
    said.clear()
    nothing = FakeServer()
    nothing.snapshot = {k: [r for r in v if r.get('program_slug') in (None, *PUBLIC)] for k, v in snapshot().items()}
    fetch_part(nothing, TAG, tmp_path / 'b', PUBLIC, log=said.append)
    fetch_part(FakeServer(), TAG, tmp_path / 'c', PUBLIC, log=said.append)
    assert said == []


def _readme(tmp_path) -> str:
    return (release_dir(tmp_path, TAG) / 'README.md').read_text(encoding='utf-8')


def test_the_readme_names_the_proprietary_data_kept_here_as_cite_does(tmp_path):
    from campfire.dr_store import load_release
    line = ('Additional proprietary data included: EMBER v0.1 '
            '(cfpipe 0.7.0 and 0.7.1, CRDS context jwst_1535.pmap).')
    # signed in: the line, as `campfire cite` and cf.cite() give it
    pull(tmp_path, member_server())
    assert line in _readme(tmp_path) and Campfire(dr=TAG, data_dir=tmp_path).cite().endswith(line)
    # a later --public-only pull leaves the proprietary data in place, and the README keeps the line
    server = member_server()
    load_release(server, TAG, data_dir=tmp_path, fetch=server.fetch, proprietary=False)
    assert line in _readme(tmp_path) and Campfire(dr=TAG, data_dir=tmp_path).cite().endswith(line)
    # ... and so does a signed-out pull
    import campfire.dr_store as m
    with patch.object(m, 'SignedOutSession', FakeServer):
        pull(tmp_path, member_server())
    assert line in _readme(tmp_path)
    # a pull that finds no proprietary data for this account removes it, and the line with it
    nothing = FakeServer(authors=[{'name': 'Ada Lovelace'}])
    nothing.snapshot = {k: [r for r in v if r.get('program_slug') in (None, *PUBLIC)] for k, v in snapshot().items()}
    pull(tmp_path, nothing)
    assert 'proprietary data included' not in _readme(tmp_path).lower()
    assert Campfire(dr=TAG, data_dir=tmp_path).cite() == _readme(tmp_path).split('\n')[4].strip()


def test_the_readme_has_no_proprietary_line_when_none_is_kept(tmp_path):
    from campfire.dr_store import load_release
    server = member_server()
    load_release(server, TAG, data_dir=tmp_path, fetch=server.fetch, proprietary=False)
    assert 'proprietary data included' not in _readme(tmp_path).lower()
    pull(tmp_path / 'b', FakeServer())
    assert 'proprietary data included' not in (release_dir(tmp_path / 'b', TAG) / 'README.md').read_text().lower()


def test_part_rows_reads_each_value_where_the_model_does():
    rows = part_rows({**{k: [] for k in snapshot()}, 'observations': snapshot()['observations']})
    p = rows['pointings'][0]
    assert p['msa_metadata_id'] == 7 and p['msa_metadata_file'] == 'jw09999_msa.fits' and p['position_angle'] == 120.0
    assert rows['observations'][0]['n_pointings'] == 1


def test_fetch_part_writes_nothing_when_there_is_no_snapshot(tmp_path):
    server = FakeServer()
    assert fetch_part(server, TAG, tmp_path, PUBLIC) is None and not part_dir(tmp_path).exists()
    server.snapshot = snapshot()
    rec = fetch_part(server, TAG, tmp_path, PUBLIC)
    meta, tables = read_part(tmp_path)
    assert meta == rec and [s['spectrum_name'] for s in tables['spectra']] == [SPEC, 'ember_p1_prism_clear_2']
    assert read_release_json(tmp_path) is None


class _Refusing(FakeServer):
    """A member's server whose snapshot routes answer *status* (or raise *error*)."""

    def __init__(self, status=None, error=None, **kw):
        super().__init__(authors=[{'name': 'Ada Lovelace'}], **kw)
        self.snapshot = snapshot()
        self.refuse_status, self.refuse_error = status, error

    def get(self, path, timeout=None, allow_redirects=True, **kw):
        if '/snapshot' in path:
            self.calls.append(path)
            if self.refuse_error is not None:
                raise self.refuse_error
            resp = super().get(f'/nothing{path}')
            resp.status_code = self.refuse_status
            resp.text = 'refused'
            return resp
        return super().get(path, timeout=timeout, allow_redirects=allow_redirects, **kw)


@pytest.mark.parametrize('status,error,raised', [
    (401, None, 'campfire login'),
    (403, None, 'Access denied'),
    (500, None, r'Could not fetch proprietary data for release .* \(500\)'),
    (502, None, r'\(502\)'),
    (None, 'timeout', 'timed out'),
])
def test_a_failed_snapshot_answer_keeps_the_part_and_the_store_of_both(tmp_path, status, error, raised):
    """Only a 404 (no snapshot, or none for this account) or a summary with no
    proprietary program removes a kept part: an expired login, a proxy's
    refusal, a server error or a timeout says nothing about the caller's programs."""
    import requests
    from campfire.dr_store import load_release
    from campfire.exceptions import CampfireError
    pull(tmp_path, member_server())
    root = release_dir(tmp_path, TAG)
    before = read_fetched(root)
    full = (root / 'meta' / FULL_DB).read_bytes()
    server = _Refusing(status, requests.Timeout('timed out') if error else None)
    with pytest.raises((CampfireError, requests.RequestException), match=raised):
        load_release(server, TAG, data_dir=tmp_path, fetch=server.fetch)
    assert any('/snapshot' in c for c in server.calls)
    assert read_fetched(root) == before and (root / 'meta' / FULL_DB).read_bytes() == full
    assert len(Campfire(dr=TAG, data_dir=tmp_path).query_spectra()) == 6


def test_a_401_is_an_authentication_error_and_a_404_removes_the_part(tmp_path):
    from campfire.exceptions import AuthenticationError
    pull(tmp_path, member_server())
    root = release_dir(tmp_path, TAG)
    with pytest.raises(AuthenticationError, match="Run 'campfire login'"):
        fetch_part(_Refusing(401), TAG, root, PUBLIC)
    assert read_fetched(root) is not None
    # 404: the release has no snapshot for this account; the part goes
    assert fetch_part(_Refusing(404), TAG, root, PUBLIC) is None and read_fetched(root) is None


def test_long_values_are_sent_in_requests_of_bounded_size(tmp_path):
    """An ``in`` node is held to an encoded size as well as a count: the tree
    travels in the URL (Node's 16 KB header limit, the gateways in front) and
    a tree is at most 20 kB in the database."""
    from urllib.parse import urlencode

    from campfire.dr_member import CHUNK, _in
    names = [f'goods_s_transients_cyc4_p9_{i:06d}_{"x" * 30}' for i in range(CHUNK)]
    sizes, seen = [], []

    class Server:
        def get(self, path, params=None, timeout=None):
            sizes.append(len(path) + len(urlencode(params)))
            seen.extend(json.loads(params['q'])['v'])

            class R:
                status_code = 200

                def json(self):
                    return {'rows': [], 'next': None}
            return R()
    _in(Server(), TAG, 'shutters', 'target_name', names)
    assert sorted(seen) == sorted(names)                     # every value, once
    assert len(sizes) > 1 and max(sizes) < 8000
    # short integer keys still go CHUNK at a time
    sizes.clear(), seen.clear()
    _in(Server(), TAG, 'objects', 'object_id', list(range(2 * CHUNK)))
    assert len(sizes) == 2 and sorted(seen) == list(range(2 * CHUNK))


def test_a_pull_of_the_release_alone_records_its_files_on_the_store_of_both(tmp_path, monkeypatch):
    """With a part kept from an earlier pull, a ``--public-only`` (or signed
    out) pull's files are on disk for ``Campfire(dr=TAG)`` too: the two stores
    share products/."""
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    server = member_server()
    key = 'data/products/nirspec/ceers2/ceers2_prism_clear_80041_spec.fits'

    def fake_download(obj, url, products_dir, session):
        return {'storage_key': obj['storage_key'], 'local_path': 'x', 'local_file_hash': obj['content_hash'],
                'local_file_size': 1, 'local_file_mtime': 1.0}

    with patch('campfire.cli._reader_session', return_value=server), \
            patch('campfire.dr_store._default_fetch', side_effect=server.fetch), \
            patch('campfire.sync._download_and_verify_key', side_effect=fake_download):
        res = CliRunner().invoke(main_cli.cli, ['pull', 'spec', '--dr', TAG])           # the part, no files
        assert res.exit_code == 0, res.output
        res = CliRunner().invoke(main_cli.cli, ['pull', 'spec', '--dr', TAG, '--public-only', '--obs', 'ceers2',
                                                '--yes'])
        assert res.exit_code == 0, res.output
        assert '1 file(s) fetched' in res.output
    root = release_dir(tmp_path, TAG)
    for name in ('campfire.db', FULL_DB):
        conn = sqlite3.connect(str(root / 'meta' / name))
        try:
            got = conn.execute('SELECT local_path FROM storage_objects WHERE storage_key = ?', (key,)).fetchone()
        finally:
            conn.close()
        assert got == ('x',), name


def test_a_mixed_object_takes_the_snapshot_s_scoped_aggregates(tmp_path):
    """The server scopes a mixed object's lists and counts to what the member
    reads (the release's public spectra and their own proprietary ones, the
    snapshot's objects_scoped view); the store keeps that row as it comes,
    with nothing of a program the member cannot read."""
    server = member_server()
    shared = next(o for o in server.snapshot['objects'] if o['object_id'] == 48)
    # what the database answers a member of EMBER for an object that also has a
    # spectrum of a program they do not hold (OTHER): scoped, OTHER nowhere
    shared.update(programs=['ceers', 'ember'], evidence_programs=['ceers', 'ember'], gratings=['G395M', 'PRISM'],
                  observations=['ceers2', 'ember_p1'], n_targets=2, n_spectra=2, max_snr=9.0,
                  max_exposure_time=6564.999, redshift_auto_spectrum_id=None, reviewed_spectrum_ids=[24791],
                  search_text=f'{SHARED} ceers ember ceers2 ember_p1')
    pull(tmp_path, server)
    store = open_store(release_dir(tmp_path, TAG))
    try:
        o = store.get_object(SHARED)
    finally:
        store.close()
    assert o['release_part'] == 'proprietary'
    assert o['programs'] == ['ceers', 'ember'] and o['gratings'] == ['G395M', 'PRISM']
    assert o['observations'] == ['ceers2', 'ember_p1'] and o['n_spectra'] == 2 and o['n_targets'] == 2
    assert o['max_snr'] == 9.0 and o['redshift_auto_spectrum_id'] is None and o['reviewed_spectrum_ids'] == [24791]
    assert 'other' not in json.dumps(o, default=str).lower()
    # its spectra: the public one and the member's, as the counts say
    assert sorted(s['spectrum_name'] for s in o['spectra']) == ['ceers2_prism_clear_80041', SPEC]
