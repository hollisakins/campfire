"""Bytes-only push: make the cloud match local products (no catalog writes).

``campfire push`` is the local→cloud half of the storage plane — the mirror
image of ``campfire pull``. It discovers tree products for a scope, diffs them
against the **server** registry (``campfire.storage.plan``), uploads only
new/changed content, and registers each landed object durably *per batch*
while the transfer runs. It never touches the science catalog (targets/spectra/
exposure upserts), never records a deployment, and never flips visibility —
that is ``campfire deploy``'s job, which now rides this same machinery and
dedup-skips everything a prior push already landed.

The intended slow-link workflow (CANDIDE → OSN): run ``campfire push`` for the
heavy bytes (resumable at file granularity — per-batch registration means an
interruption costs at most one batch), then ``campfire deploy`` afterwards,
which completes in minutes because every unchanged byte dedups.

Two things to know about push semantics:

* **Registry rows land with ``deployment_id=None``** (there is no deployment
  yet). Deployment-gated objects therefore stay admin-only until a real deploy
  attaches them (``set_active_deployment`` re-points unchanged objects at the
  new deployment). Spectrum-family objects follow their spectrum's
  ``deploy_status`` as always.
* **Pushing to the key of an already-published product replaces the served
  bytes immediately** (cloud-as-source-of-truth; same behavior as a re-deploy,
  just decoupled from the catalog update).

The local mirror ($CAMPFIRE_ROOT/meta/campfire.db — the same store ``campfire
pull``/``status`` use) caches the server rows and records the pushed_* stat
fast-path, so an unchanged re-push never re-reads file contents. The mirror is
a cache, not an authority: planning always re-fetches the candidate keys from
the server registry, so a stale mirror can never mis-skip.

``cfpipe`` may rewrite files while they are being pushed. Each upload runs
under ``PushPlan.sending`` (``campfire.storage.plan``), which fails the ones
rewritten before or during it, and the mirror records the stat of the version
that was sent, so the next push sends the new one.
"""

from __future__ import annotations

from campfire.deploy.url_batches import url_batches

import os
import time
from pathlib import Path
from typing import Callable, Iterable, Optional

from campfire_layout import KeyScheme, Scope, storage_key

from campfire.config import ensure_data_dir, meta_dir, products_dir
from campfire.storage.plan import (
    PushPlan, compose_identity, identity_kind_for_key, plan_push, pushed_record,
)
from campfire.storage.pull_plan import local_stat, same_stat
from campfire.storage.transfer import BatchFlusher
from campfire.deploy.r2 import UploadTask, upload_files_parallel

# Registry columns fetched for push planning — the mirror-row shape (everything
# the local storage_objects cache carries) plus wcs_hash and err_hash, so fetched
# rows double as a cache refresh for the keys being pushed. Those two are
# deliberately NOT mirrored locally: the planner always reads them from the live
# server fetch below, so mirroring them would cost every reducer a forced
# re-sync (a client schema bump) to store columns no decision reads.
_PLAN_COLUMNS = (
    'id, backend, bucket, storage_key, content_hash, sci_dq_hash, wcs_hash, err_hash, '
    'size_bytes, content_type, product_type, instrument, status, observation, '
    'field, filter, spectrum_name, exposure_ref, deployment_id, cfpipe_version, '
    'created_at, updated_at'
)

# Registration batch: server registry rows + local mirror bookkeeping are
# flushed every N landed files, so an interrupted push loses at most one batch
# of bookkeeping (the bytes themselves are already in the store; the next run
# re-plans those keys as changed and re-lands them idempotently).
REGISTRATION_BATCH = 200

# Deploy-lease heartbeat cadence (data releases P1): once per registration batch
# AND at least this often by wall clock, so an upload pass made of a few
# multi-GB mosaics (which never fills a batch) still keeps its lease live well
# inside the 30-minute staleness window.
HEARTBEAT_INTERVAL_S = 300.0


