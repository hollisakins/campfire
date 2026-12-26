"""``cf.create_tag`` / ``cf.edit_tag`` / ``cf.delete_tag``, ``campfire tag
create|edit|delete``, and a sync's tags: the requests sent, the server's
refusals phrased, and the local mirror following a tag that is created,
edited, renamed or deleted, here or elsewhere."""
from __future__ import annotations

import json
from unittest.mock import Mock, patch

import pytest
from click.testing import CliRunner

from campfire import Campfire
from campfire.api.client import APIClient
from campfire.db.store import LocalStore
from campfire.exceptions import (
    APIError,
    AuthenticationError,
    DRModeError,
    NotFoundError,
    ValidationError,
)

SLUG = 'me/lrds'


def _tag(id=1, slug=SLUG, **fields):
    return {'id': id, 'slug': slug, 'name': 'My LRDs', 'description': None, 'visibility': 'private',
            'is_system': False, 'created_by': 'u', 'created_at': 't0', 'updated_at': 't0', **fields}


def _response(status=200, body=None):
    resp = Mock()
    resp.status_code = status
    resp.text = ''
    if body is None:
        resp.json.side_effect = ValueError('no json')
    else:
        resp.json.return_value = body
    return resp


# -- the HTTP calls -------------------------------------------------------------

def test_the_requests_sent():
    session = Mock()
    session.post.return_value = _response(201, {'list': _tag()})
    assert APIClient(session).create_tag('My LRDs') == _tag()
    session.post.assert_called_once_with(
        '/lists', json={'name': 'My LRDs', 'visibility': 'private'}, timeout=60)
    APIClient(session).create_tag('N', slug='me/n', description='why', visibility='public_read')
    assert session.post.call_args.kwargs['json'] == {
        'name': 'N', 'slug': 'me/n', 'description': 'why', 'visibility': 'public_read'}

    session.request.return_value = _response(200, {'list': _tag(name='B')})
    assert APIClient(session).edit_tag(SLUG, name='B')['name'] == 'B'
    session.request.assert_called_once_with('PATCH', '/lists', json={'list': SLUG, 'name': 'B'}, timeout=60)

    session.request.return_value = _response(200, {'list': _tag(), 'members': 3})
    assert APIClient(session).delete_tag(SLUG) == 3
    session.request.assert_called_with('DELETE', '/lists', params={'list': SLUG}, timeout=60)
    APIClient(session).delete_tag(SLUG, force=True)
    session.request.assert_called_with('DELETE', '/lists', params={'list': SLUG, 'force': 'true'}, timeout=60)


@pytest.mark.parametrize('status, body, exc, text', [
    (409, {'error': 'Shortname "me/lrds" is already taken', 'code': 'slug_taken'}, ValidationError, 'already taken'),
    (409, {'error': 'x', 'code': 'not_empty', 'members': 12}, ValidationError, '12 objects.*force=True'),
    (409, {'error': 'x', 'code': 'not_empty', 'members': 1}, ValidationError, '1 object. '),
    (403, {'error': 'x', 'code': 'group_account'}, AuthenticationError, 'group account'),
    (403, {'error': 'x', 'code': 'cannot_comment'}, AuthenticationError, 'cannot edit tags'),
    (403, {'error': 'x', 'code': 'not_owner'}, ValidationError, 'not yours'),
    (404, {'error': 'x', 'code': 'list_not_found'}, NotFoundError, 'get_tags'),
    (400, {'error': 'Tag name must be at least 2 characters', 'code': 'bad_request'}, ValidationError, 'at least 2'),
    (404, None, APIError, 'does not support'),   # a server from before the route
    (405, None, APIError, 'does not support'),
    (401, {'error': 'Invalid or missing authentication'}, AuthenticationError, 'campfire login'),
    (500, {'error': 'Internal server error'}, APIError, '500'),
])
def test_the_refusals_are_phrased(status, body, exc, text):
    session = Mock()
    session.post.return_value = session.request.return_value = _response(status, body)
    api = APIClient(session)
    for write in (lambda: api.create_tag('My LRDs'), lambda: api.edit_tag(SLUG, name='B'),
                  lambda: api.delete_tag(SLUG)):
        with pytest.raises(exc, match=text):
            write()


# -- the client and its mirror --------------------------------------------------

