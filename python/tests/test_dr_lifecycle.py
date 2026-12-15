"""The data-release lifecycle surface: `dr --help`, the next-step hints and
`dr build` (freeze -> archive -> export, resumable)."""
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

import campfire.cli as main_cli
import campfire.deploy.dr_bytes as B
import campfire.dr as D
import campfire.dr_export as X

TAG = 'DR-t'


def test_help_lists_the_steps_in_order():
    res = CliRunner().invoke(main_cli.cli, ['dr', '--help'])
    assert res.exit_code == 0
    out = res.output
    for word in ('1. freeze', '2. archive', '3. export', '4. publish', 'campfire dr build'):
        assert word in out
    assert out.index('1. freeze') < out.index('2. archive') < out.index('3. export') < out.index('4. publish')
    assert 'build' in out and 'archive' in out


def test_next_step_hint_walks_the_lifecycle():
    h = D.next_step_hint
    assert 'dr freeze --tag DR-t' in h(TAG, None)
    assert 'freezing' in h(TAG, 'freezing')
    assert 'dr purge DR-t' in h(TAG, 'failed')
    assert 'dr archive --tag DR-t' in h(TAG, 'frozen', archive_open=10)
    assert '10 manifest file(s) still pending' in h(TAG, 'frozen', archive_open=10)
    # a partial byte pass with every export built says both (the rehearsal's shape)
    partial = h(TAG, 'copying', archive_open=357940, exports_total=133)
    assert '357,940 manifest file(s) still pending; its 133 export file(s) are built' in partial
    assert 'are built' not in h(TAG, 'copying', archive_open=3, exports_total=133, exports_remaining=1)
    assert '--retry-failed' in h(TAG, 'copying', archive_open=3, archive_failed=2)
    assert 'dr export --tag DR-t' in h(TAG, 'frozen')                       # archived, never exported
    assert 'dr export --tag DR-t' in h(TAG, 'exporting', exports_total=5, exports_remaining=1)
    assert 'dr publish DR-t' in h(TAG, 'ready', exports_total=5)
    assert 'published' in h(TAG, 'published')
    assert 'dr purge DR-t' in h(TAG, 'purging') and 'finishes' in h(TAG, 'purging')


class _Steps:
    """Records which lifecycle steps dr build ran."""

    def __init__(self, monkeypatch, *, release, archive_left=0, archive_failed=0, export_failed=()):
        self.order = []
        self.release = release
        monkeypatch.setattr(main_cli, '_dr_client', lambda local, what: ({}, object()))
        monkeypatch.setattr(main_cli, '_dr_osn_s3', lambda config, **kw: ('s3', 'bucket'))
        monkeypatch.setattr(main_cli, '_dr_hint', lambda sb, tag, say=None: self.order.append('hint'))
        monkeypatch.setattr(D, 'fetch_release', lambda sb, tag, **kw: self.release)

        def enqueue(sb, tag, components, notes=None, inline=False):
            self.order.append(('freeze', tuple(components)))
            return {'tag': tag, 'state': 'frozen'}
        monkeypatch.setattr(D, 'enqueue_freeze', enqueue)
        monkeypatch.setattr(D, 'wait_for_freeze', lambda sb, tag, **kw: {'tag': tag, 'state': 'frozen'})

        def byte_pass(sb, s3, bucket, tag, **kw):
            self.order.append('archive')
            return B.PassReport(tag=tag)
        monkeypatch.setattr(B, 'run_byte_pass', byte_pass)
        monkeypatch.setattr(B, 'fetch_summary', lambda sb, tag: {'by_state': {
            'pending': {'count': archive_left}, 'failed': {'count': archive_failed}}})

        def export(sb, s3, bucket, tag, **kw):
            self.order.append('export')
            return X.ExportReport(tag=tag, state='ready', failed=list(export_failed))
        monkeypatch.setattr(X, 'run_export', export)


def _build(*args):
    return CliRunner().invoke(main_cli.cli, ['dr', 'build', '--tag', TAG, *args])


def test_build_runs_freeze_archive_export_in_order(monkeypatch):
    steps = _Steps(monkeypatch, release=None)
    res = _build('--nirspec')
    assert res.exit_code == 0, res.output
    assert steps.order == [('freeze', ('nirspec',)), 'archive', 'export', 'hint']
    assert '1/3 Freezing' in res.output and '2/3' in res.output and '3/3' in res.output


def test_build_resumes_a_frozen_release_without_refreezing(monkeypatch):
    steps = _Steps(monkeypatch, release={'tag': TAG, 'state': 'copying'})
    res = _build('--nirspec')
    assert res.exit_code == 0, res.output
    assert steps.order == ['archive', 'export', 'hint']
    assert 'already frozen; the component options are ignored' in res.output


def test_build_needs_components_for_an_unfrozen_tag(monkeypatch):
    steps = _Steps(monkeypatch, release=None)
    res = _build()
    assert res.exit_code == 2 and 'not frozen yet' in res.output and steps.order == []


def test_build_refuses_a_published_release(monkeypatch):
    steps = _Steps(monkeypatch, release={'tag': TAG, 'state': 'published'})
    res = _build()
    assert res.exit_code == 1 and 'never rebuilt' in res.output and steps.order == []


def test_build_stops_before_exporting_while_files_are_not_archived(monkeypatch):
    steps = _Steps(monkeypatch, release={'tag': TAG, 'state': 'copying'}, archive_failed=2)
    res = _build()
    assert res.exit_code == 1 and steps.order == ['archive', 'hint']


