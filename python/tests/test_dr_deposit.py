"""Publishing a release as a resumable sequence tied to one DOI
(``campfire/dr_deposit.py``), against an in-process stand-in for Zenodo
(``scripts/dr_rehearsal/fake_zenodo.py``) and a release held in memory
(``deposit_fakes.ReleaseDb``, built by the real bundle builder).

What is held here: a run ends with one draft, one published record and one
DOI however it was interrupted; the bundle deposited is byte for byte the one
served; the gate refuses a release that fails a check and keeps its DOI; a
sandbox deposit is a rehearsal everywhere; the next version of a collection
joins its series.
"""
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from campfire import dr_bundle, dr_deposit
from campfire import zenodo as zn
from campfire.cite import release_citation

from .deposit_fakes import ReleaseDb

TOOL = Path(__file__).resolve().parents[2] / 'scripts' / 'dr_rehearsal'
_spec = importlib.util.spec_from_file_location('dr_rehearsal_fake_zenodo', TOOL / 'fake_zenodo.py')
fake_zenodo = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = fake_zenodo
_spec.loader.exec_module(fake_zenodo)

TOKEN = 'tok-not-a-real-one-0123456789'


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    monkeypatch.setattr('campfire.transient._sleep', lambda s: None)


@pytest.fixture
def z():
    with fake_zenodo.FakeZenodo() as server:
        yield server


def client_of(z, *, sandbox=True):
    return zn.Zenodo(TOKEN, sandbox=sandbox, api=z.api)


def honest_fetch(db):
    """A signed-out fetch that serves each public file as the file list states it."""
    def fetch(url):
        b = db.release['bundle']
        members = dr_deposit.bundle_members(db.s3.objects[b['storage_key']])
        for r in dr_deposit._ecsv_rows(members['tables/files.ecsv']):
            if r.get('url') == url:
                return r['sha256']
        raise RuntimeError('HTTP 404')
    return fetch


def publish(db, z, *, sandbox=True, **kw):
    kw.setdefault('fetch', honest_fetch(db))
    kw.setdefault('review', False)      # the review point has tests of its own (test_dr_record.py)
    if not sandbox:
        kw.setdefault('get', lambda url: 200)      # the real site's DOI resolver is not asked in tests
    return dr_deposit.run_publish(db.client, db.s3, 'data', db.tag,
                                  zenodo=None if z is None else client_of(z, sandbox=sandbox), **kw)


def served_bundle(db):
    b = db.release['bundle']
    return db.s3.objects[b['storage_key']], b['sha256']


# -- the whole sequence --------------------------------------------------------
def test_a_release_is_published_with_one_record_and_the_bundle_it_serves(z):
    db = ReleaseDb('spectroscopy')
    out = publish(db, z)
    assert out['steps'] == ['reserve', 'build', 'check', 'review', 'deposit', 'activate']
    d, r = db.deposit(), db.release
    # one draft was made, it is the published record, and its DOI is the release's
    assert len(z.depositions) == 1 and len(z.published()) == 1
    record = z.published()[0]
    assert r['state'] == 'published' and r['doi'] == record['doi'] == d['doi']
    assert r['concept_doi'] == record['conceptdoi'] == d['concept_doi']
    # the date the bundle carries is the date the release was published
    assert r['published_at'] == d['planned_published_at']
    # the archive in the record is byte for byte the bundle the release serves
    data, sha = served_bundle(db)
    assert record['files'][f'campfire-{db.tag}.tar.gz'] == data
    assert 'sha256:' + hashlib.sha256(data).hexdigest() == sha == d['bundle_sha256']
    members = dr_deposit.bundle_members(data)
    stated = json.loads(members['release.json'])
    assert stated['doi'] == r['doi'] and stated['published_at'] == r['published_at']
    assert r['doi'] in members['CITATION.txt'].decode()
    assert 'served by CAMPFIRE' in members['README.md'].decode() and 'may be retired' in members['README.md'].decode()
    # the record holds the archive and nothing beside it: everything else is inside
    assert list(record['files']) == [f"campfire-{r['tag']}.tar.gz"]
    assert {'README.md', 'CITATION.txt', 'CITATION.bib', 'SHA256SUMS', 'docs/data-model.md', 'tables/files.ecsv'} <= set(members)
    # the record names the file list's checksum: the external anchor
    assert hashlib.sha256(members['tables/files.ecsv']).hexdigest() in record['metadata']['notes']
    assert d['files_sha256'] == 'sha256:' + hashlib.sha256(members['tables/files.ecsv']).hexdigest()
    # building the bundle again after publication changes nothing
    again = dr_bundle.build_bundle(db.client, db.s3, 'data', db.tag)
    assert again['sha256'] == sha and not again['uploaded']


