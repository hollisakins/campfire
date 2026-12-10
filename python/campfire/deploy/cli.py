"""
Click CLI for CAMPFIRE deployment.

Usage (as subcommand of campfire):
    campfire deploy --obs ember_uds_p4
    campfire deploy --obs ember_uds_p4 --dry-run
    campfire deploy --obs ember_uds_p4 --supabase-only
    campfire deploy --obs ember_uds_p4 --force-overwrite --auto-approve
    campfire deploy --obs ember_uds_p4 --no-shutters
    campfire deploy --obs ember_uds_p4 --skip-astrometry
    campfire deploy --obs ember_uds_p4 --source-ids 12345 67890

    campfire deploy json  --obs ember_uds_p4 --source-ids 12345
    campfire deploy zfit  --obs ember_uds_p4 --force-overwrite
    campfire deploy thumbnails --obs ember_uds_p4
    campfire deploy slits --obs ember_uds_p4
    campfire deploy remove --obs ember_uds_p4 --dry-run

    campfire deploy objects                    # reconcile (default)
    campfire deploy objects reconcile --field cosmos
    campfire deploy objects rebuild --field cosmos --force  # escape hatch

Multiple observations are processed serially:
    campfire deploy --obs ember_uds_p4 ember_uds_p5 ember_uds_p6
    campfire deploy json --obs ember_uds_p4 ember_uds_p5
"""

import os
import sys

import click

from campfire.deploy.config import load_config, load_programs, resolve_imaging_config, resolve_photometry_config, resolve_tiles_dir
from campfire.modality import (
    IMAGING, SPECTROSCOPY, ModalityGroup, normalize_names, resolve_instruments,
    resolve_products,
)


class _VariadicOption(click.Option):
    """Click option that consumes multiple space-separated values after a single flag."""

    def add_to_parser(self, parser, ctx):
        super().add_to_parser(parser, ctx)
        name = self.opts[-1]
        opt = parser._long_opt.get(name)
        if opt is None:
            return
        original_process = opt.process

        def _eat_remaining(value, state):
            original_process(value, state)
            while state.rargs and not state.rargs[0].startswith('-'):
                original_process(state.rargs.pop(0), state)

        opt.process = _eat_remaining


def _parse_source_ids(ctx, param, value):
    """Convert space-separated, comma-separated, or repeated flag values to int tuple."""
    if not value:
        return None
    result = []
    for item in value:
        for part in item.replace(',', ' ').split():
            try:
                result.append(int(part))
            except ValueError:
                raise click.BadParameter(f"'{part}' is not a valid integer.")
    return tuple(result) if result else None


from campfire.deploy.deploy import (
    deploy_json,
    deploy_observation,
    deploy_pointings,
    deploy_shutters,
    deploy_slits,
    deploy_thumbnails,
    deploy_zfit,
)
from campfire.deploy.supabase import (
    get_supabase_client, upsert_programs, refresh_filter_options,
    refresh_programs_overview, refresh_observations_overview, get_latest_deployment_id,
    get_field_deployment_ids, set_deployment_status, get_user_id_from_token,
)


def _gate_admin(config: dict, *, what: str = 'Deploy') -> None:
    """Verify the deployer is an admin THROUGH the actual write client.

    *what* names the command in the refusal (default ``Deploy``); other
    admin-only verbs (``campfire archive gc``) reuse the gate with their own.

    Calls ``is_admin()`` via the same Supabase client the deploy will write
    with, so the gate and the writes share one identity + target + token — a
    gate pass therefore guarantees the writes pass. (The old gate hit
    ``/auth/whoami`` with a separately-resolved token, which could pass while
    the writes were rejected.)

    Skipped for service-role / local clients: they bypass RLS (god-mode), and
    ``is_admin()`` would falsely return false there because ``auth.uid()`` is
    NULL under the service role.
    """
    from postgrest.exceptions import APIError
    from campfire.deploy.supabase import get_supabase_client

    mode = config.get('supabase', {}).get('_auth_mode')
    if mode in ('service_role', 'local'):
        return

    client = get_supabase_client(config)
    try:
        resp = client.rpc('is_admin').execute()
    except APIError as e:
        code = getattr(e, 'code', '') or ''
        message = getattr(e, 'message', None) or str(e)
        if code in ('PGRST301', 'PGRST303') or 'jwt' in message.lower():
            print("Error: Your login session is invalid or expired. "
                  "Run: campfire login")
        else:
            print(f"Error: Failed to verify admin status: {message}")
        sys.exit(1)

    if not resp.data:
        tm = config.get('supabase', {}).get('_token_manager')
        email = tm.get_user_email() if tm else None
        print(f"Error: {what} requires admin privileges.")
        if email:
            print(f"  Logged in as: {email}")
        print("  Contact an administrator to request access.")
        sys.exit(1)


# ---------------------------------------------------------------------------
# Shared option decorators for subcommands
# ---------------------------------------------------------------------------

def shared_options(f):
    """Decorator: --config, --obs, --dry-run, --local."""
    f = click.option('--config', 'config_path', default=None,
                     help='Path to deploy config TOML.')(f)
    f = click.option('--obs', required=True, multiple=True, type=str,
                     cls=_VariadicOption,
                     help='Observation name(s) (e.g. ember_uds_p4).')(f)
    f = click.option('--dry-run', is_flag=True,
                     help='Show what would happen without making changes.')(f)
    f = click.option('--local', is_flag=True,
                     help='Use local Supabase (127.0.0.1:54321).')(f)
    return f


def _lifecycle_options(f):
    """Decorator for publish / revoke: like shared_options, but --obs is optional
    because --field is the alternative (exactly one is checked at run time)."""
    f = click.option('--config', 'config_path', default=None,
                     help='Path to deploy config TOML.')(f)
    f = click.option('--obs', multiple=True, type=str, cls=_VariadicOption,
                     help='Observation name(s) (e.g. ember_uds_p4).')(f)
    f = click.option('--dry-run', is_flag=True,
                     help='Show what would happen without making changes.')(f)
    f = click.option('--local', is_flag=True,
                     help='Use local Supabase (127.0.0.1:54321).')(f)
    return f


def _lifecycle_instrument_option(f):
    """``--instrument`` for publish / revoke --field, as `campfire push im` declares it."""
    return click.option(
        '--instrument', 'instruments', multiple=True, cls=_VariadicOption,
        help=f"With --field: only these instruments' deployments "
             f"({', '.join(IMAGING.instruments)}; default: every instrument of the field).")(f)


def _resolve_local(ctx, local: bool) -> bool:
    """Let top-level ``deploy --local`` propagate into subcommands.

    Accepts either ``campfire deploy --local <sub>`` (stored in ctx.obj)
    or ``campfire deploy <sub> --local`` (subcommand flag).
    """
    return bool(local) or bool((ctx.obj or {}).get('local', False))


def _resolve_service_role(ctx) -> bool:
    """Whether the explicit service-role escape hatch is engaged.

    True when the top-level ``--service-role`` flag was passed (stored in ctx.obj)
    or ``CAMPFIRE_DEPLOY_MODE=service-role`` is set. The env var is the universal
    switch (works for every subcommand); the flag is convenience sugar for the
    main deploy command. Either way it is an explicit opt-in — a service-role key
    merely present in the environment does NOT engage it (issue #250).
    """
    if (ctx.obj or {}).get('service_role', False):
        return True
    raw = (os.environ.get('CAMPFIRE_DEPLOY_MODE') or '').strip().lower().replace('-', '_')
    return raw in ('service_role', 'servicerole')


def _announce_auth_mode(config: dict) -> None:
    """Print the resolved deploy auth mode + where uploads land (issue #250 #4).

    Makes the login/presigned vs service-role/direct choice obvious and
    non-surprising up front, instead of silently inferring it from ambient creds.
    """
    sb = config.get('supabase', {})
    mode = sb.get('_auth_mode')
    if mode == 'login':
        tm = sb.get('_token_manager')
        email = tm.get_user_email() if tm else None
        who = f" as {email}" if email else ""
        print(f"Deploy auth: login{who} → presigned uploads (no local write keys).")
    elif mode == 'service_role':
        print("Deploy auth: service-role → direct uploads via local S3 creds "
              "(RLS bypassed).")
    elif mode == 'local':
        print("Deploy auth: local Supabase → direct uploads via local S3 creds.")


def _run_deploy_flow(fn, *args, **kwargs):
    """Run one deploy flow, surfacing the deploy lease (data releases P1).

    A live lease held by another deploy of the same scope is a clean refusal
    (exit 1 with who/where/since and the --steal-lease way out), not a
    traceback; so is a database refusing the lease because it serves another
    catalog model than this client writes. Any abnormal exit after the lease was taken — an exception,
    Ctrl-C, a sys.exit inside the flow — releases the leases this process still
    holds, so a cleanly aborted deploy does not leave a 30-minute lease behind
    (a hard crash cannot release and simply goes stale).
    """
    from campfire.catalog_model import CatalogModelMismatch
    from campfire.deploy.supabase import DeployScopeBusy, release_active_leases
    try:
        return fn(*args, **kwargs)
    except DeployScopeBusy as e:
        release_active_leases()
        print()
        print(f"Error: {e.describe()}")
        sys.exit(1)
    except CatalogModelMismatch as e:
        # The database refused the lease: this client writes another catalog
        # model. Nothing was written.
        release_active_leases()
        print()
        print(f"Error: {e}")
        sys.exit(1)
    except BaseException:
        n = release_active_leases()
        if n:
            print(f"  (released {n} deploy lease(s) on abort)")
        raise