@pytest.fixture
def cf(tmp_path):
    """A live client over a mirror with o0 and o1 on me/lrds, o0 also on other."""
    store = LocalStore(tmp_path / 'meta' / 'campfire.db')
    store.upsert_objects([{'object_id': i, 'object_name': f'o{i}', 'field': 'f', 'ra': 150.0 + i, 'dec': 2.0,
                           'programs': ['pa'], 'lists': [[SLUG, 'other'], [SLUG], []][i]} for i in range(3)])
    store.replace_tags([_tag(member_count=2), _tag(2, 'other', member_count=1)])
    store.close()
    with patch('campfire.client.APISession'):
        client = Campfire(data_dir=tmp_path)
    client._api = Mock()
    return client


def _tagged(client, slug=SLUG):
    table = client.query_objects(tags=[slug])
    return sorted(table['object_name']) if len(table) else []


def _tags(client):
    return {t['slug']: (t['name'], t['visibility'], t['member_count']) for t in client.get_tags()}


def test_create_tag_is_private_and_mirrored(cf):
    cf._api.create_tag.return_value = _tag(3, 'me/new', name='New')
    assert cf.create_tag(' New ')['slug'] == 'me/new'
    cf._api.create_tag.assert_called_once_with('New', slug=None, description=None, visibility='private')
    assert _tags(cf)['me/new'] == ('New', 'private', 0)
    cf._api.edit_tag_members.return_value = {'changed': ['o2'], 'unchanged': [], 'not_found': []}
    cf.tag_objects('me/new', ['o2'])
    assert _tagged(cf, 'me/new') == ['o2']
    assert _tags(cf)['me/new'][2] == 1


def test_edit_tag_sends_what_was_given_and_keeps_the_objects(cf):
    cf._api.edit_tag.return_value = _tag(name='B', visibility='public_read')
    assert cf.edit_tag(SLUG, name='B', visibility='public_read')['name'] == 'B'
    cf._api.edit_tag.assert_called_once_with(SLUG, name='B', visibility='public_read')
    assert _tags(cf)[SLUG] == ('B', 'public_read', 2)
    assert _tagged(cf) == ['o0', 'o1']
    cf.edit_tag(SLUG, description='')   # clears it: an empty string is a change
    cf._api.edit_tag.assert_called_with(SLUG, description='')


def test_delete_tag_leaves_the_mirror(cf):
    cf._api.delete_tag.return_value = 2
    assert cf.delete_tag(SLUG, force=True) == 2
    cf._api.delete_tag.assert_called_once_with(SLUG, force=True)
    assert set(_tags(cf)) == {'other'}
    assert _tagged(cf) == [] and _tagged(cf, 'other') == ['o0']
    assert cf.get_object('o0').tags == ['other']


def test_a_refused_delete_changes_nothing(cf):
    cf._api.delete_tag.side_effect = ValidationError('still holds 2 objects')
    with pytest.raises(ValidationError):
        cf.delete_tag(SLUG)
    cf._api.delete_tag.assert_called_once_with(SLUG, force=False)
    assert _tagged(cf) == ['o0', 'o1'] and SLUG in _tags(cf)


def test_bad_input_and_a_release_are_refused_before_any_request(cf):
    for call in (lambda: cf.create_tag(' '), lambda: cf.create_tag(None), lambda: cf.edit_tag(SLUG),
                 lambda: cf.edit_tag('', name='B'), lambda: cf.delete_tag(' ')):
        with pytest.raises(ValidationError):
            call()
    cf._dr = 'DR-t'
    for call in (lambda: cf.create_tag('New'), lambda: cf.edit_tag(SLUG, name='B'), lambda: cf.delete_tag(SLUG)):
        with pytest.raises(DRModeError, match='has no tags'):
            call()
    assert not cf._api.method_calls


def test_a_mirror_that_cannot_take_the_edit_does_not_fail_it(cf, caplog):
    cf._api.delete_tag.return_value = 2
    cf._local.delete_tag = Mock(side_effect=RuntimeError('database is locked'))
    assert cf.delete_tag(SLUG, force=True) == 2
    assert 'cf.sync()' in caplog.text


# -- a sync: what happened to the tags elsewhere ---------------------------------

def test_a_sync_drops_a_tag_that_is_gone(cf):
    cf._local.replace_tags([_tag(2, 'other', member_count=1)])
    assert set(_tags(cf)) == {'other'}
    assert _tagged(cf) == [] and _tagged(cf, 'other') == ['o0']


def test_a_sync_follows_a_renamed_slug(cf):
    # matched by id: the slug alone used to be, and the write then failed on the id
    cf._local.replace_tags([_tag(slug='me/dots', member_count=2), _tag(2, 'other', member_count=1)])
    assert set(_tags(cf)) == {'me/dots', 'other'}
    assert _tagged(cf, 'me/dots') == ['o0', 'o1'] and _tagged(cf) == []