def test_the_record_metadata_names_the_release_its_page_and_its_community(z):
    db = ReleaseDb('spectroscopy')
    db.release['authors'] = [{'name': 'Akins, Hollis', 'orcid': '0000-0003-3596-8794', 'affiliation': 'UT Austin'},
                             {'name': 'Casey, Caitlin'}]
    db.tables['dr_deposit_series'].append({'collection': 'umbrella', 'sandbox': True, 'provider': 'zenodo',
                                           'concept_doi': '10.5072/zenodo.77', 'concept_recid': '77',
                                           'latest_record_id': '78', 'latest_doi': '10.5072/zenodo.78',
                                           'latest_tag': None})
    publish(db, z)
    meta = z.published()[0]['metadata']
    assert meta['title'] == '[REHEARSAL] CAMPFIRE NIRSpec release v0.1'      # a sandbox record says what it is
    assert 'rehearsal' in meta['description'].lower()
    assert meta['creators'] == [{'name': 'Akins, Hollis', 'affiliation': 'UT Austin', 'orcid': '0000-0003-3596-8794'},
                                {'name': 'Casey, Caitlin'}]
    assert meta['license'] == 'cc-by-4.0' and meta['upload_type'] == 'dataset' and meta['version'] == 'v0.1'
    assert meta['communities'] == [{'identifier': 'campfire'}]
    related = {(r['relation'], r['identifier']) for r in meta['related_identifiers']}
    assert ('isDocumentedBy', f'https://campfire-jwst.org/releases/{db.tag}') in related
    assert ('isSupplementedBy', f'https://campfire-jwst.org/api/v1/dr/{db.tag}/files') in related
    assert ('isPartOf', '10.5072/zenodo.77') in related      # the umbrella record, by its concept DOI
    assert meta['publication_date'] == db.deposit()['planned_published_at'][:10]


# -- interruptions -------------------------------------------------------------
INTERRUPTIONS = [
    ('POST', r'/deposit/depositions$', 'error'),            # the draft is not made
    ('POST', r'/deposit/depositions$', 'lost'),             # the draft is made, the answer never arrives
    ('PUT', r'/api/files/', 'error'),                       # an upload is refused
    ('PUT', r'/deposit/depositions/\d+$', 'error'),         # the metadata is refused
    ('POST', r'/actions/publish$', 'error'),                # the record is not published
    ('POST', r'/actions/publish$', 'lost'),                 # the record IS published, the answer never arrives
    ('GET', r'/records/\d+$', 'error'),                     # the public page does not answer yet
]


@pytest.mark.parametrize('method, path, mode', INTERRUPTIONS, ids=lambda v: str(v).replace('\\', ''))
def test_an_interrupted_publish_resumes_with_the_same_doi_and_one_record(z, method, path, mode):
    db = ReleaseDb('spectroscopy')
    z.fail(method, path, mode=mode)
    with pytest.raises(Exception):
        publish(db, z)
    assert db.release['state'] == 'ready'                       # nothing went out
    reserved = (db.deposit() or {}).get('doi')
    out = publish(db, z)
    assert out['release']['state'] == 'published'
    # however it stopped: one draft was ever made, one record is published, one DOI
    assert len(z.depositions) == 1 and len(z.published()) == 1
    assert z.count('POST', r'/actions/publish$') <= 2
    assert db.release['doi'] == z.published()[0]['doi']
    if reserved:
        assert db.release['doi'] == reserved
    data, sha = served_bundle(db)
    assert z.published()[0]['files'][f'campfire-{db.tag}.tar.gz'] == data and db.deposit()['bundle_sha256'] == sha


@pytest.mark.parametrize('rpc, nth', [('dr_deposit_set', 1), ('dr_deposit_set', 2), ('dr_deposit_set', 3),
                                      ('dr_deposit_set', 4), ('dr_deposit_set', 5), ('dr_publish_checks_set', 1),
                                      ('dr_publish', 1)])
