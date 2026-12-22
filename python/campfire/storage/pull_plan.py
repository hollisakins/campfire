"""Pull planning: which files on this machine a download may replace.

The mirror image of ``campfire.storage.plan`` (local→cloud). A file that is
not the server's bytes is either an old download or a new local reduction, and
comparing the two copies cannot tell which. The third version that can is the
**base**: the hash the two last had in common, recorded at every download and
push (``storage_objects.synced_hash``).

=====================  ==================================================
file on disk           what a pull does
=====================  ==================================================
absent                 downloads it
the server's bytes     nothing (recorded, if the ledger did not know)
the base's bytes       replaces it: only the server moved
anything else          keeps it: changed on this machine (whether or not
                       the server moved too), or no base on record
=====================  ==================================================

``force`` replaces the last kind as well, and moves the file on disk to
``.superseded/`` first (:func:`set_aside`). Its caller also passes the files
taken for the server's by their size alone (``get_pending_objects(unconfirmed=
True)``), which would otherwise never be read.

The decision rests on the file's actual hash, never on what the ledger presumes
from its size and date: a re-reduction often has the size of the file it
replaces, FITS being padded to whole blocks. So every file about to be replaced
is read once here. The stat it had then travels with the row (``local_stat``),
and the download refuses to land on a file that changed in between.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .hashing import compute_file_hash, hash_files_parallel

SUPERSEDED_DIRNAME = '.superseded'

# mtime comparison tolerance (matches verify_local_objects).
_MTIME_TOL = 1e-3


@dataclass
class PullPlan:
    """``fetch``: the rows to download, by scope, as ``get_pending_objects``
    groups them; ``status`` is ``new``, ``updated`` (replaces an old download)
    or ``forced`` (replaces a file changed here, set aside first). ``kept``:
    the files changed on this machine that stay; ``server_moved`` marks those
    the server has another version of, too."""

    fetch: Dict[str, List[dict]] = field(default_factory=dict)
    kept: List[dict] = field(default_factory=list)

    @property
    def rows(self) -> List[dict]:
        return [r for rows in self.fetch.values() for r in rows]


def local_stat(path: Path) -> Optional[tuple]:
    """``(mtime, size)`` of a file; None when there is none."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime, st.st_size


def same_stat(a: Optional[tuple], b: Optional[tuple]) -> bool:
    if a is None or b is None:
        return a is b
    return abs(a[0] - b[0]) < _MTIME_TOL and a[1] == b[1]


def set_aside(path: Path, sha256: Optional[str] = None) -> Path:
    """Move a file that is not the bytes about to land to
    ``.superseded/<name>.<12 hex of its hash>`` beside it, and
    return the new path."""
    digest = (sha256 or compute_file_hash(path))[7:19]
    aside = path.parent / SUPERSEDED_DIRNAME / f"{path.name}.{digest}"
    aside.parent.mkdir(exist_ok=True)
    if aside.exists():
        path.unlink()
    else:
        path.replace(aside)
    return aside


def plan_pull(store, pending: Dict[str, List[dict]], products_dir: Path, *,
              force: bool = False, progress: bool = True) -> PullPlan:
    """Decide what to do with each pending row (module docstring), reading the
    files on disk it would replace. What the read showed is recorded in
    *store*: a file that is the server's leaves the plan, one that is not is
    listed as changed until it is pushed or replaced."""
    from campfire_layout import LayoutError

    from ..config import products_relpath

    found: Dict[str, tuple] = {}    # storage_key -> (relpath, path, stat, hash or None)
    for rows in pending.values():
        for r in rows:
            try:
                rel = products_relpath(r['storage_key'])
            except (LayoutError, ValueError):
                continue            # the download reports it
            stat = local_stat(products_dir / rel)
            if stat is None:
                continue
            # A recorded hash that is not the base's was read from the file
            # (sizes only ever vouch for the server's hash): no second read.
            known = r.get('local_file_hash')
            if known is not None and (
                    known == r.get('synced_hash')
                    or not same_stat(stat, (r.get('local_file_mtime') or 0, r.get('local_file_size')))):
                known = None
            found[r['storage_key']] = (rel, products_dir / rel, stat, known)

    hashes = hash_files_parallel(
        [path for _rel, path, _stat, known in found.values() if known is None],
        progress_desc='Checking local files' if progress else None)

    plan = PullPlan()
    synced, changed = [], []
    for scope, rows in pending.items():
        fetch = []
        for r in rows:
            if r['storage_key'] not in found:
                fetch.append({**r, 'status': 'new', 'local_stat': None})
                continue
            rel, path, stat, known = found[r['storage_key']]
            actual = known or hashes[path][0]
            record = {'storage_key': r['storage_key'], 'local_path': rel, 'local_file_hash': actual,
                      'local_file_mtime': stat[0], 'local_file_size': stat[1]}
            r = {**r, 'local_path': rel, 'local_file_hash': actual, 'local_stat': stat,
                 'server_moved': r.get('content_hash') != r.get('synced_hash')}
            if actual == r.get('content_hash'):
                synced.append(record)
            elif actual == r.get('synced_hash'):
                fetch.append({**r, 'status': 'updated'})
            else:
                changed.append(record)
                if force:
                    fetch.append({**r, 'status': 'forced'})
                else:
                    plan.kept.append(r)
        if fetch:
            plan.fetch[scope] = fetch
    store.mark_objects_synced(synced)
    store.mark_objects_changed(changed)
    return plan
