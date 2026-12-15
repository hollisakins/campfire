"""``campfire cite`` / ``Campfire.cite()`` (P5-3, design §4.5)."""
from __future__ import annotations

import json
from unittest.mock import patch

from click.testing import CliRunner

import campfire.cli as main_cli
from campfire import Campfire
from campfire.cite import LIVE_SENTENCE, cite_sentence, reader_programs, roster, versions_from_store, write_readme

from .release_tree import TAG as PULLED_TAG

TAG = 'DR2026.1'
ROSTER = {
    'pub': {'is_public': True, 'spectra': 2, 'cfpipe_versions': ['0.7.0'], 'crds_contexts': ['jwst_1535.pmap']},
    'ember': {'is_public': False, 'spectra': 1, 'cfpipe_versions': ['0.7.0'], 'crds_contexts': ['jwst_1535.pmap']},
    'zenith': {'is_public': False, 'spectra': 1, 'cfpipe_versions': ['0.7.1'], 'crds_contexts': ['jwst_1535.pmap']},
}


def release(*held, doi='10.5281/zenodo.1', with_roster=True):
    files = [{'stream': s, 'scope': p} for p in held for s in ('objects', 'spectra', 'manifest')]
    files.append({'stream': 'manifest', 'scope': 'nircam/uds'})
    rec = {'tag': TAG, 'state': 'published', 'doi': doi, 'counts': {'spectra': 4}, 'files': files,
           'frozen_at': '2026-10-01T00:00:00Z', 'published_at': '2026-10-05T00:00:00Z'}
    if with_roster:   # what the routes answer this reader: public programs + their own
        rec['programs'] = {k: v for k, v in ROSTER.items() if v['is_public'] or k in held}
    return rec


def test_the_reader_s_programs_are_the_spectra_stream_s_scopes():
    assert reader_programs(release('pub', 'ember')) == ['ember', 'pub']
    assert roster(release('ember'))['ember']['is_public'] is False and 'ember' not in roster(release())
    assert roster({'tag': TAG}) == {}


def test_public_programs_are_cited_through_the_doi_alone():
    assert cite_sentence(release('pub')) == 'CAMPFIRE DR2026.1 (October 2026). doi:10.5281/zenodo.1'
    assert cite_sentence(release('pub', 'ember'), ['pub']) == 'CAMPFIRE DR2026.1 (October 2026). doi:10.5281/zenodo.1'


def test_proprietary_programs_are_described_with_their_pipeline_versions():
    assert cite_sentence(release('pub', 'ember')) == (
        'CAMPFIRE DR2026.1 (October 2026). doi:10.5281/zenodo.1\nAdditional proprietary data included: ember (cfpipe 0.7.0, CRDS context jwst_1535.pmap).')
    assert cite_sentence(release('pub', 'ember', 'zenith')) == (
        'CAMPFIRE DR2026.1 (October 2026). doi:10.5281/zenodo.1\nAdditional proprietary data included: ember and zenith (cfpipe 0.7.0 and 0.7.1, CRDS context jwst_1535.pmap).')
    # a proprietary program's snapshot is named by the program and the release's version
    named = release('pub', 'ember')
    named.update(scope='nirspec', version_label='v1.0', authors=[{'name': 'Ada Lovelace'}, {'name': 'Grace Hopper'}])
    named['programs']['ember'] = {**named['programs']['ember'], 'name': 'EMBER'}
    assert cite_sentence(named) == (
        'Ada Lovelace, Grace Hopper (October 2026). CAMPFIRE NIRSpec release v1.0. doi:10.5281/zenodo.1\n'
        'Additional proprietary data included: EMBER v1.0 (cfpipe 0.7.0, CRDS context jwst_1535.pmap).')
    # the public file stands for every public program of the roster
    held = release('ember')
    held['files'].append({'stream': 'spectra', 'scope': 'public'})
    held['programs'] = dict(ROSTER)
    assert reader_programs(held) == ['ember', 'pub']


def test_a_selection_is_intersected_with_what_the_reader_holds():
    # zenith is not held: it cannot be cited through this reader's copy
    assert cite_sentence(release('pub', 'ember'), ['zenith', 'ember']).endswith('Additional proprietary data included: ember (cfpipe 0.7.0, CRDS context jwst_1535.pmap).')
    # no files list (the record alone): the selection stands
    bare = {'tag': TAG, 'doi': 'd', 'programs': ROSTER}
    assert 'Additional proprietary data included: ember and zenith' in cite_sentence(bare, ['ember', 'zenith'])


def test_the_store_s_versions_win_over_the_roster_s():
    asked = []
    s = cite_sentence(release('pub', 'ember'), versions_of=lambda progs: (asked.append(progs), {'cfpipe_versions': ['0.7.2'], 'crds_contexts': []})[1])
    assert asked == [['ember']]      # the described programs only, never the public ones
    assert s == 'CAMPFIRE DR2026.1 (October 2026). doi:10.5281/zenodo.1\nAdditional proprietary data included: ember (cfpipe 0.7.2).'


def test_without_a_doi_or_a_roster():
    assert cite_sentence({'tag': 'DR-x'}) == 'CAMPFIRE DR-x (n.d.). https://campfire-jwst.org/releases/DR-x'
    # a record without a roster: nothing to describe, the DOI stands
    assert cite_sentence(release('pub', 'ember', with_roster=False)) == 'CAMPFIRE DR2026.1 (October 2026). doi:10.5281/zenodo.1'


