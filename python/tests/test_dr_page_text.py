"""A release is published only with its page written: some text, and no TODO
line of the draft left. The rule is ``dr_page.PLACEHOLDER_RE`` in the client
and ``dr_page_has_placeholder`` in the database (``dr_publish``,
``dr_page_set``; guard ``supabase/tests/check_dr_page_text.sql``). These tests
hold both to the drafts the templates make."""
import pytest
from click.testing import CliRunner

import campfire.cli as main_cli
from campfire import dr_deposit, dr_draft, dr_page
from campfire.dr_record import DATA_DIR

from ._localdb import requires_local_db, run_sql
from .deposit_fakes import ReleaseDb
from .fakes import FakePostgrest
from .test_dr_draft import FIELD, NIRSPEC, _client
from .test_dr_publish import TAG, _patch, _patch_publish

PLACEHOLDERS = ['TODO', 'TODO: one or two sentences.', '- TODO, or delete this section.', '* TODO', '  + TODO x',
                '> TODO', '## TODO', '**TODO** write it', '_TODO_', '1. TODO', '2) TODO', '\tTODO', '- > TODO']
WRITTEN = ['Nothing to do.', 'todo: lower case', 'TODOS', 'TODO2','A TODO in a sentence.', '`TODO`', '', 'Done.']


def drafts():
    """The unedited draft of each scope, as `dr release` writes it (with and
    without notes). The shipped templates, read here on purpose (the other
    tests draft from tests/templates.py): what is held is only that their
    TODO lines are what the check refuses, never their wording."""
    out = {}
    for r in (NIRSPEC, FIELD):
        shipped = (DATA_DIR / dr_draft.PAGE_TEMPLATES[r['scope']]).read_text(encoding='utf-8')
        for notes in (None, 'Added F200W.'):
            out[f"{r['scope']}{'' if notes is None else '+notes'}"] = dr_draft.draft_page(
                _client(), r, what_changed=notes, template=shipped)
    return out


def written(text):
    """The draft with every TODO line written."""
    return '\n'.join('Written by the reducer.' if 'TODO' in line else line for line in text.splitlines())


def test_the_check_refuses_every_unedited_draft():
    for name, text in drafts().items():
        if name.endswith('+notes'):      # the notes fill "what changed"; any other TODO line is the template's
            continue
        assert dr_page.has_placeholder(text), name
        assert 'still has a TODO line' in dr_page.page_problem('nirspec-v1.0', text)


def test_every_todo_line_a_draft_writes_is_a_placeholder():
    for name, text in drafts().items():
        todo = [line for line in text.splitlines() if 'TODO' in line]
        assert all(dr_page.has_placeholder(line) for line in todo), (name, todo)
        assert dr_page.has_placeholder(text) == bool(todo), name
        assert dr_page.page_problem('nirspec-v1.0', written(text)) is None, name


def test_what_a_placeholder_line_is():
    for line in PLACEHOLDERS:
        assert dr_page.has_placeholder(f"# Page\n\nText.\n{line}\nMore."), line
    for line in WRITTEN:
        assert not dr_page.has_placeholder(f"# Page\n\nText.\n{line}\nMore."), line


def test_the_messages_name_the_page_push():
    assert dr_page.page_problem('nirspec-v1.0', None) == (
        'Release nirspec-v1.0 has no page text. Write it and run: campfire dr page push nirspec-v1.0 <dir>')
    assert dr_page.page_problem('nirspec-v1.0', ' \n\n ', 'nirspec-v1.0-page') == (
        'Release nirspec-v1.0 has no page text. Write it and run: campfire dr page push nirspec-v1.0 nirspec-v1.0-page')
    assert dr_page.page_problem('cosmos-v1.3', 'Text.\n- TODO, or delete this section.') == (
        'The page text of release cosmos-v1.3 still has a TODO line. '
        'Edit it and run: campfire dr page push cosmos-v1.3 <dir>')