def _under_observation_lease(config: dict, obs_name: str, dry_run: bool, fn, /, *args, **kwargs):
    """Run a standalone per-observation writer under the observation's deploy lease.

    The full `campfire deploy --obs` takes the lease itself; the standalone
    `deploy json` / `zfit` / `lines` commands write registry rows, spectra and
    line fits too, so they hold it as well: begin_deploy_scope refuses while a
    data-release freeze runs, and a live lease makes the freeze refuse, so no
    freeze can snapshot one of them half-way (Codex on #599). Claimed on
    success (the scope changed), released on any failure; dry runs skip it.
    """
    return _under_scope_lease(config, 'observation', obs_name, dry_run, fn, *args, **kwargs)


def _under_scope_lease(config: dict, scope_type: str, scope_key: str, dry_run: bool, fn, /, *args, **kwargs):
    """`_under_observation_lease` for any deploy scope ('observation' / 'field')."""
    return _under_scope_leases(config, [(scope_type, scope_key)], dry_run, fn, *args, **kwargs)


def _under_scope_leases(config: dict, scopes, dry_run: bool, fn, /, *args, **kwargs):
    """Run a standalone catalog writer under a deploy lease on every scope in `scopes`.

    The helper's own parameters are positional-only, so the writer's
    keyword arguments (``dry_run=`` above all) pass through to it untouched.

    No writer runs without its lease: the lease is what keeps a data-release
    freeze from snapshotting it half-way, so a lease that could not be taken
    (busy, or begin failing on an RPC error) refuses the command (exit 1)
    rather than running unguarded (Codex on #599). Claimed on success,
    released on any failure.
    """
    if dry_run:
        return fn(*args, **kwargs)
    from campfire.deploy.supabase import ScopeLease, get_supabase_client, get_user_id_from_token

    def run():
        client = get_supabase_client(config)
        actor = get_user_id_from_token(config)
        leases = []
        try:
            for scope_type, scope_key in dict.fromkeys(scopes):
                lease = ScopeLease(client, scope_type, scope_key, actor=actor)
                lease.begin()      # fails closed: DeployScopeBusy / DeployScopeUnavailable -> exit 1
                leases.append(lease)
            out = fn(*args, **kwargs)
        except BaseException:
            for lease in leases:
                lease.release()
            raise
        for lease in leases:
            lease.claim()
        return out
    return _run_deploy_flow(run)


def _confirm_then_lease(config: dict, field: str, dry_run: bool, yes: bool, fn, /, *args):
    """Run an interactive objects edit (split / merge): preview and confirm
    with NO lease held, then apply under the field lease.

    A lease held across the prompt would block deploys, freezes and publishes
    for as long as the operator sits at it (or after they walk away; the
    heartbeat keeps it live). The applying run re-reads every row under the
    lease and prints the plan it applies.
    """
    if not dry_run and not yes and sys.stdin.isatty():
        fn(*args, dry_run=True, yes=False)
        click.confirm("Apply?", abort=True)
    return _under_scope_lease(config, 'field', field, dry_run, fn, *args, dry_run=dry_run, yes=True)


def _fmt_bytes(n: int | float) -> str:
    """Human-readable byte count."""
    n = float(n)
    for unit in ('B', 'KB', 'MB', 'GB', 'TB', 'PB'):
        if abs(n) < 1024 or unit == 'PB':
            return f"{n:.2f} {unit}" if unit != 'B' else f"{int(n)} B"
        n /= 1024
    return f"{n:.2f} PB"


def source_ids_option(f):
    """Decorator: --source-ids."""
    f = click.option('--source-ids', multiple=True, type=str, default=None,
                     cls=_VariadicOption, callback=_parse_source_ids,
                     help='Deploy only specific source IDs.')(f)
    return f


def _field_deploy_instruments(field, instrument_names):
    """The imaging instruments one ``campfire deploy --field`` covers, one deploy
    each: those named by ``--instrument``, else every instrument with products
    of the field on this machine. With nothing on disk the first instrument of
    the vocabulary is returned, so its deploy reports the directory it expected.
    """
    if instrument_names:
        return resolve_instruments(IMAGING, instrument_names)
    from campfire.deploy.nircam import instruments_on_disk
    return instruments_on_disk(field) or list(IMAGING.instruments)[:1]


def _field_deploy_products(field, product_names, tiles, filter_names, no_mosaics,
                           instruments=('nircam',)):
    """Resolve a field deploy's ``--products`` / ``--no-mosaics`` / ``--tile``
    against the `campfire push im` vocabulary of ``instruments``, before any
    network call.

    ``--no-mosaics`` is shorthand for every product but mosaics. ``--tile``
    narrows mosaics, so it needs them in the selection, and a tile that names no
    deployable mosaic of the field is a usage error, as for ``push im --tile``.
    """
    if no_mosaics and product_names:
        raise click.UsageError('--no-mosaics is shorthand for --products exposures,expmaps; '
                               'use one or the other.')
    products = resolve_products(IMAGING, list(instruments), product_names, verb='push')
    if no_mosaics:
        products = [p for p in products if p != 'mosaics']
    tile_list = normalize_names(tiles)
    if tile_list:
        if 'mosaics' not in products:
            raise click.UsageError('--tile narrows mosaics; exposures and expmaps cover the '
                                   'whole field. Add mosaics to --products, or drop --tile.')
        from campfire.deploy.push import field_mosaic_tiles
        filters = [f.lower() for f in normalize_names(filter_names)] or None
        try:
            have = field_mosaic_tiles(field, filters, instruments=list(instruments))
        except ValueError as e:
            raise click.UsageError(str(e))
        missing = [t for t in tile_list if t not in have]
        if missing:
            raise click.UsageError(
                f"No mosaics for tile(s) {', '.join(missing)} in {field}; "
                f"available: {', '.join(sorted(have)) or 'none'}.")
    return products


# ---------------------------------------------------------------------------
# CLI group (invoke_without_command=True for full deployment)
# ---------------------------------------------------------------------------

@click.group(invoke_without_command=True)
@click.option('--config', 'config_path', default=None, help='Path to deploy config TOML.')
@click.option('--obs', default=None, multiple=True, type=str, cls=_VariadicOption,
              help='NIRSpec observation name(s) (e.g. ember_uds_p4).')
@click.option('--field', default=None, type=str,
              help='Imaging field name (e.g. cosmos). Deploys exposures/mosaics for '
                   'the field, one deploy per instrument; mutually exclusive with --obs.')
@click.option('--instrument', 'instruments', multiple=True, cls=_VariadicOption,
              help=f"--field only: these instruments ({', '.join(IMAGING.instruments)}; "
                   "default: every one with products of the field on this machine).")
@click.option('--filter', '--filters', 'filter_names', multiple=True, cls=_VariadicOption,
              help='--field only: narrow to these filters (default: all).')
@click.option('--products', 'product_names', multiple=True, cls=_VariadicOption,
              help='--field only: what to deploy, as for `campfire push im`: '
                   'mosaics, exposures, expmaps (space or comma separated; default: all).')
@click.option('--tile', 'tiles', multiple=True, type=str, cls=_VariadicOption,
              help='--field only: narrow mosaics to these fields.toml tiles.')
@click.option('--no-mosaics', 'no_mosaics', is_flag=True,
              help='--field only: shorthand for --products exposures,expmaps. '
                   'For the inspect-then-rebuild loop, where mosaics built before '
                   'masking are superseded anyway.')
@click.option('--changelog', 'changelog', default=None, metavar='TEXT',
              help='--field only: what changed in this deploy. Shown on the field '
                   'page until the next release of the field, whose notes it seeds. '
                   'Recorded per instrument: with several instruments, on each one '
                   'this run changes. Without it, a deploy that changes mosaics asks, '
                   'once per instrument.')
@click.option('--no-changelog', 'no_changelog', is_flag=True,
              help='--field only: do not ask for a changelog.')
@click.option('--dry-run', is_flag=True, help='Show what would happen without making changes.')
@click.option('--source-ids', multiple=True, type=str, default=None,
              cls=_VariadicOption, callback=_parse_source_ids,
              help='Deploy only specific source IDs.')
@click.option('--supabase-only', is_flag=True, help='Skip R2 uploads, only update Supabase.')
@click.option('--force-overwrite', is_flag=True, help='Reset inspection data for existing objects.')
@click.option('--auto-approve', is_flag=True, help='Skip confirmation prompts.')
@click.option('--steal-lease', 'steal_lease', is_flag=True,
              help='Take the deploy lease over from a deploy of the same observation/'
                   'field that is still live (heartbeat within 30 min). Only when you '
                   'are certain that deploy is dead; a lease with no heartbeat for '
                   '30 minutes is taken over automatically. See `campfire dr status`.')
@click.option('--no-shutters', is_flag=True, help='Skip shutter deployment.')
@click.option('--no-photometry', is_flag=True,
              help='Skip photometry upsert after objects reconcile.')
@click.option('--skip-astrometry', is_flag=True,
              help='Skip astrometric correction for shutters (deploy raw MSA positions).')
