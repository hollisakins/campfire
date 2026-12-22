"""A same-name redeploy prunes what the re-reduction no longer has (deploy/prune.py)."""
import pytest

from campfire.deploy import prune as pr

OBS = 'dd6541'


class FakeQuery:
    def __init__(self, db, table):
        self.db, self.table = db, table
        self.filters = []
        self.deleting = False
        self.lo, self.hi = 0, None

    def select(self, *a, **k): return self
    def order(self, *a, **k): return self
    def eq(self, c, v): self.filters.append(lambda r: r.get(c) == v); return self
    def in_(self, c, vs): s = set(vs); self.filters.append(lambda r: r.get(c) in s); return self
    def range(self, lo, hi): self.lo, self.hi = lo, hi + 1; return self
    def delete(self): self.deleting = True; return self

    def execute(self):
        rows = self.db[self.table]
        hit = [r for r in rows if all(f(r) for f in self.filters)]
        if self.deleting:
            self.db[self.table] = [r for r in rows if r not in hit]
            self.db['_log'].append((self.table, len(hit)))
            return type('R', (), {'data': hit})()
        return type('R', (), {'data': [dict(r) for r in hit[self.lo:self.hi]]})()


class FakeSB:
    def __init__(self, needed=(), rpc_fails=False, **tables):
        self.db = {'targets': [], 'spectra': [], 'comments': [], 'flag_audit_log': [],
                   'storage_objects': [], 'spectrum_exposures': [], '_log': []}
        self.db.update(tables)
        self.needed, self.rpc_fails = set(needed), rpc_fails

    def table(self, name):
        return FakeQuery(self.db, name)

    def rpc(self, name, params):
        assert name == 'retain_required_hashes'
        if self.rpc_fails:
            raise RuntimeError('boom')
        data = [h for h in params['p_hashes'] if h in self.needed]
        return type('Q', (), {'execute': lambda self: type('R', (), {'data': data})()})()


def _t(i, src):
    return {'target_id': i, 'target_name': f'{OBS}_{src}', 'observation': OBS}


def _s(i, src, grating='PRISM', filt='CLEAR', dq=0):
    sid = f'{OBS}_{grating.lower()}_{filt.lower()}_{src}'
    return {'spectrum_id': i, 'target_name': f'{OBS}_{src}', 'grating': grating, 'filter': filt,
            'spectrum_name': sid, 'dq_flags': dq}


def _f(i, key, ptype):
    return {'id': i, 'storage_key': f'data/products/nirspec/{OBS}/{key}', 'backend': 'osn',
            'bucket': 'data', 'product_type': ptype, 'observation': OBS, 'root': 'live',
            'content_hash': f'sha256:{key}'}


def _files(src, grating='prism', filt='clear', start=0):
    stem = f'{OBS}_{grating}_{filt}_{src}'
    return [_f(start, f'{stem}_spec.fits', 'nirspec_spec'),
            _f(start + 1, f'{stem}_spec.json', 'spectrum_json'),
            _f(start + 2, f'{stem}_spec_1d.json', 'spectrum_1d_json'),
            _f(start + 3, f'{stem}_zfit.json', 'zfit'),
            _f(start + 4, f'jw06541001001_03101_00001_nrs1_{src}.fits', 'nirspec_spectrum_exposure')]


def _records(*specs):
    """Plan records (the deploy's targets / spectra) for (source, grating, filter)."""
    targets = [{'target_name': f'{OBS}_{s}'} for s in sorted({s for s, _g, _f in specs})]
    spectra = [{'target_name': f'{OBS}_{s}', 'grating': g, 'filter': f,
                'fits_path': f'spectra/{OBS}/{OBS}_{g.lower()}_{f.lower()}_{s}_spec.fits'}
               for s, g, f in specs]
    return targets, spectra


def _keys(rows):
    return sorted(r['storage_key'].rsplit('/', 1)[-1] for r in rows)


def _sb_two_sources(**extra):
    rate = _f(99, 'jw06541001001_03101_00001_nrs1_rate.fits', 'nirspec_rate')
    tables = dict(
        targets=[_t(1, 100), _t(2, 125699)],
        spectra=[_s(11, 100), _s(12, 125699)],
        storage_objects=_files(100, start=0) + _files(125699, start=10) + [rate],
        spectrum_exposures=[{'id': 7, 'observation': OBS, 'source_id': 125699},
                            {'id': 8, 'observation': OBS, 'source_id': 100}])
    tables.update(extra)
    return FakeSB(**tables)


