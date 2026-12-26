"""
CAMPFIRE CLI commands.

Provides commands for authentication, catalog sync, and FITS downloading:
- campfire login: Authenticate with CAMPFIRE
- campfire logout: Remove stored credentials
- campfire whoami: Show current authenticated user
- campfire status: Check credentials, catalog, and download status
- campfire sync: Sync the full object catalog (metadata only)
- campfire pull spec|im: Download data products by modality (`download` is a back-compat alias)
"""

import shutil
import sys
from pathlib import Path
from typing import Optional

import click
import requests

from .api.session import APISession, resolve_base_url
from .api.client import APIClient
from .auth.credentials import CredentialManager
from .auth.device_flow import run_device_flow
from .auth.tokens import TokenManager
from .catalog_model import CatalogModelMismatch, check_catalog_model
from .exceptions import AuthenticationError, ClientTooOld, IndexBusy, ReleasesOnly
from ._version import __version__
from .modality import (
    IMAGING,
    SPECTROSCOPY,
    ModalityGroup,
    normalize_names,
    resolve_instruments,
    resolve_products,
)


class _VariadicOption(click.Option):
    """Click option that consumes multiple space-separated values after a single flag.

    Allows e.g. ``--obs obs1 obs2 obs3`` in addition to the standard
    ``--obs obs1 --obs obs2 --obs obs3`` syntax.
    """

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


def _require_auth(base_url: str) -> APISession:
    """Verify credentials and return an APISession. Exits on failure."""
    try:
        return APISession(base_url=base_url)
    except AuthenticationError as e:
        click.echo(f"✗ {e}")
        click.echo("  Run: campfire login")
        sys.exit(1)


def _reader_session(base_url: str) -> APISession:
    """The session that reads data releases: the caller's when this machine
    holds a login, else a signed-out one. A release's data needs an account:
    the server answers a signed-out request with a 401 (the commands then say
    to log in), unless it serves a release's data signed out, when a
    published release is listed, pulled and cited with no account."""
    from .dr_store import SignedOutSession, has_credentials
    if has_credentials(base_url):
        return APISession(base_url=base_url)
    return SignedOutSession(base_url=base_url)


def _open_store():
    """Open the LocalStore, creating it if needed.

    If the on-disk schema is outdated, prompts the user to rebuild the
    database: the catalog is synced again in full, the record of downloaded
    and pushed files is kept (``rebuild_store``).
    """
    from .db.store import LocalStore, SchemaMismatchError, rebuild_store
    from .config import ensure_data_dir, meta_dir

    ensure_data_dir()
    db_path = meta_dir() / "campfire.db"
    try:
        return LocalStore(db_path)
    except SchemaMismatchError as e:
        click.echo(f"⚠  {e}")
        click.echo("   The database must be rebuilt to match the current client version.")
        if click.confirm("   Rebuild it (the next sync is a full one)?", default=True):
            carried = rebuild_store(db_path)
            click.echo(f"   Rebuilt ({carried} downloaded or pushed file record(s) kept).")
            return LocalStore(db_path)
        else:
            click.echo("   Aborting.")
            sys.exit(1)


def _maybe_migrate_layout(store, migrate_layout: Optional[bool]) -> None:
    """Detect a pre-#212 local layout and (optionally) migrate it in place.

    Runs before the metadata sync so the relocated files are at their canonical
    ``products/nirspec/<obs>/`` paths when ``verify_local_objects`` discovers
    them — turning "nothing downloaded" back into recognized local files without
    re-downloading. A ``_meta`` marker short-circuits the scan once migrated.
    """
    from .config import resolve_data_dir
    from . import migrate as _mig

    if store.get_meta(_mig.LAYOUT_MARKER_KEY) == _mig.LAYOUT_MARKER_VALUE:
        return  # already migrated, or born on the new layout

    root = resolve_data_dir()
    plan_result = _mig.plan(root)
    if not plan_result["pending"]:
        # Fresh or already-migrated tree — stamp so we never scan again.
        store.set_meta(_mig.LAYOUT_MARKER_KEY, _mig.LAYOUT_MARKER_VALUE)
        return

    counts = plan_result["counts"]
    click.echo("\n⚠  Local data uses the old layout (products/<obs>/ instead of "
               "products/nirspec/<obs>/).")
    click.echo("   Files there won't be recognized as downloaded until the tree is migrated.")
    summary = ", ".join(f"{k}:{v}" for k, v in sorted(counts.items()))
    click.echo(f"   Planned actions (dry-run): {summary}")
    if plan_result["warnings"]:
        click.echo(f"   ({len(plan_result['warnings'])} item(s) will need manual review.)")

    if migrate_layout is False:
        click.echo("   Skipping (--no-migrate-layout). Run it yourself with:")
        click.echo("     python pipeline/scripts/migrate_layout_212.py --apply")
        return
    if migrate_layout is None:
        if not sys.stdin.isatty():
            click.echo("   Non-interactive session — not migrating automatically. Re-run with "
                       "--migrate-layout, or use pipeline/scripts/migrate_layout_212.py --apply.")
            return
        if not click.confirm("   Migrate the local layout now?", default=False):
            click.echo("   Skipped — will be offered again on the next sync.")
            return

    click.echo("   Migrating…")
    _mig.apply(root, echo=click.echo)
    # Only stamp the marker if nothing material remains (an unresolved
    # "BOTH exist" case needs a human; re-offering next sync is safe + idempotent).
    if not _mig.plan(root)["pending"]:
        store.set_meta(_mig.LAYOUT_MARKER_KEY, _mig.LAYOUT_MARKER_VALUE)
        click.echo("   ✓ Local layout migrated.")
    else:
        click.echo("   ⚠ Migration applied; some items still need manual review "
                   "(see warnings/manifest above).")


def _check_client_version(base_url: str, data: Optional[dict] = None) -> None:
    """Check if a newer client version is available. Never raises.

    ``data`` is a ``/version`` answer already fetched in this run; without
    one it is fetched here."""
    from packaging.version import Version

    try:
        if data is None:
            resp = requests.get(f"{base_url}/version", timeout=5)
            resp.raise_for_status()
            data = resp.json()

        current = Version(__version__)
        latest = Version(data.get("latest", __version__))
        minimum = Version(data.get("minimum", "0.0.0"))

        # Two supported install paths, and the CLI can't tell which one it came
        # from: a repo checkout updates via install.py, a pip install from PyPI.
        upgrade_lines = (
            "  repo checkout:  git pull && python3 install.py\n"
            "  pip install:    pip install -U campfire-jwst"
        )
        if current < minimum:
            click.echo(f"\n⚠ campfire v{__version__} is no longer supported "
                        f"(minimum: v{minimum}). Please update:")
            click.echo(upgrade_lines)
        elif current < latest:
            click.echo(f"\n  Update available: v{__version__} → v{latest}")
            click.echo(upgrade_lines)
    except Exception:
        pass  # Never block sync for a version check failure


_ACCESS_META = "access_fingerprint"      # the caller's program set at the last full sync
_LATEST_DR_META = "latest_dr_seen"       # the newest published release the tail announced


def _own_files(rows) -> str:
    """What is known of files that are not the archive's, nor old downloads."""
    changed = [r for r in rows if r["synced_hash"]]
    both = sum(1 for r in changed if r["server_moved"])
    parts = []
    if changed:
        parts.append(f"{len(changed)} changed on this machine since the last pull or deploy"
                     + (f" ({both} also updated on the server)" if both else ""))
    if len(rows) > len(changed):
        parts.append(f"{len(rows) - len(changed)} with no pull or deploy on record")
    return ", ".join(parts)


def _show_local_drift(store) -> None:
    """The files that differ from the server's, by which side changed: old
    downloads a pull replaces, and files changed here that it keeps."""
    stale, changed = store.get_stale_objects(), store.get_changed_objects()
    if stale:
        click.echo(f"\n⚠ {len(stale)} local file(s) updated on the server. Run: campfire pull --stale")
    if changed:
        click.echo(f"\n{len(changed)} local file(s) may hold your own changes, and a pull keeps those: "
                   f"{_own_files(changed)}.")


def _whoami(api) -> dict:
    """``/auth/whoami``, or {} when it does not answer: what it says picks a
    default or prints a notice, and is never a reason to fail a command."""
    try:
        return api.whoami() or {}
    except Exception:  # noqa: BLE001
        return {}


def _reads_live(me: dict) -> bool:
    """Whether the account reads the live catalog. A server that does not say
    serves it to every account."""
    return me.get("reads_live") is not False


def _newest_release_tag(me: dict) -> str:
    """The newest published spectroscopic release; ends the command without one."""
    tag = (me.get("latest_dr") or {}).get("tag")
    if not tag:
        click.echo("No data release is published yet.")
        sys.exit(0)
    return tag


def _sync_tail(me: dict, store, *, full: bool, say=click.echo) -> None:
    """The tail of ``campfire sync`` (P5-3, design §4.6): the newest published
    data release, and whether the caller's program set moved since the last
    full sync (an incremental sync keys on ``updated_at``, which a grant or a
    revocation never bumps). *me* is the ``/auth/whoami`` answer from before
    the sync, so a grant made during it is noticed by the next."""
    latest = me.get("latest_dr") or {}
    tag = latest.get("tag")
    if tag:
        if store.get_meta(_LATEST_DR_META) != tag:
            say(f"\n  {tag} published {str(latest.get('published_at') or '')[:10]}; you are on live. "
                f"`campfire pull spec --dr {tag}` fetches the release.")
            store.set_meta(_LATEST_DR_META, tag)
        else:
            say(f"  Latest data release: {tag}; you are on live.")
    fingerprint = me.get("access_fingerprint")
    if fingerprint:
        seen = store.get_meta(_ACCESS_META)
        if full or seen is None:
            store.set_meta(_ACCESS_META, fingerprint)
        elif seen != fingerprint:
            say("\n⚠ Your program access changed since the last full sync. Run: campfire sync --full")


class _CampfireGroup(click.Group):
    """The ``campfire`` group: a refusal that only an upgrade fixes (the API
    refusing this release, a catalog model of another major), an account that
    reads the data releases only, or a local index another process keeps
    locked, prints as one message and exits 1, whichever
    command it surfaces from, never as a traceback."""

    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except (ClientTooOld, CatalogModelMismatch, IndexBusy, ReleasesOnly) as e:
            click.echo(f"✗ {e}", err=True)
            sys.exit(1)


@click.group(cls=_CampfireGroup)
@click.version_option(version=__version__, prog_name="campfire")
def cli():
    """CAMPFIRE — Python client and deployment tools for NIRSpec spectroscopic data."""
    pass


def _register_deploy_group():
    """Register the operator-side commands lazily (deploy deps stay optional).

    ``deploy`` (publication), ``push`` (bytes-only local→cloud transfer), and
    ``drop-local`` (delete local files verified in cloud) all live in the deploy
    package; consumers without the extra get an install-hint stub instead.
    """
    try:
        from campfire.deploy.cli import delete_local, deploy_group, push_cmd
        from campfire.deploy.config_cli import config_group
        cli.add_command(deploy_group, name='deploy')
        cli.add_command(push_cmd, name='push')
        # Same command as `campfire deploy delete-local`, surfaced top-level as
        # the storage-plane verb paired with pull/push.
        cli.add_command(delete_local, name='drop-local')
        # The config plane (issue #303): push/pull/diff for the three
        # data-management TOMLs, mirroring the storage-plane verbs.
        cli.add_command(config_group, name='config')
    except ImportError:
        @cli.command('deploy', hidden=False)
        def deploy_stub():
            """Deploy CAMPFIRE pipeline products to Supabase + OSN. (Requires: pip install 'campfire-jwst[deploy]')"""
            click.echo("Deploy dependencies not installed. Run: pip install 'campfire-jwst[deploy]'")
            sys.exit(1)

        @cli.command('push', hidden=False)
        def push_stub():
            """Push local products to cloud storage. (Requires: pip install 'campfire-jwst[deploy]')"""
            click.echo("Deploy dependencies not installed. Run: pip install 'campfire-jwst[deploy]'")
            sys.exit(1)

        @cli.command('config', hidden=False)
        def config_stub():
            """Sync data-management config with the cloud. (Requires: pip install 'campfire-jwst[deploy]')"""
            click.echo("Deploy dependencies not installed. Run: pip install 'campfire-jwst[deploy]'")
            sys.exit(1)


def _register_fitsgl_group():
    """Register the fitsgl subgroup lazily (epic #337). The group itself needs no
    producer deps — it imports FitsGL only inside `build` — so registration rarely
    fails; the stub guards a genuinely broken/absent subpackage."""
    try:
        from campfire.fitsgl.cli import fitsgl_group
        cli.add_command(fitsgl_group, name='fitsgl')
    except ImportError:
        @cli.command('fitsgl', hidden=False)
        def fitsgl_stub():
            """Build & deploy FitsGL tile-pyramid datasets. (Requires: pip install 'campfire-jwst[fitsgl]')"""
            click.echo("FitsGL dependencies not installed. Run: pip install 'campfire-jwst[fitsgl]'")
            sys.exit(1)


# ---------------------------------------------------------------------------
# Authentication commands
# ---------------------------------------------------------------------------


@cli.command()
@click.option(
    "--browser/--api-key",
    default=None,
    help="Authentication method: --browser for device flow, --api-key for manual paste",
)
@click.option(
    "--base-url",
    default=None,
    help="API base URL (default: production)",
)
def login(browser: Optional[bool], base_url: Optional[str]):
    """
    Authenticate with CAMPFIRE.

    --browser works without a browser on this machine too: open the printed
    URL on any other. --api-key covers sync, pull and the Python client, but
    not the deploy and config commands.
    """
    base_url = base_url or resolve_base_url()
    creds = CredentialManager()

    # Check if already logged in
    if creds.exists():
        existing = creds.load()
        if existing:
            if existing.is_oauth() and existing.user_email:
                click.echo(f"Already logged in as {existing.user_email}")
            elif existing.is_api_key():
                click.echo("Already authenticated with API key")

            if not click.confirm("Do you want to re-authenticate?"):
                return

    # Determine authentication method
    if browser is None:
        if not sys.stdin.isatty():
            raise click.ClickException(
                "No interactive terminal to choose an authentication method. "
                "Run 'campfire login --browser' (device flow; works over SSH — "
                "open the printed URL on any machine) or "
                "'campfire login --api-key' to paste an API key."
            )
        click.echo("\nHow would you like to authenticate?")
        click.echo("  1. Login with web browser (recommended)")
        click.echo("  2. Paste an API key")
        choice = click.prompt("Choice", type=click.IntRange(1, 2), default=1)
        browser = choice == 1

    if browser:
        _browser_login(base_url, creds)
    else:
        _api_key_login(base_url, creds)


def _browser_login(base_url: str, creds: CredentialManager):
    """Handle browser-based OAuth flow."""
    click.echo("\nStarting browser authentication...")

    try:
        tokens = run_device_flow(base_url, open_browser=True, show_progress=True)
        user_email = _get_user_email(base_url, tokens.access_token)

        creds.save_oauth(
            tokens.access_token,
            tokens.refresh_token,
            tokens.expires_in,
            user_email,
            supabase_token=tokens.supabase_token,
            supabase_url=tokens.supabase_url,
            supabase_anon_key=tokens.supabase_anon_key,
        )

        click.echo(f"\n✓ Logged in successfully!")
        if user_email:
            click.echo(f"  Authenticated as: {user_email}")
        click.echo(f"  Credentials saved to: ~/.campfire/credentials")

    except AuthenticationError as e:
        click.echo(f"\n✗ Authentication failed: {e}", err=True)
        sys.exit(1)
    except KeyboardInterrupt:
        click.echo("\n\nAuthentication cancelled.")
        sys.exit(1)


def _api_key_login(base_url: str, creds: CredentialManager):
    """Handle manual API key entry."""
    click.echo("\nGenerate an API key at:")
    click.echo(f"  {base_url.replace('/api/v1', '')}/profile/api-keys")
    click.echo()

    api_key = click.prompt("Paste your API key", hide_input=True)

    if not api_key:
        click.echo("✗ No API key provided", err=True)
        sys.exit(1)

    if not api_key.startswith("sk_"):
        click.echo("✗ Invalid API key format (should start with 'sk_')", err=True)
        sys.exit(1)

    click.echo("Validating...", nl=False)

    try:
        response = requests.get(
            f"{base_url}/auth/whoami",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=10,
        )

        if response.status_code == 401:
            click.echo(" ✗")
            click.echo("Invalid API key", err=True)
            sys.exit(1)

        response.raise_for_status()
        click.echo(" ✓")

        creds.save_api_key(api_key)

        click.echo(f"\n✓ API key saved successfully!")
        click.echo(f"  Credentials saved to: ~/.campfire/credentials")

    except requests.RequestException as e:
        click.echo(" ✗")
        click.echo(f"Failed to validate API key: {e}", err=True)
        sys.exit(1)


def _get_user_email(base_url: str, access_token: str) -> Optional[str]:
    """Fetch user email from whoami endpoint."""
    try:
        response = requests.get(
            f"{base_url}/auth/whoami",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10,
        )
        if response.status_code == 200:
            data = response.json()
            return data.get("email")
    except requests.RequestException:
        pass
    return None


@cli.command()
@click.option("--base-url", default=None, help="API base URL")
def logout(base_url: Optional[str]):
    """Remove stored credentials and revoke server session."""
    base_url = base_url or resolve_base_url()
    creds = CredentialManager()

    if not creds.exists():
        click.echo("Not logged in.")
        return

    # Revoke server-side refresh token before deleting local credentials
    loaded = creds.load()
    if loaded and loaded.type == "oauth" and loaded.refresh_token:
        try:
            requests.post(
                f"{base_url}/auth/revoke",
                json={"token": loaded.refresh_token},
                timeout=5,
            )
        except Exception:
            pass  # Best-effort; still delete local creds

    creds.delete()
    click.echo("✓ Logged out successfully")


@cli.command()
@click.option("--base-url", default=None, help="API base URL")
def whoami(base_url: Optional[str]):
    """Show current authenticated user."""
    base_url = base_url or resolve_base_url()
    creds = CredentialManager()

    if not creds.exists():
        click.echo("Not logged in. Run: campfire login")
        sys.exit(1)

    loaded = creds.load()
    if not loaded:
        click.echo("Invalid credentials. Run: campfire login")
        sys.exit(1)

    shown_email = False
    if loaded.is_api_key():
        click.echo("Authentication: API key")
        if loaded.api_key:
            click.echo(f"Key prefix: {loaded.api_key[:20]}...")
    elif loaded.is_oauth():
        click.echo("Authentication: OAuth (device flow)")
        if loaded.user_email:
            click.echo(f"Email: {loaded.user_email}")
            shown_email = True
        if loaded.expires_at:
            click.echo(f"Token expires: {loaded.expires_at}")

    try:
        me = APIClient(APISession(base_url=base_url)).whoami()
    except Exception as e:  # noqa: BLE001 - offline or expired: the credential facts above still stand
        click.echo(f"(server not reached: {e})")
        return
    if not shown_email and me.get("email"):
        click.echo(f"Email: {me['email']}")
    if me.get("is_admin"):
        click.echo("Admin: yes")
    latest = me.get("latest_dr")
    if latest and latest.get("tag"):
        click.echo(f"Latest data release: {latest['tag']} "
                   f"(published {str(latest.get('published_at') or '')[:10]})")
    else:
        click.echo("Latest data release: none published yet")


def format_budget_lines(budget: dict) -> list[str]:
    """The `campfire status` cloud-budget lines from a get_storage_budget() payload.

    First line: bytes at rest against the cap. Second line (when the server
    reports the P2 classes): how the registry splits into live pointers,
    retained archive copies, GC-pending tombstones (superseded / revoked keys
    whose bytes are still in the bucket) and collected archive rows (hash +
    size kept, no bytes). Older servers without ``by_class`` print the first
    line only.
    """
    from .sync import format_size

    used = format_size(int(budget.get("total_bytes", 0)))
    cap = format_size(int(budget.get("cap_bytes", 0)))
    pct = budget.get("pct_used", 0)
    lines = [f"\nCloud storage: {used} of {cap} ({pct}%)"]
    classes = budget.get("by_class") or {}
    if classes:
        live = classes.get("live") or {}
        archive = classes.get("archive") or {}
        collected = classes.get("collected") or {}
        gc_pending = classes.get("gc_pending") or {}
        parts = [f"live {format_size(int(live.get('bytes', 0)))}",
                 f"archive {format_size(int(archive.get('bytes', 0)))}"]
        n_gc = int(gc_pending.get("count", 0))
        if n_gc:
            parts.append(f"gc-pending {format_size(int(gc_pending.get('bytes', 0)))} ({n_gc})")
        n_coll = int(collected.get("count", 0))
        if n_coll:
            parts.append(f"{n_coll} collected (no bytes)")
        lines.append("  " + " · ".join(parts))
    return lines


def _show_pulled_releases(data_dir: Path, me: dict) -> None:
    """The data releases on this machine and, for an account that reads the
    releases, whether the newest is among them."""
    from .dr_store import open_store, pulled_releases, release_dir
    from .exceptions import DRLoadError
    from .sync import format_size

    releases = pulled_releases(data_dir)
    if releases:
        click.echo("\nData releases on this machine:")
    for release in releases:
        tag = release["tag"]
        try:
            store = open_store(release_dir(data_dir, tag))
        except DRLoadError as e:
            click.echo(f"  {tag}: {e}")
            continue
        try:
            n, size = store._conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(size_bytes), 0) FROM storage_objects "
                "WHERE local_path IS NOT NULL").fetchone()
        finally:
            store.close()
        click.echo(f"  {tag}: {n} file(s) downloaded ({format_size(size)})")
    if not _reads_live(me):
        latest = (me.get("latest_dr") or {}).get("tag")
        if latest and latest not in {r["tag"] for r in releases}:
            click.echo(f"\nNewest data release: {latest}. Run: campfire sync")


@cli.command()
# Removed in 0.8: the scoped push-side diff is `campfire push spec|im ... --dry-run`.
@click.option("--obs", "obs_scope", multiple=True, cls=_VariadicOption, hidden=True)
@click.option("--field", "field_scope", multiple=True, cls=_VariadicOption, hidden=True)
@click.option("--base-url", default=None, help="API base URL")
def status(obs_scope, field_scope, base_url: Optional[str]):
    """Check credentials, catalog, and the local↔cloud storage state.

    What the cloud has vs what is materialized locally, plus staleness and
    (for admins) the storage budget. What a push would transfer is
    `campfire push spec --obs X --dry-run` / `campfire push im --field Y --dry-run`.
    """
    if obs_scope or field_scope:
        lines = ["`campfire status` no longer takes a scope; what a push would transfer is a "
                 "push dry run:"]
        lines += [f"  campfire push spec --obs {' '.join(obs_scope)} --dry-run"] if obs_scope else []
        lines += [f"  campfire push im --field {' '.join(field_scope)} --dry-run"] if field_scope else []
        raise click.UsageError("\n".join(lines))
    base_url = base_url or resolve_base_url()

    try:
        token_manager = TokenManager(base_url)

        if not token_manager.has_credentials():
            click.echo("✗ No credentials found")
            click.echo("  Run: campfire login")
            sys.exit(1)

        token = token_manager.get_valid_token(auto_refresh=True)

        response = requests.get(
            f"{base_url}/auth/whoami",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
        )

        data = {}
        if response.status_code == 200:
            click.echo("✓ Credentials valid")
            data = response.json()
            if data.get("email"):
                click.echo(f"  User: {data['email']}")
        else:
            click.echo("✗ Credentials invalid or expired")
            click.echo("  Run: campfire login")
            sys.exit(1)

    except AuthenticationError as e:
        click.echo(f"✗ {e}")
        click.echo("  Run: campfire login")
        sys.exit(1)
    except requests.RequestException as e:
        click.echo(f"✗ Failed to verify credentials: {e}")
        sys.exit(1)

    # Show catalog and download status
    from .config import resolve_data_dir, meta_dir as _meta_dir
    from .sync import format_size

    data_dir = resolve_data_dir()
    click.echo()
    click.echo(f"Data directory: {data_dir}")
    _show_pulled_releases(data_dir, data)
    if not _reads_live(data):
        return

    db_path = _meta_dir(data_dir) / "campfire.db"
    if not db_path.exists():
        click.echo("\nNo local catalog. Run: campfire sync")
        return

    from .db.store import LocalStore, SchemaMismatchError

    try:
        store = LocalStore(db_path)
    except SchemaMismatchError:
        click.echo("\n⚠  Local catalog has an outdated schema. Run: campfire sync")
        return

    # Catalog stats
    obs_list = store.get_synced_observations()
    last_synced = store.get_last_synced_at()
    if last_synced:
        last_str = last_synced[:16].replace("T", " ")
        click.echo(f"Catalog: {len(obs_list)} observations (last synced {last_str})")
    else:
        click.echo(f"Catalog: {len(obs_list)} observations")

    # Per-observation cloud-vs-local view, from the storage_objects mirror. Each
    # cell is local/available; intermediates only appear where the cloud has them
    # (admins reviewing a draft, or after --intermediate). No network call.
    summary = store.get_object_summary()
    materialized = [r for r in summary if r["finals_local"] or r["intermediates_local"]]
    if materialized:
        click.echo()
        click.echo(f"  {'OBSERVATION':<25} {'FINALS':<12} {'INTERMEDIATES':<15} {'SIZE':<12}")
        for r in materialized:
            finals = f"{r['finals_local']}/{r['finals_available']}"
            if r["intermediates_available"]:
                inter = f"{r['intermediates_local']}/{r['intermediates_available']}"
            else:
                inter = "—"
            size = format_size(r["local_bytes"])
            click.echo(f"  {r['observation']:<25} {finals:<12} {inter:<15} {size:<12}")
    else:
        click.echo()
        click.echo("  No files downloaded yet. Run: campfire pull spec --obs <name>  (or: campfire pull im --field <name>)")

    # Global cloud storage budget (admin-only; best-effort, skipped otherwise).
    try:
        api = APIClient(APISession(base_url=base_url))
        budget = api.get_storage_budget()
        if budget:
            for line in format_budget_lines(budget):
                click.echo(line)
    except Exception:
        pass

    _show_local_drift(store)

    # Disk usage
    if data_dir.exists():
        total = sum(f.stat().st_size for f in data_dir.rglob("*") if f.is_file())
        click.echo(f"\nDisk usage: {format_size(total)}")

    store.close()