@click.option('--draft', 'draft', is_flag=True,
              help='Deploy as an admin-only draft: spectra land deploy_status=draft '
                   '(invisible to users) until published via the admin UI. Requires the '
                   'B1 lifecycle to be applied to the target DB (checked up front).')
@click.option('--local', is_flag=True,
              help='Use local Supabase (127.0.0.1:54321).')
@click.option('--service-role', 'service_role', is_flag=True,
              help='Explicit escape hatch: authenticate to Supabase with a '
                   'service-role key and upload directly with local S3 creds '
                   '(bypasses RLS + presigned URLs). For unattended / CI deploys. '
                   'Equivalent to CAMPFIRE_DEPLOY_MODE=service-role.')
@click.pass_context
def deploy_group(ctx, config_path, obs, field, instruments, filter_names, product_names,
                 tiles, no_mosaics, changelog, no_changelog, dry_run,
                 source_ids, supabase_only, force_overwrite, auto_approve, steal_lease,
                 no_shutters, no_photometry, skip_astrometry, draft, local,
                 service_role):
    """Deploy CAMPFIRE pipeline products to Supabase + object storage.

    NIRSpec: `campfire deploy --obs <obs>`.  Imaging:
    `campfire deploy --field <field> [--instrument ...] [--products ...]
    [--filters ...] [--tile ...] [--draft]` — first-class parity, recording a
    field-scoped deployment per instrument (published by default; --draft holds
    it admin-only for review, then `deploy publish --field`). --products takes the `campfire push im` names
    (mosaics, exposures, expmaps); --tile narrows mosaics.
    """
    ctx.ensure_object(dict)
    ctx.obj['local'] = local
    # Propagate the flag to subcommands via the env switch load_config reads, so
    # ``campfire deploy --service-role <sub>`` behaves like the env var everywhere.
    if service_role:
        os.environ['CAMPFIRE_DEPLOY_MODE'] = 'service-role'
    ctx.obj['service_role'] = _resolve_service_role(ctx)
    if not local:
        # Gate once here (the group callback runs before every subcommand and
        # subgroup), through the actual write client. Skipped for service-role
        # (it bypasses RLS; the gate no-ops for that mode anyway).
        _gate_admin(load_config(config_path, local=local,
                                service_role=ctx.obj['service_role']))

    # When invoked without a subcommand: imaging field deploy (--field) or NIRSpec
    # observation deploy (--obs).
    if ctx.invoked_subcommand is None:
        if field and obs:
            print("Error: --field (imaging) and --obs (NIRSpec) are mutually exclusive.")
            sys.exit(1)
        if no_mosaics and not field:
            print("Error: --no-mosaics applies to the imaging field deploy; "
                  "use it with --field.")
            sys.exit(1)
        if (product_names or tiles or filter_names or instruments) and not field:
            raise click.UsageError(
                '--instrument, --products, --filters and --tile apply to the imaging '
                'field deploy; use them with --field.')
        if (changelog is not None or no_changelog) and not field:
            print("Error: --changelog / --no-changelog apply to the imaging field "
                  "deploy; use them with --field.")
            sys.exit(1)
        if changelog is not None and no_changelog:
            print("Error: --changelog and --no-changelog are mutually exclusive.")
            sys.exit(1)
        if changelog is not None:
            from campfire.deploy.supabase import normalize_changelog
            try:
                changelog = normalize_changelog(changelog)
            except ValueError as e:
                print(f"Error: {e}")
                sys.exit(1)
            if changelog is None:
                print("Error: --changelog is empty; say what changed, or pass --no-changelog.")
                sys.exit(1)
        if field:
            chosen = _field_deploy_instruments(field, instruments)
            products = _field_deploy_products(field, product_names, tiles, filter_names,
                                              no_mosaics, chosen)
            config = load_config(config_path, local=local,
                                 service_role=ctx.obj['service_role'])
            _announce_auth_mode(config)
            from campfire.deploy.nircam import deploy_nircam
            # One deploy per instrument, one after another, each under the
            # field's lease and with its own plan and confirmation. A
            # deployment is one instrument's, and so is its changelog: one
            # --changelog over several instruments is recorded on each
            # instrument this run changes, and the question is asked per
            # instrument.
            if len(chosen) > 1:
                print(f"Instruments of '{field}': {', '.join(chosen)} "
                      f"(one deploy each; --instrument narrows)")
            for instrument in chosen:
                _run_deploy_flow(
                    deploy_nircam, field, config,
                    filters=[f.lower() for f in normalize_names(filter_names)] or None,
                    dry_run=dry_run, draft=draft,
                    products=products, tiles=normalize_names(tiles) or None,
                    explicit_products=bool(product_names),
                    steal_lease=steal_lease, auto_approve=auto_approve,
                    changelog=changelog, no_changelog=no_changelog,
                    changelog_if_changed=len(chosen) > 1,
                    instrument=instrument)
            return
        if not obs:
            print("Error: --obs (NIRSpec) or --field (imaging) is required for full deployment.")
            print("Usage: campfire deploy --obs <observation_name>")
            print("       campfire deploy --field <field> [--filter <f> ...] [--draft]")
            sys.exit(1)

        config = load_config(config_path, local=local,
                             service_role=ctx.obj['service_role'])
        _announce_auth_mode(config)
        multi = len(obs) > 1
        if multi and config.get('supabase', {}).get('_auth_mode') == 'login':
            print(f"  Note: deploying {len(obs)} observations on a user login "
                  f"(the token auto-refreshes, so long batches are fine). For "
                  f"unattended batches, --service-role is available.")
        fields_needing_rebuild: set[str] = set()

        for obs_name in obs:
            result = _run_deploy_flow(
                deploy_observation,
                obs_name,
                config,
                dry_run=dry_run,
                supabase_only=supabase_only,
                force_overwrite=force_overwrite,
                include_shutters=not no_shutters,
                include_photometry=not no_photometry,
                skip_astrometry=skip_astrometry,
                source_ids=list(source_ids) if source_ids else None,
                auto_approve=auto_approve,
                defer_rebuild=multi,
                draft=draft,
                steal_lease=steal_lease,
            )
            if result and result.get('needs_reconcile'):
                fields_needing_rebuild.add(result['field'])

        if multi and not dry_run and fields_needing_rebuild:
            # Deferred multi-obs path: run reconcile (and photometry) once per
            # field at the end. Trade-off: changed_hashes from each observation's
            # upsert aren't threaded through here, so 'reprocessed' staleness
            # won't be detected for multi-obs deploys. Acceptable — per-obs
            # deploys (the common case) get full detection via deploy_observation.
            from campfire.deploy.reconcile import reconcile_field_objects

            sb = get_supabase_client(config)
            phot_path = None
            if not no_photometry:
                from campfire.deploy.config import resolve_photometry_config
                phot_path = resolve_photometry_config(None)

            def rebuild_field(field):
                print(f"\nReconciling objects for field '{field}'...")
                _, _, changed_ids = reconcile_field_objects(
                    sb, field, abort_on_split_merge=True,
                )

                if phot_path is not None and changed_ids:
                    from campfire.deploy.photometry import deploy_field_photometry
                    print(f"\nDeploying photometry for {len(changed_ids)} "
                          f"changed objects in '{field}'...")
                    deploy_field_photometry(
                        sb, field, phot_path, config,
                        restrict_to_object_db_ids=changed_ids,
                    )

            for field in sorted(fields_needing_rebuild):
                # the observation leases are released by now: the deferred
                # catalog writes hold the field's lease, so a data-release
                # freeze cannot land between them (Codex on #599)
                _under_scope_lease(config, 'field', field, False, rebuild_field, field)

            print()
            refresh_filter_options(sb)
            refresh_programs_overview(sb)
            refresh_observations_overview(sb)


# ---------------------------------------------------------------------------
# push — bytes-only transfer (registered TOP-LEVEL as `campfire push`)
# ---------------------------------------------------------------------------
#
# The mirror of `campfire pull <modality>` (campfire/modality.py): the same
# modalities, aliases, product names and narrowers, so a pull and a push of
# the same selection read alike.

_PUSH_LEGACY_FLAGS = ('--obs', '--field', '--filter', '--filters', '--source-ids')


def _push_options(f):
    """Auth / transfer flags shared by both push modalities."""
    f = click.option('--service-role', 'service_role', is_flag=True,
                     help='Explicit service-role mode for unattended pushes.')(f)
    f = click.option('--local', is_flag=True,
                     help='Use local Supabase (127.0.0.1:54321).')(f)
    f = click.option('--workers', type=int, default=None,
                     help='Parallel upload streams (default 16; '
                          'env CAMPFIRE_DEPLOY_UPLOAD_WORKERS).')(f)
    f = click.option('--dry-run', is_flag=True,
                     help='Plan only: show new/changed/unchanged counts.')(f)
    f = click.option('--config', 'config_path', default=None,
                     help='Path to deploy config TOML.')(f)
    return f


def _push_config(ctx, config_path, local, service_role):
    config = load_config(
        config_path, local=_resolve_local(ctx, local),
        service_role=bool(service_role) or _resolve_service_role(ctx))
    _gate_admin(config)
    _announce_auth_mode(config)
    return config


@click.group('push', cls=ModalityGroup, legacy_flags=_PUSH_LEGACY_FLAGS,
             invoke_without_command=True)