class _HeartbeatingFlusher(BatchFlusher):
    """BatchFlusher that fires a best-effort heartbeat from the on_success path.

    The heartbeat runs on the calling (single) thread like the flush itself;
    it is one cheap RPC per ``batch_size`` landed files or per
    ``HEARTBEAT_INTERVAL_S``, whichever comes first, and its failures are
    swallowed — a lost heartbeat must never fail a transfer.
    """

    def __init__(self, flush_fn, *, batch_size: int, heartbeat: Callable[[], None],
                 interval_s: float = HEARTBEAT_INTERVAL_S, clock=time.monotonic):
        super().__init__(flush_fn, batch_size=batch_size)
        self._heartbeat = heartbeat
        self._interval_s = interval_s
        self._clock = clock
        self._since_heartbeat = 0
        self._last_heartbeat = clock()
        self.heartbeats = 0

    def add(self, item) -> None:
        super().add(item)
        self._since_heartbeat += 1
        now = self._clock()
        if (self._since_heartbeat >= self._batch_size
                or now - self._last_heartbeat >= self._interval_s):
            self._since_heartbeat = 0
            self._last_heartbeat = now
            try:
                self._heartbeat()
                self.heartbeats += 1
            except Exception:
                pass


def default_upload_workers(backend: Optional[str] = None) -> int:
    """Parallel upload streams for data pushes.

    Overridable via ``CAMPFIRE_DEPLOY_UPLOAD_WORKERS``. Defaults to 16: data
    products are many ~20-40 MB files whose upload is network-bound over a
    high-latency link, so extra concurrent streams help fill the uplink.
    Clamped to a sane range.

    ``backend`` is accepted (and ignored) so callers can pass the store they
    are writing to. An earlier revision defaulted OSN to 4 on the theory that
    concurrency was provoking 500s; that was a misdiagnosis. The 500s were
    presigned URLs ageing out mid-batch on a slow uplink (see
    ``PRESIGN_BATCH_MAX_BYTES`` in ``deploy/r2.py``), which is throughput-dependent
    and entirely indifferent to stream count -- a 16-way probe against the same
    endpoint went 16/16 while a 4-way production run failed 79%.
    """
    raw = os.environ.get('CAMPFIRE_DEPLOY_UPLOAD_WORKERS')
    if raw:
        try:
            return max(1, min(64, int(raw)))
        except ValueError:
            pass
    return 16


def open_reducer_store(config: dict):
    """Open the local storage mirror for push bookkeeping, or None.

    Best-effort by design: the mirror only supplies the stat fast-path and the
    write-through cache — planning is correct without it (every candidate with
    a comparable server identity is hashed instead of stat-skipped). A schema
    mismatch (older client db) degrades gracefully rather than blocking a
    deploy.

    None in local deploy mode: the mirror under ``$CAMPFIRE_ROOT`` mirrors the
    archive, and the local stack's registry rows must not be cached into it.
    """
    if (config or {}).get('supabase', {}).get('_auth_mode') == 'local':
        return None
    try:
        from campfire.db.store import LocalStore
        ensure_data_dir()
        return LocalStore(meta_dir() / 'campfire.db')
    except Exception as e:
        print(f"  Note: local storage mirror unavailable ({e}); "
              f"pushing without the stat fast-path.")
        return None


def fetch_registry_rows(client, keys: list[str], *, backend: str) -> dict[str, dict]:
    """Fetch server registry rows for candidate keys → ``{storage_key: row}``.

    Always a live, key-scoped read (chunked ``IN`` filters) — never the full
    mirror — so push planning cannot act on stale state regardless of when
    ``campfire sync`` last ran. ``backend`` scopes to the destination store
    (a legacy R2 twin row must not satisfy an OSN push).
    """
    from campfire.deploy.registry import lacks_err_hash

    columns = _PLAN_COLUMNS
    out: dict[str, dict] = {}
    # batches sized by encoded URL length, not key count: a fixed 200 keys
    # blew past the gateway's request-line limit (414, #657)
    def fetch(chunk):
        return (
            client.table('storage_objects')
            .select(columns)
            .eq('backend', backend)
            .in_('storage_key', chunk)
            .execute()
        )

    for chunk in url_batches(keys):
        try:
            resp = fetch(chunk)
        except Exception as e:  # noqa: BLE001 - re-raised unless it is the column
            if not lacks_err_hash(e):
                raise
            columns = _PLAN_COLUMNS.replace('err_hash, ', '')
            resp = fetch(chunk)
        for r in (resp.data or []):
            out[r['storage_key']] = r
    return out


