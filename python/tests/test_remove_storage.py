"""`deploy remove` deletes the observation's registered live objects: bytes
first, then exactly those registry rows, one DeleteObjects batch at a time.
The SQL side is supabase/tests/check_remove_storage_rows.sql."""
import pytest

from campfire.deploy import remove as rm


class FakeQuery:
    def __init__(self, rows):
        self.rows = rows
        self.lo, self.hi = 0, len(rows)

    def select(self, *a, **k): return self
    def eq(self, *a, **k): return self
    def order(self, *a, **k): return self

    def range(self, lo, hi):
        self.lo, self.hi = lo, hi + 1
        return self

    def execute(self):
        return type('R', (), {'data': self.rows[self.lo:self.hi]})()


class FakeSB:
    def __init__(self, rows):
        self.rows = rows
        self.rpcs = []

    def table(self, name):
        assert name == 'storage_objects'
        return FakeQuery(self.rows)

    def rpc(self, name, params):
        self.rpcs.append((name, list(params['p_keys'])))
        n = len(params['p_keys'])
        return type('Q', (), {'execute': lambda self: type('R', (), {'data': n})()})()


class FakeS3:
    def __init__(self, purpose, log, refuse=()):
        self.purpose, self.log, self.refuse = purpose, log, set(refuse)

    def delete_objects(self, Bucket, Delete):
        keys = [o['Key'] for o in Delete['Objects']]
        self.log.append((self.purpose, Bucket, keys))
        return {'Errors': [{'Key': k, 'Code': 'AccessDenied'} for k in keys if k in self.refuse]}


def _env(monkeypatch, refuse=()):
    import campfire.deploy.backend as backend
    log = []
    monkeypatch.setattr(backend, 'make_client_for', lambda cfg, purpose: FakeS3(purpose, log, refuse))
    monkeypatch.setattr(backend, 'resolve_backend',
                        lambda cfg, purpose: type('B', (), {'bucket': f'phys-{purpose}'})())
    return log


def _rows(n, backend='osn', bucket='data'):
    return [{'id': i, 'storage_key': f'data/products/nirspec/obs1/k{i}', 'backend': backend, 'bucket': bucket}
            for i in range(n)]


def test_deletes_bytes_then_rows_per_batch(monkeypatch):
    log = _env(monkeypatch)
    monkeypatch.setattr(rm, 'DELETE_BATCH', 2)
    sb = FakeSB(_rows(3))
    steps = []
    assert rm._delete_live_objects(sb, {}, 'obs1', check=steps.append) == 3
    # OSN rows go to the osn purpose's physical bucket, two batches
    assert [(p, b, len(k)) for p, b, k in log] == [('osn', 'phys-osn', 2), ('osn', 'phys-osn', 1)]
    # each batch's rows dropped with exactly that batch's keys
    assert [keys for _n, keys in sb.rpcs] == [k for _p, _b, k in log]
    assert all(n == 'remove_observation_storage_rows' for n, _k in sb.rpcs)
    # the lease is checked before every batch
    assert steps == ['files phys-osn batch 1', 'files phys-osn batch 2']


def test_r2_rows_use_their_logical_bucket(monkeypatch):
    log = _env(monkeypatch)
    sb = FakeSB(_rows(1, backend='r2', bucket='data') + _rows(1, backend='r2', bucket='tiles'))
    rm._delete_live_objects(sb, {}, 'obs1')
    assert sorted(p for p, _b, _k in log) == ['data', 'tiles']


def test_refused_keys_keep_their_rows(monkeypatch):
    rows = _rows(2)
    _env(monkeypatch, refuse={rows[1]['storage_key']})
    sb = FakeSB(rows)
    with pytest.raises(rm.RemovalStorageError, match='registry rows were kept'):
        rm._delete_live_objects(sb, {}, 'obs1')
    assert sb.rpcs == []


def test_lease_lost_stops_before_the_next_batch(monkeypatch):
    log = _env(monkeypatch)
    monkeypatch.setattr(rm, 'DELETE_BATCH', 1)
    sb = FakeSB(_rows(2))
    calls = iter([None, RuntimeError('lease lost')])

    def check(step):
        e = next(calls)
        if e:
            raise e
    with pytest.raises(RuntimeError, match='lease lost'):
        rm._delete_live_objects(sb, {}, 'obs1', check=check)
    assert len(log) == 1 and len(sb.rpcs) == 1