@click.pass_context
def push_cmd(ctx):
    """Push local tree products to cloud storage (bytes only — no publication).

    The local→cloud half of the storage plane (mirror image of `campfire
    pull`): discovers the scope's pipeline-written products, diffs them against
    the cloud registry (content-identity dedup + a stat fast path via the
    local mirror), uploads only new/changed files, and registers each landed
    object durably per batch — so an interrupted push resumes at file
    granularity instead of restarting.

    Nothing is published: no catalog rows are written and no deployment is
    recorded. The intended slow-link workflow is `campfire push` for the heavy
    bytes (re-runnable until clean), then `campfire deploy`, which dedup-skips
    everything already landed and completes in minutes.

    \b
    Examples:
      campfire push spec --obs ember_uds_p4 --dry-run
      campfire push spec --obs ember_uds_p4 ember_uds_p5 --products spectra
      campfire push im --field cosmos --filters f444w
      campfire push im --field nep --products mosaics --tile core E
    """
    if not ctx.invoked_subcommand:
        raise click.UsageError('Pick a modality: `campfire push spec --obs ...` or '
                               '`campfire push im --field ...`.', ctx)


@click.command('spectroscopy')
@click.option('--obs', multiple=True, type=str, cls=_VariadicOption,
              help='Observation name(s) to push.')
@click.option('--instrument', 'instruments', multiple=True, cls=_VariadicOption,
              help=f"Only these instruments ({', '.join(SPECTROSCOPY.instruments)}; default: all).")
@click.option('--products', multiple=True, cls=_VariadicOption,
              help=f"What to push: {', '.join(SPECTROSCOPY.product_names())} "
                   "(space or comma separated; default: all).")
@click.option('--source-ids', multiple=True, type=str, default=None,
              cls=_VariadicOption, callback=_parse_source_ids,
              help='Push only specific source IDs (spectra and exposures; '
                   'rate files are per detector and always go whole).')
@_push_options
@click.pass_context
def push_spectroscopy(ctx, obs, instruments, products, source_ids, config_path, dry_run,
                      workers, local, service_role):
    """Spectra, exposures and detector rate files, by observation.

    \b
    Products:  spectra, exposures, rates  (default: all)
    Scope:     --obs
    Narrow:    --source-ids
    """
    if not obs:
        raise click.UsageError('Provide --obs to scope the push.')
    insts = resolve_instruments(SPECTROSCOPY, instruments)
    names = resolve_products(SPECTROSCOPY, insts, products, verb='push')
    config = _push_config(ctx, config_path, local, service_role)

    from campfire.deploy.push import push_observation
    for obs_name in normalize_names(obs):
        push_observation(
            obs_name, config,
            source_ids=list(source_ids) if source_ids else None,
            products=names, dry_run=dry_run, workers=workers)


@click.command('imaging')
@click.option('--field', 'fields', multiple=True, type=str, cls=_VariadicOption,
              help='Field name(s) to push.')
@click.option('--instrument', 'instruments', multiple=True, cls=_VariadicOption,
              help=f"Only these instruments ({', '.join(IMAGING.instruments)}; default: all).")
@click.option('--products', multiple=True, cls=_VariadicOption,
              help=f"What to push: {', '.join(IMAGING.product_names())} "
                   "(space or comma separated; default: all).")
@click.option('--filters', 'filter_names', multiple=True, type=str, cls=_VariadicOption,
              help='Narrow to these filters.')
@click.option('--tile', 'tiles', multiple=True, type=str, cls=_VariadicOption,
              help='Narrow mosaics to these tiles (fields.toml tile names).')
@_push_options
@click.pass_context
def push_imaging(ctx, fields, instruments, products, filter_names, tiles, config_path,
                 dry_run, workers, local, service_role):
    """Mosaics, exposures and exposure maps, by field.

    \b
    Products:  mosaics, exposures, expmaps  (default: all)
    Scope:     --field
    Narrow:    --filters (every product), --tile (mosaics only)
    """
    if not fields:
        raise click.UsageError('Provide --field to scope the push.')
    insts = resolve_instruments(IMAGING, instruments)
    names = resolve_products(IMAGING, insts, products, verb='push')
    tile_list = normalize_names(tiles)
    if tile_list and 'mosaics' not in names:
        raise click.UsageError('--tile narrows mosaics; exposures and expmaps cover the whole '
                               'field. Add mosaics to --products, or drop --tile.')
    config = _push_config(ctx, config_path, local, service_role)

    from campfire.deploy.push import field_mosaic_tiles, push_field
    filters = [f.lower() for f in normalize_names(filter_names)] or None
    field_list = normalize_names(fields)
    if tile_list:
        # Checked across every named field before anything moves: a tile that
        # matches no mosaic is an invalid selection, not a warning after the
        # exposures and expmaps were already pushed.
        have: set[str] = set()
        for field in field_list:
            try:
                have |= field_mosaic_tiles(field, filters,
                                           instruments=insts if instruments else None)
            except ValueError as e:
                raise click.UsageError(str(e))
        missing = [t for t in tile_list if t not in have]
        if missing:
            raise click.UsageError(
                f"No mosaics for tile(s) {', '.join(missing)} in {', '.join(field_list)}; "
                f"available: {', '.join(sorted(have)) or 'none'}.")
    for field in field_list:
        push_field(
            field, config, filters=filters, products=names,
            tiles=tile_list or None, dry_run=dry_run, workers=workers,
            instruments=insts if instruments else None)


push_cmd.add_modality(push_spectroscopy, SPECTROSCOPY.alias)
push_cmd.add_modality(push_imaging, IMAGING.alias)


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------

@deploy_group.command('json')
@shared_options
@source_ids_option
@click.pass_context
def json_cmd(ctx, config_path, obs, dry_run, local, source_ids):
    """Regenerate and upload spectrum JSON files."""
    config = load_config(config_path, local=_resolve_local(ctx, local))
    for obs_name in obs:
        _under_observation_lease(
            config, obs_name, dry_run, deploy_json,
            obs_name, config,
            dry_run=dry_run,
            source_ids=list(source_ids) if source_ids else None,
        )


@deploy_group.command()
@shared_options
@source_ids_option
@click.option('--force-overwrite', is_flag=True, help='Reset inspection data.')
@click.option('--auto-approve', is_flag=True, help='Skip confirmation prompts.')
@click.pass_context
def zfit(ctx, config_path, obs, dry_run, local, source_ids, force_overwrite, auto_approve):
    """Deploy zfit JSON files and update redshift_auto."""
    config = load_config(config_path, local=_resolve_local(ctx, local))
    for obs_name in obs:
        _under_observation_lease(
            config, obs_name, dry_run, deploy_zfit,
            obs_name, config,
            dry_run=dry_run,
            force_overwrite=force_overwrite,
            source_ids=list(source_ids) if source_ids else None,
            auto_approve=auto_approve,
        )


@deploy_group.command()
@shared_options
@source_ids_option
@click.option('--allow-auto-z', is_flag=True,
              help='Also publish fits made at the pipeline auto redshift (ZSRC=auto, '
                   'the `cfpipe nirspec linefit --allow-auto` QA path). Off by default: '
                   'the catalog carries inspected-redshift fits only.')
@click.option('--upload/--no-upload', default=True, show_default=True,
              help='Upload the _lines.fits products to OSN; --no-upload upserts the catalog rows only.')
@click.option('--auto-approve', is_flag=True,
              help='Skip the confirmation prompt for products fit with a non-release pipeline version.')
@click.pass_context
def lines(ctx, config_path, obs, dry_run, local, source_ids, allow_auto_z, upload, auto_approve):
    """Publish emission-line fits (line_fits) for a deployed observation.

    Reads the <base>_lines.fits products written by `cfpipe nirspec linefit`,
    uploads them to OSN and upserts one line_fits row per spectrum.
    The full `campfire deploy --obs` does this automatically when the products
    exist; use this to (re)publish fits without redeploying the spectra.
    """
    from campfire.deploy.lines import deploy_lines
    config = load_config(config_path, local=_resolve_local(ctx, local))
    for obs_name in obs:
        _under_observation_lease(
            config, obs_name, dry_run, deploy_lines,
            obs_name, config,
            dry_run=dry_run,
            source_ids=list(source_ids) if source_ids else None,
            allow_auto_z=allow_auto_z,
            upload=upload,
            auto_approve=auto_approve,
        )


@deploy_group.command()
@shared_options
@source_ids_option
@click.pass_context
def thumbnails(ctx, config_path, obs, dry_run, local, source_ids):
    """Regenerate spectrum thumbnail SVGs in Supabase."""
    config = load_config(config_path, local=_resolve_local(ctx, local))
    for obs_name in obs:
        deploy_thumbnails(
            obs_name, config,
            dry_run=dry_run,
            source_ids=list(source_ids) if source_ids else None,
        )


@deploy_group.command()
@shared_options
@click.pass_context
def slits(ctx, config_path, obs, dry_run, local):
    """Deploy slit geometry data to Supabase (legacy)."""
    config = load_config(config_path, local=_resolve_local(ctx, local))
    for obs_name in obs:
        deploy_slits(obs_name, config, dry_run=dry_run)