def test_build_exits_1_when_an_export_file_failed(monkeypatch):
    failed = [{'stream': 'objects', 'scope': 'p', 'error': 'boom'}]
    steps = _Steps(monkeypatch, release={'tag': TAG, 'state': 'frozen'}, export_failed=failed)
    res = _build()
    assert res.exit_code == 1 and steps.order == ['archive', 'export', 'hint']


def test_fetch_next_step_never_raises():
    class Broken:
        def table(self, name):
            raise RuntimeError('network down')
    assert D.fetch_next_step(Broken(), TAG) is None


# ---------------------------------------------------------------------------
# dr release: one scope, named by its version, freeze -> archive -> export -> publish
# ---------------------------------------------------------------------------

class _Release(_Steps):
    """`_Steps` plus what `dr release` adds: the version label on the freeze,
    the comparison with the field's previous release, and the publish."""

    def __init__(self, monkeypatch, *, release=None, previous=None, old=None, new=None,
                 configs=None, busy=0):
        super().__init__(monkeypatch, release=release)
        self.busy = busy
        monkeypatch.setattr(main_cli, '_check_conditional_put', lambda s3, say: None)
        # the written page has its own tests (test_dr_draft.py, test_dr_page_text.py)
        monkeypatch.setattr(main_cli, '_release_page_step', lambda *a, **k: None)
        monkeypatch.setattr(main_cli, '_page_written_or_exit', lambda *a, **k: None)
        monkeypatch.setattr(main_cli, '_release_bundle_step', lambda *a, **k: None)
        monkeypatch.setattr('time.sleep', lambda s: None)

        def enqueue(sb, tag, components, notes=None, inline=False, version_label=None):
            if self.busy:
                self.busy -= 1
                raise RuntimeError('a deploy is in progress (live deploy lease); wait for it')
            self.order.append(('freeze', tag, tuple(components), version_label, notes))
            return {'tag': tag, 'state': 'frozen'}
        monkeypatch.setattr(D, 'enqueue_freeze', enqueue)
        monkeypatch.setattr(D, 'previous_field_release', lambda sb, field, before_tag=None: previous)
        def files(hashes):      # {key: hash} as a release's file list: each file under its instrument's component
            out = {}
            for key, h in (hashes or {}).items():
                inst = key.split('/')[2]
                out[key] = {'hash': h, 'component': f'{inst}/cosmos',
                            'product_type': f'{inst}_mosaic_manifest' if key.endswith('_manifest.json') else f'{inst}_mosaic'}
            return out
        lists = {(previous or {}).get('tag'): files(old)}
        monkeypatch.setattr(D, 'manifest_files', lambda sb, tag, **kw: lists.get(tag, files(new)))
        self.changes = []
        monkeypatch.setattr(D, 'set_changes', lambda sb, tag, changes, since, components:
                            self.changes.append((tag, since, {c: v['changed'] for c, v in changes.items()})) or {})
        self.unreleased, self.unmanifested = [], []
        monkeypatch.setattr(D, 'unreleased_instruments', lambda sb, field: self.unreleased)
        monkeypatch.setattr(D, 'mosaics_without_manifest', lambda sb, s3, bucket, field: self.unmanifested)
        monkeypatch.setattr(D, 'frozen_field_config',
                            lambda sb, tag, field: (configs or {}).get(tag, {'tangent_point': [1, 2]}))
        monkeypatch.setattr(D, 'purge_release', lambda sb, tag: self.order.append(('purge', tag)) or {})

        # publishing is a sequence of its own (tests/test_dr_deposit.py): here, that it is reached
        def publish(sb, s3, bucket, tag, *, zenodo, doi, known_issues, community, say, stop_after=None, **_kw):
            self.order.append(('publish', tag, doi))
            return {'tag': tag, 'state': 'published'}
        monkeypatch.setattr(main_cli, '_dr_publish_sequence', publish)
        monkeypatch.setattr(main_cli, '_dr_zenodo_or_exit', lambda **kw: None)


_ZENODO_OR_EXIT = main_cli._dr_zenodo_or_exit


def _release(*args, input=None):
    return CliRunner().invoke(main_cli.cli, ['dr', 'release', *args], input=input)


PREV = {'tag': 'cosmos-v1.2', 'scope': 'imaging', 'field': 'cosmos', 'version_label': 'v1.2'}
K = 'data/products/nircam/cosmos/f444w/mosaic_a_sci.fits.gz'
K2 = 'data/products/nircam/cosmos/f410m/mosaic_a_sci.fits.gz'


def test_release_names_the_nirspec_release_by_its_version(monkeypatch):
    steps = _Release(monkeypatch)
    res = _release('--nirspec', '--tag', 'v1.0', '--notes', 'first', '--yes', '--doi', '10.1/x')
    assert res.exit_code == 0, res.output
    assert steps.order == [('freeze', 'nirspec-v1.0', ('nirspec',), 'v1.0', 'first'),
                           'archive', 'export', ('publish', 'nirspec-v1.0', '10.1/x')]
    assert 'NIRSpec release v1.0' in res.output
    assert '1/4 Freezing' in res.output and '4/4 Publishing' in res.output


