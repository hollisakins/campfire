"""``cf.tag_objects`` / ``cf.untag_objects`` and ``campfire tag add|remove``:
the request sent, the server's refusals phrased, batching, and the local
mirror following an accepted edit."""
from __future__ import annotations

from unittest.mock import Mock, patch

import pytest
from astropy.table import Table
from click.testing import CliRunner

from campfire import Campfire
from campfire.api.client import APIClient, TAG_EDIT_BATCH
from campfire.db.store import LocalStore
from campfire.exceptions import (
    APIError,
    AuthenticationError,
    DRModeError,
    NotFoundError,
    ValidationError,
)

SLUG = 'me/lrds'


def _response(status=200, body=None):
    resp = Mock()
    resp.status_code = status
    resp.text = ''
    if body is None:
        resp.json.side_effect = ValueError('no json')
    else:
        resp.json.return_value = body
    return resp


# -- the HTTP call --------------------------------------------------------------

def test_edit_tag_members_posts_the_slug_in_the_body():
    session = Mock()
    session.post.return_value = _response(200, {
        'list': {'slug': SLUG, 'name': 'My LRDs'}, 'action': 'add',
        'changed': ['a'], 'unchanged': [], 'not_found': ['b']})
    answer = APIClient(session).edit_tag_members(SLUG, 'add', ['a', 'b'])
    session.post.assert_called_once_with(
        '/lists/members', json={'list': SLUG, 'action': 'add', 'object_names': ['a', 'b']}, timeout=60)
    assert answer['changed'] == ['a'] and answer['not_found'] == ['b']


@pytest.mark.parametrize('status, body, exc, text', [
    (404, {'error': 'Tag not found', 'code': 'list_not_found'}, NotFoundError, 'get_tags'),
    (403, {'error': 'x', 'code': 'not_owner'}, ValidationError, 'only tags you own'),
    (403, {'error': 'x', 'code': 'cannot_comment'}, AuthenticationError, 'cannot edit tags'),
    (400, {'error': 'Too many object_names', 'code': 'bad_request'}, ValidationError, 'Too many'),
    # a server from before the route: Next's own 404, no JSON code
    (404, None, APIError, 'does not support'),
    (401, {'error': 'Invalid or missing authentication'}, AuthenticationError, 'campfire login'),
    (500, {'error': 'Internal server error'}, APIError, '500'),
])
def test_edit_tag_members_phrases_the_refusals(status, body, exc, text):
    session = Mock()
    session.post.return_value = _response(status, body)
    with pytest.raises(exc, match=text):
        APIClient(session).edit_tag_members(SLUG, 'add', ['a'])


# -- the client -----------------------------------------------------------------

@pytest.fixture
def cf(tmp_path):
    """A live client over a local mirror holding objects o0..o4 and the tag."""
    store = LocalStore(tmp_path / 'meta' / 'campfire.db')
    store.upsert_objects([{'object_id': i, 'object_name': f'o{i}', 'field': 'f', 'ra': 150.0 + i, 'dec': 2.0,
                           'programs': ['pa'], 'lists': ['other'] if i == 0 else []}
                          for i in range(5)])
    store.replace_tags([{'id': 1, 'slug': SLUG, 'name': 'My LRDs', 'member_count': 0}])
    store.close()
    with patch('campfire.client.APISession'):
        client = Campfire(data_dir=tmp_path)
    client._api = Mock()

    def answer(tag, action, names):
        # the server knows o0..o4; o1 already carries the tag; o4 cannot take
        # it (another object at its position holds the tag)
        known = [n for n in names if n in {f'o{i}' for i in range(5)}]
        already = [n for n in known if n == 'o1']
        conflict = [n for n in known if n == 'o4'] if action == 'add' else []
        if action == 'remove':
            already = [n for n in known if n != 'o1']
        return {'list': {'slug': tag, 'name': 'My LRDs'}, 'action': action,
                'changed': [n for n in known if n not in already and n not in conflict],
                'unchanged': already, 'conflict': conflict,
                'not_found': [n for n in names if n not in known]}

    client._api.edit_tag_members.side_effect = answer
    return client


def _tagged(client, slug=SLUG):
    table = client.query_objects(tags=[slug])
    return sorted(table['object_name']) if len(table) else []


def test_tag_objects_reports_and_mirrors_the_edit(cf):
    result = cf.tag_objects(SLUG, ['o0', 'o1', 'o0', 'nope'])
    cf._api.edit_tag_members.assert_called_once_with(SLUG, 'add', ['o0', 'o1', 'nope'])
    assert result == {'tag': SLUG, 'action': 'add', 'changed': ['o0'], 'unchanged': ['o1'],
                      'conflict': [], 'not_found': ['nope']}
    # the mirror answers a tag query at once; a name it does not hold gets no row
    assert _tagged(cf) == ['o0', 'o1']
    assert _tagged(cf, 'other') == ['o0']
    tags = {t['slug']: t['member_count'] for t in cf.get_tags()}
    assert tags[SLUG] == 1  # one newly tagged
    assert cf.get_object('o0').tags == ['me/lrds', 'other']


def test_a_conflict_is_reported_and_never_mirrored(cf):
    result = cf.tag_objects(SLUG, ['o3', 'o4'])
    assert result['changed'] == ['o3'] and result['conflict'] == ['o4']
    # the server holds no membership for o4, so neither does the mirror
    assert _tagged(cf) == ['o3']