# ---------------------------------------------------------------------------
# Observations
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Sync command (metadata only)
# ---------------------------------------------------------------------------


@cli.command(name="sync")
@click.option("--full", is_flag=True, help="Force full sync (skip incremental)")
@click.option("--no-snapshot", is_flag=True,
              help="On a full sync, page every row from the server instead of "
                   "starting from the nightly catalog snapshot")
@click.option("--base-url", default=None, help="API base URL")
@click.option("--migrate-layout/--no-migrate-layout", "migrate_layout", default=None,
              help="Migrate a pre-#212 local layout without prompting (or skip it). "
                   "Default: prompt when an old layout is detected on a TTY.")
def sync_cmd(full: bool, no_snapshot: bool, base_url: Optional[str],
             migrate_layout: Optional[bool]):
    """Sync the object catalog from the server (metadata only).

    On first run, pulls the full catalog -- from the server's nightly catalog
    snapshot when it has one, topped up with your non-public programs and
    everything changed since. On subsequent runs, only fetches objects
    modified since the last sync (incremental). Use --full to force a
    complete re-sync.

    If the local data directory still uses the pre-#212 layout, sync detects it
    and offers to migrate it in place (products/<obs>/ -> products/nirspec/<obs>/,
    plus raw/ and reference/ when observations.toml is present).

    For an account that reads the data releases, this fetches the catalog of
    the newest one into dr/TAG/ (as `campfire pull spec --dr TAG` does).
    """
    base_url = base_url or resolve_base_url()

    from .config import meta_dir as _meta_dir, products_dir as _products_dir
    from .sync import fetch_server_version, sync_metadata

    try:
        api_session = APISession(base_url=base_url)
        api = APIClient(api_session)
    except AuthenticationError as e:
        click.echo(f"✗ {e}")
        sys.exit(1)

    me = _whoami(api)
    if not _reads_live(me):
        _sync_release(me, api_session)
        _check_client_version(base_url)
        return

    # The server's catalog model, checked before the mirror is opened: a
    # client written for another major stops here, with nothing touched. An
    # unreadable /version never stops a sync.
    try:
        server_version = fetch_server_version(api)
        check_catalog_model((server_version or {}).get("catalog_model"))
    except (ClientTooOld, CatalogModelMismatch) as e:
        click.echo(f"✗ {e}", err=True)
        sys.exit(1)

    store = _open_store()

    try:
        # Migrate a pre-#212 local layout before anything reads the tree, so the
        # verify step below discovers the relocated files instead of missing them.
        _maybe_migrate_layout(store, migrate_layout)

        is_incremental = not full and store.get_max_objects_updated_at() is not None
        if is_incremental:
            click.echo("Syncing catalog (updating existing)...")
        else:
            click.echo("Syncing full CAMPFIRE catalog (may take a while)...")

        result = sync_metadata(
            api, store, _meta_dir(),
            show_progress=True,
            full=full,
            use_snapshot=not no_snapshot,
            server_version=server_version,
        )

        if result.get("snapshot_id"):
            click.echo(f"✓ Full sync complete (from catalog snapshot {result['snapshot_id']}): "
                        f"{result['observations']} observations.")
        elif result.get("incremental"):
            click.echo(f"✓ Incremental sync complete: {result['observations']} observations, "
                        f"{result['objects']} objects, {result['spectra']} spectra updated.")
        else:
            click.echo(f"✓ Full sync complete: {result['observations']} observations, "
                        f"{result['objects']} objects, {result['spectra']} spectra.")

        if result.get("objects_purged"):
            click.echo(f"  Removed {result['objects_purged']} objects deleted from server.")
        if result.get("purged_spectra"):
            click.echo(f"  Removed {result['purged_spectra']} spectra deleted from server.")

        # Verify local files so status reports correct counts immediately.
        # Cheap: one bulk directory scan + size-match adoption, no file reads —
        # frequent drift-checking is the point, so this must stay fast even on
        # a reducer tree over NFS (run `campfire verify --deep` for true
        # content hashing).
        pd = _products_dir()
        if pd.exists():
            verify = store.verify_local_objects(pd, show_progress=True)
            if verify["cleared"]:
                click.echo(f"  Detected {verify['cleared']} missing local file(s).")
            if verify["discovered"]:
                click.echo(f"  Found {verify['discovered']} existing local file(s).")

        # after the check above: it finds the files changed on this machine
        _show_local_drift(store)

        # Check for client updates (non-blocking), from the answer fetched above
        _check_client_version(base_url, server_version)
        # The newest data release; a changed program set (non-blocking)
        _sync_tail(me, store, full=not result.get("incremental"))
    except (ClientTooOld, CatalogModelMismatch, ReleasesOnly) as e:
        click.echo(f"✗ {e}", err=True)
        sys.exit(1)
    except Exception as e:
        click.echo(f"✗ Sync failed: {e}", err=True)
        sys.exit(1)
    finally:
        store.close()


def _sync_release(me: dict, api_session) -> None:
    """``campfire sync`` of an account that reads the data releases: the
    catalog of the newest one."""
    tag = _newest_release_tag(me)
    report = _load_release(api_session, tag)
    counts = report.counts
    click.echo(f"✓ Data release {tag}: {counts.get('objects', 0)} objects, {counts.get('spectra', 0)} spectra.")
    click.echo("  In Python: Campfire(). Files: campfire pull spec --obs <name>")


# ---------------------------------------------------------------------------
# Pull command (cloud→local data products; alias: download)
# ---------------------------------------------------------------------------
#
# `campfire pull <modality>`: the modality decides how data is selected and
# what the product names mean (campfire/modality.py). Bare `campfire pull`
# keeps only what spans every modality: --stale and --provenance.

_PULL_LEGACY_FLAGS = ("--obs", "--program", "--field", "--grating", "--filters",
                      "--intermediate", "--all", "--dr")


def _transfer_options(f):
    """--workers / --force / --yes / --dry-run / --base-url, shared by every pull form."""
    f = click.option("--base-url", default=None, help="API base URL")(f)
    f = click.option("--dry-run", is_flag=True, help="Show the plan without downloading")(f)
    f = click.option("--yes", is_flag=True, help="Skip confirmation")(f)
    f = click.option("--force", is_flag=True,
                     help="Also replace files changed on this machine (yours move to .superseded/)")(f)
    f = click.option("--workers", default=4, show_default=True, help="Parallel download workers")(f)
    return f


def _instrument_option(modality):
    return click.option(
        "--instrument", "instruments", multiple=True, cls=_VariadicOption,
        help=f"Only these instruments ({', '.join(modality.instruments)}; default: all)")


def _products_option(modality):
    names = ", ".join(modality.product_names())
    finals = ", ".join(modality.finals())
    return click.option(
        "--products", multiple=True, cls=_VariadicOption,
        help=f"What to fetch: {names} (space or comma separated; default: {finals})")


@cli.group(name="pull", cls=ModalityGroup, legacy_flags=_PULL_LEGACY_FLAGS,
           invoke_without_command=True)
@click.option("--stale", is_flag=True,
              help="Replace the local files the server has updated since, any modality")
@click.option("--provenance", "provenance_file", default=None, metavar="FILE",
              type=click.Path(exists=True, dir_okay=False, path_type=Path),
              help="Fetch the bytes a provenance file records: into the live tree while live "
                   "still carries them, else from the release holding them (into dr/TAG/products)")
@click.option("--no-annotations", "no_annotations", is_flag=True,
              help="Skip regenerating review annotations (admins with the deploy extra)")
@_transfer_options
@click.pass_context
def pull_group(ctx, stale, provenance_file, no_annotations, workers, force, yes, dry_run, base_url):
    """Pull cloud data products into the local tree (alias: download).

    The cloud→local half of the storage plane. Pick a modality, then a scope:

    \b
      campfire pull spectroscopy (spec)   --obs / --program / --field / --all
      campfire pull imaging (im)          --field / --all

    Each takes --products (default: the finals), --instrument, its own
    narrowers (spec: --grating; im: --filters, --tile) and --dr TAG for a
    data release. Run a subcommand with no scope to list what is available.
    An account that reads the data releases gets the newest one without --dr.

    A file changed on this machine since it was downloaded or deployed (a new
    reduction, say) is kept and listed. --force takes the archive's version
    anyway and moves yours to .superseded/ beside it.

    \b
    Examples:
      campfire pull spec --obs ember_uds_p4
      campfire pull spec --program EMBER-UDS --grating PRISM
      campfire pull spec --obs ember_egs_p1 --products spectra,exposures
      campfire pull im --field nep --products exposures,expmaps
      campfire pull im --field cosmos --filters f444w --tile A1
      campfire pull spec --dr DR2026.1 --obs ember_uds_p4
      campfire pull --stale
      campfire pull --provenance paper.campfire.json
    """
    if ctx.invoked_subcommand:
        if stale or provenance_file:
            raise click.UsageError("--stale and --provenance span every modality; "
                                   "use them without a subcommand.", ctx)
        # Transfer flags given before the subcommand still apply to it.
        ctx.obj = dict(no_annotations=no_annotations, workers=workers, force=force, yes=yes,
                       dry_run=dry_run, base_url=base_url)
        return
    if provenance_file and stale:
        raise click.UsageError("--provenance takes its selection from the file; "
                               "it does not combine with --stale.", ctx)
    if provenance_file and force:
        raise click.UsageError("--provenance always sets a file it replaces aside; "
                               "it takes no --force.", ctx)
    if provenance_file:
        _pull_provenance(provenance_file, yes, dry_run, base_url)
        return
    if stale:
        _pull_live(None, stale=True, no_annotations=no_annotations, workers=workers,
                   force=force, yes=yes, dry_run=dry_run, base_url=base_url)
        return
    raise click.UsageError("Pick a modality: `campfire pull spec ...` or `campfire pull im ...` "
                           "(run either with no scope to list what is available).", ctx)


def _merged_transfer(ctx, **local):
    """Subcommand transfer flags, OR'd with any given before the subcommand."""
    parent = ctx.obj or {}
    out = dict(local)
    for k in ("no_annotations", "force", "yes", "dry_run"):
        out[k] = bool(local.get(k)) or bool(parent.get(k))
    out["base_url"] = local.get("base_url") or parent.get("base_url")
    if parent.get("workers") not in (None, 4) and local.get("workers") == 4:
        out["workers"] = parent["workers"]
    return out


def _refuse_release_force(dr_tag, transfer) -> None:
    if dr_tag and transfer["force"]:
        raise click.UsageError("--force does not apply to a data release: its tree always holds "
                               "the release's own files.")


@click.command(name="spectroscopy")
@click.option("--obs", "obs_filter", multiple=True, cls=_VariadicOption, help="Observation name(s)")
@click.option("--program", "program_filter", multiple=True, cls=_VariadicOption, help="Program slug(s)")
@click.option("--field", "field_filter", multiple=True, cls=_VariadicOption,
              help="Field name(s): every observation in the field")
@click.option("--all", "download_all", is_flag=True, help="Every observation you can read")
@_instrument_option(SPECTROSCOPY)
@_products_option(SPECTROSCOPY)
@click.option("--grating", "grating_filter", multiple=True, cls=_VariadicOption,
              help="Narrow spectra to these gratings (e.g. PRISM G395M)")
@click.option("--dr", "dr_tag", default=None, metavar="TAG",
              help="From a data release: its catalog into dr/TAG/meta, its frozen spectra "
                   "into dr/TAG/products (never the live tree)")
@click.option("--public-only", "public_only", is_flag=True,
              help="With --dr: pull the public release only, without proprietary data")
@click.option("--no-annotations", "no_annotations", is_flag=True,
              help="Skip regenerating review annotations and inspected redshifts")
@_transfer_options
@click.pass_context
def pull_spectroscopy(ctx, obs_filter, program_filter, field_filter, download_all, instruments,
                      products, grating_filter, dr_tag, public_only, no_annotations, workers, force, yes,
                      dry_run, base_url):
    """Spectra and their exposures, by observation, program or field.

    \b
    Products:  spectra (default), exposures, rates
    Scope:     --obs, --program, --field, --all  (combine freely)
    Narrow:    --grating (spectra only)

    A scoped pull also writes the inspected redshifts to
    reference/nirspec/<obs>/redshifts.toml, and for admins with the deploy
    extra the review annotations (rate masks, stuck shutters, bkg overrides).

    \b
    Examples:
      campfire pull spec --obs ember_uds_p4 ember_uds_p5
      campfire pull spec --program EMBER-UDS --grating PRISM
      campfire pull spec --obs ember_egs_p1 --products spectra,exposures
      campfire pull spec --dr DR2026.1 --program EMBER-UDS
    """
    t = _merged_transfer(ctx, no_annotations=no_annotations, workers=workers, force=force,
                         yes=yes, dry_run=dry_run, base_url=base_url)
    sel = _Selection(
        modality=SPECTROSCOPY,
        instruments=resolve_instruments(SPECTROSCOPY, instruments),
        obs=normalize_names(obs_filter), programs=normalize_names(program_filter),
        fields=normalize_names(field_filter), all=download_all,
        gratings=normalize_names(grating_filter))
    sel.products = resolve_products(SPECTROSCOPY, sel.instruments, products, verb="pull")
    _refuse_release_force(dr_tag, t)
    if public_only and not dr_tag:
        click.echo("✗ --public-only can only be used with --dr TAG.", err=True)
        sys.exit(2)
    if dr_tag:
        _pull_release(dr_tag, sel, t["workers"], t["yes"], t["dry_run"], t["base_url"], public_only=public_only)
        return
    _pull_live(sel, **t)


@click.command(name="imaging")
@click.option("--field", "field_filter", multiple=True, cls=_VariadicOption, help="Field name(s)")
@click.option("--all", "download_all", is_flag=True, help="Every field you can read")
@_instrument_option(IMAGING)
@_products_option(IMAGING)
@click.option("--filters", "filter_filter", multiple=True, cls=_VariadicOption,
              help="Narrow to these filters (e.g. f277w f356w f444w)")
@click.option("--tile", "tile_filter", multiple=True, cls=_VariadicOption,
              help="Narrow mosaics to these tiles (fields.toml tile names)")
@click.option("--dr", "dr_tag", default=None, metavar="TAG",
              help="From a data release: its frozen mosaics into dr/TAG/products")
@click.option("--no-annotations", "no_annotations", is_flag=True,
              help="Skip regenerating review annotations (masks, exclusions)")
@_transfer_options
@click.pass_context
def pull_imaging(ctx, field_filter, download_all, instruments, products, filter_filter,
                 tile_filter, dr_tag, no_annotations, workers, force, yes, dry_run, base_url):
    """Mosaics, exposures and exposure maps, by field.

    \b
    Products:  mosaics (default), exposures, expmaps
    Scope:     --field, --all
    Narrow:    --filters (every product), --tile (mosaics only; exposures
               and expmaps cover the whole field)

    For admins with the deploy extra, a scoped pull also regenerates the
    review annotations (masks, exclusions) into reference/.

    \b
    Examples:
      campfire pull im --field cosmos
      campfire pull im --field nep --products exposures,expmaps
      campfire pull im --field egs --filters f277w f356w f444w --products mosaics,exposures
      campfire pull im --field cosmos --tile A1 A2 --filters f444w
    """
    t = _merged_transfer(ctx, no_annotations=no_annotations, workers=workers, force=force,
                         yes=yes, dry_run=dry_run, base_url=base_url)
    sel = _Selection(
        modality=IMAGING,
        instruments=resolve_instruments(IMAGING, instruments),
        fields=normalize_names(field_filter), all=download_all,
        filters=[f.lower() for f in normalize_names(filter_filter)],
        tiles=normalize_names(tile_filter))
    sel.products = resolve_products(IMAGING, sel.instruments, products, verb="pull")
    if sel.tiles and "mosaics" not in sel.products:
        raise click.UsageError("--tile narrows mosaics; exposures and expmaps cover the whole "
                               "field. Add mosaics to --products, or drop --tile.", ctx)
    _refuse_release_force(dr_tag, t)
    if dr_tag:
        _pull_release(dr_tag, sel, t["workers"], t["yes"], t["dry_run"], t["base_url"])
        return
    _pull_live(sel, **t)


pull_group.add_modality(pull_spectroscopy, SPECTROSCOPY.alias)
pull_group.add_modality(pull_imaging, IMAGING.alias)


class _Selection:
    """A resolved pull request: modality, instruments, products, scope, narrowers."""

    def __init__(self, modality, instruments, obs=(), programs=(), fields=(), all=False,
                 gratings=(), filters=(), tiles=(), products=()):
        self.modality = modality
        self.instruments = list(instruments)
        self.obs, self.programs, self.fields = list(obs), list(programs), list(fields)
        self.all = all
        self.gratings, self.filters, self.tiles = list(gratings), list(filters), list(tiles)
        self.products = list(products)

    @property
    def scoped(self) -> bool:
        return bool(self.obs or self.programs or self.fields or self.all)

    @property
    def product_types(self) -> list:
        return self.modality.pull_types(self.products, self.instruments)


def _sync_before_pull(api, store) -> None:
    from .config import meta_dir as _meta_dir
    from .sync import sync_metadata
    try:
        is_first_sync = store.get_max_objects_updated_at() is None
        click.echo("Syncing catalog for the first time..." if is_first_sync else "Syncing catalog...")
        result = sync_metadata(api, store, _meta_dir(), show_progress=is_first_sync)
        if result.get("needs_full_sync"):
            click.echo("  Local catalog out of sync with server, running full sync...")
            # A mismatch right after a snapshot bootstrap would only repeat
            # with the same snapshot: walk live instead.
            result = sync_metadata(api, store, _meta_dir(), show_progress=True, full=True,
                                   use_snapshot=not result.get("snapshot_id"))
        parts = []
        if result.get("objects"):
            parts.append(f"{result['objects']} objects updated")
        if result.get("spectra"):
            parts.append(f"{result['spectra']} spectra updated")
        if result.get("objects_purged"):
            parts.append(f"{result['objects_purged']} removed")
        click.echo(f"  {', '.join(parts)}" if parts else "  Up to date.")
    except (ClientTooOld, CatalogModelMismatch, ReleasesOnly):
        raise  # pulling on a catalog this client or account cannot read would mislead
    except Exception as e:
        click.echo(f"  ⚠ Sync failed: {e}", err=True)
        click.echo("  Continuing with existing catalog data.")


def _list_spectroscopy(store, *, tag: Optional[str] = None) -> None:
    summary = store.get_observation_summary()
    head = (f"Release {tag}: {len(summary)} observation(s)" if tag
            else f"Available observations ({len(summary)} total):")
    lines = ["", head]
    if len(summary) > 30:
        lines.append("(scroll with arrow keys, q to quit)")
    lines += ["", f"  {'OBSERVATION':<25} {'PROGRAM':<15} {'FIELD':<10} {'SPECTRA':>8}   LOCAL"]
    for row in summary:
        downloaded, total = row["downloaded_count"], row["spectrum_count"]
        local_str = (f"{downloaded} (complete)" if total and downloaded >= total
                     else f"{downloaded}/{total}" if downloaded else "")
        lines.append(f"  {row['observation']:<25} {row['program_slug'] or '':<15} "
                     f"{row['field'] or '':<10} {total:>8}   {local_str}")
    dr = f" --dr {tag}" if tag else ""
    lines += ["", f"Pull with: campfire pull spec{dr} --obs / --program / --field ..., or --all.", ""]
    output = "\n".join(lines)
    click.echo_via_pager(output) if len(summary) > 30 else click.echo(output)


def _list_imaging(store, *, tag: Optional[str] = None) -> None:
    from .modality import mosaic_types
    from .sync import format_size
    rows = store._conn.execute(
        """SELECT field, COUNT(DISTINCT LOWER(filter)) AS n_filters,
                  COUNT(*) AS n, SUM(size_bytes) AS bytes,
                  SUM(local_path IS NOT NULL) AS local
           FROM storage_objects
           WHERE product_type IN (%s) AND status = 'active' AND field IS NOT NULL
           GROUP BY field ORDER BY field""" % ",".join("?" * len(mosaic_types())),
        list(mosaic_types())).fetchall()
    head = f"Release {tag}: imaging" if tag else "Available imaging (mosaics):"
    lines = ["", head, "", f"  {'FIELD':<14} {'FILTERS':>7} {'MOSAIC FILES':>13} {'SIZE':>10}   LOCAL"]
    for r in rows:
        local = r["local"] or 0
        local_str = (f"{local} (complete)" if local and local >= r["n"]
                     else f"{local}/{r['n']}" if local else "")
        lines.append(f"  {r['field']:<14} {r['n_filters']:>7} {r['n']:>13} "
                     f"{format_size(r['bytes'] or 0):>10}   {local_str}")
    if not rows:
        lines.append("  (none)")
    dr = f" --dr {tag}" if tag else ""
    lines += ["", f"Pull with: campfire pull im{dr} --field ... [--products mosaics,exposures,expmaps], "
                  "or --all.", ""]
    click.echo("\n".join(lines))


def _imaging_fields(store, product_types) -> list:
    """Fields with an active indexed row of these product kinds."""
    ph = ",".join("?" * len(product_types)) or "NULL"
    return sorted(r["field"] for r in store._conn.execute(
        f"SELECT DISTINCT field FROM storage_objects WHERE observation IS NULL "
        f"AND field IS NOT NULL AND status = 'active' AND product_type IN ({ph})",
        list(product_types)))


def _resolve_scope(sel, store, catalog_obs, *, where: str = "the catalog"):
    """(observations, fields) of a selection; exits on a name that resolves to nothing."""
    target_obs, target_fields = set(), set()
    if sel.modality is SPECTROSCOPY:
        if sel.all:
            target_obs.update(catalog_obs)
        for name in sel.obs:
            if name not in catalog_obs:
                hint = ". Run: campfire sync" if where == "the catalog" else "."
                click.echo(f"✗ Observation '{name}' is not in {where}{hint}", err=True)
                sys.exit(1)
            target_obs.add(name)
        for prog in sel.programs:
            found = {s["observation"] for s in store.query_spectra(programs=[prog], limit=999999)
                     if s.get("observation")}
            if not found:
                click.echo(f"✗ No observations of program '{prog}' in {where}.", err=True)
                sys.exit(1)
            target_obs.update(found)
        for fld in sel.fields:
            found = {s["observation"] for s in store.query_spectra(fields=[fld], limit=999999)
                     if s.get("observation")}
            if not found:
                click.echo(f"✗ No spectroscopy in field '{fld}' in {where}"
                           f" (imaging? try: campfire pull im --field {fld}).", err=True)
                sys.exit(1)
            target_obs.update(found)
    else:
        if sel.all:
            target_fields.update(_imaging_fields(store, sel.product_types))
        for fld in sel.fields:
            target_fields.add(fld)   # checked against the indexed rows once intermediates are in
    return sorted(target_obs), sorted(target_fields)


def _check_narrowers(sel, store, target_obs, target_fields) -> None:
    """A narrower that matches nothing in the selection is an error, never a note."""
    types = sel.product_types
    ph = ",".join("?" * len(types))
    if sel.modality is IMAGING:
        for fld in target_fields:
            n = store._conn.execute(
                f"SELECT COUNT(*) FROM storage_objects WHERE field = ? AND status = 'active' "
                f"AND product_type IN ({ph})", [fld, *types]).fetchone()[0]
            if not n:
                click.echo(f"✗ No {', '.join(sel.products)} for field '{fld}'.", err=True)
                sys.exit(1)
        fph = ",".join("?" * len(target_fields)) or "NULL"
        if sel.filters:
            have = {r[0].lower() for r in store._conn.execute(
                f"SELECT DISTINCT filter FROM storage_objects WHERE field IN ({fph}) "
                f"AND product_type IN ({ph}) AND filter IS NOT NULL AND status = 'active'",
                [*target_fields, *types])}
            missing = [f for f in sel.filters if f not in have]
            if missing:
                click.echo(f"✗ No {', '.join(sel.products)} in filter(s) {', '.join(missing)} here; "
                           f"available: {', '.join(sorted(have)) or 'none'}.", err=True)
                sys.exit(1)
        if sel.tiles:
            from .modality import mosaic_tile, mosaic_types
            tiled = [t for t in types if t in mosaic_types()]
            tph = ",".join("?" * len(tiled)) or "NULL"
            have = set()
            for r in store._conn.execute(
                    f"SELECT field, storage_key FROM storage_objects WHERE field IN ({fph}) "
                    f"AND product_type IN ({tph}) AND status = 'active'",
                    [*target_fields, *tiled]):
                t = mosaic_tile(r["field"], r["storage_key"].rsplit("/", 1)[-1])
                if t:
                    have.add(t)
            missing = [t for t in sel.tiles if t not in have]
            if missing:
                click.echo(f"✗ No mosaics for tile(s) {', '.join(missing)} here; "
                           f"available: {', '.join(sorted(have)) or 'none'}.", err=True)
                sys.exit(1)
    elif sel.gratings:
        if "spectra" not in sel.products:
            click.echo("✗ --grating narrows spectra; exposures carry no grating in the index. "
                       "Add spectra to --products, or drop --grating.", err=True)
            sys.exit(2)
        oph = ",".join("?" * len(target_obs)) or "NULL"
        have = {r[0].upper() for r in store._conn.execute(
            f"SELECT DISTINCT grating FROM spectra WHERE observation IN ({oph}) AND grating IS NOT NULL",
            list(target_obs))}
        missing = [g for g in sel.gratings if g.upper() not in have]
        if missing:
            click.echo(f"✗ No spectra in grating(s) {', '.join(missing)} here; "
                       f"available: {', '.join(sorted(have)) or 'none'}.", err=True)
            sys.exit(1)