def test_the_release_ends_with_the_publish_sequence(monkeypatch):
    """The bundle is built inside the publish sequence, once, with the DOI and
    the date in it: `dr release` builds none before and none after."""
    steps = _Release(monkeypatch)
    monkeypatch.setattr(main_cli, '_release_bundle_step', lambda *a, **k: steps.order.append('bundle'))
    res = _release('--nirspec', '--tag', 'v1.0', '--notes', 'first', '--yes', '--doi', '10.1/x')
    assert res.exit_code == 0, res.output
    assert steps.order[-1] == ('publish', 'nirspec-v1.0', '10.1/x') and 'bundle' not in steps.order
    # not published (declined): the sequence is not started
    steps = _Release(monkeypatch)
    res = _release('--nirspec', '--tag', 'v1.0', '--notes', 'first', input='n\n')
    assert res.exit_code == 1 and not any(isinstance(o, tuple) and o[0] == 'publish' for o in steps.order)
    assert 'campfire dr publish nirspec-v1.0' in res.output


def test_a_release_without_the_zenodo_token_stops_before_it_freezes(monkeypatch):
    steps = _Release(monkeypatch)
    monkeypatch.setattr(main_cli, '_dr_zenodo_or_exit', _ZENODO_OR_EXIT)      # the real one
    monkeypatch.delenv('CAMPFIRE_ZENODO_TOKEN', raising=False)
    res = _release('--nirspec', '--tag', 'v1.0', '--notes', 'first', '--yes')
    assert res.exit_code == 2 and 'CAMPFIRE_ZENODO_TOKEN' in res.output and steps.order == []


def test_publish_needs_the_bucket(monkeypatch):
    """`dr publish` builds and checks the bundle: without the data bucket it does nothing."""
    monkeypatch.setattr(main_cli, '_dr_client', lambda local, what: ({}, object()))
    monkeypatch.setattr(D, 'fetch_release', lambda sb, tag, **kw: {'tag': tag, 'state': 'ready', 'page_md': 'A page.'})
    monkeypatch.setattr(main_cli, '_dr_publish_sequence', lambda *a, **k: pytest.fail('ran the sequence'))
    monkeypatch.setattr(main_cli, '_dr_osn_s3', lambda config, **kw: (None, 'no creds'))
    res = CliRunner().invoke(main_cli.cli, ['dr', 'publish', 'nirspec-v1.0', '--yes', '--no-doi'])
    assert res.exit_code == 2 and 'OSN credentials' in res.output


def test_release_of_a_field_reports_what_changed_since_the_previous_one(monkeypatch):
    steps = _Release(monkeypatch, previous=PREV, old={K: 'sha256:a'},
                     new={K: 'sha256:a', K2: 'sha256:b'})
    res = _release('--field', 'cosmos', '--tag', 'v1.3', '--notes', 'added F410M', '--yes')
    assert res.exit_code == 0, res.output
    assert steps.order[0] == ('freeze', 'cosmos-v1.3', ('imaging/cosmos',), 'v1.3', 'added F410M')
    assert steps.order[-1] == ('publish', 'cosmos-v1.3', None)
    assert 'since COSMOS-v1.2' in res.output and '1 added  (f410m: 1)' in res.output
    assert 'NIRCam: 0 changed, 1 added, 0 removed, 1 unchanged' in res.output
    assert 'COSMOS imaging release v1.3' in res.output
    # what changed is recorded on the release, per instrument
    assert steps.changes == [('cosmos-v1.3', 'cosmos-v1.2', {'nircam/cosmos': True})]


M = 'data/products/miri/cosmos/f770w/mosaic_m_sci.fits.gz'
MAN = 'data/products/nircam/cosmos/f444w/mosaic_a_manifest.json'


def test_a_field_release_says_which_instruments_changed(monkeypatch):
    # only MIRI changed: NIRCam is reported unchanged, its rebuilt manifest notwithstanding
    steps = _Release(monkeypatch, previous=PREV, old={K: 'sha256:a', MAN: 'sha256:m1', M: 'sha256:x'},
                     new={K: 'sha256:a', MAN: 'sha256:m2', M: 'sha256:y'})
    res = _release('--field', 'cosmos', '--tag', 'v1.3', '--notes', 'MIRI redone', '--yes')
    assert res.exit_code == 0, res.output
    assert 'NIRCam: unchanged (1 files)' in res.output
    assert 'MIRI: 1 changed, 0 added, 0 removed, 0 unchanged' in res.output
    assert steps.changes == [('cosmos-v1.3', 'cosmos-v1.2', {'miri/cosmos': True, 'nircam/cosmos': False})]


def test_a_release_whose_manifests_alone_differ_is_identical(monkeypatch):
    # a manifest's bytes change on every rebuild (its timestamp): not a change
    steps = _Release(monkeypatch, previous=PREV, old={K: 'sha256:a', MAN: 'sha256:m1'},
                     new={K: 'sha256:a', MAN: 'sha256:m2'})
    res = _release('--field', 'cosmos', '--tag', 'v1.3', '--notes', 'x', '--yes')
    assert res.exit_code == 1 and 'nothing changed since COSMOS-v1.2' in res.output
    assert steps.order[-1] == ('purge', 'cosmos-v1.3') and steps.changes == []


def test_a_field_release_needs_a_current_manifest_for_every_mosaic(monkeypatch):
    steps = _Release(monkeypatch)
    steps.unmanifested = [{'instrument': 'miri', 'tile': 'full', 'filter': 'f770w', 'pixel_scale': '60mas',
                           'epoch': None, 'reason': 'manifest schema 1'}]
    res = _release('--field', 'cosmos', '--tag', 'v1.3', '--notes', 'x', '--yes')
    assert res.exit_code == 1 and steps.order == []       # refused before the freeze
    assert 'MIRI f770w full 60mas: manifest schema 1' in res.output and 'Re-combine' in res.output