def _synced_objects(client, *lists):
    """The objects step of a sync: o0, o1, ... came back with these tags."""
    client._local.upsert_objects([{'object_id': i, 'object_name': f'o{i}', 'field': 'f', 'ra': 150.0 + i,
                                   'dec': 2.0, 'programs': ['pa'], 'lists': slugs}
                                  for i, slugs in enumerate(lists)])


def test_a_sync_follows_slugs_that_moved_up_one(cf):
    # 'other' became 'third', then me/lrds became 'other': the server bumps both tags' objects
    _synced_objects(cf, ['other', 'third'], ['other'])
    cf._local.replace_tags([_tag(slug='other', member_count=2), _tag(2, 'third', member_count=1)])
    assert _tagged(cf, 'other') == ['o0', 'o1'] and _tagged(cf, 'third') == ['o0']
    assert _tagged(cf) == [] and set(_tags(cf)) == {'other', 'third'}


def test_a_sync_brings_back_the_objects_of_a_tag_shown_again(cf):
    other = _tag(2, 'other', member_count=1)
    _synced_objects(cf, ['other'], [])           # made private by its owner
    cf._local.replace_tags([other])
    assert _tagged(cf) == [] and set(_tags(cf)) == {'other'}
    _synced_objects(cf, [SLUG, 'other'], [SLUG])  # and public again
    cf._local.replace_tags([_tag(member_count=2), other])
    assert _tagged(cf) == ['o0', 'o1'] and _tags(cf)[SLUG][2] == 2


def test_a_sync_keeps_the_objects_of_a_tag_made_again_under_its_slug(cf):
    # The object sync ran first and wrote the new tag's memberships.
    cf._local.replace_tags([_tag(7, member_count=2), _tag(2, 'other', member_count=1)])
    assert _tagged(cf) == ['o0', 'o1']


# -- the CLI --------------------------------------------------------------------

@pytest.fixture
def cli_client():
    client = Mock()
    client.create_tag.return_value = _tag()
    client.edit_tag.return_value = _tag(name='B', visibility='public_read')
    client.delete_tag.return_value = 2
    client._api.fetch_tags.return_value = [_tag(member_count=2)]
    with patch('campfire.client.Campfire', return_value=client):
        yield client


def _run(*args, **kwargs):
    from campfire.cli import cli
    return CliRunner().invoke(cli, ['tag', *args], **kwargs)


def test_cli_create_and_edit(cli_client):
    out = _run('create', 'My LRDs')
    assert out.exit_code == 0 and 'Created me/lrds (private)' in out.output
    cli_client.create_tag.assert_called_once_with('My LRDs', slug=None, description=None, visibility='private')
    assert json.loads(_run('create', 'My LRDs', '--json').output)['slug'] == SLUG

    out = _run('edit', SLUG, '--name', 'B', '--visibility', 'public_read')
    assert out.exit_code == 0 and 'Updated me/lrds (B, public_read)' in out.output
    cli_client.edit_tag.assert_called_once_with(SLUG, name='B', description=None, visibility='public_read')
    assert _run('edit', SLUG).exit_code == 2
    assert _run('create', 'x', '--visibility', 'everyone').exit_code == 2


def test_cli_delete_asks_first(cli_client):
    out = _run('delete', SLUG, input='n\n')
    assert out.exit_code == 1 and 'My LRDs, 2 objects' in out.output
    assert _run('delete', SLUG).exit_code == 1     # nobody there to answer
    cli_client.delete_tag.assert_not_called()

    out = _run('delete', SLUG, input='y\n')
    assert out.exit_code == 0 and 'Deleted me/lrds (2 objects untagged)' in out.output
    cli_client.delete_tag.assert_called_once_with(SLUG, force=True)

    cli_client._api.fetch_tags.reset_mock()
    assert _run('delete', SLUG, '--yes').exit_code == 0
    cli_client._api.fetch_tags.assert_not_called()


def test_cli_refusals_exit_nonzero(cli_client):
    out = _run('delete', 'me/nope')
    assert out.exit_code == 1 and "No tag 'me/nope'" in out.output
    cli_client.create_tag.side_effect = cli_client.edit_tag.side_effect = ValidationError('already taken')
    for out in (_run('create', 'My LRDs'), _run('edit', SLUG, '--name', 'B')):
        assert out.exit_code == 1 and 'already taken' in out.output