def _show_plan(pending, scopes, *, verb_new="new", kept=()) -> tuple:
    """Print the per-scope and per-product plan; returns (files, bytes).
    *kept* are the files changed on this machine that stay."""
    from collections import Counter

    from .sync import format_size
    total_files = total_bytes = 0
    by_type: dict = {}
    n_kept = Counter(r.get("observation") or r.get("field") for r in kept)
    for scope in scopes:
        rows = pending.get(scope, [])
        kept_here = [f"{n_kept[scope]} kept (yours)"] if n_kept[scope] else []
        if not rows:
            click.echo(f"  {scope}: {', '.join(kept_here) or 'up to date'}")
            continue
        n = Counter(r["status"] for r in rows)
        size = sum(r.get("size_bytes") or 0 for r in rows)
        parts = [f"{n[status]} {label}" for status, label in (
            ("new", verb_new), ("updated", "updated"),
            ("forced", "replacing yours (--force)")) if n[status]]
        click.echo(f"  {scope}: {', '.join(parts)} ({format_size(size)})"
                   + (f"; {kept_here[0]}" if kept_here else ""))
        total_files += len(rows)
        total_bytes += size
        for r in rows:
            n, b = by_type.get(r["product_type"], (0, 0))
            by_type[r["product_type"]] = (n + 1, b + (r.get("size_bytes") or 0))
    if len(by_type) > 1:
        click.echo("  by product:")
        for ptype, (n, b) in sorted(by_type.items()):
            click.echo(f"    {ptype:<28} {n:>7} files  {format_size(b):>10}")
    return total_files, total_bytes


def _show_kept(kept, products) -> None:
    """Name the files a pull leaves alone, and how to replace them."""
    if not kept:
        return
    click.echo(f"\nKept {len(kept)} local file(s) that differ from the archive's: {_own_files(kept)}.")
    for r in kept[:10]:
        click.echo(f"  {products / r['local_path']}")
    if len(kept) > 10:
        click.echo(f"  ... and {len(kept) - 10} more")
    click.echo("To replace them with the archive's version, add --force (yours move to .superseded/).")


def _pull_live(sel, *, stale=False, no_annotations=False, workers=4, force=False, yes=False,
               dry_run=False, base_url=None):
    """The live tree: one selection (or every stale file), planned locally from
    the storage_objects mirror and fetched by the product-agnostic engine.
    Files changed on this machine are kept unless *force*
    (``storage.pull_plan``)."""
    from .config import products_dir as _products_dir
    from .storage.pull_plan import plan_pull
    from .sync import download_objects, format_size, refresh_storage_scope
    from .db.store import FINAL_PRODUCT_TYPES, DOWNLOADABLE_PRODUCT_TYPES
    from .api.session import create_download_session

    base_url = base_url or resolve_base_url()
    try:
        api_session = APISession(base_url=base_url)
        api = APIClient(api_session)
    except AuthenticationError as e:
        click.echo(f"✗ {e}")
        sys.exit(1)

    me = _whoami(api)
    if not _reads_live(me):
        if stale:
            click.echo("Nothing to update: the files of a data release do not change.")
            return
        _refuse_release_force(True, {"force": force})
        _pull_newest_release(me, api, sel, workers, yes, dry_run, base_url)
        return

    store = _open_store()
    _sync_before_pull(api, store)

    catalog_obs = store.get_synced_observations()
    if not catalog_obs:
        click.echo("✗ No catalog data.")
        store.close()
        sys.exit(1)

    if stale:
        stale_files = [f for rows in store.get_pending_objects(
            product_types=list(DOWNLOADABLE_PRODUCT_TYPES), stale_only=True).values() for f in rows]
        if not stale_files:
            click.echo("All local files are up to date.")
            store.close()
            return
        target_obs = sorted({f["observation"] for f in stale_files if f.get("observation")})
        target_fields = sorted({f["field"] for f in stale_files
                                if not f.get("observation") and f.get("field")})
        product_types = sorted({f["product_type"] for f in stale_files})
        click.echo(f"Found {len(stale_files)} file(s) that differ on the server across "
                   f"{len(target_obs) + len(target_fields)} scope(s)")
        gratings = filters = tiles = None
    else:
        if not sel.scoped:
            (_list_spectroscopy if sel.modality is SPECTROSCOPY else _list_imaging)(store)
            store.close()
            return
        target_obs, target_fields = _resolve_scope(sel, store, catalog_obs)
        product_types = sel.product_types
        gratings = sel.gratings or None
        filters = sel.filters or None
        tiles = sel.tiles or None

        # The catalog sync mirrors finals only; the other products of this
        # selection are indexed here, on demand, so nobody pages through them otherwise.
        to_index = [t for t in product_types if t not in FINAL_PRODUCT_TYPES]
        if to_index:
            names = [p for p in sel.products if p not in sel.modality.finals(sel.instruments)]
            # a final product can carry companions that are not mirrored (a
            # mosaic's manifest and alignment catalog)
            from .modality import mosaic_companion_types
            if any(t in mosaic_companion_types() for t in to_index):
                names.append("mosaic manifests")
            click.echo(f"Indexing {', '.join(names)} for this selection...")
            # Imaging --all takes its fields from the index, which holds the
            # finals only: a field deployed without mosaics has no row there
            # yet. Index the requested kinds field-wide, then re-derive the
            # roster from what came back.
            discover = sel.modality is IMAGING and sel.all
            try:
                refreshed = refresh_storage_scope(
                    api, store, product_types=to_index,
                    observations=target_obs or None,
                    fields=None if discover else (target_fields or None),
                    show_progress=True)
                click.echo(f"  {refreshed['rows']} object(s) indexed.")
            except Exception as e:
                click.echo(f"  ⚠ Could not index: {e}", err=True)
                click.echo("  Continuing with what is already indexed locally.")
            if discover:
                target_fields = _imaging_fields(store, product_types)
        _check_narrowers(sel, store, target_obs, target_fields)

    if not target_obs and not target_fields:
        click.echo("Nothing to download.")
        store.close()
        return

    # Reconcile DB with filesystem before planning — scoped to this pull's
    # selection so the pre-flight stays O(selection), not O(tree).
    verify = store.verify_local_objects(
        _products_dir(), product_types=product_types, show_progress=True,
        observations=target_obs or None, fields=target_fields or None)
    if verify["cleared"]:
        click.echo(f"  Detected {verify['cleared']} missing local file(s)"
                   + ("." if stale else ", will re-download."))
    if verify["discovered"]:
        click.echo(f"  Found {verify['discovered']} existing local file(s)"
                   + ("." if force else ", skipping download."))

    click.echo("Checking files...")
    plan = plan_pull(
        store,
        store.get_pending_objects(
            observations=target_obs, product_types=product_types, gratings=gratings,
            fields=target_fields, filters=filters, tiles=tiles, stale_only=stale,
            unconfirmed=force),
        _products_dir(), force=force)
    total_files, total_bytes = _show_plan(plan.fetch, target_obs + target_fields, kept=plan.kept)
    _show_kept(plan.kept, _products_dir())

    if total_files == 0:
        click.echo("\nNothing to download." if plan.kept else "\nAll files up to date.")
        store.close()
        # Annotations are not hash-tracked — regenerate them even when the
        # products are current (an inspector may have edited masks since). Not
        # on a dry run: they write files under reference/ (and sync state).
        if not dry_run:
            _maybe_pull_annotations(target_obs, target_fields, no_annotations)
        return
    if dry_run:
        click.echo(f"\nDry run: would download {total_files} files ({format_size(total_bytes)})")
        store.close()
        return
    if not yes:
        click.echo(f"\nDownload {total_files} files ({format_size(total_bytes)})?")
        if not click.confirm("Proceed?", default=True):
            store.close()
            return

    # One product-type-agnostic pass over the planned set: presigned, fetched,
    # verified against content_hash, recorded in the storage_objects mirror.
    click.echo()
    dl_session = create_download_session(max_workers=workers)
    api_session._ensure_valid_token()
    stats = download_objects(
        api, target_obs, product_types, store, _products_dir(),
        max_workers=workers, download_session=dl_session, plan=plan)

    click.echo("\n✓ Download complete")
    click.echo(f"  Files downloaded: {stats.get('downloaded', 0)}")
    if stats.get("failed"):
        click.echo(f"  Files failed: {stats['failed']}")
    if stats.get("unauthorized"):
        click.echo(f"  Files skipped (no access): {stats['unauthorized']}")
    click.echo(f"  Total size: {format_size(total_bytes)}")
    store.close()
    _maybe_pull_annotations(target_obs, target_fields, no_annotations)


def _pull_newest_release(me, api, sel, workers, yes, dry_run, base_url) -> None:
    """`campfire pull <modality>` without --dr for an account that reads the
    data releases: the newest spectroscopic release, or each field's newest
    imaging release."""
    if sel.modality is SPECTROSCOPY:
        _pull_release(_newest_release_tag(me), sel, workers, yes, dry_run, base_url)
        return
    newest: dict = {}
    published = [r for r in api.list_releases() if r.get("scope") == "imaging" and r.get("state") == "published"]
    for release in sorted(published, key=lambda r: str(r.get("published_at") or "")):
        newest[release["field"]] = release["tag"]
    if not newest:
        click.echo("No imaging release is published yet.")
        return
    if not sel.scoped:
        click.echo("\nImaging releases:\n")
        for fld, tag in sorted(newest.items()):
            click.echo(f"  {fld:<14} {tag}")
        click.echo("\nPull with: campfire pull im --field ..., or --all.\n")
        return
    missing = [f for f in sel.fields if f not in newest]
    if missing:
        click.echo(f"✗ No imaging release of {', '.join(missing)}; available: {', '.join(sorted(newest))}.", err=True)
        sys.exit(1)
    for fld in sorted(newest if sel.all else set(sel.fields)):
        one = _Selection(sel.modality, sel.instruments, fields=[fld], filters=sel.filters,
                         tiles=sel.tiles, products=sel.products)
        _pull_release(newest[fld], one, workers, yes, dry_run, base_url)


def _load_release(api_session, tag, *, proprietary=True):
    """Fetch the bundle of release *tag* and build its store
    (``dr_store.load_release``), saying what was done; exits when it fails."""
    from .config import resolve_data_dir
    from .dr_store import load_release
    from .exceptions import CampfireError

    click.echo(f"Loading release {tag}...")
    try:
        report = load_release(api_session, tag, data_dir=resolve_data_dir(), log=click.echo, proprietary=proprietary)
    except (CampfireError, RuntimeError, requests.RequestException) as e:
        click.echo(f"✗ {e}", err=True)
        sys.exit(1)
    if report.rebuilt:
        counts = ", ".join(f"{v} {k}" for k, v in report.counts.items())
        click.echo(f"  store built from the release bundle: {counts}")
    else:
        click.echo("  store up to date (bundle verified)")
    if report.part:
        c = report.part.get("counts") or {}
        click.echo(f"  Proprietary data included: {', '.join(report.part['programs'])} "
                   f"({c.get('objects', 0)} objects, {c.get('spectra', 0)} spectra). Not part of the public release.")
    return report


def _pull_release(tag, sel, workers, yes, dry_run, base_url, public_only=False):
    """`campfire pull <modality> --dr TAG` (P5-2): the release's bundle into its own
    store (campfire.dr_store.load_release), then the bytes of the selection
    into dr/TAG/products/, verified against the release's file list and
    recorded on the release store, so an interrupted pull resumes at file
    granularity. Needs a login (`campfire login`; any account reads a
    published release): the files come through the release-aware presign
    (`ReleaseFiles`), and the proprietary programs frozen with the release
    that the caller has access to come too (campfire.dr_member), named on
    their own line; not with --public-only. Where the server serves a
    release's data signed out, a machine with no login pulls the release
    from the addresses it lists (its public pool). The live tree and the
    live mirror are never touched."""
    from .config import resolve_data_dir
    from .dr_member import has_part
    from .dr_store import (ReleaseFiles, SignedOutSession, open_store, read_release_json, release_dir,
                           sync_local_state)
    from .exceptions import DRLoadError
    from .sync import download_objects, format_size
    from .api.session import create_download_session

    finals = sel.modality.finals(sel.instruments)
    extra = [p for p in sel.products if p not in finals]
    if extra:
        click.echo(f"✗ A data release holds its finals ({', '.join(finals)}), frozen; "
                   f"{', '.join(extra)} are not in it.", err=True)
        sys.exit(2)

    base_url = base_url or resolve_base_url()
    try:
        api_session = _reader_session(base_url)
    except AuthenticationError as e:
        click.echo(f"✗ {e}")
        sys.exit(1)

    data_dir = resolve_data_dir()
    report = _load_release(api_session, tag, proprietary=not public_only)
    if ((read_release_json(release_dir(data_dir, tag)) or {}).get('state') == 'retired'
            and sel.modality is not SPECTROSCOPY and sel.scoped):
        click.echo(f"✗ Release {tag} is retired: its data is no longer available for download.", err=True)
        sys.exit(1)
    part = report.part

    root = release_dir(data_dir, tag)
    products = root / "products"
    try:
        # the store this pull refreshed: the release with the member's part, or the release alone
        store = open_store(root, public_only=not part)
    except DRLoadError as e:
        click.echo(f"✗ {e}", err=True)
        sys.exit(1)
    try:
        if not sel.scoped:
            (_list_spectroscopy if sel.modality is SPECTROSCOPY else _list_imaging)(store, tag=tag)
            return
        target_obs, target_fields = _resolve_scope(
            sel, store, store.get_synced_observations(), where=f"release {tag}")
        product_types = sel.product_types
        _check_narrowers(sel, store, target_obs, target_fields)

        # deep: a present file is hashed, never adopted on its size alone. A
        # live final copied into the release tree can have the stamped copy's
        # exact size (the CMPFRDR card usually fits in the header padding), so
        # a size match says nothing about which bytes these are.
        verify = store.verify_local_objects(products, product_types=product_types, show_progress=True,
                                            observations=target_obs or None, fields=target_fields or None,
                                            deep=True)
        if verify.get("discovered"):
            click.echo(f"  Found {verify['discovered']} existing local file(s), skipping download.")
        if verify["cleared"] or verify["changed"]:
            click.echo(f"  {verify['cleared'] + verify['changed']} local file(s) missing or "
                       f"not the release's bytes; will fetch.")

        grating_list = sel.gratings or None
        filter_list = sel.filters or None
        tile_list = sel.tiles or None
        pending = store.get_pending_objects(observations=target_obs, product_types=product_types,
                                            gratings=grating_list, fields=target_fields,
                                            filters=filter_list, tiles=tile_list)
        total_files, total_bytes = _show_plan(pending, target_obs + target_fields, verb_new="to fetch")
        if total_files == 0:
            click.echo(f"\nRelease {tag}: everything selected is on disk under {products}.")
            return
        if dry_run:
            click.echo(f"\nDry run: would fetch {total_files} file(s) ({format_size(total_bytes)}) into {products}")
            return
        if not yes and not click.confirm(f"\nFetch {total_files} file(s) ({format_size(total_bytes)})?", default=True):
            return

        click.echo()
        signed_in = not isinstance(api_session, SignedOutSession)
        stats = download_objects(ReleaseFiles(store, api=APIClient(api_session) if signed_in else None),
                                 target_obs, product_types, store, products,
                                 max_workers=workers, download_session=create_download_session(workers),
                                 gratings=grating_list, fields=target_fields, filters=filter_list,
                                 tiles=tile_list, dr=tag)
        # the other store of the release learns of the files too (they share products/): the
        # release's own after a pull with the member's part, the one with a part kept from an
        # earlier pull after a pull of the release alone (--public-only, or signed out)
        other = None
        if part:
            other = open_store(root, public_only=True)
        elif has_part(root):
            try:
                other = open_store(root)
            except DRLoadError:
                other = None      # rebuilt on its next open, carrying what is on disk
        if other is not None:
            try:
                sync_local_state(store, other)
            finally:
                other.close()
        click.echo(f"\n✓ Release {tag}: {stats.get('downloaded', 0)} file(s) fetched into {products}")
        if stats.get("failed"):
            click.echo(f"  Files failed: {stats['failed']} (run the same pull again)")
        if stats.get("unauthorized"):
            click.echo(f"  Files skipped: {stats['unauthorized']} (the release serves no copy of them to you)")
    finally:
        store.close()


def _pull_provenance(file, yes, dry_run, base_url):
    """`campfire pull --provenance FILE` (design §4.8): the bytes a provenance
    file records, from wherever still holds them. The server is asked what it
    knows about each recorded hash (identify); a file live still carries
    exactly lands in the live tree, one a release holds lands in that
    release's tree after its catalog is loaded, and a file nothing holds is
    reported (exit 1). A destination holding other bytes is set aside under
    .superseded/ first."""
    import json as _json

    from .config import resolve_data_dir
    from .dr_store import load_release
    from .provenance import ProvenanceError, load, pull

    try:
        doc = load(file)
    except (ProvenanceError, ValueError) as e:
        click.echo(f"✗ {e}", err=True)
        sys.exit(2)
    if not doc.get("files"):
        click.echo("Nothing to fetch: the file records no spectra.")
        return
    base_url = base_url or resolve_base_url()
    try:
        api_session = APISession(base_url=base_url)
        api = APIClient(api_session)
    except AuthenticationError as e:
        click.echo(f"✗ {e}")
        sys.exit(1)
    data_dir = resolve_data_dir()

    def _loader(tag):
        click.echo(f"Loading release {tag}...")
        load_release(api_session, tag, data_dir=data_dir, log=click.echo)

    def _show(result):
        names = [p.get("spectrum_name") or p.get("storage_key") or "?" for p in result["files"]]
        width = min(max((len(n) for n in names), default=1), 50)
        for name, p in zip(names, result["files"]):
            if p["source"] is None:
                click.echo(f"{name:<{width}}  unresolved: {p['reason']}")
                continue
            where = "live" if p["source"] == "live" else p["tag"]
            line = f"{name:<{width}}  {where}, {p['match']}  →  {Path(p['dest']).relative_to(data_dir)}  [{p['status']}]"
            if p.get("set_aside"):
                line += f"  (previous bytes kept at {Path(p['set_aside']).relative_to(data_dir)})"
            if p.get("error"):
                line += f"  {p['error']}"
            click.echo(line)

    result = pull(doc, data_dir, api=api, dry_run=True)
    _show(result)
    s = result["summary"]
    todo = s["to-fetch"]
    if s["unresolved"]:
        click.echo(f"\n{s['unresolved']} file(s) resolve nowhere you can see: not in live, not in a release "
                   f"(bytes not kept).")
    if dry_run:
        click.echo(f"\nDry run: would fetch {todo} file(s) ({s['present']} already on disk).")
        sys.exit(1 if result["problems"] else 0)
    if todo and not yes and not click.confirm(f"\nFetch {todo} file(s)?", default=True):
        return
    if any(p["source"] for p in result["files"]):
        # the real run, whenever anything resolved: fetch, load the catalog of
        # every release drawn on, and record present files on their store
        # (a rebuilt mirror or a copied tree learns of them here)
        click.echo()
        api_session._ensure_valid_token()
        result = pull(doc, data_dir, api=api, release_loader=_loader, log=click.echo)
        s = result["summary"]
        for name, p in zip([p.get("spectrum_name") or p.get("storage_key") or "?" for p in result["files"]],
                           result["files"]):
            if p["status"] in ("refused", "failed"):
                click.echo(f"  {name}: {p['status']}" + (f": {p['error']}" if p.get("error") else ""))
            if p.get("set_aside"):
                click.echo(f"  {name}: previous bytes kept at {Path(p['set_aside']).relative_to(data_dir)}")
    click.echo(f"\n{'✓' if not result['problems'] else '✗'} {s['fetched']} file(s) fetched, {s['present']} already on disk"
               + (f", {s['refused']} refused by the server" if s["refused"] else "")
               + (f", {s['failed']} failed (run the same pull again)" if s["failed"] else "")
               + (f", {s['unresolved']} unresolved" if s["unresolved"] else "")
               + (f", {s['catalog_not_loaded']} in a release whose catalog did not load (run again)"
                  if s.get("catalog_not_loaded") else "") + ".")
    if result["problems"]:
        sys.exit(1)


# Back-compat alias: `campfire download` ≡ `campfire pull` (the same group).
cli.add_command(cli.commands["pull"], name="download")


@cli.command(name="sql")
@click.argument("query")
@click.option("--csv", "fmt", flag_value="csv", help="Print CSV")
@click.option("--json", "fmt", flag_value="json", help="Print a JSON list, one object per row")
@click.option("--base-url", default=None, help="API base URL")
def sql(query, fmt, base_url):
    """Run one SELECT on the CAMPFIRE catalog. QUERY of - reads it from standard input.

    Example: campfire sql "SELECT object_name, redshift FROM objects WHERE redshift > 9"
    """
    import csv
    import json as _json

    from .client import _sql_table
    from .exceptions import CampfireError

    if query == "-":
        query = sys.stdin.read()
    try:
        result = APIClient(APISession(base_url=base_url or resolve_base_url())).sql(query)
    except CampfireError as e:
        click.echo(f"✗ {e}", err=True)
        sys.exit(1)
    table = _sql_table(result)
    if fmt == "json":
        click.echo(_json.dumps([dict(zip(table.colnames, row)) for row in result["rows"]], indent=2))
    elif fmt == "csv":
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(table.colnames)
        writer.writerows([_json.dumps(v) if isinstance(v, (list, dict)) else v for v in row]
                         for row in result["rows"])
    elif table.colnames:
        click.echo("\n".join(table.pformat(max_lines=-1, max_width=-1)))
        click.echo(f"({len(table)} row{'' if len(table) == 1 else 's'})", err=True)
    if result.get("truncated"):
        click.echo(f"The query matched more rows than the {len(table)} returned.", err=True)


@cli.command(name="identify")
@click.argument("files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--offline", is_flag=True, help="Only the stores on this machine; do not ask the server")
@click.option("--json", "as_json", is_flag=True, help="Machine-readable: hashes, every match, the sentence")
@click.option("--base-url", default=None, help="API base URL")
def identify(files, offline, as_json, base_url):
    """What the archive knows about FILES, from their bytes (P5-2).

    Hashes each file (whole-file sha256, plus the science hash when the
    pipeline is installed), looks the hashes up in the live mirror and every
    release store on this machine, then asks the server under your program
    scope. One line per file: "in DR2026.1, still current", "in DR2026.1,
    superseded in live on <date>", "live only, deployed <date>, not in any
    DR", "archived, collected on <date>", or unknown.
    """
    import json as _json

    from .config import resolve_data_dir
    from .identify import identify_paths, subject

    api = None
    if not offline:
        try:
            api = APIClient(APISession(base_url=base_url or resolve_base_url()))
        except AuthenticationError as e:
            click.echo(f"  (not asking the server: {e})", err=True)
    results = identify_paths(files, data_dir=resolve_data_dir(), api=api)
    if as_json:
        click.echo(_json.dumps([r.as_dict() for r in results], indent=2, default=str))
        return
    width = min(max(len(r.path.name) for r in results), 60)
    for r in results:
        if r.error:
            click.echo(f"{r.path.name:<{width}}  ✗ {r.error}")
            continue
        what = subject(r)
        click.echo(f"{r.path.name:<{width}}  {r.sentence}" + (f"  [{what}]" if what else ""))


@cli.group(name="tag")
def tag_group():
    """Create, edit and delete your own tags, and choose the objects on them."""


def _tag_client(base_url):
    import contextlib
    import io
    import warnings

    from .client import Campfire

    # which catalog it reads is not news here
    with warnings.catch_warnings(), contextlib.redirect_stderr(io.StringIO()):
        warnings.simplefilter("ignore")
        return Campfire(base_url=base_url)


_VISIBILITY = click.Choice(["private", "public_read", "public_edit"])


@tag_group.command(name="create")
@click.argument("name")
@click.option("--slug", default=None, help="Short name (default: yourusername/NAME)")
@click.option("--description", default=None)
@click.option("--visibility", type=_VISIBILITY, default="private", show_default=True,
              help="Who sees the tag; public_edit lets everyone tag objects with it")
