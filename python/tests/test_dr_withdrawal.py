"""A withdrawn release's DOI record, dated errata and the retirement
guideline (stage 8.3), against the in-process stand-in for Zenodo
(``scripts/dr_rehearsal/fake_zenodo.py``) and a release held in memory
(``deposit_fakes.ReleaseDb``).

What is held here: withdrawing a release marks its published DOI record
(title and a notice with the date, the reason and the replacement) without
writing the marking into the saved words, so an edit afterwards keeps it;
the marking is recorded, so a run that stopped half way (the record left
open for editing) is finished by running again, and a run without the token
withdraws in the database and says how to finish; publishing the release
again takes the marking off; a record is never deleted. Errata and the
retirement guideline go through their RPCs, and the guideline only warns.
"""
import json

import pytest
from click.testing import CliRunner

from campfire import cli as main_cli
from campfire import dr, dr_deposit
from campfire import dr_record as rec
from campfire import zenodo as zn

from .deposit_fakes import ReleaseDb
from .fakes import FakePostgrest
from .test_dr_deposit import TOKEN, client_of, fake_zenodo, honest_fetch


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    monkeypatch.setattr('campfire.transient._sleep', lambda s: None)


@pytest.fixture
def z():
    with fake_zenodo.FakeZenodo() as server:
        yield server


def published(z, model='imaging-field'):
    db = ReleaseDb(model)
    dr_deposit.run_publish(db.client, db.s3, 'data', db.tag, zenodo=client_of(z), fetch=honest_fetch(db), review=False)
    assert db.release['state'] == 'published' and len(z.published()) == 1
    return db


def add_release(db, tag, **row):
    """Another release of the same database (a replacement)."""
    db.tables['dr_releases'].append({'tag': tag, 'state': 'published', 'scope': db.release['scope'],
                                     'field': db.release.get('field'), 'version_label': 'v9', **row})


def record_of(z):
    return z.published()[0]


# -- marking the record -------------------------------------------------------------
def test_a_withdrawn_release_marks_its_record_and_keeps_the_words(z):
    db = published(z)
    saved = json.loads(json.dumps(db.deposit()['record_metadata']))
    files, doi = dict(record_of(z)['files']), record_of(z)['doi']
    add_release(db, 'a2744-v9', doi='10.5281/zenodo.999', doi_rehearsal=False)
    dr.withdraw_release(db.client, db.tag, 'Astrometry <off> by 0.3"', affects='F444W mosaics', replaced_by='a2744-v9')
    out = dr_deposit.mark_withdrawal(db.client, client_of(z), db.tag)
    assert out['marked']
    meta = record_of(z)['metadata']
    # a rehearsal record keeps its rehearsal marking, and says it was withdrawn
    assert meta['title'] == '[REHEARSAL] [WITHDRAWN] ' + saved['title']
    notice = meta['description'].split(rec.REHEARSAL_NOTICE)[0]
    assert notice.startswith('<p><strong>This release was withdrawn on ')
    when = db.release['withdrawn_at'][:10]
    assert when in notice and 'Astrometry &lt;off&gt; by 0.3&quot;' in notice      # escaped, never raw HTML
    assert 'https://doi.org/10.5281/zenodo.999' in notice
    # the record keeps its files and DOI; the saved words carry no marking
    assert record_of(z)['files'] == files and record_of(z)['doi'] == doi and record_of(z)['state'] == 'done'
    assert db.deposit()['record_metadata'] == saved and db.deposit()['withdrawal_marked_at']
    assert len(z.depositions) == 1
    # marked already: nothing is sent again
    edits = z.count('POST', r'/actions/edit$')
    assert dr_deposit.mark_withdrawal(db.client, client_of(z), db.tag)['unchanged']
    assert z.count('POST', r'/actions/edit$') == edits


def test_an_edit_after_the_withdrawal_keeps_the_marking(z, tmp_path):
    db = published(z)
    dr.withdraw_release(db.client, db.tag, 'Wrong zero point')
    dr_deposit.mark_withdrawal(db.client, client_of(z), db.tag)
    folder = tmp_path / 'u'
    dr_deposit.update_record(db.client, client_of(z), db.tag, folder)
    # the fixed values say it is withdrawn; the editable words do not
    doc = json.loads((folder / 'record.json').read_text())
    assert doc['fixed']['withdrawn']['reason'] == 'Wrong zero point'
    assert '[WITHDRAWN]' not in doc['editable']['title']
    (folder / 'description.md').write_text('A corrected description.\n')
    assert dr_deposit.update_record(db.client, client_of(z), db.tag, folder)['updated']
    meta = record_of(z)['metadata']
    assert meta['title'].startswith('[REHEARSAL] [WITHDRAWN] ')
    assert meta['description'].startswith('<p><strong>This release was withdrawn on ')
    assert meta['description'].endswith('<p>A corrected description.</p>')
    assert db.deposit()['withdrawal_marked_at']