def test_a_dropped_target_is_pruned_with_its_spectra_files_and_grid_rows():
    sb = _sb_two_sources()
    plan = pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR')))
    assert [t['target_name'] for t in plan.targets] == [f'{OBS}_125699']
    assert [s['spectrum_id'] for s in plan.spectra] == [12]
    assert _keys(plan.files) == sorted([
        f'{OBS}_prism_clear_125699_spec.fits', f'{OBS}_prism_clear_125699_spec.json',
        f'{OBS}_prism_clear_125699_spec_1d.json', f'{OBS}_prism_clear_125699_zfit.json',
        'jw06541001001_03101_00001_nrs1_125699.fits'])  # the rate file is per detector: kept
    assert plan.grid_ids == [7]
    assert plan.kept == [] and not plan.refused


def _capture_deletes(monkeypatch):
    deleted = []
    import campfire.deploy.remove as rm
    monkeypatch.setattr(rm, 'delete_registered_objects',
                        lambda sb_, cfg, obs, rows, check=None: deleted.extend(rows) or len(rows))
    return deleted


def test_apply_deletes_catalog_rows_then_files(monkeypatch):
    sb = _sb_two_sources()
    plan = pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR')))
    deleted = _capture_deletes(monkeypatch)
    counts = pr.apply_prune(sb, {}, OBS, plan)
    assert counts == {'targets': 1, 'spectra': 1, 'files': 5, 'grid': 1, 'files_held': 0,
                      'files_left': 0, 'files_failed': ''}
    # spectra go before their targets (plain FK), files last
    assert [t for t, _n in sb.db['_log']] == ['spectra', 'spectrum_exposures', 'targets']
    assert [t['target_name'] for t in sb.db['targets']] == [f'{OBS}_100']
    assert _keys(deleted) == _keys(plan.files)


def test_a_dropped_grating_prunes_that_spectrum_but_keeps_the_target_and_exposures():
    sb = FakeSB(targets=[_t(1, 100)],
                spectra=[_s(11, 100, 'G395M', 'F290LP'), _s(12, 100, 'G140H', 'F100LP')],
                storage_objects=_files(100, 'g395m', 'f290lp', 0) + _files(100, 'g140h', 'f100lp', 10))
    plan = pr.plan_prune(sb, OBS, *_records((100, 'G395M', 'F290LP')))
    assert plan.targets == []
    assert [s['spectrum_id'] for s in plan.spectra] == [12]
    # the source's exposure intermediates stay: the key does not say the grating
    assert _keys(plan.files) == sorted(f'{OBS}_g140h_f100lp_100{s}' for s in
                                       ('_spec.fits', '_spec.json', '_spec_1d.json', '_zfit.json'))


def test_a_target_with_comments_is_kept_with_all_its_files():
    sb = _sb_two_sources(comments=[{'target_id': 2, 'is_deleted': False}])
    plan = pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR')))
    assert plan.empty
    assert plan.kept == [f'{OBS}_125699']


def test_deleted_comments_do_not_count():
    sb = _sb_two_sources(comments=[{'target_id': 2, 'is_deleted': True}])
    plan = pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR')))
    assert [t['target_name'] for t in plan.targets] == [f'{OBS}_125699']


def test_a_spectrum_with_dq_flags_keeps_itself_and_its_target():
    sb = _sb_two_sources()
    sb.db['spectra'][1]['dq_flags'] = 4
    plan = pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR')))
    assert plan.empty
    assert plan.kept == [f'{OBS}_125699']


def test_flag_history_on_a_spectrum_keeps_it():
    sb = _sb_two_sources(flag_audit_log=[{'spectrum_id': 12, 'target_id': None}])
    plan = pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR')))
    assert plan.empty and plan.kept == [f'{OBS}_125699']