def _lifecycle_transition(ctx, config_path, obs, dry_run, local, *, to_status, verb,
                          field=None, instruments=()):
    """Shared body for the publish/revoke subcommands (epic #210, B2 / #261).

    Resolves each observation's (or an imaging field's) deployments and calls
    set_deployment_status, which flips the deployment + its spectra / mosaics
    + writes audit rows server-side. For a field, ``instruments`` (--instrument)
    narrows the transition to those instruments' deployments; without it every
    instrument the field has is flipped.
    """
    if bool(field) == bool(obs):
        raise click.UsageError("Pass exactly one of --obs or --field.")
    if instruments and not field:
        raise click.UsageError("--instrument narrows a field; use it with --field.")
    named = resolve_instruments(IMAGING, instruments) if instruments else []
    config = load_config(config_path, local=_resolve_local(ctx, local))
    sb = get_supabase_client(config)
    actor = get_user_id_from_token(config)
    if field:
        scope = f"field {field}" + (f" ({', '.join(named)})" if named else "")

        def deployment_ids():
            if not named:
                return get_field_deployment_ids(sb, field)
            ids = {d for inst in named for d in get_field_deployment_ids(sb, field, inst)}
            return sorted(ids, reverse=True)
        # Flip EVERY deployment the field has (of the named instruments), not just
        # the latest: a --filter subset re-deploy spreads a field's objects across
        # deployments, so flipping only the newest would partially publish (or leave
        # part of a revoked field public). set_deployment_status per deployment also
        # flips its mosaics.
        if dry_run:
            dep_ids = deployment_ids()
            if not dep_ids:
                print(f"  {scope}: no deployment found, skipping")
                return
            print(f"  [dry-run] {verb} {scope} ({len(dep_ids)} deployment(s): "
                  f"{', '.join('#'+str(d) for d in dep_ids)})")
            return
        def flip_all():
            # resolved under the lease, so a field deploy that finished just before
            # (even the field's first) is included (Codex on #599)
            current = deployment_ids()
            return current, sum(1 for dep_id in current
                                if set_deployment_status(sb, dep_id, to_status, actor=actor) is not None)
        # One RPC per deployment, so the field lease keeps a data-release
        # freeze from landing between them and capturing a half-published
        # field (an observation's flip is a single RPC and needs none).
        current, n_ok = _under_scope_lease(config, 'field', field, False, flip_all)
        if not current:
            print(f"  {scope}: no deployment found, skipping")
            return
        print(f"  {verb}ed {scope}: {n_ok}/{len(current)} deployment(s) -> {to_status}")
        return
    for obs_name in obs:
        dep_id = get_latest_deployment_id(sb, obs_name)
        if dep_id is None:
            print(f"  {obs_name}: no deployment found, skipping")
            continue
        if dry_run:
            print(f"  [dry-run] {verb} {obs_name} (deployment #{dep_id})")
            continue
        result = set_deployment_status(sb, dep_id, to_status, actor=actor)
        if result is None:
            print(f"  {obs_name}: {verb.lower()} failed")
            continue
        spectra = (result.get('spectra') or {})
        print(f"  {verb}ed {obs_name} (deployment #{dep_id}): "
              f"{spectra.get('updated', 0)} spectra -> {to_status}")


@deploy_group.command()
@_lifecycle_options
@click.option('--field', default=None, help='Imaging field to publish (instead of --obs).')
@_lifecycle_instrument_option
@click.pass_context
def publish(ctx, config_path, obs, dry_run, local, field, instruments):
    """Publish draft observation(s) or an imaging field: make products public."""
    _lifecycle_transition(ctx, config_path, obs, dry_run, local,
                          to_status='published', verb='Publish', field=field,
                          instruments=instruments)


@deploy_group.command()
@_lifecycle_options
@click.option('--field', default=None, help='Imaging field to revoke (instead of --obs).')
@_lifecycle_instrument_option
@click.pass_context
def revoke(ctx, config_path, obs, dry_run, local, field, instruments):
    """Revoke published observation(s) or an imaging field: hide products (bytes retained)."""
    _lifecycle_transition(ctx, config_path, obs, dry_run, local,
                          to_status='revoked', verb='Revoke', field=field,
                          instruments=instruments)


@deploy_group.command('delete-local')
@click.option('--config', 'config_path', default=None, help='Path to deploy config TOML.')
@click.option('--obs', multiple=True, cls=_VariadicOption,
              help='NIRSpec observation name(s) whose local product files to delete.')
@click.option('--field', 'fields', multiple=True, cls=_VariadicOption,
              help='NIRCam field name(s) whose local product files to delete.')
@click.option('--verify', is_flag=True,
              help='Hash each local file and require it to match the registry sha256 '
                   'before deleting (default: trust the registry row exists + has a hash).')
@click.option('--yes', is_flag=True, help='Actually delete (default is a dry-run preview).')
@click.option('--local', is_flag=True, help='Use local Supabase (127.0.0.1:54321).')
@click.pass_context
def delete_local(ctx, config_path, obs, fields, verify, yes, local):
    """Delete local product files that are verified-present in cloud storage (B4).

    Scope by NIRSpec `--obs` and/or NIRCam `--field`. The verified-in-cloud
    interlock: only files that have an *active registry row carrying a sha256
    hash* are candidates, so a local file is never deleted unless a verified cloud
    copy exists. --verify additionally requires the local file to hash-match the
    cloud copy. Files with no registry row are never touched. Dry-run by default —
    pass --yes to unlink. The delete half of the reduce -> deploy -> delete-local
    -> re-download restore loop.
    """
    from campfire.deploy import registry as reg
    from campfire.config import products_dir

    if not obs and not fields:
        raise click.UsageError("Pass --obs <observation> and/or --field <field>.")

    config = load_config(config_path, local=_resolve_local(ctx, local))
    _gate_admin(config)
    sb = get_supabase_client(config)
    proot = products_dir()

    grand_deleted = 0
    grand_bytes = 0
    scopes = [('obs', o) for o in obs] + [('field', f) for f in fields]
    for kind, name in scopes:
        plan = (reg.plan_delete_local(sb, None, proot, field=name, verify=verify)
                if kind == 'field'
                else reg.plan_delete_local(sb, name, proot, verify=verify))
        print(f"\n{name}: {len(plan.deletable)} deletable "
              f"({_fmt_bytes(plan.total_bytes)}), {len(plan.skipped)} skipped, "
              f"{len(plan.absent)} registered-but-absent")
        for local_path, _key, reason in plan.skipped:
            print(f"  skip {local_path.name}: {reason}")
        if not yes:
            for local_path, _key, _size in plan.deletable[:10]:
                print(f"  [dry-run] would delete {local_path}")
            if len(plan.deletable) > 10:
                print(f"  ... and {len(plan.deletable) - 10} more")
            continue
        for local_path, _key, size in plan.deletable:
            try:
                local_path.unlink()
                grand_deleted += 1
                grand_bytes += size
            except OSError as e:
                print(f"  ! failed to delete {local_path}: {e}")

    if yes:
        print(f"\nDeleted {grand_deleted} files ({_fmt_bytes(grand_bytes)} freed). "
              f"Restore with: campfire pull spec --obs <name> "
              f"(or --field <name> --intermediate for NIRCam).")
    else:
        print(f"\nDry run — pass --yes to delete. Interlock: only registered, "
              f"sha256-hashed{'+verified' if verify else ''} files are candidates.")


@deploy_group.command()
@shared_options
@click.option('--skip-astrometry', is_flag=True,
              help='Skip astrometric correction (deploy raw MSA positions).')
@click.pass_context
def shutters(ctx, config_path, obs, dry_run, local, skip_astrometry):
    """Deploy shutters ECSV data to Supabase."""
    config = load_config(config_path, local=_resolve_local(ctx, local))
    for obs_name in obs:
        # a release freezes the shutters of its targets, and this replaces an
        # observation's over several requests (delete, then batches)
        _under_observation_lease(
            config, obs_name, dry_run, deploy_shutters,
            obs_name, config,
            dry_run=dry_run,
            skip_astrometry=skip_astrometry,
        )


@deploy_group.command()
@shared_options
@click.pass_context
def pointings(ctx, config_path, obs, dry_run, local):
    """Deploy pointings ECSV to observations.pointings (JSONB).

    Backfills an existing observation row with pointing metadata from
    {obs}_pointings.ecsv without rerunning a full `campfire deploy`.
    """
    config = load_config(config_path, local=_resolve_local(ctx, local))
    for obs_name in obs:
        deploy_pointings(obs_name, config, dry_run=dry_run)


# ---------------------------------------------------------------------------
# remove subcommand
# ---------------------------------------------------------------------------

@deploy_group.command()
@shared_options
@click.option('--force', is_flag=True,
              help='Proceed even if targets have user inspection data.')
@click.option('--supabase-only', is_flag=True,
              help='Skip R2 deletion, only clean up Supabase.')
@click.option('--auto-approve', is_flag=True,
              help='Skip confirmation prompts.')
@click.option('--skip-rebuild', is_flag=True,
              help='Skip objects table rebuild after deletion.')
@click.pass_context
def remove(ctx, config_path, obs, dry_run, local, force, supabase_only,
           auto_approve, skip_rebuild):
    """Un-deploy observation data from Supabase + R2.

    Wipes targets, spectra, shutters, slit_regions for the observation and
    the matching R2 prefixes (spectra/, rgb/, sed/), then reconciles the
    objects table for the affected field (preserving inspection state).
    Preserves the observations row and deployments history.

    Refuses if any target has user inspection data unless --force.
    """
    from campfire.deploy.remove import RemovalLeaseLost, RemovalRefused, remove_observation

    config = load_config(config_path, local=_resolve_local(ctx, local))
    for obs_name in obs:
        try:
            remove_observation(
                obs_name, config,
                dry_run=dry_run,
                force=force,
                supabase_only=supabase_only,
                auto_approve=auto_approve,
                skip_rebuild=skip_rebuild,
            )
        except (RemovalLeaseLost, RemovalRefused) as e:
            click.echo(f"\n✗ {e}")
            sys.exit(1)


