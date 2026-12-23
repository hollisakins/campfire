"""``campfire deploy objects rebuild``: a comment follows its object by position."""
from campfire.deploy.objects import rebuild_field_objects
from tests.fakes import FakePostgrest


def test_comments_of_a_field_larger_than_one_server_response_are_relinked():
    # The server cuts a response at its row cap without saying so: a comment
    # past the cut would be left with no object, which nobody can see.
    objects = [{'object_id': i, 'object_name': f'old{i}', 'field': 'f', 'ra': 150 + i * 0.01, 'dec': 2.0}
               for i in range(1001)]
    first, last = objects[0], objects[-1]
    targets = [{'target_id': n, 'target_name': f't{n}', 'field': 'f', 'ra': o['ra'], 'dec': o['dec'],
                'program_slug': 'p', 'observation': 'o', 'object_id': o['object_id']}
               for n, o in enumerate((first, last))]
    comments = [{'id': n, 'object_id': o['object_id'], 'target_id': None}
                for n, o in enumerate((first, last))]
    client = FakePostgrest(tables={'objects': objects, 'targets': targets, 'comments': comments},
                           max_rows=1000)

    assert rebuild_field_objects(client, 'f') == (2, 0)

    rebuilt = {o['object_id']: o['ra'] for o in client.rows('objects')}
    assert [rebuilt.get(c['object_id']) for c in comments] == [first['ra'], last['ra']]