def plan_remote_push(
    client,
    store,
    tasks: list[UploadTask],
    *,
    backend: str,
    max_workers: Optional[int] = None,
    progress: bool = True,
    apply_backfill: bool = False,
) -> tuple[PushPlan, dict[str, dict]]:
    """Plan a push: live server-row fetch + local fast-path + classification.

    Returns ``(plan, server_rows)`` — callers that index derived tables (the
    NIRCam mosaic path) need the server rows for the sizes/hashes of
    dedup-skipped objects.

    ``apply_backfill`` writes ``plan.backfill`` (legacy exposure rows the
    planner *proved* unchanged) to the server registry. It defaults to **False**
    because planning is also what a dry run does: ``campfire push --dry-run``
    and scoped ``campfire status`` both call this and then return, and a command
    advertised as a read-only diff must not mutate ``storage_objects``. Only the
    paths that actually go on to transfer bytes opt in. Skipping the write is
    free: the reconciliation is re-derived on the next run.
    """
    from campfire.deploy.registry import backfill_exposure_digests

    keys = [t.r2_key for t in tasks]
    server_rows = fetch_registry_rows(client, keys, backend=backend)
    local_rows = store.get_storage_rows_by_keys(keys) if store else {}

    plan = plan_push(tasks, server_rows, local_rows=local_rows,
                     max_workers=max_workers, progress=progress)

    # Legacy exposure rows learn the digests they lack — no bytes move, and the
    # next push compares on the full exposure identity. Best-effort: a
    # failed backfill only means the same reconciliation runs again next time.
    if plan.backfill and apply_backfill:
        try:
            n = backfill_exposure_digests(client, plan.backfill, progress=progress)
            if n:
                print(f"  Completed the digests of {n} unchanged exposure row(s)")
        except Exception as e:  # noqa: BLE001 - bookkeeping must not sink a push
            print(f"  Note: exposure digest backfill skipped ({e})")

    if store:
        # Cache the fresh server rows (preserves local_*/pushed_* on conflict)
        # and record identity-confirmed unchanged files so the next run takes
        # the stat fast path. Best-effort, as every mirror write (#575).
        try:
            if server_rows:
                store.upsert_storage_objects(list(server_rows.values()))
            for key, identity, mtime, size in plan.confirmed:
                store.mark_object_pushed(key, identity, mtime, size, commit=False)
            store.commit()
            _record_unchanged(store, plan, server_rows, local_rows)
        except Exception as e:  # noqa: BLE001 - the mirror must not sink a push
            print(f"  Note: local storage mirror write failed ({type(e).__name__}: {e}); "
                  f"planning continues from the cloud registry.")

    return plan, server_rows