def test_a_marking_that_stopped_half_way_is_finished(z):
    db = published(z)
    dr.withdraw_release(db.client, db.tag, 'Wrong zero point')
    z.fail('PUT', r'/deposit/depositions/\d+$', mode='error')        # opened for editing, the metadata refused
    with pytest.raises(zn.ZenodoError):
        dr_deposit.mark_withdrawal(db.client, client_of(z), db.tag)
    # the intent was recorded before anything was sent: the record may be marked, and is not confirmed
    d = db.deposit()
    assert record_of(z)['state'] == 'inprogress' and d['withdrawal_marked_at'] and d['withdrawal_sent']['confirmed'] is False
    assert dr_deposit.withdrawal_pending(db.client, db.release, d) == 'mark'
    assert dr_deposit.mark_withdrawal(db.client, client_of(z), db.tag)['marked']
    assert record_of(z)['state'] == 'done' and '[WITHDRAWN]' in record_of(z)['metadata']['title']
    assert db.deposit()['withdrawal_marked_at'] and len(z.depositions) == 1
    assert 'confirmed' not in db.deposit()['withdrawal_sent']
    assert dr_deposit.withdrawal_pending(db.client, db.release, db.deposit()) is None


def test_a_marking_whose_answer_was_lost_is_sent_again_never_a_second_record(z):
    db = published(z, 'spectroscopy')
    dr.withdraw_release(db.client, db.tag, 'Wrong redshifts')
    z.fail('POST', r'/actions/publish$', mode='lost')
    with pytest.raises(Exception):
        dr_deposit.mark_withdrawal(db.client, client_of(z), db.tag)
    assert db.deposit()['withdrawal_sent']['confirmed'] is False      # sent, the answer lost: not taken for done
    assert dr_deposit.mark_withdrawal(db.client, client_of(z), db.tag)['marked']
    assert len(z.depositions) == 1 and '[WITHDRAWN]' in record_of(z)['metadata']['title']


def test_a_marking_that_reached_zenodo_and_not_this_database_is_taken_off_by_a_later_publish(z):
    """The record is marked on Zenodo and the run stops before saying so here. If the release is then
    published again, the record must not stay [WITHDRAWN]: the intent recorded before the send is enough."""
    db = published(z)
    dr.withdraw_release(db.client, db.tag, 'Withdrawn by mistake')
    real = dr_deposit.record
    calls = []

    def stops_after_the_send(client, tag, **patch):
        calls.append(patch)
        if patch.get('step') == 'withdrawal_marked' and 'confirmed' not in (patch.get('withdrawal') or {}):
            raise ConnectionError('the run stopped here')
        return real(client, tag, **patch)
    dr_deposit.record = stops_after_the_send
    try:
        with pytest.raises(ConnectionError):
            dr_deposit.mark_withdrawal(db.client, client_of(z), db.tag)
    finally:
        dr_deposit.record = real
    assert '[WITHDRAWN]' in record_of(z)['metadata']['title'] and db.deposit()['withdrawal_marked_at']
    dr.publish_release(db.client, db.tag)
    assert dr_deposit.withdrawal_pending(db.client, db.release, db.deposit()) == 'unmark'
    assert dr_deposit.mark_withdrawal(db.client, client_of(z), db.tag)['unmarked']
    assert '[WITHDRAWN]' not in record_of(z)['metadata']['title'] and not db.deposit()['withdrawal_marked_at']


def test_publishing_again_takes_the_marking_off(z):
    db = published(z)
    title = record_of(z)['metadata']['title']
    dr.withdraw_release(db.client, db.tag, 'Wrong zero point')
    dr_deposit.mark_withdrawal(db.client, client_of(z), db.tag)
    dr.publish_release(db.client, db.tag)
    assert db.release['withdrawn_reason'] is None and db.release['replaced_by'] is None
    assert dr_deposit.mark_withdrawal(db.client, client_of(z), db.tag)['unmarked']
    meta = record_of(z)['metadata']
    assert meta['title'] == title and meta['title'].startswith('[REHEARSAL] ')      # the rehearsal marking stays
    assert 'withdrawn' not in meta['description'] and meta['description'].startswith(rec.REHEARSAL_NOTICE)
    assert db.deposit()['withdrawal_marked_at'] is None and len(z.depositions) == 1