@click.option("--json", "as_json", is_flag=True, help="Print the new tag as JSON")
@click.option("--base-url", default=None, help="API base URL")
def tag_create(name, slug, description, visibility, as_json, base_url):
    """Create a tag called NAME."""
    import json as _json

    from .exceptions import CampfireError

    try:
        tag = _tag_client(base_url).create_tag(name, slug=slug, description=description, visibility=visibility)
    except CampfireError as e:
        click.echo(f"✗ {e}", err=True)
        sys.exit(1)
    click.echo(_json.dumps(tag, indent=2) if as_json else f"✓ Created {tag['slug']} ({tag['visibility']})")


@tag_group.command(name="edit")
@click.argument("slug")
@click.option("--name", default=None)
@click.option("--description", default=None, help="'' clears it")
@click.option("--visibility", type=_VISIBILITY, default=None)
@click.option("--json", "as_json", is_flag=True, help="Print the edited tag as JSON")
@click.option("--base-url", default=None, help="API base URL")
def tag_edit(slug, name, description, visibility, as_json, base_url):
    """Change the name, description or visibility of your tag SLUG."""
    import json as _json

    from .exceptions import CampfireError

    if name is None and description is None and visibility is None:
        click.echo("✗ Nothing to change: give --name, --description or --visibility.", err=True)
        sys.exit(2)
    try:
        tag = _tag_client(base_url).edit_tag(slug, name=name, description=description, visibility=visibility)
    except CampfireError as e:
        click.echo(f"✗ {e}", err=True)
        sys.exit(1)
    click.echo(_json.dumps(tag, indent=2) if as_json
               else f"✓ Updated {tag['slug']} ({tag['name']}, {tag['visibility']})")


@tag_group.command(name="delete")
@click.argument("slug")
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt")
@click.option("--base-url", default=None, help="API base URL")
def tag_delete(slug, yes, base_url):
    """Delete your tag SLUG. The objects stay; the list of them is gone for good."""
    from .exceptions import CampfireError

    try:
        cf = _tag_client(base_url)
        if not yes:
            tag = next((t for t in cf._api.fetch_tags() if t.get("slug") == slug), None)
            if tag is None:
                click.echo(f"✗ No tag {slug!r} that you can see.", err=True)
                sys.exit(1)
            n = tag.get("member_count") or 0
            click.confirm(f"Delete {slug} ({tag.get('name')}, {n} object{'' if n == 1 else 's'})? "
                          "This cannot be undone.", abort=True)
        n = cf.delete_tag(slug, force=True)
    except CampfireError as e:
        click.echo(f"✗ {e}", err=True)
        sys.exit(1)
    click.echo(f"✓ Deleted {slug} ({n} object{'' if n == 1 else 's'} untagged)")


def _tag_edit(action: str, slug: str, object_names, from_file, as_json: bool, base_url) -> None:
    import json as _json

    from .exceptions import CampfireError

    names = list(object_names)
    if from_file is not None:
        for line in from_file:
            line = line.split("#", 1)[0].strip()
            if line:
                names.append(line)
    if not names:
        click.echo("✗ No object names: give them as arguments or with --from-file.", err=True)
        sys.exit(2)
    try:
        cf = _tag_client(base_url)
        result = cf.tag_objects(slug, names) if action == "add" else cf.untag_objects(slug, names)
    except CampfireError as e:
        click.echo(f"✗ {e}", err=True)
        sys.exit(1)
    if as_json:
        click.echo(_json.dumps(result, indent=2))
        return

    def n_objects(n: int) -> str:
        return f"{n} object" + ("" if n == 1 else "s")

    changed, unchanged, missing = (result[k] for k in ("changed", "unchanged", "not_found"))
    if action == "add":
        line = f"✓ Tagged {n_objects(len(changed))} with {slug}"
        if unchanged:
            line += f" ({len(unchanged)} already tagged)"
    else:
        line = f"✓ Removed {slug} from {n_objects(len(changed))}"
        if unchanged:
            line += f" ({len(unchanged)} did not carry it)"
    click.echo(line)
    def shown(names) -> str:
        return ", ".join(names[:10]) + (", ..." if len(names) > 10 else "")

    conflict = result.get("conflict") or []
    if conflict:
        click.echo(f"  {len(conflict)} not tagged (another object at the same position "
                   f"carries the tag): {shown(conflict)}")
    if missing:
        click.echo(f"  {len(missing)} not found (unknown, or outside your access): {shown(missing)}")


def _tag_edit_options(f):
    f = click.option("--base-url", default=None, help="API base URL")(f)
    f = click.option("--json", "as_json", is_flag=True,
                     help="Machine-readable: the names changed, unchanged, in conflict and not found")(f)
    f = click.option("--from-file", type=click.File("r"), default=None, metavar="FILE",
                     help="Read object names from FILE, one per line ('-' for stdin; '#' starts a comment)")(f)
    f = click.argument("object_names", nargs=-1)(f)
    f = click.argument("slug")(f)
    return f


@tag_group.command(name="add")
@_tag_edit_options
def tag_add(slug, object_names, from_file, as_json, base_url):
    """Tag OBJECT_NAMES with your tag SLUG.

    Only tags you created can be edited from here; shared and community tags
    are edited in the portal. Tagging an object twice is harmless.
    """
    _tag_edit("add", slug, object_names, from_file, as_json, base_url)


@tag_group.command(name="remove")
@_tag_edit_options
def tag_remove(slug, object_names, from_file, as_json, base_url):
    """Remove your tag SLUG from OBJECT_NAMES."""
    _tag_edit("remove", slug, object_names, from_file, as_json, base_url)


@cli.command(name="cite")
@click.argument("tag")
@click.option("--program", "programs", multiple=True, metavar="SLUG",
              help="Cite the release as read through these programs only")
@click.option("--obs", "observations", multiple=True, metavar="NAME",
              help="... through the programs of these observations (needs the pulled release)")
@click.option("--json", "as_json", is_flag=True, help="Machine-readable: tag, DOI, programs, the sentence")
@click.option("--base-url", default=None, help="API base URL")
def cite(tag, programs, observations, as_json, base_url):
    """The citation for data release TAG: its authors, date, name and DOI.

    One DOI per release. Proprietary data you hold is not cited through it
    but named on a second line, with the pipeline versions it was reduced
    with:

    \b
      A. Author, B. Author (December 2026). CAMPFIRE NIRSpec release v1.0. doi:...
      Additional proprietary data included: EMBER v1.0 (cfpipe 0.7.0, CRDS context jwst_1535.pmap).

    Read from the pulled release under dr/TAG/ when there is one (no network),
    else from the server. Work from live has no citation yet: write a
    provenance file (campfire provenance).
    """
    import json as _json

    from .cite import cite_sentence, reader_programs, versions_from_store
    from .config import resolve_data_dir
    from .dr_store import bundle_path, open_store, read_release_json, release_dir
    from .exceptions import CampfireError, DRLoadError

    try:
        root = release_dir(resolve_data_dir(), tag)
    except (ValueError, DRLoadError) as e:
        click.echo(f"✗ {e}", err=True)
        sys.exit(2)
    release = read_release_json(root)
    if release is None:
        try:
            api = APIClient(_reader_session(base_url or resolve_base_url()))
            release = api.release_files(tag)
        except (CampfireError, requests.RequestException) as e:
            click.echo(f"✗ release {tag} is not on this machine and the server did not answer: {e}", err=True)
            sys.exit(1)
    chosen = set(programs)
    sentence = None
    if (root / "meta" / "campfire.db").exists() or bundle_path(root, tag).exists():
        try:
            store = open_store(root)
        except DRLoadError as e:
            click.echo(f"✗ {e}", err=True)
            sys.exit(1)
        try:
            for obs in observations:
                progs = {s["program_slug"] for s in store.query_spectra(observations=[obs], limit=None)
                         if s.get("program_slug")}
                if not progs:
                    click.echo(f"✗ Observation '{obs}' is not in release {tag}.", err=True)
                    sys.exit(1)
                chosen |= progs
            selection = sorted(chosen) if chosen else None
            if store.part_programs():
                # a member's proprietary programs: named on their own line, never cited through the DOI
                from .cite import with_part
                release = with_part(release, store)
            sentence = cite_sentence(release, selection, versions_of=lambda progs: versions_from_store(store, progs))
        finally:
            store.close()
    elif observations:
        click.echo(f"✗ --obs needs the pulled release (campfire pull spec --dr {tag}); select with --program.", err=True)
        sys.exit(2)
    selection = sorted(chosen) if chosen else None
    if sentence is None:
        sentence = cite_sentence(release, selection)
    if as_json:
        click.echo(_json.dumps({"tag": release.get("tag", tag), "doi": release.get("doi"),
                                "programs": selection or reader_programs(release), "sentence": sentence}, indent=2))
    else:
        click.echo(sentence)


@cli.group(name="provenance", invoke_without_command=True)
@click.option("--list", "lists", multiple=True, metavar="SLUG", help="The objects of this list")
@click.option("--obs", "observations", multiple=True, metavar="NAME", help="The objects of this observation")
@click.option("--program", "programs", multiple=True, metavar="SLUG", help="The objects of this program")
@click.option("--object", "objects", multiple=True, metavar="NAME", help="One object by name")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None,
              help="Write the file here (default: stdout)")
@click.pass_context
def provenance_group(ctx, lists, observations, programs, objects, output):
    """Write a provenance file for work done from live (P5-3).

    paper.campfire.json records the objects of a selection as they are now
    (version, redshift, quality) and every spectrum's file with the sha256 of
    the bytes on this machine beside the registry's, the pipeline version,
    and the data releases on this machine already holding it. Built from the
    local ledgers only; never sent anywhere. `campfire provenance check`
    re-reads one later.
    """
    if ctx.invoked_subcommand is not None:
        return
    import json as _json

    from .config import resolve_data_dir
    from .provenance import ProvenanceError, build

    data_dir = resolve_data_dir()
    db = data_dir / "meta" / "campfire.db"
    from .db.store import LocalStore
    store = LocalStore(db) if db.exists() else None
    if store is None or not store.has_catalog():
        from .dr_store import newest_pulled
        tag = newest_pulled(data_dir)
        click.echo(f"✗ A data release needs no provenance file: cite it with `campfire cite {tag}`." if tag
                   else "✗ No local catalog; run `campfire sync` first.", err=True)
        sys.exit(1)
    try:
        doc = build(store, data_dir, lists=lists, observations=observations, programs=programs, objects=objects,
                    base_url=resolve_base_url(), latest_dr=store.get_meta(_LATEST_DR_META),
                    log=lambda m: click.echo(m, err=True))
    except ProvenanceError as e:
        click.echo(f"✗ {e}", err=True)
        sys.exit(2)
    finally:
        store.close()
    text = _json.dumps(doc, indent=2)
    if output:
        output.write_text(text + "\n", encoding="utf-8")
        s = doc["summary"]
        click.echo(f"✓ {output}: {s['objects']} object(s), {s['files']} file(s) ({s['files_on_disk']} on disk)")
    else:
        click.echo(text)


@provenance_group.command(name="check")
@click.argument("file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--dr", "dr_tag", default=None, metavar="TAG",
              help="Also say whether this pulled release holds each file's science")
@click.option("--offline", is_flag=True, help="Only the stores on this machine; do not ask the server")
@click.option("--json", "as_json", is_flag=True, help="Machine-readable")
@click.option("--base-url", default=None, help="API base URL")
def provenance_check(file, dr_tag, offline, as_json, base_url):
    """Re-read a provenance FILE: are the files still those bytes, what does
    the archive say about them now, and (with --dr) does that release hold
    the same science. Exit 1 when a file was modified or no longer resolves."""
    import json as _json

    from .config import resolve_data_dir
    from .db.store import LocalStore, SchemaMismatchError
    from .provenance import ProvenanceError, check, load

    try:
        doc = load(file)
    except (ProvenanceError, ValueError) as e:
        click.echo(f"✗ {e}", err=True)
        sys.exit(2)
    data_dir = resolve_data_dir()
    api = None
    if not offline:
        try:
            api = APIClient(APISession(base_url=base_url or resolve_base_url()))
        except AuthenticationError as e:
            click.echo(f"  (not asking the server: {e})", err=True)
    store = None
    db = data_dir / "meta" / "campfire.db"
    if db.exists():
        try:
            store = LocalStore(db)
        except SchemaMismatchError:
            store = None
    try:
        result = check(doc, data_dir, store=store, api=api, dr=dr_tag)
    except ProvenanceError as e:
        click.echo(f"✗ {e}", err=True)
        sys.exit(1)
    finally:
        if store is not None:
            store.close()
    if as_json:
        click.echo(_json.dumps(result, indent=2, default=str))
    else:
        names = [r.get("spectrum_name") or r.get("storage_key") or "?" for r in result["files"]]
        width = min(max((len(n) for n in names), default=1), 50)
        for name, r in zip(names, result["files"]):
            line = f"{name:<{width}}  local: {r['local']:<12} archive: {r['archive']}"
            if "release" in r:
                line += f"  |  {r['release']}"
            click.echo(line)
        for o in result["objects"]:
            if o["state"] != "unchanged":
                click.echo(f"  object {o['object_name']}: {o['state']}")
        s = result["summary"]
        click.echo(f"\n{s['files']} file(s): {s['ok']} unchanged on disk, {s['modified']} modified, "
                   f"{s['missing']} not on disk; {len(result['objects']) - s['objects_changed']} object(s) "
                   f"unchanged, {s['objects_changed']} changed.")
    if result["problems"]:
        click.echo(f"⚠ {result['problems']} file(s) no longer resolve as recorded.", err=True)
        sys.exit(1)


def _maybe_pull_redshifts(obs_names, config) -> None:
    """Materialize inspected redshifts to reference/nirspec/<obs>/redshifts.toml.

    Any user with program access can read them (RLS on targets/objects), so
    this runs for every scoped pull; failures print a note, never fail the pull.
    """
    try:
        from campfire.deploy.nirspec_redshifts import pull_redshifts
    except ImportError:
        return
    for obs in obs_names:
        try:
            pull_redshifts(obs, config)
        except Exception as e:
            click.echo(f"  (redshifts for {obs} skipped: {e})")


def _maybe_pull_annotations(obs_names, imaging_fields, disabled: bool) -> None:
    """Regenerate review annotations for a scoped pull (admins, deploy extra).

    The annotation half of `campfire pull`: web-authored review state (masks,
    stuck shutters, bkg overrides, exclusions) regenerated into reference/ for
    the pipeline, plus the inspected redshifts (any user with program access;
    consumed by `cfpipe nirspec linefit`). Best-effort and quiet by design —
    consumers without the deploy extra (or, for the admin-only annotations,
    without admin) skip silently; a real failure prints a note but never fails
    the pull.
    """
    if disabled or (not obs_names and not imaging_fields):
        return
    try:
        from campfire.deploy.annotations import (
            pull_field_annotations,
            pull_observation_annotations,
        )
        from campfire.deploy.config import load_config
        from campfire.deploy.supabase import get_supabase_client
    except ImportError:
        return  # consumer install — annotations are an operator concern

    import contextlib
    import io
    try:
        # a machine without a deploy login (an API key, say) has none to pull:
        # load_config says so and exits, which is not the pull's to report
        with contextlib.redirect_stdout(io.StringIO()):
            config = load_config(None)
    except SystemExit:
        return

    try:
        sb = get_supabase_client(config)
        # Inspected redshifts (for `cfpipe nirspec linefit`) need only program
        # access, so they are pulled before — and regardless of — the admin gate
        # that guards the reducer-side annotations below.
        if obs_names:
            _maybe_pull_redshifts(obs_names, config)
        try:
            if not sb.rpc("is_admin").execute().data:
                return
        except Exception:
            return
        for obs in obs_names:
            pull_observation_annotations(obs, config)
        for field in imaging_fields:
            pull_field_annotations(field, config)
    except Exception as e:
        click.echo(f"  (annotations skipped: {e})")


def _verify_options(f):
    f = click.option("--json", "as_json", is_flag=True,
                     help="Machine-readable report (for CI); exit 1 on drift")(f)
    f = click.option("--deep", is_flag=True,
                     help="Content-hash changed/discovered files instead of the "
                          "size-match quick check (reads every such file)")(f)
    return f


@cli.group(name="verify", cls=ModalityGroup, legacy_flags=("--obs", "--field"),
           invoke_without_command=True)
@click.option("--cloud", "cloud", is_flag=True,
              help="Also verify the cloud registry against the actual bucket "
                   "(admin; needs OSN credentials)")
@click.option("--local", is_flag=True,
              help="--cloud against local Supabase (127.0.0.1:54321)")
@_verify_options
@click.pass_context
def verify(ctx, cloud, local, deep, as_json):
    """Verify local tree ↔ index, and optionally index ↔ cloud bucket.

    Without --cloud: reconciles the local products tree against the storage
    index via one bulk directory scan (no file reads): clears vanished files,
    and adopts present files whose size matches the cloud object (rsync-style
    quick check — the server hash is presumed, not re-computed). --deep
    additionally content-hashes every changed/discovered file. The whole tree
    by default; `verify spec --obs X` / `verify im --field Y` scope the scan.

    With --cloud (admin): additionally compares live DB pointers vs the
    registry vs what the data bucket (OSN) holds. Exits non-zero when live
    pointers lack registry rows (missing) or registry rows lack bucket objects
    (dangling), so a scheduled run can alarm on drift. It checks the whole
    catalog, so it takes no modality.
    """
    if ctx.invoked_subcommand:
        if cloud or local:
            raise click.UsageError("--cloud checks the whole catalog; run it without "
                                   "spec / im.", ctx)
        ctx.obj = dict(deep=deep, as_json=as_json)
        return
    _verify(None, None, None, cloud=cloud, deep=deep, as_json=as_json, local=local)


@click.command(name="spectroscopy")
@click.option("--obs", "obs_filter", multiple=True, cls=_VariadicOption, required=True,
              help="Observation name(s)")
@_verify_options
@click.pass_context
def verify_spectroscopy(ctx, obs_filter, deep, as_json):
    """The local spectra and exposures of these observations."""
    parent = ctx.obj or {}
    _verify(normalize_names(obs_filter), None, SPECTROSCOPY,
            cloud=False, deep=deep or parent.get("deep", False),
            as_json=as_json or parent.get("as_json", False), local=False)


@click.command(name="imaging")
@click.option("--field", "field_filter", multiple=True, cls=_VariadicOption, required=True,
              help="Field name(s)")
@_verify_options
@click.pass_context
def verify_imaging(ctx, field_filter, deep, as_json):
    """The local mosaics, exposures and expmaps of these fields."""
    parent = ctx.obj or {}
    _verify(None, normalize_names(field_filter), IMAGING,
            cloud=False, deep=deep or parent.get("deep", False),
            as_json=as_json or parent.get("as_json", False), local=False)


verify.add_modality(verify_spectroscopy, SPECTROSCOPY.alias)
verify.add_modality(verify_imaging, IMAGING.alias)


def _verify(observations, fields, modality, *, cloud, deep, as_json, local):
    import json as _json

    from .config import products_dir as _products_dir

    payload = {}
    if not as_json:
        click.echo("Verifying local tree against the index...")
    store = _open_store()
    product_types = None
    if modality is not None:
        product_types = modality.pull_types(
            [n for n in modality.product_names()
             if any(k.pullable for k in modality.kinds([n]))])
    local_totals = store.verify_local_objects(
        _products_dir(),
        product_types=product_types,
        observations=observations or None,
        fields=fields or None,
        deep=deep,
        show_progress=not as_json,
    )
    store.close()
    payload["local"] = local_totals
    if not as_json:
        click.echo(f"  cleared (file vanished): {local_totals['cleared']}")
        if deep:
            click.echo(f"  re-hashed: {local_totals['rehashed']}")
        click.echo(f"  discovered (already present): {local_totals['discovered']}")
        click.echo(f"  changed on this machine: {local_totals['changed']}")

    drift = False
    if cloud:
        try:
            from campfire.deploy.config import load_config
            from campfire.deploy.registry import cloud_reconcile_report
            from campfire.deploy.supabase import get_supabase_client
        except ImportError:
            click.echo("✗ --cloud requires the deploy extra: pip install 'campfire-jwst[deploy]'")
            sys.exit(2)
        config = load_config(None, local=local)
        sb = get_supabase_client(config)
        report = cloud_reconcile_report(config, sb)
        payload["cloud"] = report
        drift = not report.get("ok", False)
        if not as_json:
            click.echo(f"\nCloud registry: {report['registry_rows']} rows, "
                       f"{report['live_pointers']} live DB pointers")
            if report["missing"]:
                click.echo(f"  ✗ {len(report['missing'])} live pointer(s) with NO registry row:")
                for k in report["missing"][:10]:
                    click.echo(f"      missing: {k}")
            for label, b in report["backends"].items():
                click.echo(f"  [{label}] bucket objects: {b['bucket_objects']}, "
                           f"registry rows homed here: {b['registry_rows']}")
                if b["dangling"]:
                    click.echo(f"    ✗ {len(b['dangling'])} registry row(s) with no bucket object:")
                    for k in b["dangling"][:10]:
                        click.echo(f"        dangling: {k}")
                if b["orphans"]:
                    click.echo(f"    {len(b['orphans'])} orphan bucket object(s) "
                               f"({len(b['adoptable'])} adoptable)")
                if b.get("unregistered_archive"):
                    click.echo(f"    ✗ {len(b['unregistered_archive'])} unregistered archive "
                               f"object(s) (a retain copied bytes but never registered them; "
                               f"never adopted as live):")
                    for k in b["unregistered_archive"][:10]:
                        click.echo(f"        unregistered: {k}")
            for label, err in report.get("errors", {}).items():
                click.echo(f"  [{label}] bucket LIST unavailable: {err}")
            click.echo("\n  Cloud verification: "
                       + ("PASS" if report.get("ok") else "DRIFT DETECTED"))

    if as_json:
        click.echo(_json.dumps(payload, indent=2))
    if drift:
        sys.exit(1)


# ---------------------------------------------------------------------------
# Data releases (admin)
# ---------------------------------------------------------------------------


@cli.group(name="dr")
def dr_group():
    """Data releases: frozen, citable snapshots of the published catalog.

    \b
    For readers: `dr list` shows the releases you may read; `campfire pull
    --dr TAG` fetches one. The other commands are the admin's release
    workflow.

    \b
    A release goes through four steps, in this order:
      1. freeze    snapshot the published catalog into frozen tables
                   (minutes; refused while any deploy is running)
      2. archive   verify every file the release names (its manifest) and
                   copy it under archive/, so redeploys cannot break it
                   (hours for the first release: it reads every mosaic once)
      3. export    write the release's export files (gzip JSONL per stream
                   and program) for readers to download
      4. publish   make it visible to readers (a deliberate step: DOI,
                   known issues; review `dr diff` first)

    \b
    A release has one scope: the NIRSpec catalog, or one imaging field with
    every instrument of it.
    `campfire dr release --field F --tag v1.3 --notes "..."` (or `--nirspec`)
    runs all four steps for one scope, named by its version alone.

    \b
    `campfire dr build --tag T --nirspec ...` runs steps 1-3 and resumes
    where it stopped; each step can also be run on its own, and each ends by
    printing the next one. `dr status` shows every release; `dr diff`
    compares one with live; `dr refs --obs X` lists the releases that need
    an observation; `dr withdraw` hides a published release; `dr purge`
    deletes an unpublished one.
    """


def _dr_hint(sb, tag: str, say=click.echo) -> None:
    """Print the release's next step (best effort)."""
    from .dr import fetch_next_step
    hint = fetch_next_step(sb, tag)
    if hint:
        say(hint)


def _check_conditional_put(s3, say) -> None:
    """Every archive write is a conditional PUT (If-None-Match); a botocore that
    predates S3 conditional writes rejects the parameter outright."""
    model = getattr(getattr(s3, 'meta', None), 'service_model', None)
    if model is not None and 'IfNoneMatch' not in model.operation_model('PutObject').input_shape.members:
        say("✗ this boto3/botocore cannot send If-None-Match on PutObject; upgrade it (pip install -U boto3)")
        sys.exit(2)


@dr_group.command(name="list")
@click.option("--json", "as_json", is_flag=True, help="Print the releases as JSON")
@click.option("--base-url", default=None, help="API base URL")
def dr_list(as_json, base_url):
    """The data releases you may read (P5-2): published ones; every state
    past its freeze for admins. Pull one with `campfire pull spec --dr TAG`."""
    import json as _json

    from .dr_store import NOT_LOGGED_IN_RELEASES, SignedOutSession

    try:
        session = _reader_session(base_url or resolve_base_url())
    except AuthenticationError as e:
        click.echo(f"✗ {e}")
        sys.exit(1)
    try:
        releases = APIClient(session).list_releases()
    except AuthenticationError as e:
        if isinstance(session, SignedOutSession):
            click.echo(f"✗ {NOT_LOGGED_IN_RELEASES}")
            click.echo("  Run: campfire login")
        else:
            click.echo(f"✗ {e}")
        sys.exit(1)
    if as_json:
        click.echo(_json.dumps(releases, indent=2, default=str))
        return
    if not releases:
        click.echo("No data release is published yet.")
        return
    from .dr import _when, release_label
    # RELEASE is the name people read; TAG is what `--dr` takes
    names = [release_label(r, short=True) for r in releases]
    wn = max(len('RELEASE'), *(len(n) for n in names))
    wt = max(len('TAG'), *(len(str(r['tag'])) for r in releases))
    click.echo(f"  {'RELEASE':<{wn}}  {'TAG':<{wt}}  {'STATE':<10} {'FROZEN':<12} {'PUBLISHED':<12} "
               f"{'SPECTRA':>8}  DOI")
    for r, name in zip(releases, names):
        counts = r.get("counts") or {}
        click.echo(f"  {name:<{wn}}  {r['tag']:<{wt}}  {r.get('state', ''):<10} {_when(r.get('frozen_at'))[:10]:<12} "
                   f"{_when(r.get('published_at'))[:10]:<12} {str(counts.get('spectra', '')):>8}  {r.get('doi') or ''}")


