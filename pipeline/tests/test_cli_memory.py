"""Phase 4 CLI plumbing: the -mem options, policy threading and parity.

The resolver arithmetic and its seams live in ``test_memory.py``; this file
covers the wiring: every parallel command accepts ``--memory``/``--memory-margin``,
the CLI builds one :class:`MemoryPolicy` per invocation and threads it into
each stage, ``None`` when the flag is absent (today's behavior exactly), and
the steps the shipped profiles document as unmeasured (``linefit.fit``) honor
``-p`` silently while genuinely unmeasured sites still warn.

Site-level end-to-end behavior (a real observation under a tight budget) is
the manual validation of Phase 5; here the dispatch sites are captured.
"""
import types

import click
import pytest
from click.testing import CliRunner

from campfire_pipeline.common.memory import (
    GB, MemoryPolicy, load_profiles, parse_memory, parse_margin, resolve,
)
from campfire_pipeline.nirspec import cli
from campfire_pipeline.nirspec import (
    linefit_stage, stage1 as stage1_mod, stage2 as stage2_mod,
    stage3 as stage3_mod, stuck_shutters as stuck_mod,
)
from campfire_pipeline.common import parallel as parallel_mod

RUNNER = CliRunner()


def _fake_obs():
    """The little Observation surface the command bodies touch."""
    return types.SimpleNamespace(name='x', workspace_dir='/tmp/w')

BUDGETED_COMMANDS = ('run', 'stage1', 'stage2a', 'stage2b', 'stage3', 'zfit',
                     'linefit', 'detect-stuck')


@pytest.fixture
def wiring(monkeypatch):
    """Patch the CLI's setup seams and every stage entry point.

    Returns the capture dict ``{command: kwargs}`` plus the dispatch capture
    list used by the detect-stuck test.
    """
    calls = {}
    dispatched = []

    def rec(name, result=None):
        def fn(*a, **k):
            calls[name] = k
            return result if result is not None else {}
        return fn

    monkeypatch.setattr(cli, '_setup',
                        lambda config, name: (None, _fake_obs(), None))
    monkeypatch.setattr(cli, '_apply_modes', lambda *a, **k: None)
    monkeypatch.setattr(cli, 'get_stage_config', lambda *a, **k: {})
    monkeypatch.setattr(cli, '_run_summary', lambda *a, **k: None)
    monkeypatch.setattr(cli, '_fit_redshifts', rec('zfit'))
    monkeypatch.setattr(stage1_mod, 'run_stage1', rec('stage1'))
    monkeypatch.setattr(stage2_mod, 'run_stage2a', rec('stage2a'))
    monkeypatch.setattr(stage2_mod, 'run_stage2b', rec('stage2b'))
    monkeypatch.setattr(stage3_mod, 'run_stage3', rec('stage3'))
    monkeypatch.setattr(
        linefit_stage, 'run_linefit',
        rec('linefit', result={'fit': 0, 'skipped_uptodate': 0,
                               'skipped_no_z': 0, 'failed': 0}))
    monkeypatch.setattr(linefit_stage, 'resolve_linefit_observation',
                        lambda name, cfg: object())
    monkeypatch.setattr(cli, 'load_config', lambda *a, **k: {})
    monkeypatch.setattr(cli, 'setup_environment', lambda *a, **k: None)
    monkeypatch.setattr(stuck_mod, 'detect_stuck_shutters', rec('stuck'))

    def fake_dispatch(fn, tasks, **k):
        dispatched.append(k.get('n_processes'))
        return []

    monkeypatch.setattr(parallel_mod, 'dispatch', fake_dispatch)
    return {'calls': calls, 'dispatched': dispatched}


# -- the option surface ---------------------------------------------------------

@pytest.mark.parametrize('name', BUDGETED_COMMANDS)
def test_budget_options_on_every_parallel_command(name):
    cmd = cli.main.commands[name]
    opts = {p.name: p for p in cmd.params}
    assert 'memory' in opts and 'memory_margin' in opts
    assert opts['memory'].opts == ['--memory', '-mem']


def test_memory_policy_helper():
    # no --memory: None, today's behavior exactly
    assert cli._memory_policy(4, None, None) is None
    p = cli._memory_policy(4, '16G', None)
    assert isinstance(p, MemoryPolicy)
    assert p.budget == parse_memory('16G')
    assert p.margin == parse_margin('15%', p.budget)
    assert cli._memory_policy(4, '16G', '2G').margin == 2 * GB
    with pytest.raises(click.BadParameter):
        cli._memory_policy(4, '16MB', None)


