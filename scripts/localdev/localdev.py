#!/usr/bin/env python
"""LOCAL ONLY: a local CAMPFIRE stack for the portal and for test deploys.

    python scripts/localdev/localdev.py up [--reset] [--port 54380]
    python scripts/localdev/localdev.py env          # export lines for the campfire CLI
    python scripts/localdev/localdev.py status
    python scripts/localdev/localdev.py down [--stop-db]

`up` starts the local Supabase stack (`supabase start --runtime native`) if it
is not running (with `--reset`, reloads the seed), makes the local buckets,
starts the store proxy (proxy.py) and writes `web/.env.development.local`,
which `npm run dev` reads ahead of `web/.env.local`. Every database and storage
setting in it points at this machine; reads of files the local bucket does not
hold fall through to production's data bucket, read-only, so the seed renders
with real files.

`env` prints what the campfire CLI needs to deploy into the same stack:
`eval "$(python scripts/localdev/localdev.py env)"`, then `campfire deploy ...`
writes rows to the local database and files to the local bucket. With
CAMPFIRE_DEPLOY_MODE=local the client refuses any storage endpoint that is not
on this machine (campfire/deploy/config.py), whatever else the shell exports.

The production read key comes from the deploy config (`CAMPFIRE_S3_OSN_*` or
`[r2_osn]` in $CAMPFIRE_ROOT/config/deploy.toml), and only the proxy process
holds it. Without one, misses are plain 404s.

State (proxy pid and log, the CLI env file) lives in `.localdev/` at the
repository root (gitignored). `down` stops the proxy and removes the web env
file, so `npm run dev` goes back to `web/.env.local`.
"""
from __future__ import annotations

import argparse
import os
import secrets
import shlex
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / 'scripts' / 'dr_rehearsal'))

import stack as stack_mod  # noqa: E402
from stack import StackError  # noqa: E402

STATE = REPO / '.localdev'
WEB_ENV = REPO / 'web' / '.env.development.local'
CLI_ENV = STATE / 'cli.env'
PIDFILE = STATE / 'proxy.pid'
LOG = STATE / 'proxy.log'
DEFAULT_PORT = 54380
BUCKETS = ('data', 'tiles')
SUPABASE = ['npx', '-y', 'supabase@2.120.0']
# The JWT secret every local Supabase stack signs with (the CLI's documented default).
LOCAL_JWT_SECRET = 'super-secret-jwt-token-with-at-least-32-characters-long'
WEB_ENV_HEADER = ('# LOCAL ONLY, written by scripts/localdev/localdev.py up and removed by `down`.\n'
                  '# Every database and storage setting points at this machine. Never commit.\n')


# -- the stack ----------------------------------------------------------------

def ensure_stack(reset: bool):
    try:
        stack = stack_mod.discover()
    except StackError:
        print('starting the local Supabase stack (native runtime)...', flush=True)
        subprocess.run(SUPABASE + ['start', '--runtime', 'native'], cwd=REPO, check=True,
                       stdout=subprocess.DEVNULL)
        stack = stack_mod.discover()
    # --reset even after a start: a restarted stack keeps its old database
    if reset:
        print('reloading the seed (db reset)...', flush=True)
        subprocess.run(SUPABASE + ['db', 'reset', '--yes'], cwd=REPO, check=True, stdout=subprocess.DEVNULL)
    return stack


def ensure_buckets(stack) -> None:
    sys.path.insert(0, str(HERE))
    from proxy import s3_client
    s3 = s3_client(stack.s3_url, stack.s3_key_id, stack.s3_secret, stack.s3_region)
    for bucket in BUCKETS:
        try:
            s3.head_bucket(Bucket=bucket)
        except Exception:  # noqa: BLE001
            s3.create_bucket(Bucket=bucket)


