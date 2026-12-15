"""A re-reduction deployed under a new observation name takes over the exposure
registry rows the old observation still holds, so its upsert doesn't violate
``idx_storage_objects_product_exposure_active`` (one active row per
``(product_type, exposure_ref)``) while both observations are live."""
import pytest

from campfire.deploy import registry as reg


class FakeTable:
    def __init__(self, sb):
        self.sb = sb
        self.filters = []
        self.patch = None
        self.upsert_rows = None

    def select(self, *a, **k): return self
    def eq(self, col, val): self.filters.append(lambda r, c=col, v=val: r.get(c) == v); return self
    def in_(self, col, vals): self.filters.append(lambda r, c=col, v=set(vals): r.get(c) in v); return self
    def update(self, patch): self.patch = patch; return self

    def upsert(self, rows, on_conflict=None):
        self.upsert_rows = rows
        return self

    def execute(self):
        if self.upsert_rows is not None:
            for new in self.upsert_rows:
                key = (new['backend'], new['bucket'], new['storage_key'])
                self.sb.rows = [r for r in self.sb.rows
                                if (r['backend'], r['bucket'], r['storage_key']) != key]
                self.sb.rows.append(dict(new, id=1000 + len(self.sb.rows)))
            self.sb.check_unique()
            return type('R', (), {'data': self.upsert_rows})()
        hit = [r for r in self.sb.rows if all(f(r) for f in self.filters)]
        if self.patch is not None:
            for r in hit:
                r.update(self.patch)
            self.sb.updates.append([r['id'] for r in hit])
        return type('R', (), {'data': [dict(r) for r in hit]})()


class FakeSB:
    def __init__(self, rows, needed=(), rpc_fails=False):
        self.rows = rows
        self.needed = set(needed)
        self.rpc_fails = rpc_fails
        self.updates = []

    def table(self, name):
        assert name == 'storage_objects'
        return FakeTable(self)

    def rpc(self, name, params):
        assert name == 'retain_required_hashes'
        if self.rpc_fails:
            raise RuntimeError('boom')
        data = [h for h in params['p_hashes'] if h in self.needed]
        return type('Q', (), {'execute': lambda self: type('R', (), {'data': data})()})()

    def check_unique(self):
        seen = set()
        for r in self.rows:
            if r['status'] != 'active' or not r.get('exposure_ref'):
                continue
            k = (r['product_type'], r['exposure_ref'])
            if k in seen:
                raise AssertionError(f'duplicate active exposure {k}')
            seen.add(k)


def _row(obs, ref, i, status='active', ptype='nirspec_spectrum_exposure', backend='osn'):
    return {'id': i, 'backend': backend, 'bucket': 'data', 'status': status,
            'storage_key': f'data/products/nirspec/{obs}/{ref}.fits',
            'product_type': ptype, 'exposure_ref': ref, 'observation': obs,
            'content_hash': f'sha256:{obs}{ref}'}


def test_new_observation_takes_over_old_exposure_rows(capsys):
    sb = FakeSB([_row('egs4106_p6', 'jw1_nrs1_7', 1), _row('egs4106_p6', 'jw1_nrs2_7', 2)])
    new = [_row('go4106_p6', 'jw1_nrs1_7', None), _row('go4106_p6', 'jw1_nrs2_7', None)]
    assert reg.upsert_storage_objects(sb, new) == 2
    by_obs = {(r['observation'], r['exposure_ref']): r['status'] for r in sb.rows}
    assert by_obs == {('egs4106_p6', 'jw1_nrs1_7'): 'superseded', ('egs4106_p6', 'jw1_nrs2_7'): 'superseded',
                      ('go4106_p6', 'jw1_nrs1_7'): 'active', ('go4106_p6', 'jw1_nrs2_7'): 'active'}
    assert 'Took over 2 exposure file(s) registered to egs4106_p6' in capsys.readouterr().out


def test_redeploy_of_the_same_key_supersedes_nothing():
    sb = FakeSB([_row('dd6541', 'jw1_nrs1_7', 1)])
    assert reg.supersede_exposure_conflicts(sb, [_row('dd6541', 'jw1_nrs1_7', None)]) == {}
    assert sb.updates == []


def test_same_key_on_another_backend_is_a_conflict():
    # the unique index ignores backend: a legacy R2 twin row holds the exposure too
    sb = FakeSB([_row('obs', 'jw1_nrs1_7', 1, backend='r2')])
    assert reg.supersede_exposure_conflicts(sb, [_row('obs', 'jw1_nrs1_7', None)]) == {'obs': 1}
    assert sb.rows[0]['status'] == 'superseded'


def test_other_product_types_and_inactive_rows_are_left_alone():
    sb = FakeSB([_row('old', 'jw1_nrs1_7', 1, ptype='nirspec_rate'),
                 _row('old', 'jw1_nrs1_7', 2, status='superseded')])
    assert reg.supersede_exposure_conflicts(sb, [_row('new', 'jw1_nrs1_7', None)]) == {}
    assert [r['status'] for r in sb.rows] == ['active', 'superseded']


def test_rows_without_exposure_ref_skip_the_lookup():
    sb = FakeSB([])
    final = dict(_row('new', 'x', None), exposure_ref=None, product_type='nirspec_spec')
    assert reg.supersede_exposure_conflicts(sb, [final]) == {}


def test_a_row_a_release_still_needs_refuses_and_supersedes_nothing():
    old = _row('egs4106_p6', 'jw1_nrs1_7', 1)
    sb = FakeSB([old, _row('egs4106_p6', 'jw1_nrs2_7', 2)], needed={old['content_hash']})
    new = [_row('go4106_p6', 'jw1_nrs1_7', None), _row('go4106_p6', 'jw1_nrs2_7', None)]
    with pytest.raises(reg.ExposureHeldByRelease, match='held by a data release.*egs4106_p6'):
        reg.upsert_storage_objects(sb, new)
    assert [r['status'] for r in sb.rows] == ['active', 'active']


def test_unknown_release_state_refuses():
    sb = FakeSB([_row('old', 'jw1_nrs1_7', 1)], rpc_fails=True)
    with pytest.raises(reg.ExposureHeldByRelease, match='could not say'):
        reg.supersede_exposure_conflicts(sb, [_row('new', 'jw1_nrs1_7', None)])
    assert sb.rows[0]['status'] == 'active'