def test_untag_objects_removes_from_the_mirror(cf):
    cf.tag_objects(SLUG, ['o0', 'o1', 'o2'])
    result = cf.untag_objects(SLUG, ['o1', 'o3'])
    assert result['changed'] == ['o1'] and result['unchanged'] == ['o3']
    assert _tagged(cf) == ['o0', 'o2']


def test_objects_may_be_a_name_a_table_or_object_instances(cf):
    cf.tag_objects(SLUG, 'o2')
    assert cf._api.edit_tag_members.call_args.args[2] == ['o2']
    cf.tag_objects(SLUG, Table({'object_name': ['o3', 'o4'], 'ra': [1.0, 2.0]}))
    assert cf._api.edit_tag_members.call_args.args[2] == ['o3', 'o4']
    # a query_objects table: the names are read, never the integer object_id
    cf.tag_objects(SLUG, cf.query_objects(fields=['f'])[3:5])
    assert cf._api.edit_tag_members.call_args.args[2] == ['o3', 'o4']
    cf.tag_objects(SLUG, [cf.get_object('o0'), 'o1'])
    assert cf._api.edit_tag_members.call_args.args[2] == ['o0', 'o1']
    cf.tag_objects(SLUG, cf.get_object('o4'))
    assert cf._api.edit_tag_members.call_args.args[2] == ['o4']


def test_bad_input_is_refused_before_any_request(cf):
    with pytest.raises(ValidationError):
        cf.tag_objects(SLUG, [1, 2])
    with pytest.raises(ValidationError):
        cf.tag_objects(SLUG, Table({'ra': [1.0]}))
    with pytest.raises(ValidationError):
        cf.tag_objects(SLUG, Table({'object_id': ['o1']}))   # the old column: refused, not read
    with pytest.raises(ValidationError):
        cf.tag_objects('  ', ['o0'])
    assert cf.tag_objects(SLUG, [])['changed'] == []
    cf._api.edit_tag_members.assert_not_called()


def test_a_long_list_goes_in_batches(cf):
    names = [f'x{i}' for i in range(TAG_EDIT_BATCH + 3)]
    result = cf.tag_objects(SLUG, names)
    sizes = [len(c.args[2]) for c in cf._api.edit_tag_members.call_args_list]
    assert sizes == [TAG_EDIT_BATCH, 3]
    assert result['not_found'] == names


def test_a_release_client_refuses(cf):
    cf._dr = 'DR-t'
    with pytest.raises(DRModeError, match='has no tags'):
        cf.tag_objects(SLUG, ['o0'])
    cf._api.edit_tag_members.assert_not_called()


def test_a_mirror_that_cannot_take_the_edit_does_not_fail_it(cf, caplog):
    cf._local.apply_tag_edit = Mock(side_effect=RuntimeError('database is locked'))
    result = cf.tag_objects(SLUG, ['o0'])
    assert result['changed'] == ['o0']
    assert 'cf.sync()' in caplog.text


def test_tagging_works_without_a_mirror(tmp_path):
    with patch('campfire.client.APISession'), pytest.warns(UserWarning, match='No local CAMPFIRE catalog'):
        client = Campfire(data_dir=tmp_path)
    client._api = Mock()
    client._api.edit_tag_members.return_value = {'changed': ['o0'], 'unchanged': [], 'not_found': []}
    assert client.tag_objects(SLUG, ['o0'])['changed'] == ['o0']


# -- the CLI --------------------------------------------------------------------

@pytest.fixture
def cli_client():
    client = Mock()
    client.tag_objects.return_value = {'tag': SLUG, 'action': 'add', 'changed': ['a', 'b'],
                                       'unchanged': ['c'], 'conflict': ['twin'], 'not_found': ['zzz']}
    client.untag_objects.return_value = {'tag': SLUG, 'action': 'remove', 'changed': ['a'],
                                         'unchanged': [], 'conflict': [], 'not_found': []}
    with patch('campfire.client.Campfire', return_value=client):
        yield client


def test_cli_tag_add_reads_arguments_and_a_file(cli_client, tmp_path):
    from campfire.cli import cli
    names = tmp_path / 'names.txt'
    names.write_text('# my sample\nb\n\nc  # a note\n')
    out = CliRunner().invoke(cli, ['tag', 'add', SLUG, 'a', '--from-file', str(names)])
    assert out.exit_code == 0, out.output
    cli_client.tag_objects.assert_called_once_with(SLUG, ['a', 'b', 'c'])
    assert 'Tagged 2 objects with me/lrds (1 already tagged)' in out.output
    assert '1 not found' in out.output and 'zzz' in out.output
    assert '1 not tagged' in out.output and 'twin' in out.output


def test_cli_tag_remove(cli_client):
    from campfire.cli import cli
    out = CliRunner().invoke(cli, ['tag', 'remove', SLUG, 'a'])
    assert out.exit_code == 0, out.output
    cli_client.untag_objects.assert_called_once_with(SLUG, ['a'])
    assert 'Removed me/lrds from 1 object' in out.output


def test_cli_tag_refusals_exit_nonzero(cli_client):
    from campfire.cli import cli
    cli_client.tag_objects.side_effect = ValidationError('Tag is not yours')
    out = CliRunner().invoke(cli, ['tag', 'add', SLUG, 'a'])
    assert out.exit_code == 1 and 'Tag is not yours' in out.output
    out = CliRunner().invoke(cli, ['tag', 'add', SLUG])
    assert out.exit_code == 2 and 'No object names' in out.output