def test_a_step_done_but_not_recorded_is_found_again(z, rpc, nth):
    """The database call that records a step fails after the step was done."""
    db = ReleaseDb('spectroscopy')
    calls = {'n': 0}
    real = db.client.rpc_handlers[rpc]

    def flaky(params):
        calls['n'] += 1
        if calls['n'] == nth:
            raise RuntimeError('connection lost')
        return real(params)
    db.client.rpc_handlers[rpc] = flaky
    with pytest.raises(Exception):
        publish(db, z)
    out = publish(db, z)
    assert out['release']['state'] == 'published'
    assert len(z.depositions) == 1 and len(z.published()) == 1 and z.count('POST', r'/actions/publish$') == 1
    assert db.release['doi'] == z.published()[0]['doi']


@pytest.mark.parametrize('step', ['reserve', 'build', 'check', 'review', 'deposit'])
def test_a_publish_stopped_after_a_step_goes_on_from_it(z, step):
    db = ReleaseDb('spectroscopy')
    first = publish(db, z, stop_after=step)
    assert first['steps'][-1] == step and db.release['state'] == 'ready'
    doi = db.deposit()['doi']
    uploads = z.count('PUT', r'/api/files/')
    out = publish(db, z)
    assert out['release']['state'] == 'published' and db.release['doi'] == doi
    assert len(z.depositions) == 1
    if step == 'deposit':      # nothing is uploaded or published twice
        assert z.count('PUT', r'/api/files/') == uploads and z.count('POST', r'/actions/publish$') == 1


def test_a_draft_deleted_on_zenodo_is_said_not_replaced(z):
    db = ReleaseDb('spectroscopy')
    publish(db, z, stop_after='reserve')
    z.depositions.clear()
    with pytest.raises(dr_deposit.DepositError, match='no longer exists'):
        publish(db, z)
    assert len(z.depositions) == 0      # no second draft behind the owner's back
    # giving it up asks Zenodo first: without the token it is refused, with it the draft is found gone
    with pytest.raises(dr_deposit.DepositError, match='checked before it is given up'):
        dr_deposit.discard(db.client, db.tag)
    out = dr_deposit.discard(db.client, db.tag, zenodo=client_of(z))
    assert out['discarded'] and 'draft_discarded' not in out and db.release['doi'] is None
    assert publish(db, z)['release']['state'] == 'published'


# -- the gate ------------------------------------------------------------------
def test_a_failed_check_stops_before_the_deposit_and_keeps_the_doi(z):
    db = ReleaseDb('spectroscopy')
    with pytest.raises(dr_deposit.ChecksFailed) as e:
        publish(db, z, fetch=lambda url: '0' * 64)      # a public file does not match its checksum
    assert not e.value.checks['public_files']['ok'] and e.value.checks['bundle_checksums']['ok']
    d = db.deposit()
    assert d['checks_passed'] is False and d['doi'] and not d['deposited_at']
    assert z.count('PUT', r'/api/files/') == 0 and not z.published() and db.release['state'] == 'ready'
    # the server refuses to publish it as it is
    with pytest.raises(Exception, match='did not pass'):
        db.client.rpc('dr_publish', {'p_tag': db.tag, 'p_doi': d['doi'], 'p_rehearsal': True}).execute()
    out = publish(db, z)
    assert out['release']['state'] == 'published' and db.release['doi'] == d['doi'] and len(z.depositions) == 1


def test_the_checks_read_the_bundle(z):
    db = ReleaseDb('imaging-field')
    publish(db, z, stop_after='check')
    d, (data, _sha) = db.deposit(), served_bundle(db)
    assert set(d['checks']) == {'bundle_checksums', 'doi', 'columns_documented', 'public_files', 'mosaic_inputs',
                                'changed_since_previous'}
    assert all(c['ok'] for c in d['checks'].values())
    # a bundle whose date is not the planned one, or whose mosaics list no inputs, fails
    members = dr_deposit.bundle_members(data)
    other = {**d, 'planned_published_at': '2030-01-01T00:00:00+00:00'}
    assert not dr_deposit.bundle_checks(db.release, other, data, fetch=honest_fetch(db))['doi']['ok']
    members['tables/mosaic_inputs.ecsv'] = b'# %ECSV 1.0\ninstrument,tile,filter,pixel_scale,epoch\n'
    assert not dr_deposit._mosaic_inputs_check(members)['ok']
    assert not dr_deposit.bundle_checks(db.release, {**d, 'doi': '10.5072/zenodo.1'}, data,
                                        fetch=honest_fetch(db))['doi']['ok']