def production_read_key() -> dict | None:
    """Production's data bucket (OSN) from the deploy config, for the proxy's fall-through."""
    try:
        from campfire.deploy.backend import resolve_backend
        from campfire.deploy.config import _find_toml, _resolve_storage_sections
        cfg = resolve_backend(_resolve_storage_sections(_find_toml(None)), 'osn')
    except Exception as e:  # noqa: BLE001
        print(f"note: no production read key ({e}); files the seed names will 404", file=sys.stderr)
        return None
    return {'CAMPFIRE_LOCALDEV_PROD_ENDPOINT': cfg.endpoint, 'CAMPFIRE_LOCALDEV_PROD_KEY_ID': cfg.access_key_id,
            'CAMPFIRE_LOCALDEV_PROD_SECRET': cfg.secret_access_key, 'CAMPFIRE_LOCALDEV_PROD_REGION': cfg.region,
            'CAMPFIRE_LOCALDEV_PROD_BUCKET': cfg.bucket}


# -- the proxy ----------------------------------------------------------------

def proxy_pid() -> int | None:
    try:
        pid = int(PIDFILE.read_text())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def stop_proxy() -> None:
    pid = proxy_pid()
    if pid:
        os.kill(pid, signal.SIGTERM)
        for _ in range(50):
            if proxy_pid() is None:
                break
            time.sleep(0.1)
    PIDFILE.unlink(missing_ok=True)