@deploy_group.command('rename-migrate')
@click.option('--config', 'config_path', default=None, help='Path to deploy config TOML.')
@click.option('--from', 'old', required=True, help='Old observation name (still deployed).')
@click.option('--to', 'new', required=True, help='New observation name (already deployed).')
@click.option('--apply', 'do_apply', is_flag=True,
              help='Write the migration. Without it, print the plan only.')
@click.option('--force', is_flag=True,
              help='Apply despite blockers (objects that removal would orphan).')
@click.option('--yes', is_flag=True, help='Skip interactive confirmation.')
@click.option('--local', is_flag=True, help='Use local Supabase (127.0.0.1:54321).')
@click.pass_context
def rename_migrate(ctx, config_path, old, new, do_apply, force, yes, local):
    """Move user-made state from an observation to its renamed re-reduction (admin).

    Run after deploying NEW while OLD is still live, and before
    `campfire deploy remove --obs OLD`. Moves comments, flag history,
    per-spectrum DQ flags, reviewed-spectrum sets, program grants and
    observation share links, pairing targets by source id. Prints the plan
    unless --apply.
    """
    import socket

    from campfire.deploy import rename_migrate as rm
    from campfire.deploy.supabase import log_deploy_event

    local = _resolve_local(ctx, local)
    config = load_config(config_path, local=local)
    if not local:
        _gate_admin(config, what='rename-migrate')
    sb = get_supabase_client(config)

    report = rm.plan(sb, old, new)
    click.echo(rm.format_report(report))
    if not do_apply:
        click.echo("\nDry run. Re-run with --apply to write.")
        return
    if report.get('blockers') and not force:
        click.echo("\n✗ Refused: resolve the blockers above, or pass --force.")
        sys.exit(1)
    if not yes and not click.confirm("\nApply?", default=False):
        click.echo("Aborted.")
        return

    result = rm.apply(sb, old, new, force=force)
    click.echo(rm.format_report(result))
    written = result.get('written') or {}
    log_deploy_event(
        sb, action='config_sync', actor=get_user_id_from_token(config),
        observation=new, field=result.get('field'),
        affected_count=sum(v for v in written.values() if isinstance(v, int)),
        host=socket.gethostname(),
        metadata={'scope': 'rename_migrate', 'from': old, 'to': new,
                  'force': force, 'written': written},
    )
    click.echo(f"\nDone. Next: campfire deploy remove --obs {old} --force")


# ---------------------------------------------------------------------------
# objects subgroup (Phase C: persistent reconciliation)
# ---------------------------------------------------------------------------

@deploy_group.group(invoke_without_command=True)
@click.pass_context
def objects(ctx):
    """Manage the objects table (reconcile / rebuild).

    Bare `campfire deploy objects` defaults to `reconcile`.
    """
    if ctx.invoked_subcommand is None:
        ctx.invoke(objects_reconcile)


@objects.command('reconcile')
@click.option('--config', 'config_path', default=None,
              help='Path to deploy config TOML.')
@click.option('--field', type=str, default=None,
              help='Reconcile objects for a single field.')
@click.option('--all', 'all_fields', is_flag=True,
              help='Reconcile objects for all fields.')
@click.option('--dry-run', is_flag=True,
              help='Show plan without making changes.')
@click.option('--radius', type=float, default=0.2,
              help='FoF clustering radius in arcseconds (default: 0.2).')
@click.option('--yes', is_flag=True,
              help='Skip interactive confirmation for splits/merges.')
@click.option('--local', is_flag=True,
              help='Use local Supabase (127.0.0.1:54321).')
@click.pass_context
def objects_reconcile(ctx, config_path, field, all_fields, dry_run, radius, yes, local):
    """Incrementally reconcile the objects table (Phase C).

    Preserves inspection state, comments, list memberships, and photometry
    on existing objects. Inserts new objects for new clusters, soft-deletes
    orphaned objects (is_active=false), and surfaces splits/merges for
    interactive confirmation. This is the default behavior on every deploy.
    """
    if not field and not all_fields:
        raise click.UsageError("Specify --field <name> or --all.")

    from campfire.deploy.objects import fetch_distinct_fields
    from campfire.deploy.reconcile import reconcile_field_objects

    config = load_config(config_path, local=_resolve_local(ctx, local))
    sb = get_supabase_client(config)

    if all_fields:
        fields = fetch_distinct_fields(sb)
        print(f"Found {len(fields)} fields: {', '.join(fields)}")
    else:
        fields = [field]

    for f in fields:
        print(f"\nReconciling objects for field '{f}'...")
        # Reconciliation writes the field's objects over several requests;
        # the field lease keeps a data-release freeze out of the middle.
        _under_scope_lease(
            config, 'field', f, dry_run, reconcile_field_objects,
            sb, f, radius=radius, dry_run=dry_run, yes=yes,
        )  # standalone reconcile: changed_ids discarded; photometry refresh
        # is operator-driven via `campfire deploy photometry` if needed.

    if not dry_run:
        print()
        refresh_filter_options(sb)
        refresh_programs_overview(sb)

    print("Done.")


@objects.command('split')
@click.option('--config', 'config_path', default=None,
              help='Path to deploy config TOML.')
@click.option('--object', 'object_ref', required=True, type=str,
              help='Object to split (IAU object_id or integer DB id).')
@click.option('--move', 'move_target_ids', multiple=True, type=str,
              cls=_VariadicOption, required=True,
              help='Target ID(s) to move to a new object (repeat or space-separate).')
@click.option('--dry-run', is_flag=True, help='Show plan without making changes.')
@click.option('--yes', is_flag=True, help='Skip interactive confirmation.')
@click.option('--local', is_flag=True,
              help='Use local Supabase (127.0.0.1:54321).')
@click.pass_context
def objects_split(ctx, config_path, object_ref, move_target_ids, dry_run, yes, local):
    """Manually split an object by moving a subset of its targets to a new row.

    The original object keeps its DB id, inspection state, comments, and list
    memberships; the moved targets get a fresh object with a coordinate-
    derived IAU name. Photometry is re-linked by proximity to the closer
    centroid.

    Example:

        campfire deploy objects split --object J100033.42+022054.8 \\
            --move 12345 67890
    """
    from campfire.deploy.reconcile import resolve_object_ref, split_object

    config = load_config(config_path, local=_resolve_local(ctx, local))
    sb = get_supabase_client(config)
    field = resolve_object_ref(sb, object_ref)['field']
    _confirm_then_lease(config, field, dry_run, yes, split_object,
                        sb, object_ref, list(move_target_ids))


@objects.command('merge')
@click.option('--config', 'config_path', default=None,
              help='Path to deploy config TOML.')
@click.option('--into', 'survivor_ref', required=True, type=str,
              help='Survivor object (IAU object_id or integer DB id).')
@click.option('--from', 'source_refs', multiple=True, type=str,
              cls=_VariadicOption, required=True,
              help='Source object(s) to fold in (repeat or space-separate).')
@click.option('--dry-run', is_flag=True, help='Show plan without making changes.')
@click.option('--yes', is_flag=True, help='Skip interactive confirmation.')
@click.option('--local', is_flag=True,
              help='Use local Supabase (127.0.0.1:54321).')
@click.pass_context
def objects_merge(ctx, config_path, survivor_ref, source_refs, dry_run, yes, local):
    """Manually merge one or more source objects into a survivor.

    The survivor keeps its DB id and all inspection state. Each source's
    comments, list memberships, and photometry are absorbed; its targets
    re-point to the survivor; and the source is soft-deleted (is_active=false).

    Example:

        campfire deploy objects merge --into J100033.42+022054.8 \\
            --from J100033.43+022054.9
    """
    from campfire.deploy.reconcile import merge_objects, resolve_object_ref

    config = load_config(config_path, local=_resolve_local(ctx, local))
    sb = get_supabase_client(config)
    # merge_objects refuses a cross-field merge, so the survivor's field is the one
    field = resolve_object_ref(sb, survivor_ref)['field']
    _confirm_then_lease(config, field, dry_run, yes, merge_objects,
                        sb, survivor_ref, list(source_refs))


@objects.command('rebuild')
@click.option('--config', 'config_path', default=None,
              help='Path to deploy config TOML.')
@click.option('--field', type=str, default=None,
              help='Rebuild objects for a single field.')
@click.option('--all', 'all_fields', is_flag=True,
              help='Rebuild objects for all fields.')
@click.option('--dry-run', is_flag=True,
              help='Show stats without making changes.')
@click.option('--radius', type=float, default=0.2,
              help='Cross-match radius in arcseconds (default: 0.2).')
@click.option('--force', is_flag=True,
              help='Required to actually run; this WIPES inspection state.')
@click.option('--local', is_flag=True,
              help='Use local Supabase (127.0.0.1:54321).')