def registration_flusher(
    client,
    store,
    plan: PushPlan,
    *,
    backend: str,
    deployment_id: Optional[int] = None,
    uploaded_by: Optional[str] = None,
    cfpipe_version: Optional[str] = None,
    batch_size: int = REGISTRATION_BATCH,
    stored_sizes: Optional[dict[str, int]] = None,
    heartbeat: Optional[Callable[[], None]] = None,
) -> BatchFlusher:
    """Build the per-batch registration hook for an upload pass.

    Feed the returned flusher as ``on_success=flusher.add`` to
    ``upload_files_parallel``, with ``guard=plan.sending``, and call
    ``flusher.flush()`` after. Every ``batch_size`` landed files it: builds
    registry rows from the plan's hashes (never from the file, which may have
    been rewritten since it was sent; a file the guard did not hash is a
    KeyError), upserts them to the server registry, mirrors them locally, and
    records the pushed_* fast-path state.
    Durable-progress is the point: bytes already in the store stay skippable
    even if the process dies mid-run.

    ``heartbeat`` (the deploy lease, data releases P1) is called from the
    on_success thread once per ``batch_size`` landed files and, so a handful of
    multi-GB mosaics cannot let the lease go stale, whenever
    ``HEARTBEAT_INTERVAL_S`` has passed since the last call. Best-effort: its
    exceptions are swallowed and it never delays a flush.
    """
    from campfire.deploy.registry import build_registry_rows, upsert_storage_objects

    prod_dir = products_dir().resolve()

    def _flush(batch: list[UploadTask]) -> None:
        exposures = [t.r2_key for t in batch if identity_kind_for_key(t.r2_key) == 'sci_dq']
        rows = build_registry_rows(
            batch, backend=backend, deployment_id=deployment_id,
            uploaded_by=uploaded_by, cfpipe_version=cfpipe_version,
            sci_dq_hashes={k: plan.identities[k] for k in exposures},
            wcs_hashes={k: plan.wcs_hashes[k] for k in exposures},
            err_hashes={k: plan.err_hashes[k] for k in exposures},
            precomputed={t.r2_key: plan.whole_file[t.r2_key] for t in batch},
            stored_sizes=stored_sizes,
        )
        # Rewritten since it was sent: the row still describes the cloud's copy,
        # except for the science hash, which was just read from the new file.
        rewritten = {t.r2_key for t in batch
                     if not same_stat(local_stat(t.local_path), plan.stats[t.r2_key])}
        for row in rows:
            if row['storage_key'] in rewritten:
                row['science_hash'] = None
        if rewritten:
            print(f"\n  Note: {len(rewritten)} file(s) were rewritten on disk after their upload; "
                  f"push again to send the new version.")
        upsert_storage_objects(client, rows)

        # The local mirror is best-effort (see open_reducer_store): it only
        # supplies the next run's stat fast path. The server registry write above
        # is what makes this batch durable, so a mirror failure (a corrupted
        # meta/campfire.db, e.g. two hosts writing it over NFS, #575) is reported
        # once and the mirror is dropped for the rest of the run, never the push.
        if mirror['store'] is not None:
            try:
                _mirror_batch(mirror['store'], batch, rows, prod_dir, plan.stats)
            except Exception as e:  # noqa: BLE001 - the mirror must not sink a push
                mirror['store'] = None
                print(f"\n  Note: local storage mirror write failed ({type(e).__name__}: {e}); "
                      f"continuing without it. The cloud registry is unaffected; "
                      f"the next push re-plans from it.")

    mirror = {'store': store}

    if heartbeat is not None:
        return _HeartbeatingFlusher(_flush, batch_size=batch_size, heartbeat=heartbeat)
    return BatchFlusher(_flush, batch_size=batch_size)


def _record_unchanged(store, plan: PushPlan, server_rows: dict[str, dict],
                      local_rows: dict[str, dict]) -> None:
    """Record the tree files the plan found in the cloud already as this
    machine's copy of it, so they are not listed as changed here. An exposure
    counts by its identity: a re-save with other bytes is the same exposure."""
    prod_dir = products_dir().resolve()
    rows = []
    for t in plan.unchanged:
        content_hash = server_rows[t.r2_key].get('content_hash')
        mtime, size = plan.stats[t.r2_key]
        old = local_rows.get(t.r2_key) or {}
        if (old.get('synced_at') and old.get('local_file_hash') == old.get('synced_hash') == content_hash
                and old.get('local_file_mtime') == mtime and old.get('local_file_size') == size):
            continue
        rel = _tree_relpath(t.local_path, prod_dir)
        if rel is not None:
            rows.append({'storage_key': t.r2_key, 'local_path': rel, 'local_file_hash': content_hash,
                         'local_file_mtime': mtime, 'local_file_size': size})
    store.mark_objects_synced(rows)


def _tree_relpath(path, prod_dir: Path) -> Optional[str]:
    """*path* relative to the products tree; None for a file outside it (a
    product generated in a temporary directory)."""
    try:
        return str(Path(path).resolve().relative_to(prod_dir))
    except ValueError:
        return None


