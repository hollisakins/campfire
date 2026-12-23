"""One writer at a time on a local index (``campfire.db``), whichever host it is on.

``$CAMPFIRE_ROOT`` is often on a network drive that several hosts share. SQLite
leaves locking to the file system, and a network drive may not show one host
the locks of another: two hosts writing at once then corrupt the index (#575).
Every file system does refuse to create a file that exists, so a writer first
creates ``campfire.db.lock``, saying who it is, and removes it when its
transaction is done.

A writer that was killed leaves the file behind. A live one renews its date
every ``RENEW_S``, so the next writer takes over a file older than ``STALE_S``,
which leaves room for the minute an NFS client may cache a date and for clocks
that differ a little.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from campfire.exceptions import IndexBusy

logger = logging.getLogger(__name__)

RENEW_S = 10.0
STALE_S = 120.0
#: How long a writer waits for another, and after how long it says so.
WAIT_S = 300.0
NOTICE_S = 3.0


@contextmanager
def write_lock(db_path: Path) -> Iterator[None]:
    """Hold the write lock of the index at *db_path*, waiting for its turn."""
    path = Path(f"{db_path}.lock")
    me = _name()
    _acquire(path, me, db_path)
    since = time.time()
    _held.add(path)
    _start_renewing()
    try:
        yield
    finally:
        _held.discard(path)
        if time.time() - since < STALE_S:
            path.unlink(missing_ok=True)
        else:                       # it may have been taken over (a laptop that slept)
            _remove(path, me, if_stale=False)


def _name() -> str:
    """What a lock says: who holds it, and an id of its own."""
    return f"pid {os.getpid()} on {socket.gethostname()}\n{uuid.uuid4().hex}\n"


def _acquire(path: Path, me: str, db_path: Path) -> None:
    start = time.monotonic()
    told, pause = False, 0.01
    while not _create(path, me):
        held = _read(path)
        if held and _stale(held) and _remove(path, held[0], if_stale=True):
            continue
        waited = time.monotonic() - start
        who = (held[0].partition("\n")[0] if held else "") or "another process"
        if waited > WAIT_S:
            raise IndexBusy(f"{who} has been writing the local index {db_path} for over "
                            f"{WAIT_S / 60:.0f} minutes; try again when it is done")
        if waited > NOTICE_S and not told:
            logger.warning("Waiting for %s to finish writing the local index", who)
            told = True
        time.sleep(pause)
        pause = min(2 * pause, 0.5)


def _create(path: Path, me: str) -> bool:
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
    except FileExistsError:
        return False
    try:
        with os.fdopen(fd, "w") as f:
            f.write(me)
    except OSError:                 # disk full: a lock that names nobody
        path.unlink(missing_ok=True)
        raise
    return True


def _read(path: Path) -> Optional[tuple[str, float]]:
    """What the lock says and its date, or None when it is gone. Opened rather
    than looked up: opening is what makes an NFS client ask the server."""
    try:
        with open(path) as f:
            return f.read(), os.fstat(f.fileno()).st_mtime
    except OSError:
        return None


def _stale(held: tuple[str, float]) -> bool:
    return time.time() - held[1] > STALE_S


def _remove(path: Path, text: str, *, if_stale: bool) -> bool:
    """Remove the lock that says *text*, and never one that followed it. Each
    lock has its own id, and whoever creates the file named after that id is the
    one process that may remove it. False when that is another process.

    One that was killed here leaves that file, a lock like any other: it is
    removed in the same way once it is stale."""
    lock_id = text.partition("\n")[2].strip() or "unnamed"
    claim = path.with_name(f"{path.name}.{lock_id}")
    if not _create(claim, _name()):
        other = _read(claim)
        if other and _stale(other):
            _remove(claim, other[0], if_stale=True)
        return False
    try:
        held = _read(path)
        if held and held[0] == text and (_stale(held) or not if_stale):
            path.unlink(missing_ok=True)
    finally:
        claim.unlink(missing_ok=True)
    return True


#: The locks this process holds, and the one thread that renews them.
_held: set[Path] = set()
_never = threading.Event()
_renewer: Optional[threading.Thread] = None


def _start_renewing() -> None:
    global _renewer
    if _renewer is None or not _renewer.is_alive():     # not alive: in a forked process
        _renewer = threading.Thread(target=_renew, name="campfire-index-lock", daemon=True)
        _renewer.start()


def _renew() -> None:
    while not _never.wait(RENEW_S):
        for path in list(_held):
            try:
                os.utime(path)
            except OSError:
                pass
