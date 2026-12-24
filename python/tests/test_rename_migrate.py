"""campfire deploy rename-migrate: the CLI around migrate_renamed_observation.

The migration itself is guarded in supabase/tests/check_rename_migration.sql;
these tests cover the RPC call shape, the report, and the CLI's refusal and
confirmation flow.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from campfire.deploy import rename_migrate as rm


def _report(**over):
    r = {
        'old': 'cosmos_ddt', 'new': 'dd6585', 'field': 'cosmos',
        'old_program': 'cosmos_ddt', 'new_program': 'dd6585',
        'targets': {'old': 336, 'new': 340, 'paired': 330, 'old_only': 6,
                    'new_only': 10, 'object_mismatch': 0},
        'spectra': {'paired': 600, 'marks_copy': 3},
        'comments': {'to_new_target': 5, 'to_object': 1, 'stranded': 0},
        'audit': {'targets': 2, 'spectra': 4},
        'reviewed_objects': 80, 'grants': 2, 'share_links': 0,
        'programs_public': {'old': False, 'new': False},
        'at_risk_objects': [], 'blockers': [], 'applied': False,
    }
    r.update(over)
    return r


def _client(*responses):
    sb = MagicMock()
    sb.rpc.return_value.execute.side_effect = [MagicMock(data=d) for d in responses]
    return sb


def test_plan_calls_the_rpc_without_writing():
    sb = _client(_report())
    rm.plan(sb, 'cosmos_ddt', 'dd6585')
    name, params = sb.rpc.call_args[0]
    assert name == 'migrate_renamed_observation'
    assert params == {'p_old': 'cosmos_ddt', 'p_new': 'dd6585',
                      'p_apply': False, 'p_force': False}


def test_report_names_blockers_and_at_risk_objects():
    text = rm.format_report(_report(
        at_risk_objects=['J100000.00+020000.0'],
        blockers=['1 object(s) ... would be orphaned'],
    ))
    assert 'J100000.00+020000.0' in text
    assert 'BLOCKER: 1 object(s)' in text
    assert '330 paired of 336 old / 340 new' in text
    assert 'do-not-use marks to copy: 3' in text


def _run(args, sb):
    from campfire.deploy.cli import deploy_group
    with patch('campfire.deploy.cli.load_config', return_value={}), \
         patch('campfire.deploy.cli._gate_admin'), \
         patch('campfire.deploy.cli.get_supabase_client', return_value=sb), \
         patch('campfire.deploy.cli.get_user_id_from_token', return_value='u'), \
         patch('campfire.deploy.supabase.log_deploy_event') as log:
        res = CliRunner().invoke(deploy_group, ['rename-migrate', *args])
    return res, log


def test_cli_default_is_a_dry_run():
    sb = _client(_report())
    res, log = _run(['--from', 'cosmos_ddt', '--to', 'dd6585'], sb)
    assert res.exit_code == 0, res.output
    assert 'Dry run' in res.output
    assert sb.rpc.call_count == 1
    log.assert_not_called()


def test_cli_apply_refuses_on_blockers_without_force():
    sb = _client(_report(blockers=['x']))
    res, _ = _run(['--from', 'cosmos_ddt', '--to', 'dd6585', '--apply', '--yes'], sb)
    assert res.exit_code == 1
    assert sb.rpc.call_count == 1  # plan only, no apply call


def test_cli_apply_writes_and_logs():
    sb = _client(_report(), _report(applied=True, written={'comments_to_new_target': 5}))
    res, log = _run(['--from', 'cosmos_ddt', '--to', 'dd6585', '--apply', '--yes'], sb)
    assert res.exit_code == 0, res.output
    assert sb.rpc.call_args[0][1]['p_apply'] is True
    assert log.call_args.kwargs['metadata']['scope'] == 'rename_migrate'
    assert 'deploy remove --obs cosmos_ddt' in res.output