def _mirror_batch(store, batch: list[UploadTask], rows: list[dict], prod_dir: Path,
                  stats: dict[str, tuple]) -> None:
    """Record one registered batch in the local mirror: the registry rows, the
    pushed_* fast-path state and, for tree files, the synced local copy.
    *stats* is what each file's ``(mtime, size)`` was when it was sent: one
    rewritten since then differs from it, and is read by the next push."""
    store.upsert_storage_objects(rows)
    by_key = {r['storage_key']: r for r in rows}
    for t in batch:
        row = by_key.get(t.r2_key)
        if row is None:
            continue  # unregistered product type
        mtime, size = stats[t.r2_key]
        kind = identity_kind_for_key(t.r2_key)
        identity = (
            compose_identity(row.get('sci_dq_hash'), row.get('wcs_hash'), row.get('err_hash'))
            if kind == 'sci_dq' else row.get('content_hash')
        )
        store.mark_object_pushed(t.r2_key, pushed_record(identity, row.get('content_hash'), kind),
                                 mtime, size, commit=False)
        # Pull-side write-through: the file as it was sent IS byte-identical to
        # the cloud copy — record it so `status`/`pull` see it without a verify
        # pass.
        rel = _tree_relpath(t.local_path, prod_dir)
        if rel is None:
            continue
        store.mark_object_synced(
            storage_key=t.r2_key,
            local_path=rel,
            local_file_hash=row.get('content_hash'),
            local_file_size=size,
            local_file_mtime=mtime,
        )
    store.commit()


# ---------------------------------------------------------------------------
# Scope-level pushes (the `campfire push` entry points)
# ---------------------------------------------------------------------------

def push_observation(
    obs_name: str,
    config: dict,
    *,
    source_ids: Optional[list[int]] = None,
    products: Optional[Iterable[str]] = None,
    dry_run: bool = False,
    workers: Optional[int] = None,
    dry_run_note: bool = True,
) -> dict:
    """Push a NIRSpec observation's tree products to OSN (bytes only).

    Covers the pipeline-written products, by ``campfire push spec --products``
    name (``None`` = all three): ``spectra`` (stage-3 finals), ``exposures``
    (canonical spectrum-exposures) and ``rates`` (detector rate files).
    Deploy-generated derivatives (spectrum JSON, zfit JSON, thumbnails) are NOT
    pushed — they are cheap, regenerated at deploy time, and belong to the
    publication step.
    """
    want = set(products) if products is not None else {'spectra', 'exposures', 'rates'}
    from campfire.deploy.deploy import resolve_obs_dir, _filter_exposures_by_source_ids
    from campfire.deploy.discover import discover_rate_files, discover_spectrum_exposures
    from campfire.deploy.summary import filter_by_source_ids, get_spec_paths, load_summary
    from campfire.deploy.supabase import get_supabase_client, get_user_id_from_token

    obs_dir = resolve_obs_dir(obs_name)
    scope = Scope(obs=obs_name)
    tasks: list[UploadTask] = []
    cfpipe_version = None

    summary = load_summary(obs_dir, obs_name, required=False) if 'spectra' in want else None
    if summary is not None and len(summary) > 0:
        cfpipe_version = summary.meta.get('cfpipe_version')
        if source_ids:
            summary = filter_by_source_ids(summary, source_ids)
        for p in get_spec_paths(summary, obs_dir):
            tasks.append(UploadTask(
                p, storage_key('nirspec_spec', scope, p.name,
                               scheme=KeyScheme.CANONICAL),
                'application/fits'))

    exposure_files = discover_spectrum_exposures(obs_dir) if 'exposures' in want else []
    if source_ids:
        exposure_files = _filter_exposures_by_source_ids(exposure_files, source_ids)
    for p in exposure_files:
        tasks.append(UploadTask(
            p, storage_key('nirspec_spectrum_exposure', scope, p.name,
                           scheme=KeyScheme.CANONICAL),
            'application/fits'))

    # Rate files are source-independent (per-detector) — never filtered.
    for p in (discover_rate_files(obs_dir) if 'rates' in want else []):
        tasks.append(UploadTask(
            p, storage_key('nirspec_rate', scope, p.name,
                           scheme=KeyScheme.CANONICAL),
            'application/fits'))

    print(f"Observation: {obs_name}")
    print(f"  Tree products discovered: {len(tasks)}")
    if not tasks:
        print("  Nothing to push.")
        return {'planned': 0, 'pushed': 0, 'failed': 0, 'skipped': 0}

    client = get_supabase_client(config)
    store = open_reducer_store(config)
    plan, _server_rows = plan_remote_push(client, store, tasks, backend='osn',
                                          apply_backfill=not dry_run)
    print(f"  Plan: {plan.summary()}")
    for t in plan.missing:
        print(f"    missing locally: {t.local_path}")

    if dry_run or not plan.to_upload:
        if dry_run and dry_run_note:
            print("Dry run — no changes made.")
        elif not dry_run:
            print("  Cloud already matches local products.")
        return {'planned': len(tasks), 'pushed': 0, 'failed': 0,
                'skipped': len(plan.unchanged)}

    user_id = get_user_id_from_token(config)
    # Transport-compressed uploads (gzipped mosaics) report their stored byte
    # count; the flusher writes it to registry.stored_size_bytes. Wired here as
    # well as in deploy so the slow-link workflow (push heavy bytes first, then
    # deploy dedup-skips them) records it too — deploy never re-uploads.
    stored_sizes: dict[str, int] = {}
    flusher = registration_flusher(
        client, store, plan, backend='osn', deployment_id=None,
        uploaded_by=user_id, cfpipe_version=cfpipe_version,
        stored_sizes=stored_sizes)

    upload_workers = workers or default_upload_workers('osn')
    total_bytes = sum(plan.stats[t.r2_key][1] for t in plan.to_upload
                      if t.r2_key in plan.stats)
    print(f"  Pushing {len(plan.to_upload)} file(s) "
          f"({total_bytes / 1e9:.2f} GB) to OSN...")
    success, failed, failures = upload_files_parallel(
        config, plan.to_upload, desc='Pushing to OSN',
        max_workers=upload_workers, backend='osn', on_success=flusher.add,
        stored_sizes_out=stored_sizes, guard=plan.sending)
    flusher.flush()

    print(f"  Pushed: {success}, Failed: {failed}, "
          f"Skipped (unchanged): {len(plan.unchanged)}")
    for msg in failures[:10]:
        print(f"    Error: {msg}")
    if len(failures) > 10:
        print(f"    ... and {len(failures) - 10} more")
    if failed:
        print("  Re-run `campfire push` to retry the failed files "
              "(landed files will dedup-skip).")

    return {'planned': len(tasks), 'pushed': success, 'failed': failed,
            'skipped': len(plan.unchanged)}