def test_a_replacement_without_a_registered_doi_is_named_by_its_page(z):
    db = published(z)
    add_release(db, 'a2744-v9', doi='10.5072/zenodo.5', doi_rehearsal=True)
    dr.withdraw_release(db.client, db.tag, 'Wrong zero point', replaced_by='a2744-v9')
    w = rec.withdrawal_facts(db.client, db.release)
    assert w['replacement'] == 'https://campfire-jwst.org/releases/a2744-v9' and w['reason'] == 'Wrong zero point'
    assert rec.withdrawal_facts(db.client, {'tag': 'a2744-v9'}) is None      # not withdrawn: nothing to state
    # a replacement that is not out yet is not named: the public record never points at a page readers cannot open
    next(r for r in db.tables['dr_releases'] if r['tag'] == 'a2744-v9')['state'] = 'ready'
    assert rec.withdrawal_facts(db.client, db.release)['replacement'] is None


def test_a_release_without_a_record_has_nothing_to_mark(z):
    db = ReleaseDb('imaging-field')
    dr_deposit.run_publish(db.client, db.s3, 'data', db.tag, zenodo=None, fetch=honest_fetch(db), review=False)
    dr.withdraw_release(db.client, db.tag, 'x')
    assert dr_deposit.mark_withdrawal(db.client, client_of(z), db.tag) == {'no_record': True}


# -- the command ----------------------------------------------------------------------
def _cli(db, monkeypatch, *args, input=None):
    monkeypatch.setattr(main_cli, '_dr_client', lambda local, what: ({}, db.client))
    return CliRunner().invoke(main_cli.cli, ['dr', *args], input=input)


def test_withdraw_without_the_token_withdraws_and_says_how_to_finish(z, monkeypatch):
    db = published(z)
    monkeypatch.delenv(zn.TOKEN_ENV, raising=False)
    res = _cli(db, monkeypatch, 'withdraw', db.tag, '--reason', 'Wrong zero point', '--affects', 'F444W', '--yes')
    assert res.exit_code == 1, res.output
    assert db.release['state'] == 'withdrawn' and db.release['withdrawn_affects'] == 'F444W'
    assert 'not marked withdrawn yet' in res.output and 'CAMPFIRE_ZENODO_TOKEN' in res.output
    assert f'`campfire dr deposit sync {db.tag}`' in res.output      # a command safe to run as printed: no reason in it
    assert '[WITHDRAWN]' not in record_of(z)['metadata']['title']
    # the status says so too
    res = _cli(db, monkeypatch, 'deposit', 'status', db.tag)
    assert 'record not marked withdrawn yet' in res.output
    # with the token, the same command finishes it, with no second question
    monkeypatch.setenv(zn.TOKEN_ENV, TOKEN)
    monkeypatch.setenv(zn.API_ENV, z.api)
    res = _cli(db, monkeypatch, 'withdraw', db.tag, '--reason', 'Wrong zero point')
    assert res.exit_code == 0, res.output
    assert 'is marked withdrawn' in res.output and '[WITHDRAWN]' in record_of(z)['metadata']['title']
    assert TOKEN not in res.output
    res = _cli(db, monkeypatch, 'deposit', 'status', db.tag)
    assert '✓ record marked withdrawn' in res.output
    # run again unchanged: nothing is sent; with another reason: the record is sent again
    edits = z.count('POST', r'/actions/edit$')
    assert _cli(db, monkeypatch, 'withdraw', db.tag, '--reason', 'Wrong zero point').exit_code == 0
    assert z.count('POST', r'/actions/edit$') == edits
    assert _cli(db, monkeypatch, 'withdraw', db.tag, '--reason', 'Wrong zero point in F444W').exit_code == 0
    assert z.count('POST', r'/actions/edit$') == edits + 1
    assert 'Wrong zero point in F444W' in record_of(z)['metadata']['description']
    # a correction whose record update did not go through (no token) is still sent by the next run:
    # the marking was taken back with the correction, so the retry cannot pass for done
    monkeypatch.delenv(zn.TOKEN_ENV)
    res = _cli(db, monkeypatch, 'withdraw', db.tag, '--reason', 'Wrong zero point in F444W and F356W')
    assert res.exit_code == 1 and 'not marked withdrawn yet' in res.output
    # the record still carries its marking, with the old words: both facts are kept
    assert 'and F356W' not in record_of(z)['metadata']['description'] and db.deposit()['withdrawal_marked_at']
    assert db.deposit()['withdrawal_sent']['reason'] == 'Wrong zero point in F444W'
    res = _cli(db, monkeypatch, 'deposit', 'status', db.tag)
    assert 'record marked withdrawn' in res.output and 'out of date' in res.output
    monkeypatch.setenv(zn.TOKEN_ENV, TOKEN)
    res = _cli(db, monkeypatch, 'withdraw', db.tag, '--reason', 'Wrong zero point in F444W and F356W')
    assert res.exit_code == 0, res.output
    assert 'and F356W' in record_of(z)['metadata']['description'] and db.deposit()['withdrawal_marked_at']
    assert db.deposit()['withdrawal_sent']['reason'] == 'Wrong zero point in F444W and F356W'
    assert 'out of date' not in _cli(db, monkeypatch, 'deposit', 'status', db.tag).output