@dr_group.command(name="status")
@click.option("--json", "as_json", is_flag=True,
              help="Print the raw dr_readiness() report as JSON")
@click.option("--local", is_flag=True,
              help="Against local Supabase (127.0.0.1:54321)")
def dr_status(as_json, local):
    """Is the catalog ready to freeze? The stage-1 readiness numbers.

    Calls the admin-only dr_readiness() RPC and prints: published spectra by
    cfpipe_version (by observation count), draft/revoked rows, deploys in
    progress (the deploy lease), NIRCam fields with mosaics back in draft,
    registry rows pointing at deleted spectra, provisional etag: hashes,
    line-fit staleness, needs-review / implicit-pin counts and (once deployed)
    science-hash coverage. Login mode (campfire login, RLS) is the normal path;
    CAMPFIRE_DEPLOY_MODE=service-role works too.
    """
    import json as _json

    from .dr import fetch_readiness, format_readiness

    try:
        from campfire.deploy.config import load_config
        from campfire.deploy.supabase import get_supabase_client
    except ImportError:
        click.echo("✗ `campfire dr` needs the deploy extra: pip install 'campfire-jwst[deploy]'")
        sys.exit(2)
    try:
        config = load_config(None, local=local)
        sb = get_supabase_client(config)
        report = fetch_readiness(sb)
    except Exception as e:  # noqa: BLE001 - one line, not a traceback
        msg = getattr(e, "message", None) or str(e)
        if "Admin privileges required" in msg:
            click.echo("✗ dr status is admin-only.")
        elif "dr_readiness" in msg and ("404" in msg or "not find" in msg.lower()):
            click.echo("✗ dr_readiness() is not deployed on this database yet.")
        else:
            click.echo(f"✗ Could not fetch the readiness report: {msg}")
        sys.exit(1)

    if as_json:
        click.echo(_json.dumps(report, indent=2, sort_keys=True))
    else:
        click.echo(format_readiness(report))



def _dr_client(local: bool, *, what: str):
    """Resolve config + Supabase client for a dr verb, admin-gated in login mode."""
    try:
        from campfire.deploy.cli import _gate_admin
        from campfire.deploy.config import load_config
        from campfire.deploy.supabase import get_supabase_client
    except ImportError:
        click.echo("✗ `campfire dr` needs the deploy extra: pip install 'campfire-jwst[deploy]'")
        sys.exit(2)
    config = load_config(None, local=local)
    _gate_admin(config, what=what)
    return config, get_supabase_client(config)


@dr_group.command(name="freeze")
@click.option("--tag", required=True, metavar="TAG",
              help="Release tag, e.g. DR2026.1 (letters, digits, . _ -)")
@click.option("--nirspec", is_flag=True, help="Include the NIRSpec catalog component")
@click.option("--field", "fields", multiple=True, metavar="FIELD",
              help="Include the published mosaics of FIELD, of every instrument")
@click.option("--notes", default=None, help="Free-text notes stored on the release row")
@click.option("--inline", is_flag=True,
              help="Run the freeze inside the RPC call instead of a pg_cron job "
                   "(local stacks; production uses the job)")
@click.option("--no-wait", is_flag=True, help="Return after enqueueing; poll with `dr status`")
@click.option("--poll", type=float, default=5.0, show_default=True, metavar="SECONDS",
              help="Polling interval while waiting")
@click.option("--timeout", type=float, default=3600.0, show_default=True, metavar="SECONDS",
              help="Give up waiting after this long (the freeze keeps running server-side)")
@click.option("--json", "as_json", is_flag=True, help="Print the final release row as JSON")
@click.option("--local", is_flag=True, help="Against local Supabase")
def dr_freeze(tag, nirspec, fields, notes, inline, no_wait, poll, timeout, as_json, local):
    """Freeze a data release: frozen tables from the published catalog.

    Writes the frozen tables for TAG in one snapshot (P4a; full-row copies
    since P6b): dr_spectra, dr_targets, dr_objects, dr_line_fits,
    dr_lines, dr_programs, dr_observations, dr_shutters, dr_mosaics,
    dr_fields, dr_filter_options and dr_manifest (a release carries no
    photometry). Refused while a deploy lease is live or TAG is already
    published; re-freezing an unpublished tag rewrites it. Nothing is visible to non-admins until `dr publish`.
    On production the work runs as a one-shot pg_cron job and this command
    polls until it finishes; --local stacks run it inline.
    """
    import json as _json

    from .dr import (FREEZE_TERMINAL_STATES, components_from_options, enqueue_freeze,
                     format_release, wait_for_freeze)

    try:
        components = components_from_options(nirspec=nirspec, fields=fields)
    except ValueError as e:
        click.echo(f"✗ {e}")
        sys.exit(2)
    config, sb = _dr_client(local, what="`campfire dr freeze`")
    # --json: stdout carries the JSON document alone; progress goes to stderr
    say = (lambda m: click.echo(m, err=True)) if as_json else click.echo
    if local:
        inline = True
    try:
        summary = enqueue_freeze(sb, tag, components, notes=notes, inline=inline)
    except Exception as e:  # noqa: BLE001 - one line, not a traceback
        msg = getattr(e, "message", None) or str(e)
        say(f"✗ Could not start the freeze: {msg}")
        sys.exit(1)
    say(f"Freeze of {tag} ({', '.join(components)}): {summary.get('state')} "
        f"[{summary.get('mode')}]")
    row = summary
    if summary.get('state') == 'freezing' and not no_wait:
        try:
            row = wait_for_freeze(sb, tag, poll_seconds=poll, timeout_seconds=timeout, echo=say)
        except TimeoutError as e:
            say(f"… {e}; `campfire dr status` shows it when it lands.")
            sys.exit(3)
    if as_json:
        click.echo(_json.dumps(row, indent=2, sort_keys=True, default=str))
    else:
        click.echo(format_release(row))
    _dr_hint(sb, tag, say)
    if row.get('state') == 'failed':
        sys.exit(1)
    if row.get('state') not in FREEZE_TERMINAL_STATES:
        sys.exit(0)


def _dr_osn_s3(config, *, max_pool_connections: int = 10):
    """(s3 client, bucket) for the OSN data bucket the data releases live on
    (the [r2_osn] block, CAMPFIRE_S3_OSN_*), or (None, reason)."""
    from campfire.deploy.backend import make_s3_client, resolve_backend
    try:
        store = resolve_backend(config, 'osn')
    except ValueError as e:
        return None, str(e)
    if store.backend != 'osn':
        return None, f"[r2_osn] resolves to {store.backend}, not OSN"
    return make_s3_client(store, max_pool_connections=max_pool_connections), store.bucket


@dr_group.command(name="purge")
@click.argument("tag")
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt")
@click.option("--keep-exports", is_flag=True,
              help="Leave the files under dr/TAG/ (exports, page figures, bundle, snapshot dump)")
@click.option("--keep-archive", is_flag=True,
              help="Leave the archive objects only this release references (they become collectable by `campfire archive gc`)")
@click.option("--local", is_flag=True, help="Against local Supabase")
def dr_purge(tag, yes, keep_exports, keep_archive, local):
    """Delete an UNPUBLISHED release, its files and all its frozen rows.

    The clean-up after a rehearsal freeze or a failed attempt. Published
    (or withdrawn) tags are never purged. Three things go, in this order:
    the archive objects only this release references (its byte-pass copies,
    its stamped FITS, the copies the deploy gate retained for its members;
    bytes deleted, registry rows marked collected), then the frozen rows,
    then the files under dr/TAG/ (exports, page figures, the bundle and the
    snapshot dump). The archive and the files
    live on the OSN data bucket, so those steps need OSN credentials
    (CAMPFIRE_S3_OSN_* or [r2_osn] in deploy.toml); --keep-archive and
    --keep-exports skip them. With --local nothing in the bucket is touched:
    the local database redirects Supabase only, so the bucket is still the
    shared one and the same tag may be a production release. A run
    interrupted between the deletes and the row updates is healed by running
    it again.
    """
    from .archive import CollectError, collect
    from .dr import purge_archive_plan, purge_release

    config, sb = _dr_client(local, what="`campfire dr purge`")
    s3 = bucket = None
    if local and not (keep_exports and keep_archive):
        # --local redirects the database only; the object-store config is the
        # shared one, so a local purge must never delete a (possibly
        # production) release's bytes (Codex on #600)
        click.echo(f"  --local: the archive objects and the files under dr/{tag}/ are left alone "
                   f"(the bucket is the shared one)")
        keep_exports = keep_archive = True
    if not (keep_exports and keep_archive):
        # resolved BEFORE the rows go, so a missing credential never strands
        # the files of a purged tag (nothing would name them afterwards)
        s3, bucket = _dr_osn_s3(config)
        if s3 is None:
            click.echo(f"✗ Deleting the archive objects and export files of {tag} needs OSN credentials "
                       f"({bucket}); pass --keep-archive --keep-exports to purge the rows only.")
            sys.exit(2)
    plan: list[dict] = []
    if not keep_archive:
        try:
            plan = purge_archive_plan(sb, tag)
        except Exception as e:  # noqa: BLE001 - one line, not a traceback
            msg = getattr(e, "message", None) or str(e)
            click.echo(f"✗ Could not plan the archive sweep of {tag}: {msg}")
            sys.exit(1)
    if not yes:
        what = f"Delete release {tag} and every frozen row under it"
        if plan:
            from .sync import format_size
            size = sum(int(r.get('stored_size_bytes') or r.get('size_bytes') or 0) for r in plan)
            what += f", and the {len(plan):,} archive object(s) ({format_size(size)}) only it references"
        click.confirm(what + "?", abort=True)
    # An unpublished DOI record goes with the release, and goes first: before a file is deleted,
    # Zenodo is asked whether the record is really unpublished (a publication whose answer was
    # lost is public there and not yet here), and its draft is deleted.
    try:
        from .dr_deposit import DepositError, discard, fetch_deposit
        from .zenodo import Zenodo, ZenodoConfigError
        draft = fetch_deposit(sb, tag)
    except Exception:  # noqa: BLE001 - a server from before publish records
        draft = None
    if draft and draft.get('provider') == 'zenodo' and draft.get('deposition_id') and not draft.get('record_published_at'):
        where = 'sandbox.zenodo.org' if draft.get('sandbox') else 'zenodo.org'
        try:
            out = discard(sb, tag, zenodo=Zenodo.from_env(sandbox=bool(draft.get('sandbox'))))
        except (DepositError, ZenodoConfigError) as e:
            click.echo(f"✗ {e}\n  Nothing of {tag} was deleted.")
            sys.exit(1)
        except Exception as e:  # noqa: BLE001
            click.echo(f"✗ Could not give up the DOI record of {tag} on {where}: {getattr(e, 'message', None) or e}\n"
                       f"  Nothing of {tag} was deleted.")
            sys.exit(1)
        click.echo(f"  its unpublished DOI record is given up"
                   + (f" (draft {draft['deposition_id']} on {where} deleted)" if out.get('draft_discarded') else ''))
    if plan:
        try:
            collect(sb, s3, bucket, plan, tag=tag, log=click.echo)
        except CollectError as e:
            click.echo(f"✗ Archive sweep of {tag} stopped: {e}\n  No frozen row was touched; run the purge again.")
            sys.exit(1)
        except Exception as e:  # noqa: BLE001
            msg = getattr(e, "message", None) or str(e)
            click.echo(f"✗ Could not mark the archive objects of {tag} collected: {msg}\n"
                       f"  Their bytes may be gone (verify --cloud reports them as dangling); run the purge again.")
            sys.exit(1)
    try:
        result = purge_release(sb, tag)
    except Exception as e:  # noqa: BLE001 - one line, not a traceback
        msg = getattr(e, "message", None) or str(e)
        click.echo(f"✗ Could not purge {tag}: {msg}")
        sys.exit(1)
    deleted = result.get('deleted') or {}
    parts = [f"{int(v):,} {k}" for k, v in deleted.items() if v]
    click.echo(f"Purged {tag} (was {result.get('state_before')}): " + (' · '.join(parts) or 'no rows'))
    if s3 is not None and not keep_exports:
        # only after the purge succeeded: a refused purge (published tag) keeps its files
        failed = _purge_release_files(s3, bucket, tag, say=click.echo)
        if failed:
            where = f"dr/{tag}/{failed[0] + '/' if failed[0] else ''}"
            # The rows are gone, so a second purge has no release to act on, and nothing in the
            # database says any more that these files are this release's: they are removed by hand.
            click.echo(f"✗ The rows are gone, but deleting {where} failed: {failed[1]}\n"
                       f"  Delete what is left under dr/{tag}/ in the bucket {bucket} by hand; "
                       f"`campfire dr purge` cannot be run again for a release that no longer exists.")
            sys.exit(1)


# What a release keeps under dr/<tag>/ beside the archive: its export files,
# the figures of its page, its bundle with the standalone tables, and the dump
# of its snapshot (which holds proprietary rows: it must not outlive the tag).
# Anything else under the prefix goes too, so a later kind of file is never
# stranded by a purge (nothing names it once the rows are gone).
_RELEASE_FILE_AREAS = (('exports', 'export file(s)'), ('page', 'page file(s)'),
                       ('bundle', 'bundle file(s)'), ('snapshot', 'snapshot file(s)'))


def _purge_release_files(s3, bucket, tag, *, say):
    """Delete every file a purged release left under ``dr/<tag>/`` and check
    that none is left (a bulk delete answers per key and may refuse some).
    Returns None, or ``(area, error)`` for the first area not emptied."""
    from campfire.deploy.r2 import delete_r2_prefix

    def left(prefix):
        resp = s3.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=1)
        return int(resp.get('KeyCount') or len(resp.get('Contents') or []))

    for area, noun in (*_RELEASE_FILE_AREAS, ('', 'other file(s)')):
        prefix = f"dr/{tag}/{area + '/' if area else ''}"
        try:
            n = delete_r2_prefix(s3, bucket, prefix)
            if left(prefix):
                raise RuntimeError(f"files are still there after the delete ({prefix})")
        except Exception as e:  # noqa: BLE001
            return area, e
        if n or area == 'exports':
            say(f"  deleted {n:,} {noun} under {prefix}")
    return None


@dr_group.command(name="export")
@click.option("--tag", required=True, metavar="TAG", help="Release tag to export")
@click.option("--json", "as_json", is_flag=True, help="Print the run report as JSON")
@click.option("--local", is_flag=True, help="Against local Supabase (refused: the bucket is the shared one)")
def dr_export(tag, as_json, local):
    """Build the export files of a frozen release (P4b).

    Writes one gzip JSONL file per (stream, program or component) under
    dr/TAG/exports/ on the OSN data bucket, from the frozen rows, here on this
    machine (OSN credentials: CAMPFIRE_S3_OSN_* or [r2_osn] in deploy.toml).
    The dr_exports ledger makes it resumable: a rerun builds only the files
    that are not ready. Needs `campfire login` as an admin.
    """
    import json as _json

    from .dr_export import format_export_report, run_export

    say = (lambda m: click.echo(m, err=True)) if as_json else click.echo
    if local:
        # a local ledger with the shared bucket: the end-of-run sweep would
        # treat a production tag's files as superseded
        say("✗ `campfire dr export --local` is refused: the bucket is the shared one.")
        sys.exit(2)
    config, sb = _dr_client(False, what="`campfire dr export`")
    s3, bucket = _dr_osn_s3(config)
    if s3 is None:
        say(f"✗ `campfire dr export` needs OSN credentials for the data bucket ({bucket}).")
        sys.exit(2)
    say(f"Exporting {tag} …")
    try:
        report = run_export(sb, s3, bucket, tag, log=say)
    except Exception as e:  # noqa: BLE001 - one line, not a traceback
        say(f"✗ {getattr(e, 'message', None) or e}")
        sys.exit(1)
    if as_json:
        click.echo(_json.dumps(report.as_dict(), indent=2, sort_keys=True, default=str))
    else:
        click.echo(format_export_report(report))
    _dr_hint(sb, tag, say)
    if report.failed or report.remaining > 0:
        sys.exit(1)


@dr_group.command(name="archive")
@click.option("--tag", required=True, metavar="TAG", help="Release tag whose member bytes to archive")
@click.option("--obs", default=None, metavar="OBS", help="Only the NIRSpec members of one observation (the staged first run)")
@click.option("--field", default=None, metavar="FIELD", help="Only the imaging members of one field (one instrument: see --instrument)")
@click.option("--instrument", type=click.Choice(list(IMAGING.instruments)), default="nircam", show_default=True,
              help="With --field: which instrument's members of that field")
@click.option("--workers", type=int, default=8, show_default=True, help="Parallel transfers")
@click.option("--limit", type=int, default=None, help="Process at most N members this run")
@click.option("--retry-failed", is_flag=True, help="Take up members a previous run marked failed")
@click.option("--dry-run", is_flag=True, help="Report what each pending member would need; touch nothing")
@click.option("--status", "status_only", is_flag=True, help="Only print the byte-pass progress")
@click.option("--json", "as_json", is_flag=True, help="Print the report as JSON")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321)")
def dr_archive(tag, obs, field, instrument, workers, limit, retry_failed, dry_run, status_only, as_json, local):
    """Archive the files of a frozen release (P4c): its manifest, under archive/
    (under public/, the pool served signed out, for a file public at the freeze).

    Every file is first verified against the hash recorded at the freeze.
    NIRSpec FITS finals are stamped with CMPFRDR = TAG in the primary header
    (science hash unchanged, verified) and uploaded to archive/<sha256>/<relpath>;
    sidecars and mosaics are archived unstamped. A file another release already
    archived is reused, so an unchanged FITS keeps the stamp of the first
    release that archived it. Resumable: re-run until nothing is pending; a file
    whose frozen bytes are gone is marked failed with the reason. One run per
    release at a time: a second is refused while the first holds the release
    (a run that died frees it after 10 minutes), and purge waits too. Needs OSN
    credentials (CAMPFIRE_S3_OSN_* or [r2_osn] in deploy.toml) and an admin
    login. (`campfire archive gc` is the unrelated retention tool.)
    """
    import json as _json

    from campfire_layout import Scope, key_prefix
    from campfire_layout.keys import KeyScheme

    config, sb = _dr_client(local, what="`campfire dr archive`")
    # --json: stdout carries the JSON document alone; progress goes to stderr
    say = (lambda m: click.echo(m, err=True)) if as_json else click.echo
    from campfire.deploy.dr_bytes import fetch_summary, format_report, format_summary, run_byte_pass

    if obs and field:
        say("✗ Pass --obs or --field, not both.")
        sys.exit(2)
    prefix = None
    if obs:
        prefix = key_prefix('nirspec_spec', Scope(obs=obs), scheme=KeyScheme.CANONICAL) + '/'
    elif field:
        prefix = key_prefix(f'{instrument}_mosaic', Scope(field=field, filt='x'), scheme=KeyScheme.CANONICAL).rsplit('/', 1)[0] + '/'

    if status_only:
        try:
            summary = fetch_summary(sb, tag)
        except Exception as e:  # noqa: BLE001
            say(f"✗ {getattr(e, 'message', None) or e}")
            sys.exit(1)
        click.echo(_json.dumps(summary, indent=2, sort_keys=True) if as_json else format_summary(summary))
        return

    s3 = bucket = None
    if local and not dry_run:
        # a local registry with the shared bucket: every archive object written
        # would be unregistered in production (Codex on #601)
        say("✗ `campfire dr archive --local` is refused without --dry-run: the bucket is the shared one.")
        sys.exit(2)
    if not dry_run:
        # Members live on OSN (the same bucket as the exports)
        s3, bucket = _dr_osn_s3(config, max_pool_connections=max(workers, 10))
        if s3 is None:
            say("✗ `campfire dr archive` needs OSN credentials for the data bucket "
                "(CAMPFIRE_S3_OSN_* or [r2_osn] in deploy.toml): " + bucket)
            sys.exit(2)

    _check_conditional_put(s3, say)
    scope = f" under {prefix}" if prefix else ""
    say(f"{'Planning' if dry_run else 'Archiving'} the member bytes of {tag}{scope} …")
    try:
        report = run_byte_pass(sb, s3, bucket, tag, workers=workers, limit=limit,
                               include_failed=retry_failed, prefix=prefix, dry_run=dry_run,
                               log=say)
    except Exception as e:  # noqa: BLE001 - one line, not a traceback
        say(f"✗ {getattr(e, 'message', None) or e}")
        sys.exit(1)
    # Failures stored by THIS or an EARLIER run: without --retry-failed the
    # earlier ones are not even fetched, so the report alone can look clean
    # while the release can never become ready (Codex on #601).
    stored_failed = None
    summary_unknown = False
    if not dry_run:
        try:
            summary = fetch_summary(sb, tag)
            stored_failed = int(((summary.get('by_state') or {}).get('failed') or {}).get('count') or 0)
        except Exception as e:  # noqa: BLE001
            # unknown is not clean: earlier failures may remain (Codex on #601)
            summary_unknown = True
            say(f"✗ could not read the byte-pass summary ({getattr(e, 'message', None) or e}); "
                f"run `campfire dr archive --tag {tag} --status` to check for failed members")
    if as_json:
        click.echo(_json.dumps({**report.as_dict(), 'stored_failed': stored_failed},
                               indent=2, sort_keys=True, default=str))
    else:
        click.echo(format_report(report))
        if stored_failed:
            click.echo(f"✗ {stored_failed:,} member(s) of {tag} are marked failed "
                       f"(`campfire dr archive --tag {tag} --status` lists them; rerun with --retry-failed)")
    if not dry_run and not prefix:
        _dr_hint(sb, tag, say)
    elif not dry_run:
        say(f"Archived the files under {prefix}; run `campfire dr archive --tag {tag}` for the rest.")
    if not dry_run and (report.by_state.get('failed') or stored_failed or summary_unknown):
        sys.exit(1)


@dr_group.command(name="build")
@click.option("--tag", required=True, metavar="TAG", help="Release tag, e.g. DR2026.1")
@click.option("--nirspec", is_flag=True, help="Freeze with the NIRSpec catalog component (first run only)")
@click.option("--field", "fields", multiple=True, metavar="FIELD",
              help="Freeze with the published mosaics of FIELD, of every instrument (first run only)")
@click.option("--notes", default=None, help="Free-text notes stored on the release row (first run only)")
@click.option("--workers", type=int, default=8, show_default=True, help="Parallel transfers while archiving")
def dr_build(tag, nirspec, fields, notes, workers):
    """Freeze, archive and export a release: steps 1-3, resumable.

    Each step is skipped when it is already done, so re-running after an
    interruption picks up where it stopped: an unfrozen TAG is frozen with the
    given components (they are ignored once TAG is frozen; re-freeze with
    `dr freeze`), its manifest files are archived (`dr archive`), and its
    export files are built (`dr export`). Stops at the first step that leaves
    work undone and says what to fix. Publishing stays a separate, deliberate
    step: `campfire dr publish TAG`.
    """
    config, sb = _dr_client(False, what="`campfire dr build`")
    s3, bucket = _dr_osn_s3(config, max_pool_connections=max(workers, 10))
    if s3 is None:
        click.echo(f"✗ `campfire dr build` needs OSN credentials for the data bucket ({bucket}).")
        sys.exit(2)
    _check_conditional_put(s3, click.echo)
    _dr_build_steps(
        sb, s3, bucket, tag, workers=workers, notes=notes,
        components=lambda: _components_or_exit(nirspec, fields),
        ignored_options=bool(nirspec or fields or notes))


def _components_or_exit(nirspec, fields):
    from .dr import components_from_options
    try:
        return components_from_options(nirspec=nirspec, fields=fields)
    except ValueError as e:
        click.echo(f"✗ the release is not frozen yet; pass its components "
                   f"(--nirspec or --field): {e}")
        sys.exit(2)


# A freeze refuses to start while a deploy or another freeze is running. Both
# are short, so the chained commands wait for them instead of failing.
_FREEZE_BUSY = ('a deploy is in progress', 'another release is freezing')


def _field_deploy_running(sb, field) -> bool:
    """Whether a deploy holds the lease on *field* (``deploy_scope_state``; a
    stale lease counts, the caller's wait is bounded). False when it cannot be
    read."""
    try:
        rows = (sb.table('deploy_scope_state').select('scope_key')
                .eq('scope_type', 'field').eq('scope_key', field)
                .not_.is_('in_progress_since', 'null').limit(1).execute().data)
    except Exception:  # noqa: BLE001
        return False
    return bool(rows)


def _enqueue_freeze_waiting(sb, tag, components, *, notes, version_label, wait_seconds=600.0,
                            poll_seconds=15.0, sleep=None):
    import time as _time

    from .dr import enqueue_freeze

    sleep = sleep or _time.sleep
    waited = 0.0
    while True:
        try:
            extra = {} if version_label is None else {'version_label': version_label}
            # A callable is resolved on every attempt, right before the freeze
            # that may land: notes derived from what was deployed must include
            # a deploy this loop waited for.
            text = notes() if callable(notes) else notes
            return enqueue_freeze(sb, tag, components, notes=text, **extra)
        except Exception as e:  # noqa: BLE001
            msg = str(getattr(e, 'message', None) or e)
            if not any(m in msg for m in _FREEZE_BUSY) or waited >= wait_seconds:
                raise
            click.echo(f"  … {msg.splitlines()[0]}; waiting")
            sleep(poll_seconds)
            waited += poll_seconds