def test_an_instrument_with_drafts_only_is_named_and_left_out(monkeypatch):
    steps = _Release(monkeypatch)
    steps.unreleased = [{'instrument': 'miri', 'drafts': 12}]
    res = _release('--field', 'cosmos', '--tag', 'v1.3', '--notes', 'x', '--yes')
    assert res.exit_code == 0, res.output
    assert 'MIRI: 12 draft mosaics, not released' in res.output
    assert steps.order[0][:3] == ('freeze', 'cosmos-v1.3', ('imaging/cosmos',))


def test_release_of_a_field_is_refused_when_nothing_changed(monkeypatch):
    steps = _Release(monkeypatch, previous=PREV, old={K: 'sha256:a'}, new={K: 'sha256:a'})
    res = _release('--field', 'cosmos', '--tag', 'v1.3', '--notes', 'x', '--yes')
    assert res.exit_code == 1 and 'nothing changed since COSMOS-v1.2' in res.output
    # the frozen rows are removed and nothing is archived or published
    assert steps.order == [('freeze', 'cosmos-v1.3', ('imaging/cosmos',), 'v1.3', 'x'),
                           ('purge', 'cosmos-v1.3')]


def test_a_regridded_field_asks_before_releasing_a_minor(monkeypatch):
    configs = {'cosmos-v1.2': {'tangent_point': [1, 2], 'A1': {'30mas': {'crpix': [1, 1]}}},
               'cosmos-v1.3': {'tangent_point': [1, 2], 'A1': {'30mas': {'crpix': [9, 9]}}}}
    kw = dict(previous=PREV, old={K: 'sha256:a'}, new={K: 'sha256:b'}, configs=configs)

    steps = _Release(monkeypatch, **kw)
    res = _release('--field', 'cosmos', '--tag', 'v1.3', '--notes', 'x', input='n\n')
    assert res.exit_code == 1 and 'tile definitions of cosmos changed' in res.output
    assert 'archive' not in steps.order

    # a new major is the right name for a new grid: no question asked
    steps = _Release(monkeypatch, **{**kw, 'configs': {**configs, 'cosmos-v2.0': configs['cosmos-v1.3']}})
    res = _release('--field', 'cosmos', '--tag', 'v2.0', '--notes', 'x', '--yes')
    assert res.exit_code == 0 and 'tile definitions' not in res.output
    assert steps.order[-1] == ('publish', 'cosmos-v2.0', None)


def test_a_realigned_field_asks_before_releasing_a_minor(monkeypatch):
    cat = 'data/products/nircam/cosmos/astrom_cat_gaia_cosmos.fits'
    kw = dict(previous=PREV, old={K: 'sha256:a', cat: 'sha256:c1'},
              new={K: 'sha256:b', cat: 'sha256:c2'})
    steps = _Release(monkeypatch, **kw)
    res = _release('--field', 'cosmos', '--tag', 'v1.3', '--notes', 'x', input='n\n')
    assert res.exit_code == 1 and 'alignment catalog (NIRCam) of cosmos changed' in res.output
    assert 'archive' not in steps.order
    # a new major is the right name for a new astrometric frame
    steps = _Release(monkeypatch, **kw)
    res = _release('--field', 'cosmos', '--tag', 'v2.0', '--notes', 'x', '--yes')
    assert res.exit_code == 0 and 'alignment catalog' not in res.output
    # the same catalog, or a previous release that carried none, is not a new frame
    for old in ({K: 'sha256:a', cat: 'sha256:c2'}, {K: 'sha256:a'}):
        steps = _Release(monkeypatch, previous=PREV, old=old, new=kw['new'])
        res = _release('--field', 'cosmos', '--tag', 'v1.3', '--notes', 'x', '--yes')
        assert res.exit_code == 0 and 'alignment catalog' not in res.output, res.output


def test_a_resumed_release_is_not_compared_or_refrozen(monkeypatch):
    steps = _Release(monkeypatch, release={'tag': 'cosmos-v1.3', 'version_label': 'v1.3', 'state': 'copying'},
                     previous=PREV, old={K: 'sha256:a'}, new={K: 'sha256:a'})
    res = _release('--field', 'cosmos', '--tag', 'v1.3', '--notes', 'x', '--yes')
    assert res.exit_code == 0, res.output
    assert steps.order == ['archive', 'export', ('publish', 'cosmos-v1.3', None)]


def test_a_release_resumed_before_archiving_is_compared_again(monkeypatch):
    # the freeze landed but the first run stopped before (or declined) the
    # comparison: a resume must not skip it
    steps = _Release(monkeypatch, release={'tag': 'cosmos-v1.3', 'version_label': 'v1.3', 'state': 'frozen'},
                     previous=PREV, old={K: 'sha256:a'}, new={K: 'sha256:a'})
    res = _release('--field', 'cosmos', '--tag', 'v1.3', '--notes', 'x', '--yes')
    assert res.exit_code == 1 and 'nothing changed since COSMOS-v1.2' in res.output
    assert steps.order == [('purge', 'cosmos-v1.3')]