def start_proxy(stack, port: int) -> str:
    stop_proxy()
    env = {k: v for k, v in os.environ.items() if not k.startswith('CAMPFIRE_LOCALDEV_')}
    env |= {'CAMPFIRE_LOCALDEV_STORE_URL': stack.s3_url, 'CAMPFIRE_LOCALDEV_KEY_ID': stack.s3_key_id,
            'CAMPFIRE_LOCALDEV_SECRET': stack.s3_secret, 'CAMPFIRE_LOCALDEV_REGION': stack.s3_region}
    env |= production_read_key() or {}
    with open(LOG, 'ab') as log:
        proc = subprocess.Popen([sys.executable, str(HERE / 'proxy.py'), str(port)], env=env, stdout=log,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    PIDFILE.write_text(str(proc.pid))
    url = f'http://127.0.0.1:{port}/storage/v1/s3'
    for _ in range(100):
        if proc.poll() is not None:
            raise StackError(f"the store proxy exited; see {LOG}")
        try:
            urllib.request.urlopen(urllib.request.Request(url + '/', method='OPTIONS'), timeout=1)
            return url
        except OSError:
            time.sleep(0.1)
    raise StackError(f"the store proxy did not answer on port {port}; see {LOG}")


# -- env files ----------------------------------------------------------------

def web_values(stack, store: str) -> dict[str, str]:
    db = urlsplit(stack.db_url)
    values = {
        'NEXT_PUBLIC_SUPABASE_URL': stack.api_url, 'SUPABASE_URL': stack.api_url,
        'NEXT_PUBLIC_SUPABASE_ANON_KEY': stack.anon_key, 'SUPABASE_SERVICE_ROLE_KEY': stack.service_role_key,
        'SUPABASE_JWT_SECRET': LOCAL_JWT_SECRET, 'JWT_SECRET': secrets.token_hex(24),
        'WORKER_JWT_SECRET': secrets.token_hex(18), 'CRON_SECRET': secrets.token_hex(18),
        'NEXT_PUBLIC_APP_URL': 'http://localhost:3000',
        'SQL_DATABASE_URL': f'postgresql://campfire_reader@{db.hostname}:{db.port}{db.path}',
        # off locally: the delivery Worker, app email, host aliases
        'CDN_FRONT_URL': '', 'RESEND_API_KEY': '', 'ADMIN_NOTIFICATION_EMAIL': '', 'NEXT_PUBLIC_HOST_ALIASES': '',
        'S3_OSN_RW_ACCESS_KEY_ID': stack.s3_key_id, 'S3_OSN_RW_SECRET_ACCESS_KEY': stack.s3_secret,
        'S3_TILES_PUBLIC_URL_BASE': f'{store}/tiles',
    }
    for prefix, bucket in (('S3_OSN_', 'data'), ('S3_TILES_', 'tiles')):
        values |= {f'{prefix}ENDPOINT': store, f'{prefix}REGION': stack.s3_region,
                   f'{prefix}ACCESS_KEY_ID': stack.s3_key_id, f'{prefix}SECRET_ACCESS_KEY': stack.s3_secret,
                   f'{prefix}BUCKET_NAME': bucket, f'{prefix}FORCE_PATH_STYLE': 'true',
                   f'{prefix}ACCOUNT_ID': ''}
    return values


def cli_values(stack, store: str) -> dict[str, str]:
    return {
        'CAMPFIRE_DEPLOY_MODE': 'local',
        'CAMPFIRE_API_URL': 'http://localhost:3000/api/v1',
        'CAMPFIRE_LOCAL_SUPABASE_URL': stack.api_url,
        'CAMPFIRE_LOCAL_SUPABASE_SERVICE_ROLE_KEY': stack.service_role_key,
        'CAMPFIRE_LOCAL_S3_ENDPOINT': store,
        'CAMPFIRE_LOCAL_S3_ACCESS_KEY_ID': stack.s3_key_id,
        'CAMPFIRE_LOCAL_S3_SECRET_ACCESS_KEY': stack.s3_secret,
        'CAMPFIRE_LOCAL_S3_REGION': stack.s3_region,
    }


def write_env(path: Path, values: dict[str, str], *, header: str, export: bool) -> None:
    lead = 'export ' if export else ''
    path.write_text(header + ''.join(f'{lead}{k}={shlex.quote(v) if export else v}\n' for k, v in values.items()))
    path.chmod(0o600)


def shadowed(values: dict[str, str]) -> list[str]:
    """Web settings the shell exports: Next.js lets the process environment beat every env file."""
    return sorted(k for k in values if k in os.environ)


# -- commands -----------------------------------------------------------------

def up(args) -> None:
    STATE.mkdir(exist_ok=True)
    stack = ensure_stack(args.reset)
    ensure_buckets(stack)
    store = start_proxy(stack, args.port)
    web = web_values(stack, store)
    write_env(WEB_ENV, web, header=WEB_ENV_HEADER, export=False)
    write_env(CLI_ENV, cli_values(stack, store), header='# LOCAL ONLY (scripts/localdev). Never commit.\n', export=True)
    print(f"database   {stack.api_url}  (studio: supabase status)")
    print(f"store      {store}  (proxy log: {LOG.relative_to(REPO)})")
    print(f"web env    {WEB_ENV.relative_to(REPO)}  ->  cd web && npm run dev")
    print(f"CLI env    eval \"$(python {Path(__file__).relative_to(REPO)} env)\"  ->  campfire deploy ...")
    print("sign in    admin@campfire.dev / password123 (seed accounts)")
    if bad := shadowed(web):
        print(f"warning: the shell exports {', '.join(bad)}; npm run dev would use those over the local values",
              file=sys.stderr)


def env(args) -> None:
    if not CLI_ENV.exists() or proxy_pid() is None:
        raise StackError('the local stack is not up: run `localdev.py up` first')
    sys.stdout.write(CLI_ENV.read_text())


def status(args) -> None:
    try:
        stack = stack_mod.discover()
        print(f"database   up at {stack.api_url}")
    except StackError as e:
        print(f"database   down ({e})")
    pid = proxy_pid()
    print(f"proxy      {'running, pid ' + str(pid) if pid else 'stopped'}")
    print(f"web env    {'written' if WEB_ENV.exists() else 'absent'} ({WEB_ENV.relative_to(REPO)})")


def down(args) -> None:
    stop_proxy()
    for path in (WEB_ENV, CLI_ENV):
        path.unlink(missing_ok=True)
    if args.stop_db:
        subprocess.run(SUPABASE + ['stop'], cwd=REPO, check=False)
    print('stopped the store proxy and removed the local env files' + (' ; stopped the database' if args.stop_db else ''))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('up')
    p.add_argument('--reset', action='store_true', help='reload the seed (supabase db reset) first')
    p.add_argument('--port', type=int, default=DEFAULT_PORT, help=f'store proxy port (default {DEFAULT_PORT})')
    p.set_defaults(fn=up)
    sub.add_parser('env').set_defaults(fn=env)
    sub.add_parser('status').set_defaults(fn=status)
    p = sub.add_parser('down')
    p.add_argument('--stop-db', action='store_true', help='also stop the local Supabase stack')
    p.set_defaults(fn=down)
    args = parser.parse_args(argv)
    try:
        args.fn(args)
    except StackError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