def _dr_build_steps(sb, s3, bucket, tag, *, workers, notes, components, ignored_options=False,
                    version_label=None, total=3, after_freeze=None, rerun=None):
    """Freeze, archive and export TAG, each step skipped when already done.

    ``components`` is called only when TAG still has to be frozen.
    ``after_freeze(row)`` runs while TAG is frozen and nothing of it has been
    archived or exported: right after a freeze this call started, and again on
    a run resumed at that point (a freeze wait that timed out, a check that
    was declined), so a resume never skips it. Exits non-zero at the first step that leaves work
    undone. ``rerun`` is the command to suggest for resuming.
    """
    from campfire.deploy.dr_bytes import fetch_summary, format_report, run_byte_pass

    from .dr import fetch_release, format_release, wait_for_freeze
    from .dr_export import format_export_report, run_export

    rerun = rerun or f"campfire dr build --tag {tag}"

    # 1. freeze (unless TAG is already frozen)
    row = fetch_release(sb, tag, totals=True)
    if row is not None and row.get('state') in ('published', 'withdrawn', 'retired'):
        click.echo(f"✗ {tag} is {row['state']}; a published release is never rebuilt (make a new tag).")
        sys.exit(1)
    froze_now = False
    if row is None or row.get('state') == 'failed':
        comps = components()
        click.echo(f"1/{total} Freezing {tag} ({', '.join(comps)}) …")
        try:
            row = _enqueue_freeze_waiting(sb, tag, comps, notes=notes, version_label=version_label)
        except Exception as e:  # noqa: BLE001
            click.echo(f"✗ Could not start the freeze: {getattr(e, 'message', None) or e}")
            sys.exit(1)
        froze_now = True
    else:
        if ignored_options:
            click.echo(f"  ({tag} is already frozen; the component options are ignored. "
                       f"Re-freeze it with `campfire dr freeze`.)")
        click.echo(f"1/{total} {tag} is frozen.")
    if row.get('state') == 'freezing':
        try:
            row = wait_for_freeze(sb, tag, echo=click.echo)
        except TimeoutError as e:
            click.echo(f"… {e}; re-run `{rerun}` once `dr status` shows it frozen.")
            sys.exit(3)
    if row.get('state') == 'failed':
        click.echo(format_release(row))
        _dr_hint(sb, tag)
        sys.exit(1)
    if after_freeze is not None and (froze_now or row.get('state') == 'frozen'):
        after_freeze(row)

    # 2. archive
    click.echo(f"2/{total} Archiving the manifest files of {tag} …")
    try:
        report = run_byte_pass(sb, s3, bucket, tag, workers=workers, log=click.echo)
    except Exception as e:  # noqa: BLE001
        click.echo(f"✗ {getattr(e, 'message', None) or e}")
        sys.exit(1)
    if report.seen:
        click.echo(format_report(report))
    by = (fetch_summary(sb, tag) or {}).get('by_state') or {}
    if int((by.get('failed') or {}).get('count') or 0) or int((by.get('pending') or {}).get('count') or 0):
        _dr_hint(sb, tag)
        sys.exit(1)

    # 3. export
    click.echo(f"3/{total} Exporting {tag} …")
    try:
        exp = run_export(sb, s3, bucket, tag, log=click.echo)
    except Exception as e:  # noqa: BLE001
        click.echo(f"✗ {getattr(e, 'message', None) or e}")
        sys.exit(1)
    click.echo(format_export_report(exp))
    if total == 3:
        _dr_hint(sb, tag)
    if exp.failed or exp.remaining > 0:
        if total != 3:
            _dr_hint(sb, tag)
        sys.exit(1)


@dr_group.command(name="release")
@click.option("--tag", "version", required=True, metavar="VERSION",
              help="The version alone, e.g. v1.3 (the scope names the rest)")
@click.option("--field", default=None, metavar="FIELD",
              help="Release the published mosaics of FIELD, of every instrument")
@click.option("--nirspec", is_flag=True, help="Release the NIRSpec catalog")
@click.option("--notes", default=None,
              help="What changed in this release (its public changelog). For a field it "
                   "defaults to the changelog of the deploys since the previous release")
@click.option("--doi", default=None, metavar="DOI",
              help="A DOI minted elsewhere: publish with it and make no Zenodo record")
@click.option("--no-doi", "no_doi", is_flag=True, help="Publish without a DOI (no Zenodo record)")
@click.option("--sandbox", is_flag=True,
              help="Deposit on sandbox.zenodo.org: a rehearsal, with a test DOI that does not resolve")
@click.option("--community", default="campfire", show_default=True, help="Zenodo community of the record")
@click.option("--known-issues", default=None, help="Recorded as a dated erratum of the release (see `dr erratum`)")
@click.option("--workers", type=int, default=8, show_default=True, help="Parallel transfers while archiving")
@click.option("--page-dir", "page_dir", default=None, type=click.Path(file_okay=False),
              help="Directory of the release's written page (README.md, figures, docs/). "
                   "Default: ./<tag>-page, drafted there when it does not exist")
@click.option("--review-dir", "review_dir", default=None, type=click.Path(file_okay=False),
              help="Folder for the review of the Zenodo record (default: ./<tag>-zenodo)")
@click.option("--no-review", "no_review", is_flag=True,
              help="Deposit the proposed Zenodo record without stopping for its review")
@click.option("--yes", is_flag=True, help="Skip the confirmation prompts")
def dr_release(version, field, nirspec, notes, doi, no_doi, sandbox, community, known_issues, workers,
               page_dir, review_dir, no_review, yes):
    """Cut a release of one scope: freeze, archive, export, publish.

    A release is the NIRSpec catalog (--nirspec) or one imaging field with
    every instrument that has published mosaics of it (--field). It carries
    no photometry: the photometric catalogs stay in the live catalog. It is
    named by its version alone (--tag v1.3) and stored as <field>-<version>
    or nirspec-<version>.

    Resumable: re-running the same command picks up where it stopped. A deploy
    or another freeze in progress is waited for.

    For a field, every mosaic needs a current manifest (re-combine a field
    reduced before manifests named their inputs). The frozen files are compared
    with the field's previous release, instrument by instrument, before
    anything is archived: the release is refused when nothing changed, and a
    changed tile definition or alignment catalog in any instrument without a
    new major version asks for confirmation (files of one major are meant to
    share a pixel grid).

    Before publishing, the release gets its written page: a draft of what it
    contains (programs and observations, or filters and tiles), what changed and how it was reduced is written to --page-dir with
    a copy of the docs that describe it, for you to edit. The release is not
    published while its page has no text or a TODO line is left in it. The
    page stays editable after publication (`campfire dr page push`).

    Publishing gives the release its DOI: a record on Zenodo (the token in
    CAMPFIRE_ZENODO_TOKEN; --sandbox for a rehearsal), reserved before the
    bundle is built so the bundle carries it, and reviewed before it is
    deposited, see `campfire dr publish`.
    """
    from .dr import (compare_components, fetch_release, field_changelog_since,
                     format_component_changes, format_release,
                     frozen_field_config, instrument_label, manifest_files, mosaics_without_manifest,
                     notes_from_changelog, previous_field_release,
                     purge_release, realigned_components, release_key, release_label,
                     set_changes, tiling_of, unreleased_instruments, version_major)

    if bool(field) == bool(nirspec):
        click.echo("✗ a release has one scope: pass --nirspec or --field FIELD (not both).")
        sys.exit(2)
    notes = (notes or '').strip()
    if not notes and not field:
        click.echo("✗ --notes is required; say what changed in this release.")
        sys.exit(2)
    try:
        tag = release_key(version, field=field)
    except ValueError as e:
        click.echo(f"✗ {e}")
        sys.exit(2)
    scope = {'scope': 'imaging' if field else 'nirspec', 'field': field, 'version_label': version}
    label = release_label({'tag': tag, **scope})

    config, sb = _dr_client(False, what="`campfire dr release`")
    s3, bucket = _dr_osn_s3(config, max_pool_connections=max(workers, 10))
    if s3 is None:
        click.echo(f"✗ `campfire dr release` needs OSN credentials for the data bucket ({bucket}).")
        sys.exit(2)
    _check_conditional_put(s3, click.echo)
    # the DOI record is the last step: a missing token is said now, not after the build
    zenodo = _dr_zenodo_or_exit(sandbox=sandbox, no_doi=no_doi, doi=doi)
    click.echo(f"{label}  [{tag}]")

    shown = []

    def _changelog_notes():
        """A field's notes default to what its deploys said since the previous
        release (`campfire deploy --field F --changelog "..."`). Read when the
        freeze is about to be enqueued, and again after every wait, so a deploy
        the release waited for (and therefore freezes) is in them."""
        prev = previous_field_release(sb, field, before_tag=tag)
        entries = field_changelog_since(sb, field, (prev or {}).get('frozen_at'))
        text = notes_from_changelog(entries)
        if not text:
            if _field_deploy_running(sb, field):
                # its changelog is not written yet; the freeze would wait for it anyway
                raise RuntimeError(f"a deploy is in progress on {field} (its changelog is not recorded yet)")
            click.echo(f"✗ no deploy of {field} since its previous release recorded a changelog; "
                       f"pass --notes.")
            sys.exit(2)
        if shown != [text]:
            shown[:] = [text]
            click.echo(f"  notes, from the changelog of {len(entries)} deploy(s):")
            for line in text.splitlines():
                click.echo(f"    {line}")
        return text

    def _compare_with_previous(row):
        """A field release: what changed since the field's previous release."""
        if not field:
            return
        prev = previous_field_release(sb, field, before_tag=tag)
        if prev is None:
            click.echo(f"  first release of {field}.")
            return
        old_files, new_files = manifest_files(sb, prev['tag']), manifest_files(sb, tag)
        changes = compare_components(old_files, new_files)
        prev_label = release_label(prev, short=True)
        if not any(c['changed'] for c in changes.values()):
            click.echo(f"✗ nothing changed since {prev_label}: every file is identical. "
                       f"Removing the unpublished {tag}.")
            try:
                purge_release(sb, tag)
            except Exception as e:  # noqa: BLE001
                click.echo(f"  (could not remove it: {getattr(e, 'message', None) or e}; "
                           f"`campfire dr purge {tag}`)")
            sys.exit(1)
        click.echo(f"  since {prev_label}:")
        for line in format_component_changes(changes):
            click.echo(line)
        try:      # what the release page says changed, instrument by instrument
            set_changes(sb, tag, changes, since=prev['tag'], components=list(row.get('components') or []))
        except Exception as e:  # noqa: BLE001 - a server without dr_set_changes: the page goes without the line
            click.echo(f"  (the per-instrument summary was not recorded: {getattr(e, 'message', None) or e})")
        same_major = version_major(version) == version_major(prev.get('version_label'))
        regridded = (tiling_of(frozen_field_config(sb, tag, field))
                     != tiling_of(frozen_field_config(sb, prev['tag'], field)))
        # A new astrometric frame is the other thing files of one major must
        # share, judged per instrument: any instrument's makes the field's
        # version a major.
        realigned = realigned_components(old_files, new_files)
        if (regridded or realigned) and same_major:
            what = ' and '.join(w for w, hit in (
                ('tile definitions', regridded),
                ('alignment catalog (' + ', '.join(instrument_label(c.split('/', 1)[0]) for c in realigned) + ')',
                 bool(realigned))) if hit)
            click.echo(f"⚠  The {what} of {field} changed since {prev_label}, but "
                       f"{version} keeps the same major version. Files of one major are meant "
                       f"to share a pixel grid and an astrometric frame.")
            if not yes and not click.confirm("Release it as a minor anyway?", default=False):
                click.echo(f"Aborted. `campfire dr purge {tag}` removes the frozen rows.")
                sys.exit(1)

    def _check_field_before_freeze():
        """What a field release needs of the field as it stands, before the
        freeze: a current manifest for every published mosaic (refused
        otherwise), and a word on any instrument that is left out."""
        for u in unreleased_instruments(sb, field):
            click.echo(f"  {instrument_label(u['instrument'])}: {u['drafts']:,} draft mosaic"
                       f"{'' if u['drafts'] == 1 else 's'}, not released")
        bad = mosaics_without_manifest(sb, s3, bucket, field)
        if bad:
            click.echo(f"✗ {len(bad):,} mosaic(s) of {field} cannot be released: a release lists the "
                       f"exposures behind each mosaic from its manifest.")
            for m in bad[:20]:
                name = ' '.join(str(x) for x in (instrument_label(m['instrument']), m['filter'], m['tile'],
                                                 m['pixel_scale'], m['epoch']) if x)
                click.echo(f"    {name}: {m['reason']}")
            if len(bad) > 20:
                click.echo(f"    … and {len(bad) - 20:,} more")
            click.echo(f"  Re-combine the field (cfpipe <instrument> combine --field {field}) and deploy it, "
                       f"then run this again.")
            sys.exit(1)

    existing = fetch_release(sb, tag, totals=True)
    if existing is not None and existing.get('state') == 'published':
        # a re-run after the release went out has nothing left to do
        click.echo(f"✓ {label} is already published.")
        click.echo(format_release({**scope, **existing}))
        return
    if (existing is not None and existing.get('state') not in ('failed', 'withdrawn', 'retired')
            and existing.get('version_label') != version):
        # Frozen by `dr freeze` / `dr build`: it has no version label, and once
        # past `frozen` the comparison with the previous release would never
        # run. Resuming it here would publish a release this command did not check.
        click.echo(f"✗ {tag} already exists and was not frozen by `dr release` (it carries no "
                   f"version). Remove it with `campfire dr purge {tag}` and run this again, or "
                   f"finish it as it is with `campfire dr build --tag {tag}` and "
                   f"`campfire dr publish {tag}`.")
        sys.exit(1)

    if field and (existing is None or existing.get('state') in ('failed', 'withdrawn', 'retired', 'draft')):
        _check_field_before_freeze()

    rerun = (f"campfire dr release --field {field} --tag {version} --notes ..." if field
             else f"campfire dr release --nirspec --tag {version} --notes ...")
    _dr_build_steps(
        sb, s3, bucket, tag, workers=workers, notes=notes or _changelog_notes, version_label=version, total=4,
        components=lambda: _components_or_exit(nirspec, (field,) if field else ()),
        after_freeze=_compare_with_previous, rerun=rerun)

    # The written page, before the release goes out. Editable afterwards too.
    row = fetch_release(sb, tag, totals=True) or {}
    _release_page_step(sb, s3, bucket, {**scope, **row, 'tag': tag}, page_dir or f"{tag}-page", yes=yes)
    _page_written_or_exit(tag, (fetch_release(sb, tag) or {}).get('page_md'), page_dir or f"{tag}-page")

    # 4. publish: the DOI is reserved, the bundle (the one small archive of the
    # release a reader keeps) is built once with it, the release is checked,
    # the bundle is deposited and the release goes out.
    click.echo(f"4/4 Publishing {tag} …")
    _warn_live_moved_on(sb, tag)
    if not yes and not click.confirm(f"Publish {label}?", default=False):
        click.echo(f"Not published. `campfire dr publish {tag}` publishes it later.")
        sys.exit(1)
    row = _dr_publish_sequence(sb, s3, bucket, tag, zenodo=zenodo, doi=doi, known_issues=known_issues,
                               community=community, say=click.echo, review=not no_review,
                               review_dir=review_dir or f"{tag}-zenodo", rerun=rerun)
    if row is None:      # stopped for the review of the Zenodo record
        return
    click.echo(format_release({**scope, **row}))


def _dr_zenodo_or_exit(*, sandbox: bool, no_doi: bool, doi, say=None):
    """The Zenodo site a publication deposits to, or None for one without a
    record of its own (--no-doi, or --doi naming one minted elsewhere). A
    missing token ends the command with what to set."""
    say = say or click.echo
    if no_doi and doi:
        say("✗ --no-doi and --doi contradict each other.")
        sys.exit(2)
    if no_doi or doi:
        if sandbox:
            say("✗ --sandbox deposits on Zenodo's sandbox; it does not go with --no-doi or --doi.")
            sys.exit(2)
        return None
    from .zenodo import Zenodo, ZenodoConfigError
    try:
        return Zenodo.from_env(sandbox=True if sandbox else None)
    except ZenodoConfigError as e:
        say(f"✗ {e}")
        say("  (--no-doi publishes without a DOI; --sandbox rehearses with a test DOI)")
        sys.exit(2)


def _dr_publish_sequence(sb, s3, bucket, tag, *, zenodo, doi, known_issues, community, say, stop_after=None,
                         review=True, review_dir=None, rerun=None):
    """Run the publication of *tag* (`dr_deposit.run_publish`), saying what
    to do when it stops; returns the release row, or None when it stopped
    for the review of the Zenodo record (in *review_dir*). Re-running goes
    on from the first step that is not done."""
    from .dr_deposit import ChecksFailed, DepositError, run_publish, signed_in_fetch
    from .dr_store import has_credentials
    from .zenodo import ZenodoError

    def after_build():      # the database index and the snapshot are loaded from the bundle
        _release_index_step(sb, s3, bucket, tag, say=say)
        _release_snapshot_step(sb, s3, bucket, tag, say=say)
    # the public files are fetched as a signed-in reader reads them: a release's data needs an account
    base_url = resolve_base_url()
    fetch = signed_in_fetch(APISession(base_url=base_url)) if has_credentials(base_url) else None
    try:
        out = run_publish(sb, s3, bucket, tag, zenodo=zenodo, doi=doi, known_issues=known_issues,
                          community=community, log=say, after_build=after_build, stop_after=stop_after,
                          review=review, review_dir=review_dir or f"{tag}-zenodo", fetch=fetch)
    except ChecksFailed as e:
        say(f"✗ {tag} is not published: {e}")
        say(f"  Fix what failed and run `campfire dr publish {tag}` again; its DOI is kept.")
        sys.exit(1)
    except (DepositError, ZenodoError) as e:
        say(f"✗ {tag} is not published: {e}")
        say(f"  `campfire dr publish {tag}` goes on from where it stopped; `campfire dr deposit status {tag}` shows it.")
        sys.exit(1)
    except Exception as e:  # noqa: BLE001
        say(f"✗ Could not publish {tag}: {getattr(e, 'message', None) or e}")
        say(f"  `campfire dr publish {tag}` goes on from where it stopped.")
        sys.exit(1)
    if out.get('stopped') == 'review':
        where = out['review_dir']
        say(f"  The Zenodo record of {tag} is in {where}/: description.md, record.json (open preview.html "
            f"to read it).")
        say(f"  Edit them if needed, then run `{rerun or f'campfire dr publish {tag}'}` again to deposit it.")
        return None
    d = out.get('deposit') or {}
    if d.get('doi'):
        from .zenodo import is_rehearsal_doi
        say(f"  DOI {d['doi']}" + (' (rehearsal, not registered)' if is_rehearsal_doi(d['doi']) else '')
            + (f"; all versions {d['concept_doi']}" if d.get('concept_doi') else ''))
    return out['release']


def _page_written_or_exit(tag, page_md, page_dir='<dir>', *, say=None):
    """Stop before anything of the publication is done when the release has
    no page text or a TODO line is left in it (``dr_page.page_problem``;
    ``dr_publish`` refuses it too)."""
    from .dr_page import page_problem
    say = say or click.echo
    problem = page_problem(tag, page_md, page_dir)
    if problem:
        say(f"✗ {problem}")
        say(f"  Then run: campfire dr publish {tag}")
        sys.exit(1)


def _release_page_step(sb, s3, bucket, release, page_dir, *, yes):
    """Give the release its written page: draft it into *page_dir* (unless the
    directory already holds one), let the reducer edit it, push it. A release
    that already has a page and no local directory is left as it is."""
    from pathlib import Path

    from .dr_draft import write_draft
    from .dr_page import PageError, push_page

    tag = release['tag']
    if release.get('page_md') and not (Path(page_dir) / 'README.md').exists():
        return
    try:
        draft = write_draft(sb, release, page_dir, what_changed=release.get('notes'))
    except Exception as e:  # noqa: BLE001 - the page never blocks the release
        click.echo(f"  (could not draft the release page: {getattr(e, 'message', None) or e}; "
                   f"`campfire dr page push {tag} <dir>` sets it later)")
        return
    d = draft['directory']
    if draft['created']:
        click.echo(f"  Release page drafted in {d}/ (README.md"
                   + (f", docs/ with {len(draft['docs'])} page(s)" if draft['docs'] else ', no docs/: not run from a checkout')
                   + ").")
        for rel, reason in draft.get('missing_docs') or []:
            # the docs are frozen with the release as its method documentation: a page that is not
            # written is left out, and said, so that a release does not go out without it unnoticed
            click.echo(f"  ⚠ the documentation page {rel} is not included ({reason}): write it under "
                       f"web/lib/docs/content/, then copy it into {d}/docs/ before the page is pushed")
        if not yes:
            click.echo("  Edit it now: it is the release's public page. It can also be edited after publishing.")
            if not click.confirm("  Push the page as it is on disk now?", default=True):
                click.echo(f"  Not pushed. `campfire dr page push {tag} {d}` sets it later.")
                return
    try:
        result = push_page(sb, s3, bucket, tag, d, log=lambda m: None)
    except (PageError, Exception) as e:  # noqa: BLE001
        click.echo(f"  (the release page was not pushed: {getattr(e, 'message', None) or e}; "
                   f"`campfire dr page push {tag} {d}` sets it later)")
        return
    click.echo(f"  Release page set from {d}/"
               + (f", {result['docs']} docs page(s)" if result.get('docs') else '') + '.')


def _release_bundle_step(sb, s3, bucket, tag, *, say=None):
    """Build, upload and record the release bundle. Never blocks: a release
    whose export is not finished has none yet, and `campfire dr bundle` builds
    it later."""
    from .dr_bundle import build_bundle
    say = say or click.echo
    try:
        result = build_bundle(sb, s3, bucket, tag)
    except Exception as e:  # noqa: BLE001
        say(f"  (no release bundle: {getattr(e, 'message', None) or e}; `campfire dr bundle {tag}` builds it)")
        return None
    if result.get('uploaded'):
        say(f"  Release bundle built: {len(result['members'])} files, {result['size_bytes']:,} bytes.")
    _release_index_step(sb, s3, bucket, tag, say=say)
    _release_snapshot_step(sb, s3, bucket, tag, say=say)
    return result


def _release_index_step(sb, s3, bucket, tag, *, say=None):
    """Load the release's tables into its own schema (`rel_<tag>`), from the
    bundle just built. Spectroscopy releases only. Never blocks:
    `campfire dr index` builds it later."""
    from .dr_index import IndexBuildError, build_index
    say = say or click.echo
    try:
        result = build_index(sb, s3, bucket, tag)
    except IndexBuildError as e:
        if 'imaging release' not in str(e):
            say(f"  (no database index: {e}; `campfire dr index {tag}` builds it)")
        return None
    except Exception as e:  # noqa: BLE001
        say(f"  (no database index: {getattr(e, 'message', None) or e}; `campfire dr index {tag}` builds it)")
        return None
    if not result.get('current'):
        say(f"  Database index built: schema {result['schema']}, "
            f"{sum(result['rows'].values()):,} rows in {len(result['rows'])} tables.")
    return result


def _warn_live_moved_on(sb, tag, *, err=False):
    """Before a publish confirmation: say what changed in live since TAG was
    frozen. A ready release no longer pins its observations (its bytes are
    archived), so live may have moved on (Fable review of #602); `campfire dr
    diff` has the details. A warning only; publishing decides for itself."""
    from .dr import fetch_diff
    try:
        counts = (fetch_diff(sb, tag, limit=0) or {}).get('counts') or {}
    except Exception:  # noqa: BLE001
        counts = {}
    moved = {k: int(counts.get(k) or 0) for k in
             ('spectrum_gone', 'spectrum_unpublished', 'spectrum_science_changed')}
    if any(moved.values()):
        click.echo(f"⚠  Live has moved on since {tag} was frozen: " +
                   ', '.join(f"{v:,} {k.replace('_', ' ')}" for k, v in moved.items() if v) +
                   f" (`campfire dr diff {tag}`). The release still publishes its frozen rows.",
                   err=err)


@dr_group.command(name="bundle")
@click.argument("tag")
@click.option("--out", "out_path", default=None, type=click.Path(dir_okay=False),
              help="Also write the archive to this file (e.g. to deposit it for a DOI)")