def _field_instruments(field: str, instruments: Optional[Iterable[str]] = None) -> list[str]:
    """The imaging instruments a field push covers: those named, else every one
    with products of the field on this machine (the default instrument when
    none has, so its missing directory is what gets reported)."""
    from campfire.deploy.nircam import imaging_instruments, instruments_on_disk
    if instruments:
        return list(instruments)
    return instruments_on_disk(field) or list(imaging_instruments())[:1]


def field_mosaic_tiles(field: str, filters: Optional[list[str]] = None,
                       instruments: Optional[Iterable[str]] = None) -> set[str]:
    """Tiles of the field's deployable mosaics on disk, as ``push_field`` scopes
    them, across its imaging instruments (or ``instruments``).

    ``campfire push im --tile`` checks its selection against this for every named
    field before anything is uploaded, so a tile that matches no mosaic is a usage
    error instead of a warning after the other products were pushed. Raises
    ``ValueError`` when the mosaics cannot be scoped to fields.toml.
    """
    from campfire.deploy.nircam import (
        _discover_filters, _resolve_imaging_dirs, deployable_mosaics,
        discover_mosaics, imaging_profile, scope_mosaics_to_fields_toml,
    )
    tiles: set[str] = set()
    for instrument in _field_instruments(field, instruments):
        dirs = _resolve_imaging_dirs(instrument, field)
        if not dirs['products'].exists():
            continue
        available = _discover_filters(dirs)
        chosen = [f for f in filters if f in available] if filters else available
        if not chosen:
            continue
        mosaics = scope_mosaics_to_fields_toml(
            deployable_mosaics(discover_mosaics(dirs, field, chosen,
                                                imaging_profile(instrument))),
            field, imaging_profile(instrument).instrument)
        tiles |= {m['tile'] for m in mosaics if m.get('tile')}
    return tiles