def test_release_warns_when_live_moved_on_before_it_publishes(monkeypatch):
    # the same warning `dr publish` gives, before the chained command's prompt
    _Release(monkeypatch)
    monkeypatch.setattr(D, 'fetch_diff', lambda sb, tag, limit=20: {
        'counts': {'spectrum_gone': 2, 'spectrum_science_changed': 0}})
    res = _release('--nirspec', '--tag', 'v1.0', '--notes', 'first', input='n\n')
    assert res.exit_code == 1 and 'Not published' in res.output
    assert 'Live has moved on since nirspec-v1.0 was frozen: 2 spectrum gone' in res.output
    assert res.output.index('Live has moved on') < res.output.index('Publish NIRSpec')


def test_fetch_release_reads_a_server_from_before_field_releases():
    # PostgREST rejects a select naming a column the table does not have
    class Old:
        def __init__(self):
            self.selects = []

        def table(self, name):
            self.name = name
            return self

        def select(self, cols):
            if self.name == 'dr_releases':
                self.selects.append(cols)
            return self

        def eq(self, *a):
            return self

        def limit(self, n):
            return self

        def execute(self):
            if self.name == 'dr_release_totals':      # such a server has no totals table either
                raise RuntimeError('relation "public.dr_release_totals" does not exist')
            if 'version_label' in self.selects[-1]:
                raise RuntimeError('column dr_releases.retired_at does not exist')
            return SimpleNamespace(data=[{'tag': TAG, 'state': 'frozen'}])

    old = Old()
    assert D.fetch_release(old, TAG) == {'tag': TAG, 'state': 'frozen'}
    # newest columns first (a withdrawal's), then the field releases', then the oldest set
    assert len(old.selects) == 3 and 'replaced_by' in old.selects[0] and 'scope' not in old.selects[2]

    # a current server: an admin's read carries what the freeze held over every program
    class Now(Old):
        def execute(self):
            if self.name == 'dr_release_totals':
                return SimpleNamespace(data=[{'counts': {'spectra': 163}}])
            return SimpleNamespace(data=[{'tag': TAG, 'state': 'frozen', 'counts': {'spectra': 138}}])
    assert D.fetch_release(Now(), TAG) == {'tag': TAG, 'state': 'frozen', 'counts': {'spectra': 138}}
    assert D.fetch_release(Now(), TAG, totals=True) == {'tag': TAG, 'state': 'frozen', 'counts': {'spectra': 138},
                                                        'totals': {'spectra': 163}}

    class Down(Old):
        def execute(self):
            raise RuntimeError('network down')
    with pytest.raises(RuntimeError, match='network down'):
        D.fetch_release(Down(), TAG)


def test_release_of_an_already_published_tag_says_so(monkeypatch):
    steps = _Release(monkeypatch, release={'tag': 'cosmos-v1.3', 'version_label': 'v1.3',
                                           'scope': 'imaging', 'field': 'cosmos', 'state': 'published'})
    res = _release('--field', 'cosmos', '--tag', 'v1.3', '--notes', 'x', '--yes')
    assert res.exit_code == 0 and 'already published' in res.output
    assert steps.order == []


def test_release_refuses_a_tag_frozen_by_the_older_commands(monkeypatch):
    # `dr freeze` / `dr build` leave no version label, and past `frozen` the
    # comparison with the previous release would be skipped
    for state in ('frozen', 'copying', 'ready'):
        steps = _Release(monkeypatch, release={'tag': 'cosmos-v1.3', 'state': state},
                         previous=PREV, old={K: 'sha256:a'}, new={K: 'sha256:b'})
        res = _release('--field', 'cosmos', '--tag', 'v1.3', '--notes', 'x', '--yes')
        assert res.exit_code == 1 and 'not frozen by `dr release`' in res.output
        assert steps.order == []
    # a failed freeze is simply frozen again, with the version
    steps = _Release(monkeypatch, release={'tag': 'cosmos-v1.3', 'state': 'failed'},
                     previous=PREV, old={K: 'sha256:a'}, new={K: 'sha256:b'})
    res = _release('--field', 'cosmos', '--tag', 'v1.3', '--notes', 'x', '--yes')
    assert res.exit_code == 0, res.output
    assert steps.order[0][:4] == ('freeze', 'cosmos-v1.3', ('imaging/cosmos',), 'v1.3')


def test_manifest_hashes_leave_out_the_release_page_figures():
    from .fakes import FakePostgrest
    sb = FakePostgrest(tables={'dr_manifest': [
        {'tag': 'cosmos-v1.2', 'storage_key': K, 'content_hash': 'sha256:a', 'component': 'nircam/cosmos'},
        {'tag': 'cosmos-v1.2', 'storage_key': 'dr/cosmos-v1.2/page/0123456789abcdef/fig.png',
         'content_hash': 'sha256:f', 'component': 'page'},
        {'tag': 'other', 'storage_key': K2, 'content_hash': 'sha256:b', 'component': 'nircam/cosmos'},
    ]})
    assert D.manifest_hashes(sb, 'cosmos-v1.2') == {K: 'sha256:a'}


def test_release_waits_for_a_running_deploy(monkeypatch):
    steps = _Release(monkeypatch, busy=2)
    res = _release('--nirspec', '--tag', 'v1.0', '--notes', 'x', '--yes')
    assert res.exit_code == 0, res.output
    assert res.output.count('waiting') == 2 and steps.order[0][0] == 'freeze'