def test_a_release_without_a_record_is_not_published():
    db = ReleaseDb('spectroscopy')
    with pytest.raises(Exception, match='no publish record'):
        db.client.rpc('dr_publish', {'p_tag': db.tag}).execute()


# -- rehearsal and real ----------------------------------------------------------
def test_a_sandbox_deposit_is_a_rehearsal_everywhere(z):
    db = ReleaseDb('spectroscopy')
    publish(db, z)
    r = db.release
    assert zn.is_rehearsal_doi(r['doi']) and r['doi_rehearsal'] is True
    members = dr_deposit.bundle_members(served_bundle(db)[0])
    assert json.loads(members['release.json'])['doi_rehearsal'] is True
    assert 'rehearsal DOI, not registered' in members['CITATION.txt'].decode()
    assert 'doi          =' not in members['CITATION.bib'].decode()       # never a citable doi field
    assert 'rehearsal DOI, not registered' in release_citation(r)['text']


def test_a_sandbox_deposit_never_becomes_a_real_release(z):
    db = ReleaseDb('spectroscopy')
    publish(db, z, stop_after='deposit')
    # the real site is asked for a release that is on the sandbox: refused, nothing made there
    with fake_zenodo.FakeZenodo(doi_prefix='10.5281') as real:
        with pytest.raises(dr_deposit.DepositError, match='sandbox'):
            publish(db, real, sandbox=False)
        assert not real.depositions
    # and the server publishes a sandbox deposit only as a rehearsal
    d = db.deposit()
    with pytest.raises(Exception, match='rehearsal'):
        db.client.rpc('dr_publish', {'p_tag': db.tag, 'p_doi': d['doi'], 'p_rehearsal': False}).execute()
    # without the token it is not silently published without a DOI either
    with pytest.raises(dr_deposit.DepositError, match='DOI record in progress'):
        publish(db, None)


def test_a_real_deposit_gets_a_real_doi():
    db = ReleaseDb('spectroscopy')
    with fake_zenodo.FakeZenodo(doi_prefix='10.5281') as real:
        out = publish(db, real, sandbox=False)
        assert out['release']['doi'].startswith('10.5281/') and db.release['doi_rehearsal'] is False
        meta = real.published()[0]['metadata']
        assert meta['title'] == 'CAMPFIRE NIRSpec release v0.1' and 'rehearsal' not in meta['description'].lower()
        cite = release_citation(db.release)['text']
        assert f"doi:{db.release['doi']}" in cite and 'rehearsal' not in cite
    # a sandbox DOI cannot be recorded for a real deposit
    db2 = ReleaseDb('spectroscopy')
    with fake_zenodo.FakeZenodo(doi_prefix='10.5072') as wrong:
        with pytest.raises(dr_deposit.DepositError, match='not a real DOI'):
            publish(db2, wrong, sandbox=False)


def test_publishing_without_a_doi_is_a_recorded_choice():
    db = ReleaseDb('spectroscopy')
    out = publish(db, None)
    assert out['steps'] == ['reserve', 'build', 'check', 'review', 'deposit', 'activate']
    d = db.deposit()
    assert d['provider'] == 'none' and d['checks_passed'] and db.release['state'] == 'published'
    assert db.release['doi'] is None and db.release['published_at'] == d['planned_published_at']
    # a DOI minted elsewhere is in the bundle before the release goes out
    db2 = ReleaseDb('spectroscopy')
    publish(db2, None, doi='10.5281/zenodo.424242')
    members = dr_deposit.bundle_members(served_bundle(db2)[0])
    assert json.loads(members['release.json'])['doi'] == '10.5281/zenodo.424242' == db2.release['doi']