def push_field(
    field: str,
    config: dict,
    *,
    filters: Optional[list[str]] = None,
    products: Optional[Iterable[str]] = None,
    tiles: Optional[Iterable[str]] = None,
    dry_run: bool = False,
    workers: Optional[int] = None,
    dry_run_note: bool = True,
    instruments: Optional[Iterable[str]] = None,
) -> dict:
    """Push an imaging field's tree products to OSN (bytes only).

    Every imaging instrument with products of the field on this machine, one
    after another, or those named by ``instruments`` (``push im --instrument``);
    the counts are summed.

    Covers, by ``campfire push im --products`` name (``None`` = all three):
    ``exposures`` (canonical exposures, sci_dq identity, plus their preview/full
    PNGs), ``expmaps`` (coverage maps plus their plots and the field layout
    plot) and ``mosaics``
    (whole-file identity), the mosaics optionally narrowed to ``tiles`` (the
    tile each mosaic's manifest names; a tile this field lacks pushes no mosaic
    of it, and the CLI rejects a tile no named field has before any upload, via
    ``field_mosaic_tiles``). No deployment is recorded and no
    ``exposures``/``mosaics`` rows are touched — a later
    ``campfire deploy --field`` attaches everything to a deployment and
    dedup-skips the bytes this push landed.
    """
    chosen = _field_instruments(field, instruments)
    total = {'planned': 0, 'pushed': 0, 'failed': 0, 'skipped': 0}
    for instrument in chosen:
        counts = _push_field_instrument(
            field, config, instrument, filters=filters, products=products, tiles=tiles,
            dry_run=dry_run, workers=workers,
            # the dry-run note once, after the last instrument
            dry_run_note=dry_run_note and instrument == chosen[-1])
        for k in total:
            total[k] += counts.get(k, 0)
    return total