def test_release_takes_exactly_one_scope_and_real_notes(monkeypatch):
    steps = _Release(monkeypatch)
    assert _release('--tag', 'v1.0', '--notes', 'x').exit_code == 2
    assert _release('--nirspec', '--field', 'cosmos', '--tag', 'v1.0', '--notes', 'x').exit_code == 2
    # a release carries no photometry: the option does not exist
    assert _release('--nirspec', '--photometry', 'cosmos/C', '--tag', 'v1', '--notes', 'x').exit_code == 2
    assert _release('--nirspec', '--tag', 'v1.0', '--notes', '  ').exit_code == 2
    assert _release('--nirspec', '--tag', 'bad tag', '--notes', 'x').exit_code == 2
    assert steps.order == []


def test_field_release_notes_default_to_the_deploy_changelog(monkeypatch):
    steps = _Release(monkeypatch, previous={**PREV, 'frozen_at': '2026-10-01T00:00:00+00:00'},
                     old={K: 'sha256:a'}, new={K: 'sha256:b'})
    asked = {}

    def entries(sb, field, since):
        asked.update(field=field, since=since)
        return [{'id': 7, 'at': '2026-10-05T00:00:00+00:00', 'changelog': 'F444W re-reduced'},
                {'id': 9, 'at': '2026-10-09T00:00:00+00:00', 'changelog': 'added F410M'}]
    monkeypatch.setattr(D, 'field_changelog_since', entries)
    res = _release('--field', 'cosmos', '--tag', 'v1.3', '--yes')
    assert res.exit_code == 0, res.output
    assert asked == {'field': 'cosmos', 'since': '2026-10-01T00:00:00+00:00'}
    assert steps.order[0][-1] == 'F444W re-reduced\nadded F410M'
    assert 'changelog of 2 deploy(s)' in res.output

    # explicit notes win, and the changelog is not read
    monkeypatch.setattr(D, 'field_changelog_since', lambda *a: pytest.fail('read the changelog'))
    steps = _Release(monkeypatch, previous=PREV, old={K: 'sha256:a'}, new={K: 'sha256:b'})
    assert _release('--field', 'cosmos', '--tag', 'v1.3', '--notes', 'mine', '--yes').exit_code == 0
    assert steps.order[0][-1] == 'mine'


def test_field_release_without_notes_or_changelog_is_refused(monkeypatch):
    steps = _Release(monkeypatch, previous=PREV)
    monkeypatch.setattr(D, 'field_changelog_since', lambda sb, field, since: [])
    res = _release('--field', 'cosmos', '--tag', 'v1.3', '--yes')
    assert res.exit_code == 2 and 'pass --notes' in res.output and steps.order == []
    # the NIRSpec release has no deploy changelog to fall back on
    assert _release('--nirspec', '--tag', 'v1.0').exit_code == 2


def test_default_notes_include_a_deploy_the_release_waited_for(monkeypatch):
    # a deploy is running when the release starts: the freeze waits for it and
    # freezes its products, so its changelog entry belongs in the notes
    steps = _Release(monkeypatch, previous=PREV, old={K: 'sha256:a'}, new={K: 'sha256:b'}, busy=1)
    log = [{'id': 7, 'at': '2026-10-05T00:00:00+00:00', 'changelog': 'F444W re-reduced'}]
    reads = []

    def entries(sb, field, since):
        reads.append(len(log))
        if len(reads) == 1:          # the running deploy records its entry before it finishes
            out = list(log)
            log.append({'id': 9, 'at': '2026-10-09T00:00:00+00:00', 'changelog': 'added F410M'})
            return out
        return list(log)
    monkeypatch.setattr(D, 'field_changelog_since', entries)
    res = _release('--field', 'cosmos', '--tag', 'v1.3', '--yes')
    assert res.exit_code == 0, res.output
    assert steps.order[0][-1] == 'F444W re-reduced\nadded F410M'

    # nothing recorded yet, but a deploy of the field is running: wait, do not refuse
    steps = _Release(monkeypatch, previous=PREV, old={K: 'sha256:a'}, new={K: 'sha256:b'})
    running = [True]

    def lease(sb, field):
        was, running[0] = running[0], False      # it finishes during the wait
        return was
    monkeypatch.setattr(main_cli, '_field_deploy_running', lease)

    def late(sb, field, since):
        return [] if running[0] else [{'id': 9, 'at': '2026-10-09T00:00:00+00:00', 'changelog': 'added F410M'}]
    monkeypatch.setattr(D, 'field_changelog_since', late)
    res = _release('--field', 'cosmos', '--tag', 'v1.3', '--yes')
    assert res.exit_code == 0, res.output
    assert steps.order[0][-1] == 'added F410M'


def test_a_resumed_field_release_does_not_need_the_changelog(monkeypatch):
    steps = _Release(monkeypatch, release={'tag': 'cosmos-v1.3', 'version_label': 'v1.3', 'state': 'copying'}, previous=PREV)
    monkeypatch.setattr(D, 'field_changelog_since', lambda *a: pytest.fail('read the changelog'))
    res = _release('--field', 'cosmos', '--tag', 'v1.3', '--yes')
    assert res.exit_code == 0, res.output