@requires_local_db
def test_the_database_reads_a_placeholder_as_the_client_does():
    cases = [f"# Page\n\n{line}\n" for line in PLACEHOLDERS + WRITTEN]
    cases += list(drafts().values()) + [written(t) for t in drafts().values()]
    for text in cases:
        assert '$md$' not in text
    sql = ''.join(f"SELECT {i}, dr_page_has_placeholder($md${text}$md$);\n" for i, text in enumerate(cases))
    res = run_sql('\\pset format unaligned\n\\pset tuples_only on\n' + sql)
    assert res.returncode == 0, res.stderr
    got = dict(line.split('|') for line in res.stdout.split() if '|' in line)
    assert {int(k): v == 't' for k, v in got.items()} == {i: dr_page.has_placeholder(t) for i, t in enumerate(cases)}


# -- the commands ----------------------------------------------------------------
@pytest.mark.parametrize('page, said', [
    (None, f'✗ Release {TAG} has no page text. Write it and run: campfire dr page push {TAG} <dir>'),
    ('Text.\n\nTODO: one or two sentences on what is specific to this reduction.\n',
     f'✗ The page text of release {TAG} still has a TODO line. Edit it and run: campfire dr page push {TAG} <dir>'),
])
def test_dr_publish_stops_before_anything_is_done(monkeypatch, page, said):
    c = FakePostgrest(rpc_handlers={'dr_publish': lambda p: pytest.fail('published')})
    _patch(monkeypatch, c)
    _patch_publish(monkeypatch, c)
    c.tables['dr_releases'][0]['page_md'] = page
    monkeypatch.setattr(main_cli, '_dr_publish_sequence', lambda *a, **k: pytest.fail('ran the sequence'))
    monkeypatch.setattr(main_cli, '_dr_zenodo_or_exit', lambda **k: pytest.fail('asked for Zenodo'))
    res = CliRunner().invoke(main_cli.cli, ['dr', 'publish', TAG, '--yes'])
    assert res.exit_code == 1
    assert said in res.output and f'Then run: campfire dr publish {TAG}' in res.output
    assert c.rpc_names() == []


def test_dr_release_names_its_page_directory(capsys):
    with pytest.raises(SystemExit) as stop:
        main_cli._page_written_or_exit('nirspec-v1.0', drafts()['nirspec'], 'nirspec-v1.0-page')
    assert stop.value.code == 1
    assert ('✗ The page text of release nirspec-v1.0 still has a TODO line. '
            'Edit it and run: campfire dr page push nirspec-v1.0 nirspec-v1.0-page') in capsys.readouterr().out
    main_cli._page_written_or_exit('nirspec-v1.0', written(drafts()['nirspec']), 'nirspec-v1.0-page')


def test_the_publish_sequence_refuses_before_the_doi_is_reserved():
    db = ReleaseDb('spectroscopy')
    db.release['page_md'] = drafts()['nirspec']
    with pytest.raises(dr_deposit.DepositError, match='still has a TODO line'):
        dr_deposit.run_publish(db.client, db.s3, 'data', db.tag, zenodo=None, review=False)
    assert db.deposit() is None and db.client.rpc_names() == [] and db.release['state'] == 'ready'


def test_a_published_page_does_not_get_a_placeholder_back(tmp_path):
    (tmp_path / 'README.md').write_text('## What is in this release\n\n- TODO, or delete this section.\n')
    c = FakePostgrest(tables={'dr_releases': [{'tag': TAG, 'state': 'published'}]},
                      rpc_handlers={'dr_page_set': lambda p: pytest.fail('set the page')})
    with pytest.raises(dr_page.PageError, match=f'still has a TODO line, and release {TAG} is published'):
        dr_page.push_page(c, None, 'data', TAG, tmp_path)
    # before publication a draft may be pushed as it is
    c.tables['dr_releases'][0]['state'] = 'ready'
    c.rpc_handlers['dr_page_set'] = lambda p: {'tag': TAG, 'state': 'ready', 'markdown_bytes': 1, 'assets': 0,
                                               'removed_keys': []}
    assert dr_page.push_page(c, None, 'data', TAG, tmp_path)['state'] == 'ready'