def _push_field_instrument(
    field: str,
    config: dict,
    instrument: str,
    *,
    filters: Optional[list[str]] = None,
    products: Optional[Iterable[str]] = None,
    tiles: Optional[Iterable[str]] = None,
    dry_run: bool = False,
    workers: Optional[int] = None,
    dry_run_note: bool = True,
) -> dict:
    """One instrument's share of :func:`push_field`."""
    from campfire.deploy.nircam import (
        _discover_filters, _resolve_imaging_dirs, build_fits_upload_tasks,
        build_upload_tasks, deployable_mosaics, discover_expmap_tasks,
        discover_exposures, discover_layout_tasks, discover_mosaics, imaging_profile,
        mosaic_upload_tasks, scope_mosaics_to_fields_toml, _read_field_provenance,
    )
    from campfire.deploy.supabase import get_supabase_client, get_user_id_from_token

    profile = imaging_profile(instrument)
    dirs = _resolve_imaging_dirs(instrument, field)
    if not dirs['products'].exists():
        print(f"Error: Products directory not found: {dirs['products']}")
        return {'planned': 0, 'pushed': 0, 'failed': 0, 'skipped': 0}

    available = _discover_filters(dirs)
    if filters:
        # An explicit selection stays a selection: unknown filters are dropped
        # with a warning, and an all-unknown selection pushes NOTHING — falling
        # back to every filter here would turn a typo (--filter f999w) into an
        # unintended full-field transfer.
        missing = [f for f in filters if f not in available]
        if missing:
            print(f"Warning: no products for filter(s): {', '.join(missing)}")
        filters = [f for f in filters if f in available]
        if not filters:
            print("No matching filters — nothing to push.")
            return {'planned': 0, 'pushed': 0, 'failed': 0, 'skipped': 0}
    else:
        filters = available

    want = set(products) if products is not None else {'exposures', 'expmaps', 'mosaics'}
    tasks: list[UploadTask] = []
    if 'exposures' in want:
        exposures = discover_exposures(dirs, filters, profile)
        tasks += list(build_fits_upload_tasks(field, exposures, profile))
        tasks += [t[0] for t in build_upload_tasks(dirs, field, filters, profile)]
    if 'expmaps' in want:
        # The coverage maps and the field layout plot drawn from them: the same
        # files `campfire deploy --field --products expmaps` ships.
        tasks += list(discover_expmap_tasks(dirs, field, filters, profile))
        tasks += list(discover_layout_tasks(dirs, field, profile))
    if 'mosaics' in want:
        # Scope mosaics to the current fields.toml — a stray on-disk tile/epoch must
        # not have its bytes pushed to OSN (they would sit orphaned, un-indexed).
        try:
            scoped_mosaics = scope_mosaics_to_fields_toml(
                deployable_mosaics(discover_mosaics(dirs, field, filters, profile)), field,
                profile.instrument)
        except ValueError as e:
            print(f"Error: {e}")
            return {'planned': 0, 'pushed': 0, 'failed': 0, 'skipped': 0}
        if tiles:
            tile_set = set(tiles)
            found = {m.get('tile') for m in scoped_mosaics}
            missing = sorted(tile_set - found)
            if missing:
                print(f"Warning: no mosaics for tile(s): {', '.join(missing)} "
                      f"(found: {', '.join(sorted(t for t in found if t)) or 'none'})")
            scoped_mosaics = [m for m in scoped_mosaics if m.get('tile') in tile_set]
        tasks += mosaic_upload_tasks(scoped_mosaics)

    print(f"Field: {field} ({profile.label})")
    print(f"  Filters: {', '.join(filters)}")
    print(f"  Products: {', '.join(sorted(want))}" + (f" (tiles: {', '.join(tiles)})" if tiles else ""))
    print(f"  Tree products discovered: {len(tasks)}")
    if not tasks:
        print("  Nothing to push.")
        return {'planned': 0, 'pushed': 0, 'failed': 0, 'skipped': 0}

    client = get_supabase_client(config)
    store = open_reducer_store(config)
    plan, _server_rows = plan_remote_push(client, store, tasks, backend='osn',
                                          apply_backfill=not dry_run)
    print(f"  Plan: {plan.summary()}")

    if dry_run or not plan.to_upload:
        if dry_run and dry_run_note:
            print("Dry run — no changes made.")
        elif not dry_run:
            print("  Cloud already matches local products.")
        return {'planned': len(tasks), 'pushed': 0, 'failed': 0,
                'skipped': len(plan.unchanged)}

    cfpipe_version, _jwst, _crds = _read_field_provenance(dirs, field, filters,
                                                          profile=profile)
    user_id = get_user_id_from_token(config)
    # Transport-compressed uploads (gzipped mosaics) report their stored byte
    # count; the flusher writes it to registry.stored_size_bytes. Wired here as
    # well as in deploy so the slow-link workflow (push heavy bytes first, then
    # deploy dedup-skips them) records it too — deploy never re-uploads.
    stored_sizes: dict[str, int] = {}
    flusher = registration_flusher(
        client, store, plan, backend='osn', deployment_id=None,
        uploaded_by=user_id, cfpipe_version=cfpipe_version,
        stored_sizes=stored_sizes)

    upload_workers = workers or default_upload_workers('osn')
    total_bytes = sum(plan.stats[t.r2_key][1] for t in plan.to_upload
                      if t.r2_key in plan.stats)
    print(f"  Pushing {len(plan.to_upload)} file(s) "
          f"({total_bytes / 1e9:.2f} GB) to OSN...")
    success, failed, failures = upload_files_parallel(
        config, plan.to_upload, desc='Pushing to OSN',
        max_workers=upload_workers, backend='osn', on_success=flusher.add,
        stored_sizes_out=stored_sizes, guard=plan.sending)
    flusher.flush()

    print(f"  Pushed: {success}, Failed: {failed}, "
          f"Skipped (unchanged): {len(plan.unchanged)}")
    for msg in failures[:10]:
        print(f"    Error: {msg}")
    if failed:
        print("  Re-run `campfire push` to retry the failed files "
              "(landed files will dedup-skip).")

    return {'planned': len(tasks), 'pushed': success, 'failed': failed,
            'skipped': len(plan.unchanged)}