# -- versions ------------------------------------------------------------------
def test_the_next_version_of_a_collection_joins_its_series(z):
    first = ReleaseDb('spectroscopy')
    publish(first, z)
    second = ReleaseDb('spectroscopy', tag='nirspec-v0.2', version='v0.2')
    second.share_series_with(first)
    z.fail('POST', r'/actions/newversion$', mode='lost')      # the new version is made, the answer is lost
    with pytest.raises(Exception):
        publish(second, z)
    publish(second, z)
    assert len(z.depositions) == 2 and len(z.published()) == 2
    a, b = sorted(z.published(), key=lambda d: d['id'])
    assert a['conceptrecid'] == b['conceptrecid'] and a['doi'] != b['doi']
    assert second.release['concept_doi'] == first.release['concept_doi'] and second.release['doi'] == b['doi']
    # the new version holds the new release's files, not the previous version's
    assert f'campfire-{second.tag}.tar.gz' in b['files'] and f'campfire-{first.tag}.tar.gz' not in b['files']
    assert b['metadata']['version'] == 'v0.2'
    series = second.series('spectroscopy', True)
    assert series['latest_tag'] == 'nirspec-v0.2' and series['latest_record_id'] == str(b['id'])


def test_a_collection_is_deposited_one_release_at_a_time(z):
    """A release reserved while an earlier one of its collection is still a
    draft would start a second series: it waits for the first."""
    first = ReleaseDb('spectroscopy')
    publish(first, z, stop_after='check')
    second = ReleaseDb('spectroscopy', tag='nirspec-v0.2', version='v0.2')
    second.share_series_with(first)
    with pytest.raises(Exception, match='in the middle of the publication of nirspec-v0.1'):
        publish(second, z)
    assert len(z.depositions) == 1 and second.deposit() is None
    publish(first, z)
    publish(second, z)
    a, b = sorted(z.published(), key=lambda d: d['id'])
    assert a['conceptrecid'] == b['conceptrecid'] and len(z.depositions) == 2


# -- after the deposit -----------------------------------------------------------
def test_the_deposited_bundle_is_not_replaced(z):
    db = ReleaseDb('spectroscopy')
    publish(db, z)
    _data, sha = served_bundle(db)
    db.release['page_md'] += '\n\nAn erratum added after publication.\n'
    out = dr_bundle.build_bundle(db.client, db.s3, 'data', db.tag)
    assert out.get('kept_deposited') and out['sha256'] == sha and db.release['bundle']['sha256'] == sha
    with pytest.raises(Exception, match='not replaced'):
        db.client.rpc('dr_bundle_set', {'p_tag': db.tag, 'p_bundle': {'storage_key': 'x', 'sha256': 'sha256:' + '1' * 64,
                                                                      'size_bytes': 1}}).execute()
    # the DOI of a deposited release is its record's
    with pytest.raises(Exception, match="its record's"):
        dr_deposit.set_doi(db.client, db.tag, '10.5281/zenodo.1')


def test_an_unpublished_record_is_discarded_with_its_draft_and_a_published_one_never(z):
    db = ReleaseDb('spectroscopy')
    publish(db, z, stop_after='check')
    out = dr_deposit.discard(db.client, db.tag, zenodo=client_of(z))
    assert out['discarded'] and out['draft_discarded'] and not z.depositions and db.release['doi'] is None
    publish(db, z)
    with pytest.raises(Exception, match='never discarded'):
        dr_deposit.discard(db.client, db.tag, zenodo=client_of(z))


def test_a_record_published_behind_a_lost_answer_is_not_given_up(z):
    """Zenodo published the record and the answer never arrived: this database does not know it is
    public. Giving the record up would forget its DOI, and the next publication would make a second."""
    db = ReleaseDb('spectroscopy')
    z.fail('POST', r'/actions/publish$', mode='lost')      # it is published; the answer is lost
    with pytest.raises(Exception):
        publish(db, z)
    d = db.deposit()
    assert z.published() and not d['record_published_at'] and db.release['state'] == 'ready'
    with pytest.raises(dr_deposit.DepositError, match='is published on Zenodo'):
        dr_deposit.discard(db.client, db.tag, zenodo=client_of(z))
    assert db.deposit()['doi'] == d['doi'] and db.release['doi'] == d['doi']      # nothing was forgotten
    out = publish(db, z)                                     # and the publication goes on from it, with the same DOI
    assert out['release']['state'] == 'published' and out['release']['doi'] == d['doi'] and len(z.published()) == 1