def test_field_changelog_since_reads_published_deploys_after_the_cutoff():
    import types
    rows = [
        {'id': 1, 'deployed_at': '2026-09-01T00:00:00+00:00', 'published_at': None, 'changelog': 'old'},
        {'id': 2, 'deployed_at': '2026-10-02T00:00:00+00:00', 'published_at': None, 'changelog': 'b'},
        # a draft published later counts from its publication
        {'id': 3, 'deployed_at': '2026-09-20T00:00:00+00:00',
         'published_at': '2026-10-01T12:00:00Z', 'changelog': 'a'},
    ]

    class Q:
        def __init__(self):
            self.calls = []
            self.not_ = self

        def __getattr__(self, name):
            def step(*a, **k):
                self.calls.append((name, a))
                return self
            return step

        def execute(self):
            return types.SimpleNamespace(data=rows)

    q = Q()
    client = types.SimpleNamespace(table=lambda name: q)
    got = D.field_changelog_since(client, 'cosmos', '2026-10-01T00:00:00+00:00')
    assert [e['changelog'] for e in got] == ['a', 'b']
    assert ('eq', ('field', 'cosmos')) in q.calls and ('eq', ('status', 'published')) in q.calls
    assert ('is_', ('changelog', 'null')) in q.calls
    assert [e['id'] for e in D.field_changelog_since(client, 'cosmos', None)] == [1, 3, 2]
    assert D.notes_from_changelog(got + got) == 'a\nb'


def test_release_labels_never_show_a_bare_version():
    assert D.release_key('v1.3', field='goods-n') == 'goods-n-v1.3'
    assert D.release_key('v1.0') == 'nirspec-v1.0'
    row = {'tag': 'goods-n-v1.3', 'scope': 'imaging', 'field': 'goods-n', 'version_label': 'v1.3'}
    assert D.release_label(row) == 'GOODS-N imaging release v1.3'
    assert D.release_label(row, short=True) == 'GOODS-N-v1.3'
    assert D.release_label({'tag': 'nirspec-v1.0', 'scope': 'nirspec', 'version_label': 'v1.0'}) == \
        'NIRSpec release v1.0'
    # a release that predates the labels is named by its tag
    assert D.release_label({'tag': 'DR2026.1', 'scope': 'nirspec'}) == 'DR2026.1'
    assert (D.version_major('v1.3'), D.version_major('v10'), D.version_major('seed')) == ('1', '10', None)


def test_tiling_ignores_everything_but_the_grids():
    base = {'tangent_point': [1, 2], 'filters': ['f444w'], 'bkg': {'n_iterations': 3},
            'A1': {'30mas': {'crpix': [1, 1], 'naxis': [5, 5]}}}
    assert D.tiling_of(base) == D.tiling_of({**base, 'filters': ['f444w', 'f410m'],
                                             'bkg': {'n_iterations': 9}})
    assert D.tiling_of(base) != D.tiling_of({**base, 'A1': {'30mas': {'crpix': [2, 1], 'naxis': [5, 5]}}})
    assert D.tiling_of(base) != D.tiling_of({**base, 'B1': {'corners': [[0, 0]]}})


def test_the_same_tiles_declared_in_grids_are_the_same_tiling():
    tile = {'30mas': {'crpix': [1, 1], 'naxis': [5, 5]}}
    old = {'tangent_point': [150.1, 2.2], 'filters': ['f444w'],
           'fiducial_tiles': ['A1'],
           'A1': {**tile, 'rotation': 20, 'fiducial': True},
           'primer': {**tile, 'tangent_point': [150.12, 2.33]}}
    new = {'tiling': {'default': 'cw',
                      'cw': {'tangent_point': [150.1, 2.2], 'rotation': 20,
                             'tiles': {'A1': tile}},
                      'primer': {'tangent_point': [150.12, 2.33],
                                 'tiles': {'primer': tile}}},
           'nircam': {'filters': ['f444w']}}
    assert D.tiling_of(old) == D.tiling_of(new)
    moved = {'tiling': {**new['tiling'],
                        'cw': {**new['tiling']['cw'], 'rotation': 21}}}
    assert D.tiling_of(moved) != D.tiling_of(new)
    # a grid of one tile given directly is that tile
    direct = {'tiling': {**new['tiling'],
                         'primer': {'tangent_point': [150.12, 2.33], **tile}}}
    assert D.tiling_of(direct) == D.tiling_of(new)

    # a tile an older config kept in an instrument's table is the same tile
    inner = {'tangent_point': [150.1, 2.2], 'miri': {'B2': tile}}
    assert D.tiling_of(inner) == D.tiling_of(
        {'tiling': {'main': {'tangent_point': [150.1, 2.2], 'tiles': {'B2': tile}}}})
    cells = {'tiling': {'cells': {'skymap': 'roman', 'region': '149p03'}}}
    assert D.tiling_of(cells) == D.tiling_of({'region': '149p03'})
    assert D.tiling_of(cells) != D.tiling_of(
        {'tiling': {'cells': {'skymap': 'roman', 'region': '261p72'}}})


def test_a_grid_by_rule_is_part_of_the_tiling():
    rule = {'scheme': 1, 'tangent_point': [150.1, 2.2], 'pixel_scale': '30mas',
            'naxis': [20000, 20000], 'overlap': 400}
    a = {'tiling': {'cos': rule}, 'nircam': {'filters': ['f444w']}}
    assert D.tiling_of(a) == {'grid:cos': {
        **rule, 'rotation': 0.0, 'overlap': [400, 400]}}
    # another spelling of the same rule is the same tiling
    spelled = {**rule, 'rotation': 0, 'overlap': [400, 400],
               'tangent_point': (150.1, 2.2)}
    assert D.tiling_of({'tiling': {'cos': spelled}}) == D.tiling_of(a)
    assert D.tiling_of(a) != D.tiling_of({'tiling': {'cos': {**rule, 'rotation': 5}}})
    assert D.tiling_of(a) == D.tiling_of({**a, 'nircam': {'filters': ['f200w']}})
    assert D.tiling_of(a) != D.tiling_of({'tiling': {'cos': {**rule, 'overlap': 800}}})