@click.pass_context
def objects_rebuild(ctx, config_path, field, all_fields, dry_run, radius, force, local):
    """Legacy wipe-and-rebuild escape hatch — destroys inspection state.

    Use only when reconcile produces structurally wrong results that
    warrant starting over. Requires --force AND a typed confirmation.
    """
    if not field and not all_fields:
        raise click.UsageError("Specify --field <name> or --all.")

    from campfire.deploy.objects import fetch_distinct_fields, rebuild_field_objects

    config = load_config(config_path, local=_resolve_local(ctx, local))
    sb = get_supabase_client(config)

    if all_fields:
        fields = fetch_distinct_fields(sb)
        print(f"Found {len(fields)} fields: {', '.join(fields)}")
    else:
        fields = [field]

    if not dry_run:
        if not force:
            raise click.UsageError(
                "--force is required for rebuild. This WIPES all object-level "
                "inspection state (redshift_inspected, redshift_quality, "
                "last_inspected_*) unrecoverably; comments, list memberships, "
                "and photometry are re-linked by spatial proximity (0.3\") "
                "with possible loss.  Use `campfire deploy objects reconcile` "
                "instead unless you have a specific reason to start over."
            )
        click.echo(
            f"\nWARNING: about to wipe and rebuild objects for "
            f"{len(fields)} field(s): {', '.join(fields)}"
        )
        click.echo("Inspection state (redshift, quality) will be LOST — not re-linked.")
        click.echo("Comments, list memberships, and photometry will be re-linked by")
        click.echo("spatial proximity (0.3\"); anything farther is orphaned/soft-deleted.")
        click.echo("Type DESTROY to confirm.")
        if click.prompt("> ", type=str) != "DESTROY":
            click.echo("Aborted.")
            sys.exit(1)

    for f in fields:
        print(f"\nRebuilding objects for field '{f}'...")
        n_obj, n_multi = _under_scope_lease(
            config, 'field', f, dry_run, rebuild_field_objects,
            sb, f, radius=radius, dry_run=dry_run,
        )
        if not dry_run:
            print(f"  {n_obj} objects ({n_multi} multi-target)")

    if not dry_run:
        print()
        refresh_filter_options(sb)
        refresh_programs_overview(sb)

    print("Done.")


# ---------------------------------------------------------------------------
# photometry subcommand
# ---------------------------------------------------------------------------

@deploy_group.command()
@click.option('--config', 'config_path', default=None,
              help='Path to deploy config TOML.')
@click.option('--field', required=True, type=str,
              help='Field name (e.g. cosmos).')
@click.option('--photometry-config', default=None,
              help='Path to photometry.toml.')
@click.option('--dry-run', is_flag=True,
              help='Show stats without making changes.')
@click.option('--no-photoz', is_flag=True,
              help='Skip photo-z extraction and P(z) sidecar upload.')
@click.option('--prune', is_flag=True,
              help='Delete photometry rows whose (catalog_name, catalog_id) '
                   'is no longer in the catalog (cleanup after upstream '
                   'catalog regeneration).')
@click.option('--supersede', is_flag=True,
              help='After the upsert, delete every row in the field that '
                   'belongs to a different catalog_name — retires the '
                   'previous release of a catalog (e.g. v0.9 → v0.98). '
                   'Refused when the new catalog matched fewer than half the '
                   'rows it would retire, unless --force is given.')
@click.option('--force', is_flag=True,
              help='With --supersede: retire the other catalogs even when the '
                   'new match count is far below theirs.')
@click.option('--local', is_flag=True,
              help='Use local Supabase (127.0.0.1:54321).')
@click.pass_context
def photometry(ctx, config_path, field, photometry_config, dry_run, no_photoz,
               prune, supersede, force, local):
    """Deploy photometric catalog data for a field."""
    from campfire.deploy.photometry import deploy_field_photometry

    phot_config_path = resolve_photometry_config(photometry_config)
    if phot_config_path is None:
        print("Error: No photometry.toml found.")
        print("  Use --photometry-config <path> or set $CAMPFIRE_ROOT")
        sys.exit(1)

    config = load_config(config_path, local=_resolve_local(ctx, local))
    sb = get_supabase_client(config)

    print(f"\nDeploying photometry for field '{field}'...")
    # under the field's deploy lease: the catalog upsert / prune / supersede
    # and the object photo-z sync are several requests, and a data-release
    # freeze must never snapshot them half-way (Codex on #599)
    result = _under_scope_lease(
        config, 'field', field, dry_run, deploy_field_photometry,
        sb, field, phot_config_path, config,
        include_photoz=not no_photoz,
        dry_run=dry_run,
        prune=prune,
        supersede=supersede,
        supersede_force=force,
    )

    print(f"\n{'='*60}")
    print(f"Photometry deployment summary")
    print(f"{'='*60}")
    print(f"  Objects in field:   {result['n_objects']}")
    print(f"  Matched to catalog: {result['n_matched']}")
    print(f"  Bands configured:   {result['n_bands']}")
    if not no_photoz:
        print(f"  P(z) sidecars:      {result['n_pz']}")
    if supersede:
        label = "Rows to retire:    " if dry_run else "Retired rows:      "
        print(f"  {label} {result.get('n_superseded', 0)}")
    print()

    if dry_run:
        print("Dry run — no changes made.")
    else:
        # mv_filter_options carries photometry_bands, which feeds the portal's
        # band picker — without this refresh a band deployed here is
        # filterable by a hand-built URL but absent from the picker until the
        # nightly backstop runs. The full field/observation deploys refresh
        # after their own photometry step for the same reason.
        refresh_filter_options(sb)
        print("Done.")


# ---------------------------------------------------------------------------
# sync-programs subcommand
# ---------------------------------------------------------------------------

@deploy_group.command('sync-programs', hidden=True)
@click.option('--config', 'config_path', default=None, help='Path to deploy config TOML.')
@click.option('--dry-run', is_flag=True, help='Show what would happen without making changes.')
@click.option('--local', is_flag=True,
              help='Use local Supabase (127.0.0.1:54321).')
@click.pass_context
def sync_programs(ctx, config_path, dry_run, local):
    """Upsert all programs from $CAMPFIRE_ROOT/config/programs.toml.

    Hidden legacy alias — superseded by ``campfire config push --programs``
    (issue #303), which adds the lossless config mirror and divergence guard.
    """
    print("Note: `deploy sync-programs` is superseded by "
          "`campfire config push --programs`.")
    programs_config = load_programs()
    program_slugs = list(programs_config.keys())

    print(f"Found {len(program_slugs)} programs in programs.toml")
    for slug, info in programs_config.items():
        print(f"  {slug}: {info.get('program_name', '?')} (cycle {info.get('cycle', '?')})")

    if dry_run:
        print("\nDry run — no changes made.")
        return

    config = load_config(config_path, local=_resolve_local(ctx, local))
    sb = get_supabase_client(config)

    print("\nUpserting programs...")
    upsert_programs(sb, program_slugs, programs_config)

    print("\nRefreshing materialized view...")
    refresh_programs_overview(sb)

    print("Done.")


# ---------------------------------------------------------------------------
# sync-fields subcommand  (issue #303)
# ---------------------------------------------------------------------------

@deploy_group.command('sync-fields', hidden=True)
@click.option('--config', 'config_path', default=None, help='Path to deploy config TOML.')
@click.option('--field', default=None,
              help='Sync a single field (default: every field with deployed data).')
@click.option('--dry-run', is_flag=True, help='Show what would happen without making changes.')
@click.option('--local', is_flag=True,
              help='Use local Supabase (127.0.0.1:54321).')
@click.pass_context
def sync_fields_cmd(ctx, config_path, field, dry_run, local):
    """Upsert fields.toml config into the cloud `fields` table (issue #303).

    Hidden legacy alias — superseded by ``campfire config push --fields``,
    which adds the divergence guard. Same scope: fields that already have
    deployed NIRCam data (or a single ``--field``). Only the config columns
    are written — the deploy-computed coverage area and latest_deployment_id
    (owned by ``campfire deploy --field``) are left untouched.
    """
    from campfire.deploy.fields import load_fields_toml, sync_fields
    print("Note: `deploy sync-fields` is superseded by "
          "`campfire config push --fields`.")

    if not load_fields_toml():
        print("No fields.toml found (or empty) at $CAMPFIRE_ROOT/config/.")
        return

    config = load_config(config_path, local=_resolve_local(ctx, local))
    sb = get_supabase_client(config)

    field_names = [field] if field else None
    print("Syncing fields.toml -> fields table"
          + (f" (field={field})" if field else " (all deployed fields)"))
    n = sync_fields(sb, field_names, dry_run=dry_run)
    print("\nDry run — no changes made." if dry_run else f"\nDone. Synced {n} field(s).")


# ---------------------------------------------------------------------------
# Retired commands: answered with their replacement, not a bare "no such command"
# ---------------------------------------------------------------------------

def _retired(group, name: str, message: str):
    """Register hidden command ``name`` on ``group`` that takes any arguments and
    fails with ``message`` (exit 2), so an old script or habit learns the new
    command instead of reading "No such command"."""
    @group.command(name, hidden=True, add_help_option=False,
                   context_settings={'ignore_unknown_options': True,
                                     'allow_extra_args': True})
    @click.argument('_args', nargs=-1, type=click.UNPROCESSED)
    def _cmd(_args):
        raise click.UsageError(message)
    _cmd.help = f"Retired. {message}"
    return _cmd