def test_a_correction_that_did_not_reach_zenodo_does_not_hide_the_marking_from_a_later_publish(z, monkeypatch):
    """Withdrawn and marked; the reason corrected with no token; then published again. The record still
    says [WITHDRAWN] on Zenodo, so the publication must take it off, and the status must say so until it has."""
    db = published(z)
    monkeypatch.setenv(zn.TOKEN_ENV, TOKEN)
    monkeypatch.setenv(zn.API_ENV, z.api)
    assert _cli(db, monkeypatch, 'withdraw', db.tag, '--reason', 'First words', '--yes').exit_code == 0
    monkeypatch.delenv(zn.TOKEN_ENV)
    assert _cli(db, monkeypatch, 'withdraw', db.tag, '--reason', 'Corrected words').exit_code == 1
    res = _cli(db, monkeypatch, 'publish', db.tag, '--yes')
    assert res.exit_code == 1 and db.release['state'] == 'published' and 'freed of its withdrawal marking' in res.output
    assert '[WITHDRAWN]' in record_of(z)['metadata']['title']
    assert '✗ record marked withdrawn' in _cli(db, monkeypatch, 'deposit', 'status', db.tag).output
    monkeypatch.setenv(zn.TOKEN_ENV, TOKEN)
    assert _cli(db, monkeypatch, 'publish', db.tag, '--yes').exit_code == 0
    assert '[WITHDRAWN]' not in record_of(z)['metadata']['title']
    assert not db.deposit()['withdrawal_marked_at'] and not db.deposit()['withdrawal_sent']


def test_a_replacement_published_later_is_named_by_the_next_run(z):
    db = published(z)
    add_release(db, 'a2744-v9', state='ready')
    dr.withdraw_release(db.client, db.tag, 'Wrong zero point', replaced_by='a2744-v9')
    assert dr_deposit.mark_withdrawal(db.client, client_of(z), db.tag)['marked']
    assert 'Replaced by' not in record_of(z)['metadata']['description']      # not out yet: not named
    assert dr_deposit.mark_withdrawal(db.client, client_of(z), db.tag)['unchanged']
    next(r for r in db.tables['dr_releases'] if r['tag'] == 'a2744-v9')['state'] = 'published'
    assert dr_deposit.withdrawal_pending(db.client, db.release, db.deposit()) == 'mark'
    assert dr_deposit.mark_withdrawal(db.client, client_of(z), db.tag)['marked']
    assert '/releases/a2744-v9' in record_of(z)['metadata']['description']


def test_a_marking_sent_with_words_since_corrected_is_not_taken_for_current(z):
    """One run sends the record while another corrects the reason: what was sent is what is recorded."""
    db = published(z)
    dr.withdraw_release(db.client, db.tag, 'First words')
    sent = rec.withdrawal_facts(db.client, db.release)
    dr.withdraw_release(db.client, db.tag, 'Corrected words')          # meanwhile
    dr_deposit.record(db.client, db.tag, step='withdrawal_marked', withdrawal=sent)
    assert db.deposit()['withdrawal_marked_at'] and dr_deposit.withdrawal_pending(db.client, db.release, db.deposit()) == 'mark'


