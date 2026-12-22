"""Push planning — the local→cloud differ.

The pull direction has always had a differ (``LocalStore.get_pending_objects``:
a cloud row is pending when no local hash matches it). This module is its
mirror image: given locally-discovered upload tasks and the server registry's
rows for those keys, classify each file as **new** (no active cloud object),
**changed** (content identity differs), or **unchanged** (skip the upload).

Content identity is per-product-type, not per-direction:

* Imaging instruments' canonical exposures compare on the **exposure
  identity**: the science-only ``sci_dq_hash``, the astrometric ``wcs_hash``
  *and* the ``err_hash`` of ERR and the variances, all of which must match to
  skip an upload. Whole-file hashes churn on every pipeline re-save (header
  timestamps), so they cannot drive dedup (epic #261, D1) — but the science
  digest alone is blind to a re-alignment, which rewrites an exposure's WCS
  without touching one SCI or DQ pixel, and to a step that refits only the
  variances (#928).
* Everything else compares on the whole-file ``content_hash``. Only an
  authoritative ``sha256:`` value is comparable; a provisional ``etag:`` row
  (bucket-metadata backfill) always re-uploads.

The stat fast path: when the local mirror's ``pushed_*`` bookkeeping records
that this same file (mtime+size unchanged) was already confirmed against the
same server identity, the file is skipped **without reading it** — the
rsync-style short-circuit that keeps a no-op re-push at directory-walk cost
instead of a full re-hash of hundreds of GB. Files are only hashed when their
stat changed, and then only to answer "did the science or the astrometry change,
or was this a re-save". The pipeline's own manifest logic (``file_unchanged``)
uses the same idiom at reduction time.

**Legacy exposure rows.** Registry rows written before ``wcs_hash`` or
``err_hash`` existed have it NULL, so their exposure identity is not directly
comparable. Rather than re-upload an entire NIRCam corpus over a slow link,
those rows are *reconciled*: when every digest they do carry matches, the local
whole-file sha256 is compared against the row's authoritative ``content_hash``,
and a byte-for-byte match proves the cloud copy carries this file's WCS and
errors — so the upload is skipped and the row's missing digests are backfilled
(``PushPlan.backfill``). Anything that fails that proof uploads, which is the
correct outcome: it is exactly the exposure the shorter identity missed.

**A file rewritten while the push runs.** ``cfpipe`` can replace a file at any
moment of a push that takes hours. Every upload therefore runs inside
:meth:`PushPlan.sending`: the file is hashed before its bytes go, and must have
the stat the plan saw both before and after, so a hash is registered only for
bytes the cloud has. ``drop-local`` deletes on the strength of that hash (#928).

This module is pure bookkeeping — no Supabase, no network. The deploy-side
wrapper (``campfire.deploy.push``) fetches the server rows for the candidate
keys, applies the plan's bookkeeping to the local mirror, and flushes the
digest backfill to the registry.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from campfire.modality import exposure_types

from .hashing import (
    ExposureIdentity, exposure_identities_parallel, exposure_identity, hash_file, hash_files_parallel,
)
from .pull_plan import same_stat

# Product types whose push identity is the exposure identity (kind 'sci_dq'):
# every imaging instrument's canonical exposure.
IDENTITY_SCI_DQ_TYPES = frozenset(exposure_types())

# mtime comparison tolerance (matches verify_local_objects).
_MTIME_TOL = 1e-3


def identity_kind_for_key(storage_key: str) -> str:
    """Return ``'sci_dq'`` or ``'whole_file'`` for a storage key.

    Unknown/unparseable keys fall back to whole-file identity (the
    conservative choice: whole-file mismatches always re-upload).
    """
    try:
        from campfire_layout import parse_key
        parsed = parse_key(storage_key)
        product_type = parsed.product_type
    except Exception:
        return 'whole_file'
    return 'sci_dq' if product_type in IDENTITY_SCI_DQ_TYPES else 'whole_file'


def compose_identity(sci_dq: Optional[str], wcs: Optional[str],
                     err: Optional[str] = None) -> Optional[str]:
    """The exposure identity token: science, astrometric and error digests.

    A single opaque string, because that is what the local mirror stores in one
    column (:func:`pushed_record`). A digest that is None is left out, so a
    token says which ones it was made from. None in, None out: an exposure with
    no readable science digest has no identity at all.
    """
    if not sci_dq:
        return None
    return sci_dq + (f'+wcs={wcs}' if wcs else '') + (f'+err={err}' if err else '')


def pushed_record(identity: Optional[str], content_hash: Optional[str],
                  kind: str) -> Optional[str]:
    """What the local mirror records as ``pushed_identity`` for a file with this
    identity. An exposure's names the cloud content it was found in as well,
    for a registry row that does not record the whole identity."""
    return f'{identity}+cloud={content_hash}' if identity and kind == 'sci_dq' else identity


def server_identity_for(row: Optional[dict], kind: str) -> Optional[str]:
    """The comparable cloud-side identity for a registry row, or None.

    None means "no comparable identity" — the caller must treat the file as
    changed (always upload): a missing/inactive row, a provisional ``etag:``
    whole-file hash, or a legacy exposure row without a science digest.

    For ``sci_dq`` rows this is the composed exposure identity. A row with a
    NULL ``wcs_hash`` or ``err_hash`` (written before that component existed)
    composes to a shorter token, which will not equal a local identity — see
    the reconciliation pass in :func:`plan_push`, which resolves those without
    re-uploading files that are provably unchanged.
    """
    if not row or row.get('status') != 'active':
        return None
    if kind == 'sci_dq':
        h = row.get('sci_dq_hash')
        if h and h.startswith('sha256:'):
            return compose_identity(h, row.get('wcs_hash'), row.get('err_hash'))
        return None
    h = row.get('content_hash')
    if h and h.startswith('sha256:'):
        return h
    return None


def _confirmed_against(pushed: Optional[str], row: dict, identity: str, kind: str) -> bool:
    """Whether the mirror's ``pushed_identity`` was confirmed against this
    row, whose identity is *identity*.

    An exposure row without an ``err_hash`` cannot tell that another machine
    uploaded other errors, nor can the record of an older client, which did not
    compare them. So there the record must name the errors, and the cloud must
    still hold the very content it was made for.
    """
    if kind != 'sci_dq':
        return pushed == identity
    mine, _, cloud = (pushed or '').partition('+cloud=')
    if '+err=' in identity:
        return mine == identity
    return mine.startswith(f'{identity}+err=') and cloud == row.get('content_hash')


class FileRewritten(RuntimeError):
    """A file changed on disk while it was being pushed."""


def _fresh_stat(path: Path) -> Tuple[float, int]:
    """``(mtime, size)`` of the file at *path* now. Through an open: on NFS a
    bare stat may be answered from a cache up to a minute old."""
    with open(path, 'rb') as f:
        st = os.fstat(f.fileno())
    return st.st_mtime, st.st_size


@dataclass
class PushPlan:
    """Classification of upload tasks against the cloud registry.

    ``to_upload`` preserves the input task order (new + changed interleaved).
    ``identities`` maps ``r2_key`` → the local **registerable** digest for every
    task hashed so far (the science-only digest for exposures, the whole-file
    sha256 otherwise), and ``wcs_hashes`` / ``err_hashes`` the other digests of
    an exposure — each goes into its own registry column, so they are kept
    apart here rather than composed. ``whole_file`` carries ``(sha256, size)``.
    What planning did not need, :meth:`sending` fills in as each file goes out,
    so registration never reads a file again. ``stats`` is each file's
    ``(mtime, size)`` when the plan was made. ``confirmed`` lists
    ``(r2_key, identity, mtime, size)`` for identity-verified unchanged files —
    the caller records these in the mirror so the next run takes the stat fast
    path — where ``identity`` is a :func:`pushed_record`. ``backfill`` lists ``(r2_key, content_hash, digests)`` for
    legacy rows proven unchanged: the registry columns to fill in, and the cloud
    content they were proven for.
    """

    to_upload: List = field(default_factory=list)
    new: List = field(default_factory=list)
    changed: List = field(default_factory=list)
    unchanged: List = field(default_factory=list)
    missing: List = field(default_factory=list)
    fast_skipped: int = 0
    identities: Dict[str, Optional[str]] = field(default_factory=dict)
    wcs_hashes: Dict[str, Optional[str]] = field(default_factory=dict)
    err_hashes: Dict[str, Optional[str]] = field(default_factory=dict)
    whole_file: Dict[str, Tuple[str, int]] = field(default_factory=dict)
    stats: Dict[str, Tuple[float, int]] = field(default_factory=dict)
    confirmed: List[Tuple[str, str, float, int]] = field(default_factory=list)
    backfill: List[Tuple[str, str, Dict[str, str]]] = field(default_factory=list)

    def _set_exposure(self, key: str, identity: ExposureIdentity) -> None:
        self.identities[key], self.wcs_hashes[key], self.err_hashes[key] = identity

    @contextmanager
    def sending(self, task):
        """Run one upload of *task* so that the hashes recorded here are those
        of the bytes sent (module docstring). Raises :class:`FileRewritten`,
        before the upload or after it, when the file is no longer the one the
        plan saw. Called from the upload workers; each touches its own key."""
        key, path = task.r2_key, Path(task.local_path)
        now = _fresh_stat(path)
        planned = self.stats.setdefault(key, now)
        if not same_stat(now, planned):
            raise FileRewritten('rewritten on disk since the push began, not uploaded; push again')
        if identity_kind_for_key(key) == 'sci_dq' and key not in self.identities:
            self._set_exposure(key, exposure_identity(path))
        if key not in self.whole_file:
            self.whole_file[key] = hash_file(path)
        yield
        if not same_stat(_fresh_stat(path), planned):
            raise FileRewritten('rewritten on disk during its upload; push again')

    def summary(self) -> str:
        parts = [
            f"{len(self.new)} new",
            f"{len(self.changed)} changed",
            f"{len(self.unchanged)} unchanged",
        ]
        if self.fast_skipped:
            parts.append(f"{self.fast_skipped} via stat fast-path")
        if self.backfill:
            # "reconciled", not "backfilled": the plan only determines these —
            # whether the registry write happens is the caller's call (a dry run
            # never writes). The actual write count is printed by the backfill.
            parts.append(f"{len(self.backfill)} legacy row(s) reconciled")
        if self.missing:
            parts.append(f"{len(self.missing)} missing locally")
        return ", ".join(parts)


def plan_push(
    tasks,
    server_rows: Dict[str, dict],
    *,
    local_rows: Optional[Dict[str, dict]] = None,
    max_workers: Optional[int] = None,
    progress: bool = True,
) -> PushPlan:
    """Classify ``tasks`` (UploadTask-shaped) against the server registry.

    Parameters
    ----------
    tasks
        Locally-discovered candidates (``.local_path`` / ``.r2_key`` /
        ``.content_type``).
    server_rows
        ``{storage_key: row}`` fetched from the **server** registry for these
        keys (authoritative — never a possibly-stale full mirror). Rows carry
        ``status`` / ``content_hash`` / ``sci_dq_hash`` / ``wcs_hash`` /
        ``err_hash``. The last two are read only from here, never from the local
        mirror, so a reducer whose mirror predates them still plans correctly.
    local_rows
        ``{storage_key: row}`` from the local mirror, supplying the
        ``pushed_*`` stat fast-path bookkeeping. Optional: without it every
        candidate with a comparable server identity is hashed (still correct,
        just slower).
    """
    plan = PushPlan()
    local_rows = local_rows or {}

    # Verdicts are recorded per task index and emitted in input order at the
    # end, so the multi-pass classification below (hash, then reconcile legacy
    # rows) cannot disturb ``to_upload``'s documented ordering.
    verdict: Dict[int, str] = {}
    # (index, task, kind, server_identity, row, stat) needing a local hash.
    undecided: List[Tuple] = []
    ordered: List[Tuple[int, object]] = []

    for idx, task in enumerate(tasks):
        key = task.r2_key
        path = Path(task.local_path)
        try:
            st = os.stat(path)
        except OSError:
            plan.missing.append(task)
            continue
        ordered.append((idx, task))
        plan.stats[key] = (st.st_mtime, st.st_size)

        kind = identity_kind_for_key(key)
        row = server_rows.get(key)
        identity = server_identity_for(row, kind)

        if identity is None:
            # No comparable cloud identity: brand-new object, inactive row, or
            # provisional/absent digest → always upload.
            verdict[idx] = 'changed' if (row and row.get('status') == 'active') else 'new'
            continue

        # Stat fast path: this machine already confirmed this exact file
        # (mtime+size) against this exact server identity — skip without
        # reading a byte.
        lrow = local_rows.get(key)
        if (
            lrow
            and _confirmed_against(lrow.get('pushed_identity'), row, identity, kind)
            and lrow.get('pushed_mtime') is not None
            and lrow.get('pushed_size') is not None
            and abs(st.st_mtime - lrow['pushed_mtime']) < _MTIME_TOL
            and st.st_size == lrow['pushed_size']
        ):
            verdict[idx] = 'unchanged'
            plan.fast_skipped += 1
            # The record names the err_hash an older row lacks: a dry run
            # reconciled the row without writing, or the column is new there.
            if kind == 'sci_dq' and 'err_hash' in row and not row['err_hash']:
                err = lrow['pushed_identity'].partition('+err=')[2].partition('+cloud=')[0]
                plan.backfill.append((key, row['content_hash'], {'err_hash': err}))
            continue

        undecided.append((idx, task, kind, identity, row, st))

    # Hash the undecided files (stat changed, or no fast-path record), grouped
    # by identity kind so each file is read once with the right reader.
    exp_paths = [Path(t.local_path) for _i, t, k, _id, _r, _s in undecided
                 if k == 'sci_dq']
    whole_paths = [Path(t.local_path) for _i, t, k, _id, _r, _s in undecided
                   if k == 'whole_file']

    exp_local = exposure_identities_parallel(
        exp_paths, max_workers=max_workers,
        progress_desc='Hashing exposures' if progress else None,
    ) if exp_paths else {}
    whole_local = hash_files_parallel(
        whole_paths, max_workers=max_workers,
        progress_desc='Hashing changed candidates' if progress else None,
    ) if whole_paths else {}

    # Legacy exposure rows that survive the identity comparison and need the
    # whole-file proof: (index, task, path, local_identity, row, stat).
    reconcile: List[Tuple] = []

    for idx, task, kind, identity, row, st in undecided:
        key = task.r2_key
        path = Path(task.local_path)
        exposure = ExposureIdentity()
        if kind == 'sci_dq':
            exposure = exp_local.get(path, exposure)
            plan._set_exposure(key, exposure)
            local_identity = compose_identity(*exposure)
        else:
            local_identity, size = whole_local[path]
            plan.whole_file[key] = (local_identity, size)
            plan.identities[key] = local_identity

        if local_identity is not None and local_identity == identity:
            # Identical on every comparable component — skip the upload and
            # record the fresh stat so the next run takes the fast path.
            verdict[idx] = 'unchanged'
            plan.confirmed.append((key, pushed_record(local_identity, row.get('content_hash'), kind),
                                   st.st_mtime, st.st_size))
            continue

        # A legacy row (every digest it records matches, one is not recorded)
        # is not evidence of a change — only of a row written before that digest
        # was part of the identity. Defer it to the reconciliation pass rather
        # than re-uploading a whole corpus on the first post-upgrade push.
        if kind == 'sci_dq' and identity == compose_identity(
                exposure.sci_dq,
                exposure.wcs if row.get('wcs_hash') else None,
                exposure.err if row.get('err_hash') else None):
            reconcile.append((idx, task, path, local_identity, row, st))
            continue

        verdict[idx] = 'changed'

    # Reconciliation: the cloud object's bytes ARE this local file's bytes iff
    # the whole-file sha256 matches the row's authoritative content_hash — which
    # proves the cloud copy carries this WCS and these errors, so the row can
    # simply learn the digests it lacks. Anything else uploads: a byte
    # difference with a digest not recorded is unprovable, and is precisely the
    # exposure the shorter identity used to skip.
    if reconcile:
        legacy_hashes = hash_files_parallel(
            [p for _i, _t, p, _id, _r, _s in reconcile],
            max_workers=max_workers,
            progress_desc='Reconciling legacy exposure rows' if progress else None,
        )
        for idx, task, path, local_identity, row, st in reconcile:
            key = task.r2_key
            whole, size = legacy_hashes[path]
            plan.whole_file[key] = (whole, size)
            if whole == row.get('content_hash'):
                verdict[idx] = 'unchanged'
                plan.confirmed.append((key, pushed_record(local_identity, whole, 'sci_dq'),
                                       st.st_mtime, st.st_size))
                # A column the row does not have at all is one the server lacks.
                missing = {c: h for c, h in (('wcs_hash', plan.wcs_hashes[key]),
                                             ('err_hash', plan.err_hashes[key]))
                           if h and c in row and not row[c]}
                if missing:
                    plan.backfill.append((key, whole, missing))
            else:
                verdict[idx] = 'changed'

    for idx, task in ordered:
        v = verdict[idx]
        if v == 'unchanged':
            plan.unchanged.append(task)
            continue
        task = _with_plan_hashes(task, server_rows.get(task.r2_key), plan)
        (plan.new if v == 'new' else plan.changed).append(task)
        plan.to_upload.append(task)

    return plan


def _with_plan_hashes(task, row: Optional[dict], plan: PushPlan):
    """Stamp the registry hash the plan saw and the local sha256 onto an upload.

    The presign route's retain-on-supersede gate compares ``expected_old_hash``
    with the live registry (drift between plan and PUT) and skips the archive
    copy when ``new_hash`` equals the registry hash. Only whole-file sha256s are
    sent: an exposure's registerable identity is the science digest, which is
    not what the gate compares. Tasks without the fields (foreign shapes in
    tests) pass through untouched.
    """
    if not hasattr(task, '_replace') or not hasattr(task, 'expected_old_hash'):
        return task
    old = row.get('content_hash') if row and row.get('status') == 'active' else None
    whole = plan.whole_file.get(task.r2_key)
    new = whole[0] if whole else None
    if old is None and new is None:
        return task
    return task._replace(expected_old_hash=old, new_hash=new)