AUTHORS = [{'name': 'Ada Lovelace'}, {'name': 'Grace Hopper'}]
PULLED = 'Ada Lovelace, Grace Hopper (December 2026). CAMPFIRE NIRSpec release v0.1. doi:10.5281/zenodo.42'


def _pulled(tmp_path):
    """A release pulled into tmp_path (its public tables; the route names its authors)."""
    from .release_tree import FakeServer, pull
    pull(tmp_path, FakeServer(authors=AUTHORS))
    return tmp_path / 'dr' / PULLED_TAG


def test_versions_from_store_and_the_readme(tmp_path):
    from campfire.dr_store import open_store
    root = _pulled(tmp_path)
    store = open_store(root)
    assert versions_from_store(store, ['go_1871']) == {'cfpipe_versions': ['0.6.1.dev12+g46e8959'],
                                                       'crds_contexts': ['jwst_1481.pmap']}
    assert versions_from_store(store, []) == {'cfpipe_versions': [], 'crds_contexts': []}
    store.close()
    # the README of a record holding a proprietary program describes it
    rel = release('pub', 'ember')
    rel['counts_loaded'] = {'spectra': 2}
    rel['loaded_at'] = '2026-10-29T10:00:00Z'
    path = write_readme(root, rel, versions_of=lambda progs: {'cfpipe_versions': ['0.7.3'], 'crds_contexts': ['jwst_1535.pmap']})
    text = path.read_text()
    assert text.startswith('# CAMPFIRE DR2026.1')
    assert 'Additional proprietary data included: ember (cfpipe 0.7.3' in text
    assert 'Programs held in this copy: ember, pub.' in text
    assert 'public, on the DOI record: pub; proprietary, described in the sentence: ember.' in text
    assert 'Campfire(dr=\'DR2026.1\')' in text and '2 spectra' in text


def test_a_pulled_release_holds_the_programs_of_its_tables():
    held = {'tag': TAG, 'held_programs': ['pub'], 'files': [{'stream': 'spectra', 'scope': 'ember'}],
            'programs': ROSTER}
    assert reader_programs(held) == ['pub']
    # a proprietary program it does not hold is never described
    assert cite_sentence(held) == cite_sentence(held, ['ember']) == release_citation_text(held)


def release_citation_text(rec):
    from campfire.cite import release_citation
    return release_citation(rec)['text']


def test_a_release_client_cites_from_its_store_with_authors_offline(tmp_path):
    _pulled(tmp_path)
    with patch('requests.Session.request', side_effect=AssertionError('network')):
        cf = Campfire(dr=PULLED_TAG, data_dir=tmp_path)
        assert cf.cite() == PULLED
        assert cf.cite(['ceers']) == PULLED
    live = Campfire.__new__(Campfire)
    assert live.cite() == LIVE_SENTENCE


def test_cite_command_reads_the_pulled_release(tmp_path, monkeypatch):
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    _pulled(tmp_path)
    runner = CliRunner()
    with patch('requests.Session.request', side_effect=AssertionError('network')):
        res = runner.invoke(main_cli.cli, ['cite', PULLED_TAG])
        assert res.exit_code == 0, res.output
        assert res.output.strip() == PULLED
        res = runner.invoke(main_cli.cli, ['cite', PULLED_TAG, '--obs', 'ceers2'])
        assert res.exit_code == 0 and res.output.strip() == PULLED
        res = runner.invoke(main_cli.cli, ['cite', PULLED_TAG, '--obs', 'nope'])
        assert res.exit_code == 1 and 'not in release' in res.output
        res = runner.invoke(main_cli.cli, ['cite', PULLED_TAG, '--program', 'ceers', '--json'])
        assert res.exit_code == 0 and json.loads(res.output)['programs'] == ['ceers']
        assert json.loads(res.output)['sentence'] == PULLED


def test_cite_command_asks_the_server_when_the_release_is_not_pulled(tmp_path, monkeypatch):
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))

    class Api:
        def __init__(self, *a, **k):
            pass

        def release_files(self, tag):
            assert tag == TAG
            return release('pub', 'ember')

    with patch('campfire.cli.APISession'), patch('campfire.cli.APIClient', Api):
        res = CliRunner().invoke(main_cli.cli, ['cite', TAG])
        assert res.exit_code == 0, res.output
        assert 'Additional proprietary data included: ember (cfpipe 0.7.0' in res.output
        res = CliRunner().invoke(main_cli.cli, ['cite', TAG, '--obs', 'obs_e'])
        assert res.exit_code == 2 and '--obs needs the pulled release' in res.output


def test_a_release_is_cited_by_its_scope_and_version_never_a_bare_version():
    from campfire.cite import cite_name, cite_sentence
    nirspec = {'tag': 'nirspec-v1.0', 'scope': 'nirspec', 'version_label': 'v1.0', 'doi': '10.1/x'}
    field = {'tag': 'goods-n-v1.3', 'scope': 'imaging', 'field': 'goods-n', 'version_label': 'v1.3'}
    assert cite_name(nirspec) == 'NIRSpec release v1.0'
    assert cite_name(field) == 'GOODS-N imaging release v1.3'
    assert cite_sentence(nirspec) == 'CAMPFIRE NIRSpec release v1.0 (n.d.). doi:10.1/x'
    assert cite_sentence(field) == 'CAMPFIRE GOODS-N imaging release v1.3 (n.d.). https://campfire-jwst.org/releases/goods-n-v1.3'
    # a release that predates the labels keeps its tag
    assert cite_name({'tag': 'DR2026.1', 'scope': 'nirspec'}) == 'DR2026.1'