@click.option("--no-upload", is_flag=True, help="Build only (with --out); upload and record nothing")
def dr_bundle(tag, out_path, no_upload):
    """Build the release bundle of TAG: the one small archive a reader keeps.

    It holds the release's written page and figures, its docs, its citation,
    its catalog tables (the public programs) and file list with a hash for
    every product, and a script that downloads the products. Uploaded to the
    data bucket and offered on the release page. Deterministic: rebuilding an
    unchanged release changes nothing. Rebuild it after editing the page, the
    docs or the authors (`dr page push` does it for you). Admin only.
    """
    from .dr_bundle import BundleError, build_bundle

    if no_upload and not out_path:
        click.echo("✗ --no-upload needs --out FILE")
        sys.exit(2)
    config, sb = _dr_client(False, what="`campfire dr bundle`")
    s3, bucket = _dr_osn_s3(config)
    if s3 is None:
        click.echo(f"✗ `campfire dr bundle` needs OSN credentials for the data bucket ({bucket}).")
        sys.exit(2)
    try:
        result = build_bundle(sb, s3, bucket, tag, out_path=out_path, upload=not no_upload, log=click.echo)
    except BundleError as e:
        click.echo(f"✗ {e}")
        sys.exit(2)
    except Exception as e:  # noqa: BLE001
        click.echo(f"✗ {getattr(e, 'message', None) or e}")
        sys.exit(1)
    click.echo(f"{tag}: {len(result['members'])} files, {result['size_bytes']:,} bytes, {result['sha256']}")
    if out_path:
        click.echo(f"  written to {out_path}")
    if result.get('uploaded'):
        click.echo(f"  uploaded to {result['storage_key']}")
    if not no_upload:
        _release_index_step(sb, s3, bucket, tag)


def _release_snapshot_step(sb, s3, bucket, tag, *, say=None):
    """Copy the release's frozen catalog, every program's, into its snapshot
    schema (`snap_<tag>`) and write its dump. Spectroscopy releases only.
    Never blocks: `campfire dr snapshot` does it later."""
    from .dr_snapshot import build_snapshot, dump_snapshot
    say = say or click.echo
    try:
        release = (sb.table('dr_releases').select('scope').eq('tag', tag).limit(1).execute().data or [{}])[0]
        if release.get('scope') != 'nirspec':
            return None
        result = build_snapshot(sb, tag)
        if not result.get('current'):
            dump_snapshot(sb, s3, bucket, tag)
            say(f"  Snapshot built and dumped: schema {result['schema']}, "
                f"{sum(int(v or 0) for v in result['rows'].values()):,} rows in {len(result['rows'])} tables.")
    except Exception as e:  # noqa: BLE001
        say(f"  (no snapshot: {getattr(e, 'message', None) or e}; `campfire dr snapshot {tag}` builds it)")
        return None
    return result


@dr_group.command(name="snapshot")
@click.argument("tag")
@click.option("--rebuild", is_flag=True, help="Drop the schema and copy it again from the frozen rows")
@click.option("--dump", "dump_only", is_flag=True, help="Write the dump of the existing snapshot again")
@click.option("--restore", is_flag=True, help="Rebuild the schema from its dump (after --drop, or when the frozen rows are gone)")
@click.option("--drop", is_flag=True, help="Drop the schema and stop (its dump stays)")
@click.option("--status", "status_only", is_flag=True, help="Show the schema and its tables; change nothing")
def dr_snapshot(tag, rebuild, dump_only, restore, drop, status_only):
    """Build the snapshot of release TAG: its catalog with every program.

    A release is published as its public programs. Its snapshot, the schema
    `snap_<tag>`, holds the whole frozen catalog, proprietary programs
    included, for signed-in members: each sees the programs they may read
    today. It is copied from the frozen rows and dumped to the data bucket
    (`dr/<tag>/snapshot/`), from which `--restore` rebuilds it. `dr release`
    builds it for you. Admin only.
    """
    from .dr_snapshot import (SnapshotError, build_snapshot, drop_snapshot, dump_snapshot, restore_snapshot,
                              snapshot_status)

    if sum(map(bool, (rebuild, dump_only, restore, drop, status_only))) > 1:
        click.echo("✗ choose one of --rebuild, --dump, --restore, --drop, --status")
        sys.exit(2)
    config, sb = _dr_client(False, what="`campfire dr snapshot`")
    try:
        if status_only:
            row = snapshot_status(sb, tag)
            if not row:
                click.echo(f"{tag}: no snapshot schema")
                return
            dumped = (row.get('source') or {}).get('dumped_at')
            click.echo(f"{tag}: schema {row['schema_name']}, {row['state']}, " + (f"dumped {dumped}" if dumped else "not dumped"))
            for t in row.get('tables') or []:
                click.echo(f"  {t['name']:<16} {int(t.get('rows') or 0):>9,} rows")
            return
        if drop:
            dropped = drop_snapshot(sb, tag)
            click.echo(f"{tag}: dropped {', '.join(dropped)}" if dropped else f"{tag}: no snapshot schema")
            return
        s3, bucket = _dr_osn_s3(config)
        if s3 is None:
            click.echo(f"✗ `campfire dr snapshot` needs OSN credentials for the data bucket ({bucket}).")
            sys.exit(2)
        if restore:
            result = restore_snapshot(sb, s3, bucket, tag, log=click.echo)
        else:
            result = {'schema': (snapshot_status(sb, tag) or {}).get('schema_name')} if dump_only else \
                build_snapshot(sb, tag, rebuild=rebuild)
            if dump_only or not result.get('current') or not ((snapshot_status(sb, tag) or {}).get('source') or {}).get('dump'):
                dump = dump_snapshot(sb, s3, bucket, tag, log=click.echo)
                click.echo(f"  dumped to dr/{tag}/snapshot/ ({sum(t['size_bytes'] for t in dump['tables'].values()):,} bytes)")
    except SnapshotError as e:
        click.echo(f"✗ {e}")
        sys.exit(2)
    except Exception as e:  # noqa: BLE001
        click.echo(f"✗ {getattr(e, 'message', None) or e}")
        sys.exit(1)
    rows = result.get('rows') or {}
    click.echo(f"{tag}: schema {result.get('schema')}"
               + (f", {sum(int(v or 0) for v in rows.values()):,} rows in {len(rows)} tables" if rows else "")
               + (" (already current)" if result.get('current') else ""))


@dr_group.command(name="index")
@click.argument("tag")
@click.option("--rebuild", is_flag=True, help="Drop the schema and load it again from the release's files")
@click.option("--drop", is_flag=True, help="Drop the schema and stop (the release keeps its files)")
@click.option("--status", "status_only", is_flag=True, help="Show the schema and its tables; change nothing")
def dr_index(tag, rebuild, drop, status_only):
    """Load the tables of release TAG into its own database schema.

    A spectroscopy release is browsed and queried in SQL through one schema,
    `rel_<tag>`, holding its tables as published. It is loaded from the
    release bundle and from nothing else, so it can be dropped and rebuilt at
    any time; `dr release` and `dr bundle` build it for you. An imaging
    release has no schema. Admin only.
    """
    from .dr_index import IndexBuildError, build_index, drop_index, index_status

    if sum(map(bool, (rebuild, drop, status_only))) > 1:
        click.echo("✗ choose one of --rebuild, --drop, --status")
        sys.exit(2)
    config, sb = _dr_client(False, what="`campfire dr index`")
    try:
        if status_only:
            row = index_status(sb, tag)
            if not row:
                click.echo(f"{tag}: no index schema")
                return
            click.echo(f"{tag}: schema {row['schema_name']} ({row['data_model']}), {row['state']}")
            for t in row.get('tables') or []:
                click.echo(f"  {t['name']:<14} {int(t.get('rows') or 0):>9,} rows")
            return
        if drop:
            dropped = drop_index(sb, tag)
            click.echo(f"{tag}: dropped {', '.join(dropped)}" if dropped else f"{tag}: no index schema")
            return
        s3, bucket = _dr_osn_s3(config)
        if s3 is None:
            click.echo(f"✗ `campfire dr index` needs OSN credentials for the data bucket ({bucket}).")
            sys.exit(2)
        result = build_index(sb, s3, bucket, tag, rebuild=rebuild, log=click.echo)
    except IndexBuildError as e:
        click.echo(f"✗ {e}")
        sys.exit(2)
    except Exception as e:  # noqa: BLE001
        click.echo(f"✗ {getattr(e, 'message', None) or e}")
        sys.exit(1)
    click.echo(f"{tag}: schema {result['schema']} ({result['data_model']}), "
               f"{sum(result['rows'].values()):,} rows in {len(result['rows'])} tables"
               + (" (already current)" if result.get('current') else ""))


@dr_group.command(name="authors")
@click.argument("tag")
@click.option("--set", "names", default=None, metavar='"NAME; NAME; ..."',
              help="Replace the list: names in citation order, separated by semicolons")
@click.option("--file", "path", default=None, type=click.Path(dir_okay=False, exists=True),
              help='Replace the list from a JSON file: [{"name": ..., "orcid": ..., "affiliation": ...}, ...]')
@click.option("--suggest", is_flag=True,
              help="Propose a list from who deployed the release's files and who inspected its objects")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321)")
def dr_authors(tag, names, path, suggest, local):
    """Show or set who a release is cited as.

    The freeze seeds the list from the people whose deployments the release's
    files came from, most files first. --suggest adds who inspected its
    objects and prints a draft to edit: it sets nothing. Set the list with
    --set (names) or --file (names with an ORCID iD and affiliation, which
    the DOI record carries), at any time, also after publication. Admin only.
    """
    import json as _json

    from .dr import author_names, fetch_release, set_authors

    _config, sb = _dr_client(local, what="`campfire dr authors`")
    if sum(x is not None and x is not False for x in (names, path, suggest or None)) > 1:
        click.echo("✗ pass one of --set, --file, --suggest.")
        sys.exit(2)
    if names is not None or path is not None:
        if path is not None:
            try:
                wanted = _json.loads(open(path, encoding='utf-8').read())
            except ValueError as e:
                click.echo(f"✗ {path} is not JSON: {e}")
                sys.exit(2)
            if not isinstance(wanted, list):
                click.echo(f"✗ {path} must hold a JSON array of authors")
                sys.exit(2)
        else:
            wanted = [n.strip() for n in names.split(';') if n.strip()]
        try:
            stored = set_authors(sb, tag, wanted)
        except Exception as e:  # noqa: BLE001
            click.echo(f"✗ {getattr(e, 'message', None) or e}")
            sys.exit(1)
        click.echo(f"{tag}: " + ('; '.join(stored) if stored else '(no authors)'))
        click.echo(f"  The release bundle carries the citation: `campfire dr bundle {tag}` rebuilds it "
                   f"(a bundle already deposited with a DOI record keeps the list of its day).")
        return
    row = fetch_release(sb, tag, totals=True)
    if row is None:
        click.echo(f"✗ no release {tag}")
        sys.exit(1)
    if suggest:
        from .dr_deposit import suggest_authors
        proposed = suggest_authors(sb, {**row, 'tag': tag})
        if not proposed:
            click.echo(f"{tag}: nobody to propose (no deployer on the release, no inspector on its objects)")
            return
        click.echo(f"{tag}: a draft, nothing is set. Edit the order and the names, then --set or --file.")
        for a in proposed:
            click.echo(f"  {a['name']:<32} {a['why']}")
        click.echo('  --set "' + '; '.join(a['name'] for a in proposed) + '"')
        return
    current = author_names(row)
    click.echo(f"{tag}: " + ('; '.join(current) if current else '(no authors)'))


@dr_group.command(name="publish")
@click.argument("tag")
@click.option("--doi", default=None, metavar="DOI",
              help="A DOI minted elsewhere: publish with it and make no Zenodo record")
@click.option("--no-doi", "no_doi", is_flag=True, help="Publish without a DOI (no Zenodo record)")
@click.option("--sandbox", is_flag=True,
              help="Deposit on sandbox.zenodo.org: a rehearsal, with a test DOI that does not resolve")
@click.option("--community", default="campfire", show_default=True, help="Zenodo community of the record")
@click.option("--known-issues", default=None, help="Recorded as a dated erratum of the release (see `dr erratum`)")
@click.option("--stop-after", "stop_after", default=None,
              type=click.Choice(['reserve', 'build', 'check', 'review', 'deposit']),
              help="Stop after this step (the next run goes on from it)")
@click.option("--review-dir", "review_dir", default=None, type=click.Path(file_okay=False),
              help="Folder for the review of the Zenodo record (default: ./<tag>-zenodo)")
@click.option("--no-review", "no_review", is_flag=True,
              help="Deposit the proposed Zenodo record without stopping for its review")
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt")
@click.option("--json", "as_json", is_flag=True, help="Print the release row as JSON")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321)")
def dr_publish(tag, doi, no_doi, sandbox, community, known_issues, stop_after, review_dir, no_review, yes, as_json,
               local):
    """Publish a release: ready -> published, with its DOI.

    The release must be `ready` (every export file built, every member
    archived) and have its page written: some text, and no TODO line left
    (`campfire dr page push`). Publishing is a sequence, each step recorded as it finishes:

    \b
      1. reserve   a draft record on Zenodo; its DOI is known at once
      2. build     the release bundle, with the DOI and the date inside
      3. check     the bundle's checksums and documentation, a public file
                   fetched from its address, the field or index rules
      4. review    the proposed Zenodo record is written to --review-dir
                   and the command stops; edit it, run again to approve it
      5. deposit   the bundle goes into the record, which is published
      6. activate  the release becomes visible to readers

    Stopped anywhere, the same command goes on from the first step that is
    not done; a release never gets a second DOI, and the bundle that was
    deposited is the one served. The approved record is saved with the
    release and is what any later run deposits. Its description is written from
    the template python/campfire/data/zenodo_description_<kind>.md
    (`campfire dr deposit preview` shows it); a
    published record's metadata is edited with `campfire dr deposit update`.

    The Zenodo token is read from CAMPFIRE_ZENODO_TOKEN (never from a file).
    --sandbox (or CAMPFIRE_ZENODO_SANDBOX=1) deposits on sandbox.zenodo.org:
    a rehearsal whose DOI (10.5072/...) does not resolve and is marked as a
    rehearsal everywhere. --no-doi publishes without a record; --doi names a
    DOI minted elsewhere. A `withdrawn` release is simply published again.
    Admin only.
    """
    import json as _json

    from .dr import fetch_release, format_release, publish_release

    say = (lambda m: click.echo(m, err=True)) if as_json else click.echo
    config, sb = _dr_client(local, what="`campfire dr publish`")
    row = fetch_release(sb, tag, totals=True)
    if row is None:
        say(f"✗ no release {tag}")
        sys.exit(1)
    if row.get('state') == 'withdrawn':
        # it went out once, through the gate: publishing it again changes nothing in it
        if not yes and not click.confirm(f"Publish {tag} again?", default=False, err=as_json):
            say("Aborted.")
            sys.exit(1)
        try:
            row = publish_release(sb, tag, known_issues=known_issues)
        except Exception as e:  # noqa: BLE001
            say(f"✗ Could not publish {tag}: {getattr(e, 'message', None) or e}")
            sys.exit(1)
        click.echo(_json.dumps(row, indent=2, sort_keys=True, default=str) if as_json else format_release(row))
        _dr_sync_withdrawal_mark(sb, tag, say=say, local=local)
        return
    if row.get('state') == 'published':
        # published again earlier, with its DOI record still marked withdrawn: finish that
        from .dr_deposit import fetch_deposit
        d = fetch_deposit(sb, tag) or {}
        if d.get('withdrawal_marked_at'):
            _dr_sync_withdrawal_mark(sb, tag, say=say, local=local)
            return
    if row.get('state') != 'published':
        _page_written_or_exit(tag, row.get('page_md'), say=say)
    s3, bucket = _dr_osn_s3(config)
    if s3 is None:
        say(f"✗ `campfire dr publish` needs OSN credentials for the data bucket ({bucket}): it builds and checks "
            f"the release bundle.")
        sys.exit(2)
    zenodo = _dr_zenodo_or_exit(sandbox=sandbox, no_doi=no_doi, doi=doi, say=say)
    _warn_live_moved_on(sb, tag, err=as_json)
    what = ('as a rehearsal on the Zenodo sandbox' if zenodo is not None and zenodo.sandbox
            else 'with a DOI record on Zenodo' if zenodo is not None
            else f'with DOI {doi}' if doi else 'without a DOI')
    if not yes and not click.confirm(f"Publish {tag} {what}?", default=False, err=as_json):
        say("Aborted.")
        sys.exit(1)
    row = _dr_publish_sequence(sb, s3, bucket, tag, zenodo=zenodo, doi=doi, known_issues=known_issues,
                               community=community, say=say, stop_after=stop_after, review=not no_review,
                               review_dir=review_dir or f"{tag}-zenodo")
    if row is None:      # stopped for the review of the Zenodo record
        return
    if stop_after:
        say(f"  stopped after {stop_after}; `campfire dr publish {tag}` goes on.")
        return
    click.echo(_json.dumps(row, indent=2, sort_keys=True, default=str) if as_json else format_release(row))
    _dr_hint(sb, tag, say)


@dr_group.command(name="doi")
@click.argument("tag")
@click.argument("doi", required=False)
@click.option("--concept", "concept_doi", default=None, metavar="DOI",
              help="The DOI of every version of the release's collection")
@click.option("--clear", is_flag=True, help="Remove the release's DOI")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321)")
def dr_doi(tag, doi, concept_doi, clear, local):
    """Show, set or correct the DOI of a release that is out.

    With no DOI: show it. With one: set or correct it on a published release
    without withdrawing it (a release published with --no-doi gets its DOI
    later; a mistyped one is corrected). A release deposited by
    `campfire dr publish` keeps its record's DOI. Admin only.
    """
    from .dr import fetch_release
    from .dr_deposit import fetch_deposit, format_deposit, set_doi
    from .zenodo import is_rehearsal_doi

    _config, sb = _dr_client(local, what="`campfire dr doi`")
    if doi is None and not clear:
        row = fetch_release(sb, tag)
        if row is None:
            click.echo(f"✗ no release {tag}")
            sys.exit(1)
        full = (sb.table('dr_releases').select('doi,concept_doi,doi_rehearsal').eq('tag', tag).limit(1)
                .execute().data or [{}])[0]
        if full.get('doi'):
            click.echo(f"{tag}: {full['doi']}"
                       + (' (rehearsal, not registered)' if full.get('doi_rehearsal') or is_rehearsal_doi(full['doi']) else '')
                       + (f"; all versions {full['concept_doi']}" if full.get('concept_doi') else ''))
        else:
            click.echo(f"{tag}: no DOI")
        for line in format_deposit(fetch_deposit(sb, tag)):
            click.echo(line)
        return
    if clear and doi:
        click.echo("✗ pass a DOI or --clear, not both.")
        sys.exit(2)
    try:
        row = set_doi(sb, tag, None if clear else doi, concept_doi=concept_doi)
    except Exception as e:  # noqa: BLE001
        click.echo(f"✗ {getattr(e, 'message', None) or e}")
        sys.exit(1)
    click.echo(f"{tag}: " + (row.get('doi') or 'no DOI')
               + (' (rehearsal, not registered)' if row.get('doi_rehearsal') else ''))
    click.echo(f"  The release bundle carries the DOI: `campfire dr bundle {tag}` rebuilds it.")


@dr_group.group(name="deposit")
def dr_deposit_group():
    """The DOI records of the releases (Zenodo)."""


@dr_deposit_group.command(name="status")
@click.argument("tag")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321)")
def dr_deposit_status(tag, local):
    """How far the publication of TAG is: its DOI record and each step."""
    from .dr_deposit import fetch_deposit, format_deposit

    from .dr import fetch_release

    _config, sb = _dr_client(local, what="`campfire dr deposit status`")
    click.echo(tag)
    from .dr_deposit import withdrawal_pending

    row = fetch_release(sb, tag) or {}
    d = fetch_deposit(sb, tag)
    for line in format_deposit(d, release_state=row.get('state'), pending=withdrawal_pending(sb, {**row, 'tag': tag}, d)):
        click.echo(line)


@dr_deposit_group.command(name="sync")
@click.argument("tag")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321)")
def dr_deposit_sync(tag, local):
    """Make TAG's published DOI record say what the release is.

    Marks the record of a withdrawn release (title and notice), sends it
    again when its reason or replacement changed, and takes the marking off
    a release that is out again, published or retired. Nothing of the
    release changes. This is what `dr withdraw` and `dr publish` do at
    their end; run it when one of them could not (no token, or Zenodo
    failed). The token is read from CAMPFIRE_ZENODO_TOKEN. Admin only.
    """
    from .dr_deposit import fetch_deposit, withdrawal_pending

    _config, sb = _dr_client(local, what="`campfire dr deposit sync`")
    d = fetch_deposit(sb, tag)
    if not d or d.get('provider') != 'zenodo' or not d.get('record_published_at'):
        click.echo(f"{tag}: no published DOI record")
        return
    row = (sb.table('dr_releases').select('tag,state').eq('tag', tag).limit(1).execute().data or [{}])[0]
    if withdrawal_pending(sb, {**row, 'tag': tag}, d) is None:
        click.echo(f"{tag}: its DOI record ({d.get('doi')}) says what the release is; nothing to send.")
        return
    _dr_sync_withdrawal_mark(sb, tag, say=click.echo, local=local)


@dr_deposit_group.command(name="preview")
@click.argument("tag")
@click.option("--dir", "directory", default=None, type=click.Path(file_okay=False),
              help="Folder to write (default: ./<tag>-zenodo-preview)")
@click.option("--sandbox", is_flag=True, help="Show it as a sandbox record (a rehearsal)")
@click.option("--community", default="campfire", show_default=True, help="Zenodo community of the record")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321)")
def dr_deposit_preview(tag, directory, sandbox, community, local):
    """Write the Zenodo record of TAG to a folder, to read before publishing.

    description.md, record.json and preview.html (open it in a browser), as
    `campfire dr publish` would propose them at its review, or as approved
    once they are. Nothing is sent to Zenodo or recorded. Before the DOI is
    reserved the record shows a placeholder DOI. Admin only.
    """
    from .dr_deposit import DepositError, preview_record
    from .dr_record import PLACEHOLDER_DOI, PREVIEW_FILE, TemplateError

    _config, sb = _dr_client(local, what="`campfire dr deposit preview`")
    directory = directory or f"{tag}-zenodo-preview"
    try:
        out = preview_record(sb, tag, directory, sandbox=True if sandbox else None, community=community)
    except (DepositError, TemplateError) as e:
        click.echo(f"✗ {e}")
        sys.exit(1)
    except Exception as e:  # noqa: BLE001
        click.echo(f"✗ {getattr(e, 'message', None) or e}")
        sys.exit(1)
    d = out['directory']
    if out['kept_edits']:
        click.echo(f"{tag}: {d}/ keeps your edits; {PREVIEW_FILE} shows them.")
    else:
        click.echo(f"{tag}: the {'approved' if out['saved'] else 'proposed'} Zenodo record is in {d}/ "
                   f"(open {PREVIEW_FILE}).")
    if out['doi'] == PLACEHOLDER_DOI:
        click.echo("  The DOI is a placeholder until `campfire dr publish` reserves it.")


@dr_deposit_group.command(name="update")
@click.argument("tag")
@click.option("--dir", "directory", default=None, type=click.Path(file_okay=False),
              help="Folder of the record (default: ./<tag>-zenodo)")
@click.option("--sandbox", is_flag=True, help="The record is on sandbox.zenodo.org")
@click.option("--community", default="campfire", show_default=True, help="Zenodo community of the record")
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321)")
def dr_deposit_update(tag, directory, sandbox, community, yes, local):
    """Edit the metadata of TAG's published Zenodo record.

    The first run writes the record as saved to the folder (description.md,
    record.json); edit it and run again: the description, title, creators
    and keywords are sent to the published record and saved with the
    release. Its files and DOI do not change. An edit that stopped half way
    is finished by running again. The token is read from
    CAMPFIRE_ZENODO_TOKEN. Admin only.
    """
    from pathlib import Path

    from .dr_deposit import DepositError, fetch_deposit, update_record
    from .dr_record import matches, read_state
    from .zenodo import Zenodo, ZenodoConfigError, ZenodoError

    _config, sb = _dr_client(local, what="`campfire dr deposit update`")
    try:
        zenodo = Zenodo.from_env(sandbox=True if sandbox else None)
    except ZenodoConfigError as e:
        click.echo(f"✗ {e}")
        sys.exit(2)
    directory = directory or f"{tag}-zenodo"
    d = fetch_deposit(sb, tag) or {}
    if (not yes and matches(read_state(Path(directory)), tag=tag, doi=d.get('doi'))
            and not click.confirm(f"Send the record in {directory}/ to the published record of {tag}?",
                                  default=False)):
        click.echo("Aborted.")
        sys.exit(1)
    try:
        out = update_record(sb, zenodo, tag, directory, community=community, log=click.echo)
    except (DepositError, ZenodoError) as e:
        click.echo(f"✗ {e}")
        sys.exit(1)
    except Exception as e:  # noqa: BLE001
        click.echo(f"✗ {getattr(e, 'message', None) or e}")
        click.echo("  Running the command again finishes the edit.")
        sys.exit(1)
    if out.get('written'):
        click.echo(f"{tag}: the record is in {out['written']}/ (description.md, record.json, preview.html). "
                   f"Edit it, then run this again to send it.")
    elif out.get('unchanged'):
        click.echo(f"{tag}: {out['directory']}/ holds the record as it is; nothing to send.")
    else:
        click.echo(f"{tag}: the published record's metadata is updated and saved.")