# -- the umbrella record ---------------------------------------------------------
def test_the_umbrella_record_is_made_once(z):
    db = ReleaseDb('spectroscopy')
    z.fail('POST', r'/actions/publish$', mode='lost')
    with pytest.raises(Exception):
        dr_deposit.create_umbrella(db.client, client_of(z))
    series = dr_deposit.create_umbrella(db.client, client_of(z))
    again = dr_deposit.create_umbrella(db.client, client_of(z))
    assert len(z.depositions) == 1 and len(z.published()) == 1 and series['concept_doi'] == again['concept_doi']
    record = z.published()[0]
    assert record['metadata']['title'] == '[REHEARSAL] CAMPFIRE data releases' and 'README.md' in record['files']
    assert series['concept_doi'] == record['conceptdoi']
    # the next release names it
    publish(db, z)
    release_record = max(z.published(), key=lambda d: d['id'])
    assert {'identifier': series['concept_doi'], 'relation': 'isPartOf', 'scheme': 'doi'} in \
        release_record['metadata']['related_identifiers']


# -- authors, proposed -----------------------------------------------------------
def test_authors_are_proposed_from_deployers_and_inspectors_and_never_set():
    db = ReleaseDb('spectroscopy')
    db.release['authors'] = [{'name': 'Akins, Hollis'}]
    db.client.tables['dr_objects'] = [{'tag': db.tag, 'id': i, 'last_inspected_by': n}
                               for i, n in enumerate(['Casey, Caitlin', 'Casey, Caitlin', 'akins, hollis', None,
                                                      'Franco, Max'])]
    proposed = dr_deposit.suggest_authors(db.client, db.release)
    assert [a['name'] for a in proposed] == ['Akins, Hollis', 'Casey, Caitlin', 'Franco, Max']
    assert proposed[1]['why'] == 'inspected 2 objects' and proposed[2]['why'] == 'inspected 1 object'
    assert db.release['authors'] == [{'name': 'Akins, Hollis'}] and not db.client.rpcs


# -- the client -------------------------------------------------------------------
def test_the_token_is_read_from_the_environment_and_never_shown(z, monkeypatch):
    monkeypatch.delenv(zn.TOKEN_ENV, raising=False)
    monkeypatch.delenv(zn.API_ENV, raising=False)
    with pytest.raises(zn.ZenodoConfigError, match=zn.TOKEN_ENV):
        zn.Zenodo.from_env(sandbox=True)
    monkeypatch.setenv(zn.TOKEN_ENV, TOKEN)
    assert zn.Zenodo.from_env(sandbox=True).api == zn.SANDBOX_API
    assert zn.Zenodo.from_env(sandbox=False).api == zn.REAL_API
    monkeypatch.setenv(zn.SANDBOX_ENV, '1')
    assert zn.Zenodo.from_env().sandbox is True
    # a test server stands in for the sandbox only
    monkeypatch.setenv(zn.API_ENV, z.api)
    with pytest.raises(zn.ZenodoConfigError, match='test server'):
        zn.Zenodo.from_env(sandbox=False)
    client = zn.Zenodo.from_env(sandbox=True)
    assert client.api == z.api and TOKEN not in repr(client)
    z.fail('GET', r'/deposit/depositions/\d+$')
    dep = client.create_draft('x')
    with pytest.raises(zn.ZenodoError) as e:
        client.get(dep['id'])
    assert TOKEN not in str(e.value) and e.value.status == 500
    with pytest.raises(zn.ZenodoNotFound):
        client.get(999999)
    # an answer that is an error says what Zenodo said
    with pytest.raises(zn.ZenodoError, match='Missing data for required field'):
        client.publish(dep['id'])


def test_a_sandbox_draft_reports_the_doi_it_will_be_published_under():
    """The sandbox reserves 10.5281/zenodo.<id> on a draft and publishes
    10.5072/zenodo.<id> (seen on sandbox.zenodo.org, 2026-12)."""
    from campfire import zenodo as zn
    draft = {'id': 656035, 'submitted': False, 'links': {'html': 'https://sandbox.zenodo.org/deposit/656035'},
             'metadata': {'prereserve_doi': {'doi': '10.5281/zenodo.656035', 'recid': 656035}}}
    assert zn.reserved_doi(draft) == '10.5072/zenodo.656035'
    # the real site's draft keeps its prefix
    real = {**draft, 'links': {'html': 'https://zenodo.org/deposit/656035'}}
    assert zn.reserved_doi(real) == '10.5281/zenodo.656035'
    # a published record is known by the DOI it has, whatever it reserved
    done = {**draft, 'submitted': True, 'doi': '10.5072/zenodo.656035'}
    assert zn.reserved_doi(done) == '10.5072/zenodo.656035'