# -- parity: no -mem is exactly today ------------------------------------------

def test_run_threads_no_policy_without_mem(wiring):
    res = RUNNER.invoke(cli.main, ['run', '--obs', 'x', '--all', '-p', '8'])
    assert res.exit_code == 0, res.output
    for name in ('stage1', 'stage2a', 'stage2b', 'stage3'):
        assert wiring['calls'][name]['memory_policy'] is None
        assert wiring['calls'][name]['n_processes'] == 8
    # zfit stays serial and takes no policy at all
    assert 'memory_policy' not in wiring['calls']['zfit']
    assert wiring['calls']['zfit']['n_processes'] == 8
    assert 'inert' not in res.output


def test_run_threads_policy_with_mem(wiring):
    res = RUNNER.invoke(cli.main, ['run', '--obs', 'x', '--all', '--linefit',
                                   '-p', '8', '-mem', '16G',
                                   '--memory-margin', '2G'])
    assert res.exit_code == 0, res.output
    for name in ('stage1', 'stage2a', 'stage2b', 'stage3', 'linefit'):
        policy = wiring['calls'][name]['memory_policy']
        assert isinstance(policy, MemoryPolicy)
        assert policy.budget == parse_memory('16G')
        assert policy.margin == 2 * GB
        assert policy.max_p == 8
    # zfit stays serial: the flag is inert but announced
    assert wiring['calls']['zfit']['n_processes'] == 8
    assert 'inert' in res.output


def test_stage1_and_linefit_thread_policy(wiring):
    res = RUNNER.invoke(cli.main, ['stage1', '--obs', 'x', '-p', '4'])
    assert res.exit_code == 0, res.output
    assert wiring['calls']['stage1']['memory_policy'] is None

    res = RUNNER.invoke(cli.main, ['linefit', '--obs', 'x', '-p', '4',
                                   '-mem', '64G'])
    assert res.exit_code == 0, res.output
    assert isinstance(wiring['calls']['linefit']['memory_policy'], MemoryPolicy)


def test_zfit_announces_inert_budget_only_when_set(wiring):
    res = RUNNER.invoke(cli.main, ['zfit', '--obs', 'x', '-p', '4'])
    assert res.exit_code == 0, res.output
    assert 'inert' not in res.output
    res = RUNNER.invoke(cli.main, ['zfit', '--obs', 'x', '-p', '4', '-mem', '16G'])
    assert res.exit_code == 0, res.output
    assert 'inert' in res.output


# -- a real dispatch site end to end -------------------------------------------

def test_detect_stuck_dispatch_sites_honor_the_budget(wiring, monkeypatch):
    # fake observation with no canonicals: only the resample dispatch runs
    fake = types.SimpleNamespace(name='x', discover_files=lambda **kw: [])
    monkeypatch.setattr(cli, '_setup',
                        lambda config, name: (None, fake, None))
    monkeypatch.setattr(cli, 'Observation',
                        types.SimpleNamespace(group_files=lambda f: f))

    res = RUNNER.invoke(cli.main, ['detect-stuck', '--obs', 'x', '-p', '4'])
    assert res.exit_code == 0, res.output
    assert wiring['dispatched'] == [4]          # parity: -p everywhere

    res = RUNNER.invoke(cli.main, ['detect-stuck', '--obs', 'x', '-p', '4',
                                   '-mem', '512M'])
    assert res.exit_code == 0, res.output
    # detect-stuck.resample aliases stage2a.resample (~272M/task): a 512M
    # budget leaves 435M effective -> 1 worker, under the -p ceiling of 4
    assert wiring['dispatched'][-1] == 1
    assert wiring['calls']['stuck']['memory_policy'].budget == parse_memory('512M')


# -- documented-unmeasured steps stay quiet (choice (b)) ------------------------

def test_documented_unmeasured_silent_with_shipped_profiles(capsys):
    profiles = load_profiles()          # the cache identity carries not_measured
    assert resolve('linefit.fit', 4, parse_memory('16G'), 0, profiles) == 4
    assert 'WARNING' not in capsys.readouterr().out


def test_unmeasured_warns_with_explicit_profiles(capsys):
    # an explicit profile dict carries no not_measured list: the warning stays
    assert resolve('linefit.fit', 4, parse_memory('16G'), 0, {}) == 4
    assert 'WARNING' in capsys.readouterr().out