def test_fetch_inspected_counts_reviewed_and_dq_flagged_spectra():
    """A spectrum is inspected when its object's last inspection covered it
    (objects.reviewed_spectrum_ids) or it carries DQ flags; a spectrum of an
    inspected object that the inspection did not cover is not."""
    from tests.fakes import FakePostgrest
    client = FakePostgrest(tables={
        'targets': [{'target_id': 1, 'target_name': 'obs_1', 'object_id': 5, 'observation': 'obs'},
                    {'target_id': 2, 'target_name': 'obs_2', 'object_id': 6, 'observation': 'obs'}],
        'spectra': [
            {'spectrum_id': 11, 'spectrum_name': 'obs_prism_clear_1', 'target_name': 'obs_1',
             'dq_flags': 0, 'observation': 'obs'},
            {'spectrum_id': 12, 'spectrum_name': 'obs_g395m_f290lp_1', 'target_name': 'obs_1',
             'dq_flags': 0, 'observation': 'obs'},
            {'spectrum_id': 13, 'spectrum_name': 'obs_prism_clear_2', 'target_name': 'obs_2',
             'dq_flags': 4, 'observation': 'obs'},
        ],
        'objects': [{'object_id': 5, 'object_name': 'J1', 'reviewed_spectrum_ids': [11],
                     'redshift_quality': 4},
                    {'object_id': 6, 'object_name': 'J2', 'reviewed_spectrum_ids': None}],
    })
    got = {r['spectrum_name']: r['why'] for r in rm._fetch_inspected(client, 'obs')}
    assert got == {'obs_prism_clear_1': 'reviewed at the last inspection',
                   'obs_prism_clear_2': 'dq_flags=0x4'}


def _inspected_object(reviewed, spectra):
    from tests.fakes import FakePostgrest
    return FakePostgrest(tables={
        'targets': [{'target_id': 1, 'target_name': 'obs_1', 'object_id': 5, 'observation': 'obs'}],
        'spectra': [{'spectrum_id': sid, 'spectrum_name': name, 'target_name': 'obs_1', 'dq_flags': 0,
                     'observation': 'obs', 'deploy_status': status, 'created_at': created}
                    for sid, name, status, created in spectra],
        'objects': [{'object_id': 5, 'object_name': 'J1', 'reviewed_spectrum_ids': reviewed,
                     'last_inspected_at': '2026-12-01T12:00:00.123+00:00'}],
    })


def test_fetch_inspected_counts_a_draft_that_existed_at_the_inspection():
    """The stamp holds published spectra only: a draft of an inspected object
    whose row existed at the inspection counts (spectra.created_at, a UTC
    timestamp without time zone, against objects.last_inspected_at); a draft
    deployed after it, or a published spectrum the stamp left out, does not."""
    client = _inspected_object([11], [
        (11, 'obs_prism_clear_1', 'published', '2026-11-01T00:00:00'),
        (12, 'obs_g395m_f290lp_1', 'draft', '2026-12-01T11:59:59.5'),       # before: counts
        (13, 'obs_g235m_f170lp_1', 'draft', '2026-12-01T12:00:01'),         # after: does not
        (14, 'obs_g140m_f100lp_1', 'published', '2026-11-02T00:00:00'),     # not in the stamp
    ])
    got = {r['spectrum_name']: r['why'] for r in rm._fetch_inspected(client, 'obs')}
    assert got == {'obs_prism_clear_1': 'reviewed at the last inspection',
                   'obs_g395m_f290lp_1': 'its object was inspected (unpublished spectrum)'}


def test_fetch_inspected_counts_every_spectrum_of_an_inspected_object_with_no_stamp():
    client = _inspected_object(None, [
        (11, 'obs_prism_clear_1', 'published', '2026-11-01T00:00:00'),
        (13, 'obs_g235m_f170lp_1', 'draft', '2026-12-02T00:00:00'),
    ])
    got = {r['spectrum_name']: r['why'] for r in rm._fetch_inspected(client, 'obs')}
    assert got == {n: 'its object was inspected (no record of the spectra it covered)'
                   for n in ('obs_prism_clear_1', 'obs_g235m_f170lp_1')}


def test_fetch_inspected_reads_past_the_first_page(monkeypatch):
    """Claude on #818: an inspected spectrum beyond PostgREST's row cap must still
    be reported, or the removal proceeds without --force."""
    from tests.fakes import FakePostgrest
    monkeypatch.setattr(rm, 'PAGE_SIZE', 2)
    client = FakePostgrest(tables={
        'targets': [{'target_id': i, 'target_name': f'obs_{i}', 'object_id': None, 'observation': 'obs'}
                    for i in range(1, 6)],
        'spectra': [{'spectrum_id': 10 + i, 'spectrum_name': f'obs_prism_clear_{i}',
                     'target_name': f'obs_{i}', 'dq_flags': 4 if i == 5 else 0, 'observation': 'obs'}
                    for i in range(1, 6)],
        'objects': [],
    })
    got = [r['spectrum_name'] for r in rm._fetch_inspected(client, 'obs')]
    assert got == ['obs_prism_clear_5']