def test_a_published_record_joins_its_community_by_an_accepted_request():
    """Zenodo opens an inclusion request for a record whose metadata names a
    community (seen on the sandbox); the owner's account accepts it."""
    with fake_zenodo.FakeZenodo() as server:
        client = zn.Zenodo(TOKEN, sandbox=True, api=server.api)
        dep = client.create_draft('a record')
        rid = zn.deposition_id(dep)
        client.upload(dep['links']['bucket'], 'README.md', b'x')
        client.set_metadata(rid, {'title': 'a record', 'upload_type': 'dataset', 'description': 'd',
                                  'creators': [{'name': 'A'}], 'communities': [{'identifier': 'campfire'}]})
        client.publish(rid)
        # named in the metadata, yet not a member: a request waits
        assert server.depositions[int(rid)].get('joined', []) == []
        assert client.ensure_in_community(rid, 'campfire') == 'accepted'
        assert server.depositions[int(rid)]['joined'] == ['campfire']
        assert client.ensure_in_community(rid, 'campfire') == 'member'      # again: nothing to do
        # a community the metadata did not name: the request is made, then accepted
        assert client.ensure_in_community(rid, 'other') == 'accepted'


def test_the_public_files_are_fetched_as_a_signed_in_reader(monkeypatch):
    """A release's data needs an account, so the publish checks fetch a
    public file as a signed-in reader: its address (the download host)
    redirects to the portal's file route, which takes the bearer, and then to
    the object store. The credential goes to the portal only."""
    from unittest.mock import patch
    body = b'release bytes'
    sent = []

    class R:
        def __init__(self, status, location=None, content=b''):
            self.status_code = status
            self.headers = {'Location': location} if location else {}
            self._content = content

        def iter_content(self, n):
            yield self._content

        def close(self):
            pass

    def plain_get(url, **kw):
        assert kw.get('allow_redirects') is False and 'headers' not in kw
        sent.append(('plain', url))
        if url.startswith('https://download.example/public/'):
            return R(302, location='https://portal.example/api/dr/file/public/ab/x.fits')
        if url.startswith('https://osn.example/'):
            return R(200, content=body)
        return R(404)

    class Session:
        base_url = 'https://portal.example/api/v1'

        def get(self, url, **kw):
            assert kw.get('allow_redirects') is False
            sent.append(('bearer', url))
            return R(302, location='https://osn.example/data/public/ab/x.fits?sig=1')

    with patch('requests.get', side_effect=plain_get):
        got = dr_deposit.signed_in_fetch(Session())('https://download.example/public/ab/x.fits')
    assert got == hashlib.sha256(body).hexdigest()
    assert sent == [('plain', 'https://download.example/public/ab/x.fits'),
                    ('bearer', 'https://portal.example/api/dr/file/public/ab/x.fits'),
                    ('plain', 'https://osn.example/data/public/ab/x.fits?sig=1')]
    # a login through the portal's other name: the redirect to the primary
    # name still gets the bearer; an unrelated portal host does not
    assert 'campfire-jwst.org' in dr_deposit.PORTAL_HOSTS

    def alias_get(url, **kw):
        sent.append(('plain', url))
        if url.startswith('https://download.example/'):
            return R(302, location='https://campfire-jwst.org/api/dr/file/public/ab/x.fits')
        if url.startswith('https://osn.example/'):
            return R(200, content=body)
        return R(401)

    for base, who in (('https://campfire.hollisakins.com/api/v1', 'bearer'), ('https://portal.example/api/v1', 'plain')):
        Session.base_url = base
        sent.clear()
        with patch('requests.get', side_effect=alias_get):
            if who == 'bearer':
                assert dr_deposit.signed_in_fetch(Session())('https://download.example/public/ab/x.fits') == hashlib.sha256(body).hexdigest()
            else:
                with pytest.raises(RuntimeError, match='HTTP 401'):
                    dr_deposit.signed_in_fetch(Session())('https://download.example/public/ab/x.fits')
        assert sent[1] == (who, 'https://campfire-jwst.org/api/dr/file/public/ab/x.fits')
    Session.base_url = 'https://portal.example/api/v1'
    # a 401 is the check's failure, named
    with patch('requests.get', side_effect=lambda url, **kw: R(401)):
        with pytest.raises(RuntimeError, match='HTTP 401'):
            dr_deposit.signed_in_fetch(Session())('https://download.example/public/ab/x.fits')