def test_deposit_sync_finishes_a_marking_and_changes_nothing_of_the_release(z, monkeypatch):
    """`dr deposit sync` is what the hints name: it takes no reason, so the public reason is never
    replaced by a retry, and it also takes the marking off a release retired before the retry."""
    db = published(z)
    assert _cli(db, monkeypatch, 'withdraw', db.tag, '--reason', 'Wrong zero point', '--yes').exit_code == 1      # no token
    monkeypatch.setenv(zn.TOKEN_ENV, TOKEN)
    monkeypatch.setenv(zn.API_ENV, z.api)
    res = _cli(db, monkeypatch, 'deposit', 'sync', db.tag)
    assert res.exit_code == 0, res.output
    assert 'is marked withdrawn' in res.output and '[WITHDRAWN]' in record_of(z)['metadata']['title']
    assert db.release['withdrawn_reason'] == 'Wrong zero point' and 'Wrong zero point' in record_of(z)['metadata']['description']
    assert 'nothing to send' in _cli(db, monkeypatch, 'deposit', 'sync', db.tag).output
    # published again with no token, then retired before the retry: the marking still comes off
    monkeypatch.delenv(zn.TOKEN_ENV)
    assert _cli(db, monkeypatch, 'publish', db.tag, '--yes').exit_code == 1
    db.release['state'] = 'retired'
    monkeypatch.setenv(zn.TOKEN_ENV, TOKEN)
    res = _cli(db, monkeypatch, 'deposit', 'sync', db.tag)
    assert res.exit_code == 0, res.output
    assert '[WITHDRAWN]' not in record_of(z)['metadata']['title'] and not db.deposit()['withdrawal_marked_at']


def test_an_edit_of_a_withdrawn_record_announces_its_marking_first_and_keeps_its_community(z, tmp_path):
    """`dr deposit update` on a withdrawn release sends the marking too: the intent is recorded before
    the send, as for `dr withdraw`, and the record stays in the community it is in."""
    db = published(z)
    record_of(z)['metadata']['communities'] = [{'identifier': 'another'}]
    dr.withdraw_release(db.client, db.tag, 'Wrong zero point')          # withdrawn, its record not marked yet
    folder = tmp_path / 'u'
    dr_deposit.update_record(db.client, client_of(z), db.tag, folder)
    (folder / 'description.md').write_text('Corrected words.\n')
    seen = []
    real = dr_deposit.record

    def watch(client, tag, **patch):
        seen.append((patch.get('step'), (patch.get('withdrawal') or {}).get('confirmed', True),
                     '[WITHDRAWN]' in record_of(z)['metadata']['title']))
        return real(client, tag, **patch)
    dr_deposit.record = watch
    try:
        assert dr_deposit.update_record(db.client, client_of(z), db.tag, folder)['updated']
    finally:
        dr_deposit.record = real
    assert seen[0] == ('withdrawal_marked', False, False)      # said before anything was sent
    assert seen[-1][0] == 'metadata_updated' and db.deposit()['withdrawal_marked_at']
    assert 'confirmed' not in db.deposit()['withdrawal_sent']
    meta = record_of(z)['metadata']
    assert '[WITHDRAWN]' in meta['title'] and meta['communities'] == [{'identifier': 'another'}]


def test_publish_again_takes_the_marking_off_or_says_how_to_finish(z, monkeypatch):
    db = published(z)
    monkeypatch.setenv(zn.TOKEN_ENV, TOKEN)
    monkeypatch.setenv(zn.API_ENV, z.api)
    assert _cli(db, monkeypatch, 'withdraw', db.tag, '--reason', 'x', '--yes').exit_code == 0
    monkeypatch.delenv(zn.TOKEN_ENV)
    res = _cli(db, monkeypatch, 'publish', db.tag, '--yes')
    assert res.exit_code == 1 and db.release['state'] == 'published'
    assert 'freed of its withdrawal marking' in res.output and f'campfire dr deposit sync {db.tag}' in res.output
    res = _cli(db, monkeypatch, 'deposit', 'status', db.tag)
    assert '✗ record marked withdrawn' in res.output and 'takes the marking off' in res.output
    monkeypatch.setenv(zn.TOKEN_ENV, TOKEN)
    res = _cli(db, monkeypatch, 'publish', db.tag, '--yes')
    assert res.exit_code == 0, res.output
    assert 'no longer says it is withdrawn' in res.output and '[WITHDRAWN]' not in record_of(z)['metadata']['title']
    assert db.deposit()['withdrawal_marked_at'] is None


def test_withdraw_refuses_an_unknown_replacement(z, monkeypatch):
    db = published(z)
    res = _cli(db, monkeypatch, 'withdraw', db.tag, '--reason', 'x', '--replaced-by', 'nope', '--yes')
    assert res.exit_code == 1 and 'no release nope' in res.output and db.release['state'] == 'published'