@dr_deposit_group.command(name="discard")
@click.argument("tag")
@click.option("--sandbox", is_flag=True, help="The record is on sandbox.zenodo.org")
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321)")
def dr_deposit_discard(tag, sandbox, yes, local):
    """Give up the unpublished DOI record of TAG, and its reserved DOI.

    For a draft that was deleted on Zenodo, or a rehearsal to be followed by
    the real deposit. Refused once the record is published (a published
    record is never deleted), also when Zenodo says it is published and this
    database does not know yet: `campfire dr publish` goes on from it. The
    draft on Zenodo is deleted first; needs CAMPFIRE_ZENODO_TOKEN. Admin only.
    """
    from .dr_deposit import discard, fetch_deposit
    from .zenodo import Zenodo, ZenodoConfigError

    _config, sb = _dr_client(local, what="`campfire dr deposit discard`")
    d = fetch_deposit(sb, tag)
    if d is None:
        click.echo(f"{tag}: no publish record")
        return
    zenodo = None
    if d.get('provider') == 'zenodo' and d.get('deposition_id'):
        try:
            zenodo = Zenodo.from_env(sandbox=bool(d.get('sandbox')) or sandbox)
        except ZenodoConfigError as e:      # its state on Zenodo is checked before it is given up
            click.echo(f"✗ {e}")
            sys.exit(2)
    if not yes and not click.confirm(f"Give up the DOI record of {tag} ({d.get('doi') or 'no DOI yet'})?", default=False):
        click.echo("Aborted.")
        sys.exit(1)
    try:
        out = discard(sb, tag, zenodo=zenodo)
    except Exception as e:  # noqa: BLE001
        click.echo(f"✗ {getattr(e, 'message', None) or e}")
        sys.exit(1)
    click.echo(f"{tag}: publish record dropped" + (', draft deleted on Zenodo' if out.get('draft_discarded') else ''))


@dr_deposit_group.command(name="umbrella")
@click.option("--sandbox", is_flag=True, help="On sandbox.zenodo.org (a rehearsal)")
@click.option("--community", default="campfire", show_default=True, help="Zenodo community of the record")
@click.option("--authors", "path", default=None, type=click.Path(dir_okay=False, exists=True),
              help='JSON file of its creators: [{"name": ..., "orcid": ..., "affiliation": ...}, ...]')
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321)")
def dr_deposit_umbrella(sandbox, community, path, yes, local):
    """Make the record every release is part of ("CAMPFIRE data releases").

    Once per site. Each release's record then names it (isPartOf). A record
    already made is shown as it is. The token is read from
    CAMPFIRE_ZENODO_TOKEN. Admin only.
    """
    import json as _json

    from .dr_deposit import DepositError, create_umbrella
    from .zenodo import Zenodo, ZenodoConfigError, ZenodoError, is_rehearsal_doi

    _config, sb = _dr_client(local, what="`campfire dr deposit umbrella`")
    try:
        zenodo = Zenodo.from_env(sandbox=True if sandbox else None)
    except ZenodoConfigError as e:
        click.echo(f"✗ {e}")
        sys.exit(2)
    authors = None
    if path:
        try:
            authors = _json.loads(open(path, encoding='utf-8').read())
        except ValueError as e:
            click.echo(f"✗ {path} is not JSON: {e}")
            sys.exit(2)
    where = 'the Zenodo sandbox (a rehearsal)' if zenodo.sandbox else 'Zenodo'
    if not yes and not click.confirm(f"Make the umbrella record on {where}? A published record is permanent.",
                                     default=False):
        click.echo("Aborted.")
        sys.exit(1)
    try:
        series = create_umbrella(sb, zenodo, community=community, authors=authors, log=click.echo)
    except (DepositError, ZenodoError) as e:
        click.echo(f"✗ {e}")
        click.echo("  Running the command again goes on with the same draft.")
        sys.exit(1)
    doi = series.get('concept_doi')
    click.echo(f"umbrella record: {doi}" + (' (rehearsal, not registered)' if is_rehearsal_doi(doi) else ''))


@dr_group.command(name="withdraw")
@click.argument("tag")
@click.option("--reason", required=True, help="Why (shown on the release's page and its DOI record)")
@click.option("--affects", default=None, help="What is affected (shown on the release's page; \"\" takes it off)")
@click.option("--replaced-by", "replaced_by", default=None, metavar="TAG",
              help="The release that replaces it (else the page names the next one of its collection; \"\" takes it off)")
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt")
@click.option("--json", "as_json", is_flag=True, help="Print the release row as JSON")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321)")
def dr_withdraw(tag, reason, affects, replaced_by, yes, as_json, local):
    """Withdraw a published release: readers see why, not the release.

    Its page says it was withdrawn, why, what is affected and what replaces
    it; its data, downloads and browser are no longer shown. Rows and
    archive objects stay (a published release is never deleted);
    `dr publish TAG` makes it visible again. Its published DOI record is
    marked withdrawn (title and notice; never deleted), which needs
    CAMPFIRE_ZENODO_TOKEN. Run again on a withdrawn release, it finishes the
    marking, and the reason (with --affects / --replaced-by when given)
    replaces what was said. Admin only.
    """
    import json as _json

    from .dr import fetch_release, format_release, withdraw_release

    say = (lambda m: click.echo(m, err=True)) if as_json else click.echo
    config, sb = _dr_client(local, what="`campfire dr withdraw`")
    before = fetch_release(sb, tag)
    if before is None:
        say(f"✗ No release {tag}.")
        sys.exit(1)
    if before.get('state') != 'withdrawn' and not yes and not click.confirm(
            f"Withdraw {tag}? Readers lose access until it is published again.", default=False, err=as_json):
        say("Aborted.")
        sys.exit(1)
    try:
        row = withdraw_release(sb, tag, reason, affects=affects, replaced_by=replaced_by)
    except Exception as e:  # noqa: BLE001
        say(f"✗ Could not withdraw {tag}: {getattr(e, 'message', None) or e}")
        sys.exit(1)
    click.echo(_json.dumps(row, indent=2, sort_keys=True, default=str) if as_json else format_release(row))
    # the record is sent again whenever what it states is not the release's (a corrected reason,
    # a replacement since published), on this run or any later one
    _dr_sync_withdrawal_mark(sb, tag, say=say, local=local)


def _dr_sync_withdrawal_mark(sb, tag, *, say, local: bool = False) -> None:
    """Make the release's published DOI record say whether it is withdrawn
    (``dr_deposit.mark_withdrawal``), when it does not, or says it with a
    reason or replacement that is no longer the release's
    (``withdrawal_pending``). Without the token, or when Zenodo fails, the
    command ends saying the record is not marked yet and that
    ``campfire dr deposit sync TAG`` finishes it: a command that takes no
    reason and changes nothing of the release, so it is safe to run as
    printed, whatever state the release is in by then."""
    command = f"campfire dr deposit sync {tag}{' --local' if local else ''}"
    from .dr_deposit import DepositError, fetch_deposit, mark_withdrawal, withdrawal_pending
    from .zenodo import Zenodo, ZenodoConfigError, ZenodoError

    d = fetch_deposit(sb, tag) or {}
    if d.get('provider') != 'zenodo' or not d.get('record_published_at'):
        return
    row = (sb.table('dr_releases').select('tag,state').eq('tag', tag).limit(1).execute().data or [{}])[0]
    withdrawn = row.get('state') == 'withdrawn'
    if withdrawal_pending(sb, {**row, 'tag': tag}, d) is None:
        return
    what = 'marked withdrawn' if withdrawn else 'freed of its withdrawal marking'
    where = 'sandbox.zenodo.org' if d.get('sandbox') else 'zenodo.org'
    try:
        zenodo = Zenodo.from_env(sandbox=bool(d.get('sandbox')))
    except ZenodoConfigError:
        say(f"  Its DOI record ({d.get('doi')}, {where}) is not {what} yet: set CAMPFIRE_ZENODO_TOKEN and run "
            f"`{command}`.")
        sys.exit(1)
    try:
        out = mark_withdrawal(sb, zenodo, tag, log=say)
    except (DepositError, ZenodoError) as e:
        say(f"✗ Its DOI record ({d.get('doi')}) is not {what} yet: {e}\n  `{command}` finishes it.")
        sys.exit(1)
    except Exception as e:  # noqa: BLE001
        say(f"✗ Its DOI record ({d.get('doi')}) is not {what} yet: {getattr(e, 'message', None) or e}\n"
            f"  `{command}` finishes it.")
        sys.exit(1)
    if out.get('marked'):
        say(f"  Its DOI record ({d.get('doi')}) is marked withdrawn.")
    elif out.get('unmarked'):
        say(f"  Its DOI record ({d.get('doi')}) no longer says it is withdrawn.")


@dr_group.group(name="erratum")
def dr_erratum_group():
    """Dated errata of a release, shown on its page (not part of its data)."""


@dr_erratum_group.command(name="add")
@click.argument("tag")
@click.argument("text")
@click.option("--date", "dated", default=None, metavar="YYYY-MM-DD", help="The erratum's date (default: today, UTC)")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321)")
def dr_erratum_add(tag, text, dated, local):
    """Add an erratum to a published, retired or withdrawn release. Admin only."""
    from datetime import date as _date

    from .dr import add_erratum

    if dated is not None:
        try:
            dated = _date.fromisoformat(dated).isoformat()
        except ValueError:
            click.echo(f"✗ --date {dated} is not a date (YYYY-MM-DD).")
            sys.exit(2)
    _config, sb = _dr_client(local, what="`campfire dr erratum add`")
    try:
        row = add_erratum(sb, tag, text, dated=dated)
    except Exception as e:  # noqa: BLE001
        click.echo(f"✗ Could not add the erratum: {getattr(e, 'message', None) or e}")
        sys.exit(1)
    click.echo(f"{tag}: erratum {row.get('id')} ({row.get('dated')}) added.")


@dr_erratum_group.command(name="list")
@click.argument("tag")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321)")
def dr_erratum_list(tag, local):
    """The errata of a release, newest first, with their ids. Admin only."""
    from .dr import list_errata

    _config, sb = _dr_client(local, what="`campfire dr erratum list`")
    rows = list_errata(sb, tag)
    if not rows:
        click.echo(f"{tag}: no errata")
        return
    for r in rows:
        click.echo(f"  {r.get('id'):>5}  {r.get('dated')}  {r.get('body')}")


@dr_erratum_group.command(name="remove")
@click.argument("erratum_id", metavar="ID", type=int)
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321)")
def dr_erratum_remove(erratum_id, yes, local):
    """Remove an erratum by its id (`dr erratum list` shows them). Admin only."""
    from .dr import remove_erratum

    _config, sb = _dr_client(local, what="`campfire dr erratum remove`")
    if not yes and not click.confirm(f"Remove erratum {erratum_id}?", default=False):
        click.echo("Aborted.")
        sys.exit(1)
    try:
        row = remove_erratum(sb, erratum_id)
    except Exception as e:  # noqa: BLE001
        click.echo(f"✗ Could not remove erratum {erratum_id}: {getattr(e, 'message', None) or e}")
        sys.exit(1)
    click.echo(f"{row.get('tag')}: erratum {erratum_id} removed.")


@dr_group.command(name="retire")
@click.argument("tag")
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt")
@click.option("--keep-archive", is_flag=True,
              help="Retire without deleting the files now (`campfire dr retire TAG` again, or `campfire archive gc`, deletes them)")
@click.option("--local", is_flag=True, help="Against local Supabase; the files are left alone (the bucket is the shared one)")
def dr_retire(tag, yes, keep_archive, local):
    """Retire a published imaging field release: keep the record, delete the files.

    The release stays listed with its notes, the list of files it contained,
    its preview images, mosaic manifests and alignment catalog. Its mosaics
    and exposure maps are deleted from the archive, except files a later
    release still holds. This cannot be undone. It differs from `dr withdraw`,
    which hides a release because something is wrong with it and keeps every
    file. Deleting needs OSN credentials (CAMPFIRE_S3_OSN_* or [r2_osn] in
    deploy.toml). A run interrupted part-way is finished by running it again.
    A release is retired once it is a year old or two newer versions of its
    field are published: before that, the command says so and asks (--yes
    goes on without asking). Admin only.
    """
    from .archive import CollectError, collect
    from .dr import (fetch_release, format_release, release_label, retire_archive_plan, retire_facts,
                     retire_guideline_unmet, retire_release)
    from .sync import format_size

    config, sb = _dr_client(local, what="`campfire dr retire`")
    if local and not keep_archive:
        click.echo("  --local: the archived files are left alone (the bucket is the shared one)")
        keep_archive = True
    row = fetch_release(sb, tag, totals=True)
    if row is None:
        click.echo(f"✗ No release {tag}.")
        sys.exit(1)
    if row.get('scope') != 'imaging':
        click.echo(f"✗ {tag} is not an imaging field release; only a field release is retired.")
        sys.exit(1)
    if row.get('state') not in ('published', 'retired'):
        click.echo(f"✗ {tag} is {row.get('state')}; only a published release is retired "
                   f"(`campfire dr purge {tag}` removes an unpublished one).")
        sys.exit(1)
    s3 = bucket = None
    if not keep_archive:
        # resolved BEFORE the release is retired, so a missing credential stops
        # the run with nothing changed
        s3, bucket = _dr_osn_s3(config)
        if s3 is None:
            click.echo(f"✗ Deleting the files of {tag} needs OSN credentials ({bucket}); "
                       f"pass --keep-archive to retire it and delete them later.")
            sys.exit(2)
    resuming = row.get('state') == 'retired'
    if not resuming:
        try:
            unmet = retire_guideline_unmet(retire_facts(sb, tag))
        except Exception as e:  # noqa: BLE001
            msg = str(getattr(e, 'message', None) or e)
            if getattr(e, 'code', None) == 'PGRST202' or 'dr_retire_facts' in msg and 'not find' in msg.lower():
                unmet = None      # a server from before the facts: no guideline to state
            else:                 # said, never skipped in silence: what follows cannot be undone
                unmet = f"The retirement guideline could not be checked ({msg[:160]})."
        if unmet:
            click.echo(f"  {unmet}")
        if not yes:
            click.confirm(f"Retire {release_label(row)}{' all the same' if unmet else ''}? Its mosaics and exposure "
                          f"maps are deleted for good; the release stays listed.", abort=True)
        try:
            row = retire_release(sb, tag)
        except Exception as e:  # noqa: BLE001 - one line, not a traceback
            click.echo(f"✗ Could not retire {tag}: {getattr(e, 'message', None) or e}")
            sys.exit(1)
    click.echo(format_release(row))
    if keep_archive:
        click.echo(f"  The files are still archived; `campfire dr retire {tag}` deletes them.")
        return
    try:
        plan = retire_archive_plan(sb, tag)
    except Exception as e:  # noqa: BLE001
        click.echo(f"✗ {tag} is retired, but its files could not be listed: {getattr(e, 'message', None) or e}\n"
                   f"  Run `campfire dr retire {tag}` again.")
        sys.exit(1)
    if not plan:
        click.echo("  No archived file left to delete.")
        return
    size = sum(int(r.get('stored_size_bytes') or r.get('size_bytes') or 0) for r in plan)
    click.echo(f"  Deleting {len(plan):,} archived file(s) ({format_size(size)}) …")
    try:
        totals = collect(sb, s3, bucket, plan, log=click.echo)
    except CollectError as e:
        click.echo(f"✗ Deleting the files of {tag} stopped: {e}\n  Run `campfire dr retire {tag}` again.")
        sys.exit(1)
    except Exception as e:  # noqa: BLE001
        click.echo(f"✗ Could not finish deleting the files of {tag}: {getattr(e, 'message', None) or e}\n"
                   f"  Run `campfire dr retire {tag}` again.")
        sys.exit(1)
    click.echo(f"  Deleted {int(totals.get('collected') or 0):,} file(s).")


@dr_group.command(name="diff")
@click.argument("tag")
@click.argument("against", required=False, default="live", type=click.Choice(["live"]))
@click.option("--limit", type=int, default=20, show_default=True, help="Samples per kind")
@click.option("--json", "as_json", is_flag=True, help="Print the diff as JSON")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321)")
def dr_diff(tag, against, limit, as_json, local):
    """What changed in live since TAG was frozen (P4d).

    Spectra whose science changed, left the published set or are new;
    objects renamed, re-redshifted, re-graded or deactivated; review
    contradictions raised or cleared since the freeze. Admin only.
    """
    import json as _json

    from .dr import fetch_diff, format_diff

    config, sb = _dr_client(local, what="`campfire dr diff`")
    try:
        diff = fetch_diff(sb, tag, limit=limit)
    except Exception as e:  # noqa: BLE001
        click.echo(f"✗ Could not diff {tag}: {getattr(e, 'message', None) or e}", err=as_json)
        sys.exit(1)
    click.echo(_json.dumps(diff, indent=2, sort_keys=True, default=str) if as_json else format_diff(diff))


@dr_group.group(name="page")
def dr_page_group():
    """The release page document: markdown and figures shown on /releases/TAG.

    Authored before publication from a directory holding README.md and its
    figures (produced by the scripts under scripts/dr/); frozen with the
    release once it is published.
    """


@dr_page_group.command(name="push")
@click.argument("tag")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.option("--dry-run", is_flag=True, help="List what would be uploaded and set; write nothing")
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON")
@click.option("--local", is_flag=True,
              help="Against local Supabase (127.0.0.1:54321, or CAMPFIRE_LOCAL_SUPABASE_URL); the bucket stays the shared one")
def dr_page_push(tag, directory, dry_run, as_json, local):
    """Upload DIRECTORY's files under dr/TAG/page/<sha16>/ and set TAG's page.

    DIRECTORY must hold README.md (the page markdown); every other regular
    file is a figure (no subdirectories; at most 50 files of 25 MB). Needs
    OSN credentials (CAMPFIRE_S3_OSN_* or [r2_osn] in deploy.toml) and
    `campfire login` as an admin. A docs/ subdirectory holds the documentation
    pages the release keeps as its own copy (docs/<name>.md), replaced as a
    set. The page and the docs stay editable after publication; only a
    withdrawn release refuses. Keys are
    content-addressed (the first 16 hex of each file's sha256), never
    overwritten: a file already there with the same bytes is reused, a
    different one fails the push; the keys the database retires are
    deleted after the page is set. --local is refused without --dry-run:
    the local database redirects Supabase only, the bucket is the shared one.
    """
    import json as _json

    from .dr_page import PageError, check_editable, push_page

    say = (lambda m: click.echo(m, err=True)) if as_json else click.echo
    if local and not dry_run:
        say("✗ --local refused without --dry-run (the bucket is the shared one)")
        sys.exit(2)
    config, sb = _dr_client(local, what="`campfire dr page push`")
    s3 = bucket = None
    try:
        # the release first: the operator sees the real reason before the
        # credentials check (review on P6b-3)
        check_editable(sb, tag)
        if not dry_run:
            s3, bucket = _dr_osn_s3(config)
            if s3 is None:
                say(f"✗ `campfire dr page push` needs OSN credentials for the data bucket ({bucket}).")
                sys.exit(2)
        result = push_page(sb, s3, bucket, tag, directory, dry_run=dry_run, log=say)
    except PageError as e:
        say(f"✗ {e}")
        sys.exit(2)
    except Exception as e:  # noqa: BLE001 - one line, not a traceback
        say(f"✗ {getattr(e, 'message', None) or e}")
        sys.exit(1)
    if as_json:
        click.echo(_json.dumps(result, indent=2, sort_keys=True, default=str))
    elif dry_run:
        click.echo("Dry run: nothing uploaded or set.")
    else:
        ups = result.get('uploads') or {}
        summary = ', '.join(f"{n} {k}" for k in ('uploaded', 'reused')
                            if (n := sum(1 for v in ups.values() if v == k)))
        click.echo(f"Set the page of {tag}: {result.get('markdown_bytes', 0):,} bytes of markdown, "
                   f"{result.get('assets', 0)} asset(s)" + (f" ({summary})" if summary else ''))
        if result.get('deleted'):
            click.echo(f"  deleted {len(result['deleted'])} retired file(s) under dr/{tag}/page/")
    # the bundle carries the page and the docs: keep it in step
    if not dry_run and s3 is not None:
        _release_bundle_step(sb, s3, bucket, tag, say=say)


@dr_page_group.command(name="show")
@click.argument("tag")
@click.option("--json", "as_json", is_flag=True, help="Print the page as JSON")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321, or CAMPFIRE_LOCAL_SUPABASE_URL)")
def dr_page_show(tag, as_json, local):
    """Print TAG's page markdown and its registered figures."""
    import json as _json

    from .dr_page import fetch_page, format_page

    config, sb = _dr_client(local, what="`campfire dr page show`")
    page = fetch_page(sb, tag)
    if page is None:
        click.echo(f"✗ no release {tag} (or not visible to this account)")
        sys.exit(1)
    if as_json:
        click.echo(_json.dumps(page, indent=2, sort_keys=True, default=str))
    else:
        click.echo(format_page(page))


@dr_group.command(name="refs")
@click.option("--obs", required=True, metavar="OBS", help="Observation name")
@click.option("--json", "as_json", is_flag=True, help="Print the references as JSON")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321)")
def dr_refs(obs, as_json, local):
    """Which releases froze spectra of OBS, and whether they block a removal (P4d).

    `deploy remove` runs the same check and refuses while any release
    blocks; check it by hand before the manual grating-delete procedure.
    """
    import json as _json

    from .dr import format_references, observation_references

    config, sb = _dr_client(local, what="`campfire dr refs`")
    try:
        refs = observation_references(sb, obs)
    except Exception as e:  # noqa: BLE001
        click.echo(f"✗ Could not read references: {getattr(e, 'message', None) or e}", err=as_json)
        sys.exit(1)
    click.echo(_json.dumps(refs, indent=2, sort_keys=True, default=str) if as_json else format_references(obs, refs))
    if any(r.get('blocks') for r in refs):
        sys.exit(1)


# ---------------------------------------------------------------------------
# Archive (admin)
# ---------------------------------------------------------------------------


@cli.group(name="archive")
def archive_group():
    """Content-addressed archive tooling (admin): retention."""


@archive_group.command(name="gc")
@click.option("--dry-run", is_flag=True, help="List the collectable objects; change nothing")
@click.option("--yes", is_flag=True, help="Collect without the confirmation prompt")
@click.option("--limit", type=int, default=None,
              help="List at most N candidate rows (the totals, and a collection, always cover every candidate)")
@click.option("--json", "as_json", is_flag=True, help="Print the report as JSON")
@click.option("--local", is_flag=True, help="Against local Supabase (127.0.0.1:54321); lists only, the bucket is the shared one")
def archive_gc(dry_run, yes, limit, as_json, local):
    """Collect the archive objects no data release references.

    The archive holds exactly the files releases reference; what no release's
    manifest names (a purged release's leftovers, a copy retained for a member
    later purged) is collectable, whatever its type and age. Collection
    deletes the bytes and marks the registry rows collected (hash, size and
    date kept). Without --dry-run the candidates are listed and, after a
    confirmation (--yes skips it), collected; that needs OSN credentials
    (CAMPFIRE_S3_OSN_* or [r2_osn] in deploy.toml). Admin-only: a non-admin's
    RLS view of the registry holds no archive rows.
    """
    import json as _json

    from .archive import CollectError, collect, format_gc_report, gc_candidates, gc_report

    try:
        from campfire.deploy.cli import _gate_admin
        from campfire.deploy.config import load_config
        from campfire.deploy.supabase import get_supabase_client
    except ImportError:
        click.echo("✗ `campfire archive` needs the deploy extra: pip install 'campfire-jwst[deploy]'")
        sys.exit(2)
    if local and not dry_run:
        click.echo("  --local: listing only (the bucket is the shared one)")
        dry_run = True
    config = load_config(None, local=local)
    # Admin gate through the same client the listing uses: under RLS a
    # non-admin sees only status = 'active' rows, so the archive query would
    # succeed with nothing and read as "no candidates". Skipped for
    # service-role / --local clients (no auth.uid()), like every deploy verb.
    _gate_admin(config, what="`campfire archive gc`")
    s3 = bucket = None
    if not dry_run:
        # resolved BEFORE anything is listed or confirmed
        s3, bucket = _dr_osn_s3(config)
        if s3 is None:
            click.echo(f"✗ Collecting needs OSN credentials ({bucket}); pass --dry-run to list only.")
            sys.exit(2)
    try:
        sb = get_supabase_client(config)
        rows = gc_candidates(sb)
    except Exception as e:  # noqa: BLE001 - one line, not a traceback
        msg = getattr(e, "message", None) or str(e)
        click.echo(f"✗ Could not list archive rows: {msg}")
        sys.exit(1)
    report = gc_report(rows, max_rows=limit, dry_run=dry_run)
    if as_json and dry_run:
        click.echo(_json.dumps(report, indent=2, sort_keys=True))
    else:
        click.echo(format_gc_report(report, max_rows=limit if limit is not None else 20))
    if dry_run or not rows:
        return
    if not yes:
        click.confirm(f"Delete these {len(rows):,} archive object(s) and mark their rows collected?", abort=True)
    try:
        totals = collect(sb, s3, bucket, rows, log=click.echo)
    except CollectError as e:
        click.echo(f"✗ Collection stopped: {e}\n  Rows whose bytes went are reported by `campfire verify --cloud`; run again.")
        sys.exit(1)
    except Exception as e:  # noqa: BLE001
        msg = getattr(e, "message", None) or str(e)
        click.echo(f"✗ Could not mark the rows collected: {msg}\n  Run again (a missing object deletes cleanly).")
        sys.exit(1)
    if as_json:
        click.echo(_json.dumps({**report, 'dry_run': False, 'result': totals}, indent=2, sort_keys=True))


def main():
    """Entry point for the CLI."""
    _register_deploy_group()
    _register_fitsgl_group()
    cli()


if __name__ == "__main__":
    main()