def test_legacy_target_inspection_history_does_not_keep_a_target():
    # target-level redshift_quality / redshift_inspected rows predate object-level
    # inspection: the inspection lives on the object, so the stale target goes.
    sb = _sb_two_sources(flag_audit_log=[
        {'target_id': 2, 'spectrum_id': None, 'field_name': 'redshift_quality'},
        {'target_id': 2, 'spectrum_id': None, 'field_name': 'redshift_inspected'}])
    plan = pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR')))
    assert [t['target_name'] for t in plan.targets] == [f'{OBS}_125699']
    assert [s['spectrum_id'] for s in plan.spectra] == [12]
    assert plan.kept == []


@pytest.mark.parametrize('field', ['dq_flags', 'object_flags', 'spectral_features'])
def test_target_flag_history_still_keeps_a_target(field):
    sb = _sb_two_sources(flag_audit_log=[{'target_id': 2, 'spectrum_id': None, 'field_name': field}])
    plan = pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR')))
    assert plan.targets == [] and plan.spectra == []
    assert plan.kept == [f'{OBS}_125699']


def test_a_summary_that_drops_most_targets_is_refused():
    srcs = list(range(100, 130))
    sb = FakeSB(targets=[_t(i, s) for i, s in enumerate(srcs)],
                spectra=[_s(100 + i, s) for i, s in enumerate(srcs)])
    plan = pr.plan_prune(sb, OBS, *_records(*[(s, 'PRISM', 'CLEAR') for s in srcs[:20]]))
    assert plan.refused and 'drops 10 of 30' in plan.refused
    assert plan.empty
    assert pr.apply_prune(sb, {}, OBS, plan) == {'targets': 0, 'spectra': 0, 'files': 0, 'grid': 0,
                                                 'files_held': 0, 'files_left': 0,
                                                 'files_failed': ''}


def test_a_handful_is_always_allowed():
    sb = FakeSB(targets=[_t(1, 100), _t(2, 101), _t(3, 102)],
                spectra=[_s(11, 100), _s(12, 101), _s(13, 102)])
    plan = pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR')))
    assert not plan.refused and len(plan.targets) == 2


def test_files_left_by_an_interrupted_prune_are_found_without_catalog_rows():
    # the targets were pruned but the file delete never ran
    sb = FakeSB(targets=[_t(1, 100)], spectra=[_s(11, 100)],
                storage_objects=_files(100, start=0) + _files(125699, start=10))
    plan = pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR')))
    assert plan.targets == [] and plan.spectra == []
    assert len(plan.files) == 5 and all('125699' in r['storage_key'] for r in plan.files)


def test_first_deploy_has_nothing_to_prune():
    sb = FakeSB(storage_objects=_files(125699))
    assert pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR'))).empty


def test_keys_of_other_shapes_are_never_matched():
    odd = [_f(50, 'notes.fits', 'nirspec_spectrum_exposure'),
           _f(51, 'otherobs_prism_clear_125699_spec.fits', 'nirspec_spec')]
    sb = FakeSB(targets=[_t(1, 100)], spectra=[_s(11, 100)], storage_objects=odd)
    assert pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR'))).files == []


def test_spectrum_name_of_matches_the_generated_column():
    assert pr.spectrum_name_of('spectra/dd6541/dd6541_prism_clear_100_spec.fits') == 'dd6541_prism_clear_100'
    assert pr.spectrum_name_of('X_SPEC.FITS') == 'X'


def test_plan_renders_the_prune_line():
    from campfire.deploy.deploy_plan import NirspecDeployPlan, render_nirspec_plan
    sb = _sb_two_sources()
    plan = NirspecDeployPlan(obs_name=OBS, field='goods-s', program_slug='dd6541',
                             targets=[], spectra=[], file_groups=[])
    plan.prune = pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR')))
    text = render_nirspec_plan(plan, dry_run=True)
    assert 'Pruned (not in this reduction)' in text
    assert '1 targets, 1 spectra; deletes 5 files, 1 grid rows' in text


def test_files_a_release_still_needs_are_left(monkeypatch):
    held = f'sha256:{OBS}_prism_clear_125699_spec.fits'
    sb = _sb_two_sources(needed={held})
    plan = pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR')))
    deleted = _capture_deletes(monkeypatch)
    counts = pr.apply_prune(sb, {}, OBS, plan)
    assert counts['files'] == 4 and counts['files_held'] == 1
    assert f'{OBS}_prism_clear_125699_spec.fits' not in _keys(deleted)
    # the catalog rows still go: a release snapshots rows, not live bytes
    assert counts['targets'] == 1 and counts['spectra'] == 1