_retired(deploy_group, 'fetch-config',
         "`campfire deploy fetch-config` is retired. The current definitions come from "
         "`campfire config pull --obs <obs>` (the observations.toml section and the "
         "stuck-shutter / background-override lists); what one deploy used is recorded "
         "on its `deployments` row (config_snapshot, stuck_shutters, bkg_overrides).")


# ---------------------------------------------------------------------------
# NIRCam subcommand group (exposure tracking)
# ---------------------------------------------------------------------------

@deploy_group.group('nircam')
def nircam():
    """NIRCam inspection round-trip (retired commands only).

    Field deploy is the top-level `campfire deploy --field <field>`. The portal's
    reviewer masks and exposure triage status are two-way config, synced per
    exposure with the exposures table by `campfire config push / pull / diff --masks`
    (and by the deploy of the field). The old `pull` / `pull-masks` answer with
    that command.
    """
    pass


for _name in ('pull', 'pull-masks'):
    _retired(nircam, _name,
             f"`campfire deploy nircam {_name}` is retired: the NIRCam masks and triage "
             "status are synced by the config plane. Use `campfire config pull --masks "
             "--field <field>` (and `campfire config push --masks --field <field>` to "
             "publish local edits; `campfire config diff --masks --field <field>` to compare).")


@deploy_group.group('nirspec')
def nirspec():
    """NIRSpec inspection round-trip utilities (NIRSpec review loop, design §3.5).

    Observation deploy is the top-level `campfire deploy --obs <obs>`. These
    subcommands materialize the portal's DB-resident review state into the reduction
    workspace: `pull-redshifts` writes the inspected redshifts
    (objects.redshift / redshift_quality) to reference/nirspec/<obs>/redshifts.toml for
    `cfpipe nirspec linefit`; `pull-rate-masks` writes the web-drawn rate-file masks
    (nirspec_rate_exposures.mask_regions) to reference/nirspec/<obs>/masks/*.reg.
    `campfire pull spec --obs <obs>` runs both.

    The stuck-shutter and background-override lists
    (reference/nirspec/<obs>/stuck_closed_shutters.toml, nodded_background_overrides.toml)
    are not here: they are two-way config, synced entry by entry with
    nirspec_source_review by `campfire config push / pull / diff` (and by the deploy
    of the observation). The old `pull-stuck-shutters` / `pull-bkg-overrides` answer
    with that command.
    """
    pass


@nirspec.command('pull-redshifts', hidden=True)
@click.option('--config', 'config_path', default=None,
              help='Path to deploy config TOML.')
@click.option('--obs', required=True, help='Observation name (e.g. ember_uds_p4).')
@click.option('--dry-run', is_flag=True,
              help='Report the inspection counts without writing the file.')
@click.option('--local', is_flag=True,
              help='Use local Supabase (127.0.0.1:54321).')
@click.pass_context
def nirspec_pull_redshifts(ctx, config_path, obs, dry_run, local):
    """Materialize the portal's inspected redshifts to reference/nirspec/<obs>/redshifts.toml.

    One table per target (objects.redshift + redshift_quality via the target's
    object), regenerated in full from the DB; `cfpipe nirspec linefit` fits
    emission lines at these redshifts. Any user with program access may pull —
    `campfire pull spec --obs <obs>` runs this automatically.
    """
    from campfire.deploy.nirspec_redshifts import pull_redshifts
    config = load_config(config_path, local=_resolve_local(ctx, local))
    pull_redshifts(obs, config, dry_run=dry_run,
                   generated_by='campfire deploy nirspec pull-redshifts')


@nirspec.command('pull-rate-masks', hidden=True)
@click.option('--config', 'config_path', default=None,
              help='Path to deploy config TOML.')
@click.option('--obs', required=True, help='Observation name (e.g. ember_uds_p4).')
@click.option('--dry-run', is_flag=True,
              help='Show what would be written without touching files.')
@click.option('--local', is_flag=True,
              help='Use local Supabase (127.0.0.1:54321).')
@click.pass_context
def nirspec_pull_rate_masks(ctx, config_path, obs, dry_run, local):
    """Materialize Supabase rate mask_regions to reference/nirspec/<obs>/masks/*.reg.

    Only writes files for rate exposures with a non-null mask_regions row; the
    pipeline reads these before stage 2 (masks.py) and ORs DO_NOT_USE into the
    rate .dq. Filenames match the rate file (<root>_<detector>.reg).
    """
    from campfire.deploy.nirspec_masks import pull_rate_masks
    config = load_config(config_path, local=_resolve_local(ctx, local))
    pull_rate_masks(obs, config, dry_run=dry_run)


for _name in ('pull-stuck-shutters', 'pull-bkg-overrides'):
    _retired(nirspec, _name,
             f"`campfire deploy nirspec {_name}` is retired: the stuck-shutter and "
             "background-override lists are synced by the config plane. Use "
             "`campfire config pull --obs <obs>` (and `campfire config push --obs <obs>` "
             "to publish local edits; `campfire config diff --obs <obs>` to compare).")


# ---------------------------------------------------------------------------
# Tiles subcommand (per-field, does NOT use @shared_options)
# ---------------------------------------------------------------------------

def _parse_zoom(ctx, param, value):
    """Click callback to parse zoom range string like '5-8' or '5'."""
    if value is None:
        return None
    if '-' in value:
        parts = value.split('-')
        return (int(parts[0]), int(parts[1]))
    z = int(value)
    return (z, z)


@deploy_group.command()
@click.option('--config', 'config_path', default=None,
              help='Path to deploy config TOML.')
@click.option('--field', required=True,
              help='Field name (e.g. cosmos).')
@click.option('--filter', 'filter_names', multiple=True, cls=_VariadicOption,
              help='Filter(s) to process (e.g. --filter f444w f150w). Default: all.')
@click.option('--dry-run', is_flag=True,
              help='Show estimates without making changes.')
@click.option('--generate-only', is_flag=True,
              help='Generate tiles only (no cloud operations).')
@click.option('--upload-only', is_flag=True,
              help='Upload existing tiles and register (skip generation).')
@click.option('--register-only', is_flag=True,
              help='Register layers in Supabase only.')
@click.option('--no-register', is_flag=True,
              help='Skip registration after upload.')
@click.option('--clean', is_flag=True,
              help='Delete stale R2 tiles before uploading.')
@click.option('--pixel-scale', type=float, default=None,
              help='Override output pixel scale (arcsec).')
@click.option('--zoom', callback=_parse_zoom, default=None,
              help='Zoom range for upload (e.g. "5-8", "5").')
@click.option('--workers', type=int, default=4,
              help='Parallel workers (default: 4).')
@click.option('--overwrite', is_flag=True,
              help='Regenerate existing tiles.')
@click.option('--tile-dir', default=None,
              help='Custom tile output directory.')
@click.option('--imaging-config', default=None,
              help='Path to imaging.toml.')
@click.option('--preview', is_flag=True,
              help='Generate RGB preview only (use with --filter rgb).')
@click.option('--preview-ra', type=float, default=None,
              help='RA for preview center (degrees).')
@click.option('--preview-dec', type=float, default=None,
              help='Dec for preview center (degrees).')
@click.option('--verbose', '-v', is_flag=True,
              help='Enable debug logging.')
@click.option('--local', is_flag=True,
              help='Use local Supabase (127.0.0.1:54321).')
@click.pass_context
def tiles(ctx, config_path, field, filter_names, dry_run, generate_only,
          upload_only, register_only, no_register, clean, pixel_scale, zoom,
          workers, overwrite, tile_dir, imaging_config, preview, preview_ra,
          preview_dec, verbose, local):
    """Generate, upload, and register map tiles for a field."""
    import logging

    if verbose:
        logging.basicConfig(
            level=logging.DEBUG,
            format='[%(asctime)s] %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S',
        )

    from campfire.deploy.tiles import deploy_tiles

    tile_dir_path = resolve_tiles_dir(tile_dir)
    imaging_config_path = resolve_imaging_config(imaging_config)
    if imaging_config_path is None:
        print("Error: No imaging.toml found. Tiles deployment requires imaging.toml.")
        print("  Use --imaging-config <path> or set $CAMPFIRE_ROOT")
        raise SystemExit(1)

    # Determine which phases to run
    if generate_only:
        do_generate, do_upload, do_register = True, False, False
    elif upload_only:
        do_generate, do_upload, do_register = False, True, not no_register
    elif register_only:
        do_generate, do_upload, do_register = False, False, True
    else:
        # Default: all phases
        do_generate, do_upload, do_register = True, True, True

    # Only load deploy config if we need cloud operations
    if do_upload or do_register or clean:
        config = load_config(config_path, local=_resolve_local(ctx, local))
    else:
        config = {}

    # None means all filters; single filter passed directly
    filters = list(filter_names) if filter_names else [None]

    for filter_name in filters:
        deploy_tiles(
            config=config,
            tile_dir=tile_dir_path,
            field=field,
            filter_name=filter_name,
            pixel_scale=pixel_scale,
            workers=workers,
            overwrite=overwrite,
            dry_run=dry_run,
            imaging_config_path=imaging_config_path,
            generate=do_generate,
            upload=do_upload,
            register=do_register,
            clean=clean,
            zoom_range=zoom,
            preview=preview,
            preview_ra=preview_ra,
            preview_dec=preview_dec,
        )