# ---------------------------------------------------------------------------
# dr retire: a field release keeps its record and gives up its mosaics
# ---------------------------------------------------------------------------

import campfire.archive as A

FIELD_REL = {'tag': 'cosmos-v1.2', 'scope': 'imaging', 'field': 'cosmos', 'version_label': 'v1.2',
             'state': 'published'}


class _Retire:
    def __init__(self, monkeypatch, *, release, plan=(), osn=True):
        self.order = []
        self.release = dict(release) if release else None
        monkeypatch.setattr(main_cli, '_dr_client', lambda local, what: ({}, object()))
        monkeypatch.setattr(main_cli, '_dr_osn_s3',
                            lambda config, **kw: ('s3', 'bucket') if osn else (None, 'no credentials'))
        monkeypatch.setattr(D, 'fetch_release', lambda sb, tag, **kw: self.release)

        def retire(sb, tag):
            self.order.append(('retire', tag))
            self.release['state'] = 'retired'
            return self.release
        monkeypatch.setattr(D, 'retire_release', retire)
        monkeypatch.setattr(D, 'retire_archive_plan', lambda sb, tag: self.order.append('plan') or list(plan))

        def collect(sb, s3, bucket, rows, tag=None, log=None):
            self.order.append(('collect', len(rows), tag))
            return {'collected': len(rows)}
        monkeypatch.setattr(A, 'collect', collect)


def _retire(*args, input=None):
    return CliRunner().invoke(main_cli.cli, ['dr', 'retire', *args], input=input)


PLAN = [{'id': 1, 'storage_key': 'archive/aa/x_sci.fits.gz', 'stored_size_bytes': 10, 'backend': 'osn'},
        {'id': 2, 'storage_key': 'archive/bb/y_sci.fits.gz', 'size_bytes': 20, 'backend': 'osn'}]


def test_retire_flips_the_release_then_deletes_its_files_without_a_tag(monkeypatch):
    steps = _Retire(monkeypatch, release=FIELD_REL, plan=PLAN)
    res = _retire('cosmos-v1.2', '--yes')
    assert res.exit_code == 0, res.output
    # no tag on the collection: a tag would leave the release `purging`
    assert steps.order == [('retire', 'cosmos-v1.2'), 'plan', ('collect', 2, None)]
    assert 'Deleted 2 file(s)' in res.output


def test_retire_asks_first_and_names_the_release(monkeypatch):
    steps = _Retire(monkeypatch, release=FIELD_REL, plan=PLAN)
    res = _retire('cosmos-v1.2', input='n\n')
    assert res.exit_code == 1 and steps.order == []
    assert 'COSMOS imaging release v1.2' in res.output and 'for good' in res.output


def test_retire_again_resumes_the_deletion_without_asking(monkeypatch):
    steps = _Retire(monkeypatch, release={**FIELD_REL, 'state': 'retired'}, plan=PLAN[:1])
    res = _retire('cosmos-v1.2')
    assert res.exit_code == 0, res.output
    assert steps.order == ['plan', ('collect', 1, None)]


def test_retire_refuses_other_scopes_and_states(monkeypatch):
    steps = _Retire(monkeypatch, release={'tag': 'nirspec-v1.0', 'scope': 'nirspec', 'state': 'published'})
    res = _retire('nirspec-v1.0', '--yes')
    assert res.exit_code == 1 and 'only a field release is retired' in res.output and steps.order == []
    steps = _Retire(monkeypatch, release={**FIELD_REL, 'state': 'ready'})
    res = _retire('cosmos-v1.2', '--yes')
    assert res.exit_code == 1 and 'only a published release is retired' in res.output and steps.order == []
    steps = _Retire(monkeypatch, release=None)
    assert _retire('nope', '--yes').exit_code == 1 and steps.order == []


def test_retire_without_credentials_changes_nothing(monkeypatch):
    steps = _Retire(monkeypatch, release=FIELD_REL, plan=PLAN, osn=False)
    res = _retire('cosmos-v1.2', '--yes')
    assert res.exit_code == 2 and steps.order == [] and '--keep-archive' in res.output


def test_retire_keep_archive_and_local_leave_the_files(monkeypatch):
    steps = _Retire(monkeypatch, release=FIELD_REL, plan=PLAN, osn=False)
    res = _retire('cosmos-v1.2', '--yes', '--keep-archive')
    assert res.exit_code == 0, res.output
    assert steps.order == [('retire', 'cosmos-v1.2')]
    steps = _Retire(monkeypatch, release=FIELD_REL, plan=PLAN)
    res = _retire('cosmos-v1.2', '--yes', '--local')
    assert res.exit_code == 0 and steps.order == [('retire', 'cosmos-v1.2')]


def test_a_retired_release_is_terminal_in_the_hints_and_the_build(monkeypatch):
    assert 'retired' in D.next_step_hint(TAG, 'retired')
    assert 'retired' in D.FREEZE_TERMINAL_STATES
    steps = _Steps(monkeypatch, release={'tag': TAG, 'state': 'retired'})
    res = _build()
    assert res.exit_code == 1 and 'never rebuilt' in res.output and steps.order == []