def test_unknown_release_state_deletes_no_files(monkeypatch):
    sb = _sb_two_sources(rpc_fails=True)
    plan = pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR')))
    deleted = _capture_deletes(monkeypatch)
    counts = pr.apply_prune(sb, {}, OBS, plan)
    assert deleted == [] and counts['files'] == 0 and counts['files_held'] == 5


def test_catalog_only_prune_touches_no_files(monkeypatch):
    sb = _sb_two_sources()
    plan = pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR')))
    deleted = _capture_deletes(monkeypatch)
    counts = pr.apply_prune(sb, {}, OBS, plan, delete_files=False)
    assert deleted == [] and counts['files'] == 0 and counts['targets'] == 1
    # the files left behind are found by the next full deploy
    assert len(pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR'))).files) == 5


@pytest.mark.parametrize('why', ['--supabase-only', 'no OSN write keys on this machine'])
def test_plan_says_why_files_are_left(why):
    from campfire.deploy.deploy_plan import NirspecDeployPlan, render_nirspec_plan
    plan = NirspecDeployPlan(obs_name=OBS, field='goods-s', program_slug='dd6541',
                             targets=[], spectra=[], file_groups=[], prune_files_left=why)
    plan.prune = pr.plan_prune(_sb_two_sources(), OBS, *_records((100, 'PRISM', 'CLEAR')))
    text = render_nirspec_plan(plan, dry_run=True)
    assert f'5 files left ({why})' in text and 'deletes 5 files' not in text


# ---------------------------------------------------------------------------
# Files that cannot be deleted never stop the deploy (#813)
# ---------------------------------------------------------------------------

OSN = {'r2_osn': {'endpoint': 'https://osn.example', 'access_key_id': 'k',
                  'secret_access_key': 's', 'bucket_name': 'b'}}


def test_without_write_keys_the_rows_go_and_the_files_are_reported():
    """A login-mode deploy has no OSN write keys: its uploads are presigned."""
    sb = _sb_two_sources()
    plan = pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR')))
    counts = pr.apply_prune(sb, {}, OBS, plan)
    assert counts['targets'] == 1 and counts['spectra'] == 1
    assert counts['files'] == 0 and counts['files_left'] == 5
    assert 'CAMPFIRE_S3_OSN_*' in counts['files_failed']
    # still registered, so a deploy that has the keys finds and deletes them
    assert len(pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR'))).files) == 5


def test_a_bucket_that_refuses_a_delete_does_not_stop_the_deploy(monkeypatch):
    import campfire.deploy.backend as backend

    class Refuses:
        def delete_objects(self, Bucket, Delete):
            return {'Errors': [{'Key': Delete['Objects'][0]['Key'], 'Code': 'AccessDenied'}]}
    monkeypatch.setattr(backend, 'make_client_for', lambda cfg, purpose: Refuses())
    sb = _sb_two_sources()
    plan = pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR')))
    counts = pr.apply_prune(sb, OSN, OBS, plan)
    assert counts['files_left'] == 5 and 'AccessDenied' in counts['files_failed']
    # never the advice `deploy remove` gives: it would delete the observation
    assert 'deploy remove' not in counts['files_failed']


def test_a_lost_lease_still_stops_the_prune(monkeypatch):
    import campfire.deploy.backend as backend
    monkeypatch.setattr(backend, 'make_client_for', lambda cfg, purpose: object())
    sb = _sb_two_sources()
    plan = pr.plan_prune(sb, OBS, *_records((100, 'PRISM', 'CLEAR')))

    def check(step):
        if step.startswith('files'):
            raise RuntimeError('lease lost')
    with pytest.raises(RuntimeError, match='lease lost'):
        pr.apply_prune(sb, OSN, OBS, plan, check=check)


def test_can_delete_files_needs_the_keys_of_every_bucket():
    files = [{'backend': 'osn', 'bucket': 'data'}]
    assert pr.can_delete_files(OSN, files) and not pr.can_delete_files({}, files)
    assert not pr.can_delete_files(OSN, files + [{'backend': 'r2', 'bucket': 'data'}])
    assert pr.can_delete_files({}, [])
