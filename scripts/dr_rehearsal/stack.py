"""LOCAL ONLY: find the local Supabase stack and refuse anything else.

The rehearsal (rehearse.py) rewrites release states and file hashes with
triggers disabled and fills a bucket with synthetic bytes. It must never reach
a real database, so everything here comes from the local stack's own status
(`supabase status --env`) and :func:`require_local` refuses a host that is not
this machine. Nothing is read from the shell's CAMPFIRE_* / SUPABASE_*
variables, which on a deploy machine point at production.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

REPO = Path(__file__).resolve().parents[2]
BUCKET = 'data'
LOCAL_HOSTS = {'127.0.0.1', 'localhost', '::1'}
# Where the native stack keeps its own Postgres client (supabase start --runtime native).
NATIVE_PSQL = '~/.supabase/cache/stack/slim-services/postgres/*/*/bin/psql'
STATUS_COMMANDS = (['supabase', 'status', '--env'], ['npx', '-y', 'supabase@2.120.0', 'status', '--env'])
REQUIRED = ('API_URL', 'DB_URL', 'ANON_KEY', 'SERVICE_ROLE_KEY', 'STORAGE_S3_URL',
            'S3_PROTOCOL_ACCESS_KEY_ID', 'S3_PROTOCOL_ACCESS_KEY_SECRET')


class StackError(RuntimeError):
    """The local stack is not usable for a rehearsal; the message says why."""


@dataclass(frozen=True)
class Stack:
    api_url: str
    db_url: str
    anon_key: str
    service_role_key: str
    s3_url: str
    s3_key_id: str
    s3_secret: str
    s3_region: str = 'local'

    def __repr__(self) -> str:      # never show a key, even in a traceback
        return f"Stack(api_url={self.api_url!r}, db={urlparse(self.db_url).hostname}:{urlparse(self.db_url).port})"


def parse_status(text: str) -> dict[str, str]:
    """The variables of `supabase status --env`: one JSON object on a line, or
    KEY=VALUE lines (quoted or not), whichever the CLI version prints. Other
    lines (update notices) are ignored."""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('{') and line.endswith('}'):
            try:
                return {str(k): str(v) for k, v in json.loads(line).items()}
            except json.JSONDecodeError:
                pass
    out = {}
    for line in text.splitlines():
        key, sep, value = line.strip().partition('=')
        if sep and key.isidentifier() and key.isupper():
            out[key] = value.strip().strip('"').strip("'")
    return out


def require_local(url: str, what: str) -> None:
    """Refuse *url* unless its host is this machine."""
    host = urlparse(url).hostname
    if host not in LOCAL_HOSTS:
        raise StackError(f"refusing to run: the {what} is at {host!r}, not this machine. "
                         "The rehearsal rewrites release rows with triggers disabled; it only runs on the local stack.")


def stack_from(variables: dict[str, str]) -> Stack:
    missing = [k for k in REQUIRED if not variables.get(k)]
    if missing:
        raise StackError(f"`supabase status --env` did not give {', '.join(missing)}; is the stack running "
                         "(`supabase start --runtime native`)?")
    for key, what in (('DB_URL', 'database'), ('API_URL', 'API'), ('STORAGE_S3_URL', 'object store')):
        require_local(variables[key], what)
    return Stack(api_url=variables['API_URL'].rstrip('/'), db_url=variables['DB_URL'], anon_key=variables['ANON_KEY'],
                 service_role_key=variables['SERVICE_ROLE_KEY'], s3_url=variables['STORAGE_S3_URL'],
                 s3_key_id=variables['S3_PROTOCOL_ACCESS_KEY_ID'], s3_secret=variables['S3_PROTOCOL_ACCESS_KEY_SECRET'],
                 s3_region=variables.get('S3_PROTOCOL_REGION') or 'local')


def discover() -> Stack:
    """The local stack of this checkout, from the Supabase CLI."""
    last = ''
    for command in STATUS_COMMANDS:
        if shutil.which(command[0]) is None:
            continue
        done = subprocess.run(command, cwd=REPO, capture_output=True, text=True)
        variables = parse_status(done.stdout)
        # Another CLI version may not read the stack's state and print an error
        # object instead: try the next command (the pinned one).
        if variables.get('API_URL'):
            return stack_from(variables)
        if variables.get('error'):
            last = str(variables['error'])[:200]
            continue
        last = (done.stderr or done.stdout).strip().splitlines()[-1:] and (done.stderr or done.stdout).strip().splitlines()[-1]
    raise StackError(f"could not read the local stack's status ({last or 'no supabase CLI on PATH'}); "
                     "start it with `supabase start --runtime native`.")


def find_psql() -> str:
    found = shutil.which('psql')
    if found:
        return found
    native = sorted(glob.glob(os.path.expanduser(NATIVE_PSQL)))
    if native:
        return native[-1]
    raise StackError(f"psql is not on PATH. The native stack ships one under {NATIVE_PSQL}: add that bin directory to PATH.")


def outside_repo(path: str | os.PathLike) -> Path:
    """*path* resolved, refused when it lies inside the repository: the file
    written there holds the local stack's keys and must never be committed."""
    resolved = Path(path).expanduser().resolve()
    if resolved == REPO or REPO in resolved.parents:
        raise StackError(f"refusing to write {resolved}: it is inside the repository. Choose a path outside it.")
    return resolved