# -- errata -----------------------------------------------------------------------------
def test_erratum_commands_go_through_their_rpcs(monkeypatch):
    seen = []

    def add(p):
        seen.append(('add', p))
        return {'id': 7, 'tag': p['p_tag'], 'dated': p['p_dated'] or '2026-12-07', 'body': p['p_body']}

    def remove(p):
        seen.append(('remove', p))
        return {'id': p['p_id'], 'tag': 'a2744-v0.3'}
    c = FakePostgrest(tables={'dr_errata': [
        {'id': 1, 'tag': 'a2744-v0.3', 'dated': '2026-01-02', 'body': 'older'},
        {'id': 2, 'tag': 'a2744-v0.3', 'dated': '2026-03-04', 'body': 'newer'}]},
        rpc_handlers={'dr_erratum_add': add, 'dr_erratum_remove': remove})
    monkeypatch.setattr(main_cli, '_dr_client', lambda local, what: ({}, c))
    run = lambda *a, **k: CliRunner().invoke(main_cli.cli, ['dr', 'erratum', *a], **k)      # noqa: E731
    res = run('add', 'a2744-v0.3', 'A trail in B3', '--date', '2026-12-01')
    assert res.exit_code == 0 and 'erratum 7 (2026-12-01) added' in res.output
    assert seen[-1] == ('add', {'p_tag': 'a2744-v0.3', 'p_body': 'A trail in B3', 'p_dated': '2026-12-01'})
    assert run('add', 'a2744-v0.3', 'x', '--date', '12/01/2026').exit_code == 2
    res = run('list', 'a2744-v0.3')
    assert res.output.index('newer') < res.output.index('older')      # newest first
    res = run('remove', '2', input='n\n')
    assert res.exit_code == 1 and seen[-1][0] == 'add'
    res = run('remove', '2', '--yes')
    assert res.exit_code == 0 and seen[-1] == ('remove', {'p_id': 2})


def test_known_issues_given_at_publication_become_an_erratum(z):
    db = ReleaseDb('imaging-field')
    dr_deposit.run_publish(db.client, db.s3, 'data', db.tag, zenodo=client_of(z), fetch=honest_fetch(db),
                           review=False, known_issues='Tile B3 has a trail')
    assert db.tables['dr_errata'][-1]['body'] == 'Tile B3 has a trail' and not db.release.get('known_issues')


# -- the retirement guideline ------------------------------------------------------------
def test_the_guideline_is_met_by_age_or_two_newer_versions():
    young = {'tag': 'a2744-v0.2', 'age_days': 200, 'year_old': False, 'newer_tags': ['a2744-v0.3']}
    why = dr.retire_guideline_unmet(young)
    assert why and '200 days ago' in why and '1 newer version is out (a2744-v0.3)' in why
    assert 'no newer version' in dr.retire_guideline_unmet({**young, 'newer_tags': []})
    assert dr.retire_guideline_unmet({**young, 'year_old': True, 'age_days': 400}) is None
    assert dr.retire_guideline_unmet({**young, 'newer_tags': ['a2744-v0.3', 'a2744-v0.4']}) is None


def test_retire_states_an_unmet_guideline_and_asks_but_never_refuses(monkeypatch):
    release = {'tag': 'a2744-v0.2', 'scope': 'imaging', 'field': 'a2744', 'version_label': 'v0.2',
               'state': 'published'}
    calls = []

    def retire(p):
        calls.append(p)
        release['state'] = 'retired'
        return dict(release)
    c = FakePostgrest(tables={'dr_releases': [release]}, rpc_handlers={
        'dr_retire_facts': lambda p: {'tag': 'a2744-v0.2', 'age_days': 30, 'year_old': False, 'newer_tags': [],
                                      'newer_count': 0},
        'dr_retire': retire})
    monkeypatch.setattr(main_cli, '_dr_client', lambda local, what: ({}, c))
    res = CliRunner().invoke(main_cli.cli, ['dr', 'retire', 'a2744-v0.2', '--local'], input='n\n')
    assert res.exit_code == 1 and not calls
    assert 'does not meet the retirement guideline' in res.output and '30 days ago' in res.output
    assert 'all the same' in res.output
    res = CliRunner().invoke(main_cli.cli, ['dr', 'retire', 'a2744-v0.2', '--local', '--yes'])
    assert res.exit_code == 0, res.output
    assert calls and 'does not meet the retirement guideline' in res.output
