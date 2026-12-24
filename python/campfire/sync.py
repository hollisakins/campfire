"""CAMPFIRE sync engine.

Provides metadata synchronization (catalog pull) and FITS file downloading.
Session creation and manifest fetching are delegated to the ``api`` subpackage.
"""

import hashlib
import json
import sys
import time
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests
from tqdm import tqdm

from .api.session import create_download_session
from .catalog_model import check_catalog_model
from .db.store import DOWNLOADABLE_PRODUCT_TYPES, FINAL_PRODUCT_TYPES
from .exceptions import CampfireError, ClientTooOld, DownloadError, ReleasesOnly


# Single hashing implementation lives in the shared storage core; re-exported
# here for the established import path (store.verify_local_objects, tests).
from .storage.hashing import compute_file_hash  # noqa: E402  (re-export)


def _make_progress(show, unit, desc, position=None):
    """Create a tqdm progress bar and page-complete callback.

    ``position`` pins the bar to a fixed terminal row so the four sync streams
    render as a stable stacked group while they fetch concurrently. When
    ``show`` is False, returns ``(None, None)`` and the paginator skips progress
    reporting entirely.
    """
    if not show:
        return None, None
    pbar = tqdm(unit=unit, desc=desc, position=position, leave=True)

    def callback(fetched, total):
        # total is only known once the first page returns (include_counts); until
        # then the bar renders indeterminate, then snaps to a percentage.
        if total:
            pbar.total = total
        pbar.n = fetched
        pbar.refresh()

    return pbar, callback


def _tombstones_not_refetched(deleted_ids, rows, key):
    """Tombstones minus the rows this walk fetched anyway (``key`` is the
    stream's integer key: ``object_id``, ``spectrum_id``, the registry ``id``).

    ``deleted_ids`` is a snapshot taken on the first page; later pages are
    later snapshots. A row that changed between the two (a spectrum published
    while a multi-page delta was walking, say) is tombstoned by page one and
    re-sent as a normal row by a later page. The fetched row is the newer
    fact, so it wins: deleting it would leave a hole the next incremental
    cursor (already past its timestamp) never fills.
    """
    if not deleted_ids:
        return []
    fetched = {r.get(key) for r in rows}
    return [i for i in deleted_ids if i not in fetched]


def _apply_objects(store, fetched, updated_since, sync_ts):
    """Apply fetched objects to the local store (main-thread write phase).

    Returns (object_count, purged_count, incremental, needs_full_sync).
    ``purged_count`` covers both the full-sync purge and the incremental
    tombstones (soft-deleted or un-published objects the server named).
    """
    all_objects, server_total, deleted_ids = fetched
    incremental = updated_since is not None

    obj_count = store.upsert_objects(all_objects)

    purged = 0
    deleted_ids = _tombstones_not_refetched(deleted_ids, all_objects, "object_id")
    if deleted_ids:
        purged += store.delete_objects_by_ids(deleted_ids)

    # Fallback for what tombstones cannot express (hard deletes, a change in
    # program access): a count mismatch after the delta still forces a full
    # resync. With tombstones this should be rare rather than routine.
    needs_full_sync = False
    if incremental and server_total > 0:
        local_total = store._conn.execute("SELECT COUNT(*) FROM objects").fetchone()[0]
        if local_total != server_total:
            needs_full_sync = True

    if not incremental:
        purged += store.purge_stale_objects(sync_ts)

    return obj_count, purged, incremental, needs_full_sync


def _apply_spectra(store, fetched, updated_since, sync_ts):
    """Apply fetched spectra to the local store.

    Returns (spectra_count, purge_result, incremental). ``purge_result`` is
    the full-sync purge dict, or ``{"purged_spectra": n}`` for the tombstones
    an incremental delta named (revoked spectra, members of a soft-deleted
    object); None when nothing was removed.
    """
    all_spectra, _server_total, deleted_ids = fetched
    incremental = updated_since is not None

    spec_count = store.upsert_spectra(all_spectra)

    purge_result = None
    deleted_ids = _tombstones_not_refetched(deleted_ids, all_spectra, "spectrum_id")
    if deleted_ids:
        n = store.delete_spectra_by_ids(deleted_ids)
        if n:
            purge_result = {"purged_spectra": n}
    if not incremental:
        full = store.purge_stale_spectra(sync_ts)
        if purge_result:
            full["purged_spectra"] = full.get("purged_spectra", 0) + purge_result["purged_spectra"]
        purge_result = full

    return spec_count, purge_result, incremental


def _apply_photometry(store, fetched, updated_since, sync_ts):
    """Apply fetched photometry to the local store.

    Returns (record_count, purged_count).
    """
    all_records, _total_count, _deleted = fetched

    rec_count = store.upsert_photometry(all_records)

    purged = 0
    if updated_since is None:
        purged = store.purge_stale_photometry(sync_ts)

    return rec_count, purged


def _apply_line_fits(store, fetched, updated_since, sync_ts):
    """Apply fetched emission-line fits to the local store.

    Returns (record_count, purged_count).
    """
    all_records, _total_count, _deleted = fetched

    rec_count = store.upsert_line_fits(all_records)

    purged = 0
    if updated_since is None:
        purged = store.purge_stale_line_fits(sync_ts)

    return rec_count, purged


def _sync_tags(api, store, show_progress):
    """Sync tag metadata from the server."""
    try:
        tags_data = api.fetch_tags()
        return store.replace_tags(tags_data)
    except requests.RequestException:
        return 0


def _parse_ts(ts: str) -> Optional[datetime]:
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _next_storage_cursor(previous: Optional[str], rows) -> Optional[str]:
    """The storage walk's cursor after applying ``rows``: the newest server
    ``updated_at`` among them, never behind the cursor the walk started from.
    Only rows this walk fetched count (see ``LocalStore.get_storage_sync_cursor``)."""
    latest, latest_dt = previous, _parse_ts(previous) if previous else None
    for r in rows:
        ts = r.get("updated_at")
        dt = _parse_ts(ts) if ts else None
        if dt is not None and (latest_dt is None or dt > latest_dt):
            latest, latest_dt = ts, dt
    return latest


def _apply_storage(store, fetched, updated_since, sync_ts):
    """Apply the fetched storage_objects mirror to the local store.

    Returns (row_count, purged, orphaned). The full-sync purge is scoped to
    the product kinds this sync walked (``MIRRORED_PRODUCT_TYPES``): rows of
    the intermediate kinds are refreshed per selection by ``pull
    --intermediate`` (see ``refresh_storage_scope``) and must survive a
    catalog sync that never asked for them. Rows of kinds the client cannot
    download at all (sidecar JSON, previews, rate files — the bulk of the
    registry, mirrored by older clients) are dropped on every sync.
    """
    all_rows, _server_total, deleted_ids = fetched
    incremental = updated_since is not None

    n = store.upsert_storage_objects(all_rows)

    purged = store.drop_unmirrored_storage_rows(DOWNLOADABLE_PRODUCT_TYPES)
    orphaned: List[str] = []
    deleted_ids = _tombstones_not_refetched(deleted_ids, all_rows, "id")
    if deleted_ids:
        res = store.delete_storage_objects_by_ids(deleted_ids)
        purged += res["purged"]
        orphaned.extend(res["orphaned_files"])
    if not incremental:
        res = store.purge_stale_storage_objects(
            sync_ts, product_types=list(MIRRORED_PRODUCT_TYPES),
        )
        purged += res["purged"]
        orphaned.extend(res["orphaned_files"])

    return n, purged, orphaned


#: Product kinds `campfire sync` mirrors: the finals the client downloads by
#: default. The registry also carries every spectrum's sidecars (JSON, 1-D
#: JSON, zfit, line fits), previews and rate files — several rows per spectrum
#: that no client command reads — and the intermediates, which are fetched per
#: selection when a pull asks for them (`--products exposures`, ...). Walking only this set is
#: what keeps the storage stream, the largest of the five, proportional to the
#: spectra catalog instead of several times it.
MIRRORED_PRODUCT_TYPES = FINAL_PRODUCT_TYPES

# The kinds the local index was last synced with (``_meta``). The storage walk
# is incremental on ``updated_at`` over the mirrored kinds, so a kind that
# joins the set (another imaging instrument's mosaics, after NIRCam's) has
# registry rows older than the cursor that an incremental walk would never
# return. A sync that
# finds the set grown walks the new kinds once, in full. An index written
# before the set was recorded mirrored the two kinds below.
_MIRRORED_META = "mirrored_product_types"
_MIRRORED_BEFORE_RECORDED = ("nirspec_spec", "nircam_mosaic")


def _newly_mirrored_types(store) -> List[str]:
    """Mirrored kinds the local index has never walked."""
    raw = store.get_meta(_MIRRORED_META)
    try:
        known = set(json.loads(raw)) if raw else set(_MIRRORED_BEFORE_RECORDED)
    except (TypeError, ValueError):
        known = set(_MIRRORED_BEFORE_RECORDED)
    return [t for t in MIRRORED_PRODUCT_TYPES if t not in known]


# The five independent /sync/* catalogs, each pinned to a fixed progress row
# (option A): a stable stacked group so every count stays anchored to a real
# per-entity total instead of a meaningless catalog-wide sum. Fields:
# (result key, APIClient method name, tqdm unit, padded bar label, extra
# keyword arguments for the fetcher).
_FETCH_STREAMS = (
    ("objects", "fetch_all_objects", "obj", "Objects   ", {}),
    ("spectra", "fetch_all_spectra", "spec", "Spectra   ", {}),
    ("storage", "fetch_all_storage", "obj", "Storage   ",
     {"product_types": list(MIRRORED_PRODUCT_TYPES)}),
    ("photometry", "fetch_all_photometry", "rec", "Photometry", {}),
    ("line_fits", "fetch_all_line_fits", "fit", "Line fits ", {}),
)


def _fetch_all_concurrent(api, cursors, use_bars, show_progress, snapshot=None):
    """Fetch the independent /sync/* catalogs concurrently.

    Each stream is network-bound and independent, so wall time collapses from the
    sum of the four fetches toward the slowest single one. The SQLite store is
    single-threaded, so workers only touch the network here; every write happens
    on the caller's thread afterwards. Returns ``{key: (rows, server_total)}``.

    ``snapshot`` turns every walk into that sync snapshot's extras walk (the
    rows a public-scope snapshot cannot carry for this caller).
    """
    snapshot_kwargs = {"snapshot": snapshot} if snapshot is not None else {}
    bars = []
    results: Dict[str, Tuple[List[dict], int]] = {}
    try:
        with ThreadPoolExecutor(max_workers=len(_FETCH_STREAMS)) as executor:
            future_to_key = {}
            for position, (key, method_name, unit, desc, kwargs) in enumerate(_FETCH_STREAMS):
                pbar, callback = _make_progress(use_bars, unit, desc, position=position)
                bars.append(pbar)
                method = getattr(api, method_name)
                future = executor.submit(
                    method, updated_since=cursors[key], on_page_complete=callback,
                    **kwargs, **snapshot_kwargs,
                )
                future_to_key[future] = key
            # Surfaces the first failing stream's exception once the pool drains.
            for future in as_completed(future_to_key):
                results[future_to_key[future]] = future.result()
    finally:
        for pbar in bars:
            if pbar is not None:
                pbar.close()
        if use_bars:
            # Drop the cursor below the (leave=True) stacked bars so whatever the
            # caller prints next doesn't overwrite them.
            sys.stderr.write("\n" * len(_FETCH_STREAMS))
            sys.stderr.flush()

    if show_progress and not use_bars:
        # Non-TTY (CI, redirected logs): no live bars, so emit one completion
        # line per stream instead.
        for key, _method_name, _unit, desc, _kwargs in _FETCH_STREAMS:
            rows = results.get(key, ([], 0, []))[0]
            print(f"  {desc.strip()}: {len(rows):,}", file=sys.stderr)

    return results


_SNAPSHOT_UPSERTS = {
    "objects": "upsert_objects",
    "spectra": "upsert_spectra",
    "storage": "upsert_storage_objects",
    "photometry": "upsert_photometry",
    "line_fits": "upsert_line_fits",
}

#: ``_meta`` key tracking an unfinished snapshot bootstrap across runs:
#: ``{"phase": "loading"}`` while snapshot / extras rows go in (an interrupted
#: load forces the next sync to start over as a full one), then
#: ``{"phase": "catchup", "snapshot_id", "started_at", "purge_ts"}`` until the
#: catch-up walk and the purge complete (an interrupted catch-up resumes from
#: the snapshot's watermark on the next sync, then purges).
_BOOTSTRAP_META = "sync_bootstrap"


def _bootstrap_state(store) -> Optional[dict]:
    raw = store.get_meta(_BOOTSTRAP_META)
    if not isinstance(raw, str) or not raw:
        return None
    try:
        state = json.loads(raw)
    except ValueError:
        return {"phase": "loading"}      # unreadable: start over
    return state if isinstance(state, dict) else {"phase": "loading"}


def _set_bootstrap_state(store, state: Optional[dict]) -> None:
    store.set_meta(_BOOTSTRAP_META, json.dumps(state) if state else "")


def _bootstrap_from_snapshot(api, store, meta_dir: Path, sync_ts: str,
                             use_bars: bool, show_progress: bool) -> Optional[dict]:
    """Load the server's nightly catalog snapshot in place of a full walk.

    1. Download the latest public-scope snapshot and upsert its rows.
    2. Run the extras walk (``snapshot=<id>`` on every stream): rows in this
       caller's non-public programs, objects spanning public and proprietary
       programs (their aggregates must cover everything the caller sees), and
       objects in the caller's private lists (their ``lists`` field). These
       overwrite the snapshot's copies.

    The caller then runs the normal incremental walk from the snapshot's
    ``started_at`` watermark -- everything changed since the build began,
    tombstones included -- and only then purges the mirror rows none of the
    three touched (everything they wrote is stamped after ``sync_ts``). Purging
    last keeps the local bookkeeping of rows the catch-up restores.

    Returns ``{"snapshot_id", "started_at"}``, or None when there is no usable
    snapshot or any step fails; the caller then walks live. The ``_meta``
    bootstrap state makes an interrupted run recover on the next sync.
    """
    from .api.session import create_download_session
    from .snapshot import (SnapshotError, download_snapshot_file,
                           iter_snapshot_rows, validate_snapshot)

    try:
        info = api.get_sync_snapshot()
    except ReleasesOnly:
        raise  # the live walk would be refused too
    except (requests.RequestException, CampfireError) as e:
        print(f"  Catalog snapshot unavailable ({e}); fetching live.", file=sys.stderr)
        return None
    if info is None:
        return None

    snap_dir = meta_dir / "snapshot"
    try:
        files = validate_snapshot(info)
        session = create_download_session(1)
        if show_progress:
            total_mb = sum(f.get("size", 0) for f in files.values()) / 1e6
            print(f"  Downloading catalog snapshot ({total_mb:.0f} MB)...", file=sys.stderr)
        paths = {key: download_snapshot_file(f, snap_dir, session) for key, f in files.items()}

        # From the first row written until the extras are in, the mirror holds
        # a public-scope subset: a run that dies here must not look like a
        # completed sync to the next one.
        _set_bootstrap_state(store, {"phase": "loading"})
        for position, (key, path) in enumerate(paths.items()):
            upsert = getattr(store, _SNAPSHOT_UPSERTS[key])
            pbar = (tqdm(total=files[key].get("rows"), unit="row", position=position,
                         desc=f"Loading {key:<10}", leave=True) if use_bars else None)
            for batch in iter_snapshot_rows(path):
                upsert(batch)
                if pbar is not None:
                    pbar.update(len(batch))
            if pbar is not None:
                pbar.close()
        if use_bars:
            # Park the cursor below the stacked bars (see _fetch_all_concurrent).
            sys.stderr.write("\n" * len(paths))
            sys.stderr.flush()

        snapshot_id = info["snapshot_id"]
        extras = _fetch_all_concurrent(
            api, {key: None for key in _SNAPSHOT_UPSERTS}, use_bars, show_progress,
            snapshot=snapshot_id,
        )
        for key, method in _SNAPSHOT_UPSERTS.items():
            rows = extras[key][0]
            if rows:
                getattr(store, method)(rows)
    except (SnapshotError, requests.RequestException, CampfireError, OSError) as e:
        print(f"  Catalog snapshot bootstrap failed ({e}); fetching live.", file=sys.stderr)
        return None
    finally:
        for leftover in snap_dir.glob("*.jsonl.gz*") if snap_dir.exists() else ():
            leftover.unlink(missing_ok=True)

    _set_bootstrap_state(store, {
        "phase": "catchup", "snapshot_id": snapshot_id,
        "started_at": info["started_at"], "purge_ts": sync_ts,
    })
    return {"snapshot_id": snapshot_id, "started_at": info["started_at"]}


#: ``_meta`` key: hard deletes up to this moment are applied to the local index.
#: The incremental walks cannot see them (a row that is gone has no
#: ``updated_at`` to return), so every sync also asks the server's deletion
#: journal for the ids removed since then.
_DELETIONS_META = "deletions_applied_through"

#: How far before a sync's start its watermark is set. The journal stamps the
#: server's clock at the start of the deleting transaction and the watermark is
#: this machine's, so a delete still in flight, or a clock running fast, would
#: fall behind it for good. Ids listed twice cost nothing: they are gone.
_DELETIONS_OVERLAP = timedelta(hours=1)


def _deletions_since_last_sync(api, store) -> Optional[dict]:
    """Ids hard-deleted on the server since the last completed sync, per stream.

    None when they cannot be known: an index that never recorded a watermark
    (it may hold rows deleted at any time before), or a journal the server has
    already trimmed past it (it reaches back a few nightly snapshots). Only a
    full sync finds the rows to drop then.
    """
    since = store.get_meta(_DELETIONS_META)
    if not isinstance(since, str) or not since:
        return None
    return api.get_sync_deletions(since)


def _apply_deletions(store, deleted: Optional[dict]) -> dict:
    """Drop the rows the server's deletion journal names. Returns counts per
    stream, plus ``orphaned_files`` (local files whose registry row went)."""
    deleted = deleted or {}
    dropped = {"objects": 0, "spectra": 0, "storage": 0, "photometry": 0, "line_fits": 0,
               "orphaned_files": []}
    for stream, method in (
        ("objects", store.delete_objects_by_ids),
        ("spectra", store.delete_spectra_by_ids),
        ("photometry", store.delete_photometry_by_ids),
        ("line_fits", store.delete_line_fits_by_spectrum_ids),
    ):
        if deleted.get(stream):
            dropped[stream] = method(deleted[stream])
    if deleted.get("storage"):
        res = store.delete_storage_objects_by_ids(deleted["storage"])
        dropped["storage"], dropped["orphaned_files"] = res["purged"], res["orphaned_files"]
    return dropped


def _purge_after_bootstrap(store, purge_ts: str) -> dict:
    """The full-sync purge of a snapshot bootstrap, run after its catch-up."""
    purged = {
        "objects": store.purge_stale_objects(purge_ts),
        "spectra": (store.purge_stale_spectra(purge_ts) or {}).get("purged_spectra", 0),
        "photometry": store.purge_stale_photometry(purge_ts),
        "line_fits": store.purge_stale_line_fits(purge_ts),
    }
    storage = store.purge_stale_storage_objects(
        purge_ts, product_types=list(MIRRORED_PRODUCT_TYPES))
    purged["storage"] = storage["purged"] + store.drop_unmirrored_storage_rows(
        DOWNLOADABLE_PRODUCT_TYPES)
    purged["orphaned_files"] = storage["orphaned_files"]
    return purged


#: ``sync_metadata``'s default for ``server_version``: fetch it.
_FETCH_VERSION = object()

#: ``_meta`` keys holding the catalog model the server served at the last sync.
CATALOG_MODEL_META = ("catalog_model_major", "catalog_model_minor")


def fetch_server_version(api) -> Optional[dict]:
    """The server's ``/version`` answer, or None when it cannot be read.

    A sync never stops because this check failed (an older server, a network
    hiccup): only a 426 (:class:`ClientTooOld`) raises, since every later
    request would be refused the same way.
    """
    try:
        data = api.get_version()
    except ClientTooOld:
        raise
    except Exception:  # noqa: BLE001 - the check is advisory
        return None
    return data if isinstance(data, dict) else None


def _record_catalog_model(store, model) -> None:
    """Note the server's catalog model in ``_meta`` after a completed sync."""
    if not isinstance(model, dict):
        return
    for key, field in zip(CATALOG_MODEL_META, ("major", "minor")):
        value = model.get(field)
        if isinstance(value, int) and not isinstance(value, bool):
            store.set_meta(key, str(value))


def sync_metadata(
    api, store, meta_dir: Path,
    show_progress: bool = False,
    full: bool = False,
    use_snapshot: bool = True,
    server_version=_FETCH_VERSION,
) -> dict:
    """Sync the objects + spectra catalog from the server.

    On first sync (or ``full=True``), fetches the entire catalog: from the
    server's nightly catalog snapshot when it offers one (and
    ``use_snapshot``), else by walking every stream. On subsequent syncs,
    only fetches records modified since the last sync (incremental), using
    the server-side ``updated_at`` timestamp, and drops the rows the server
    hard-deleted since then (its deletion journal). When the journal no longer
    reaches back to the last sync, the sync is a full one.

    Before anything else it compares the server's catalog model
    (``catalog_model`` in ``/version``) with the one this client is written
    for and raises :class:`~campfire.catalog_model.CatalogModelMismatch`
    without touching the store when the majors differ. ``server_version`` is
    an answer the caller already fetched (``fetch_server_version``; None when
    it could not be read), so the run asks only once.

    Returns
    -------
    dict
        Summary with keys: observations, objects, spectra, photometry,
        line_fits, tags, stale_count, stale_files, incremental.
    """
    from .db.export import export_catalogs

    if server_version is _FETCH_VERSION:
        server_version = fetch_server_version(api)
    catalog_model = (server_version or {}).get("catalog_model")
    check_catalog_model(catalog_model)

    use_bars = show_progress and sys.stderr.isatty()

    # One timestamp captured before any fetch. Purge removes rows whose
    # _synced_at predates it; every upsert below stamps a strictly later time, so
    # only rows the server no longer returns get purged.
    sync_ts = datetime.now(timezone.utc).isoformat()

    # An earlier run that died mid-bootstrap: a load that never finished makes
    # this a full sync again; a catch-up that never finished resumes below.
    pending = _bootstrap_state(store)
    if pending and pending.get("phase") != "catchup":
        full = True
        pending = None

    # Rows hard-deleted since the last sync. Asked for before the walks: an id
    # on the list never comes back, so no walk below can return it, and what is
    # deleted from here on falls to the next sync (_DELETIONS_OVERLAP).
    deleted = None
    if not full and pending is None:
        deleted = _deletions_since_last_sync(api, store)
        if deleted is None:
            if store.get_max_objects_updated_at() is not None:
                print("  The server cannot list what was deleted since the last sync; "
                      "fetching the full catalog.", file=sys.stderr)
            full = True

    # Incremental cursors are store reads, so resolve them here on the main thread
    # before the workers start (workers must not touch the single-threaded
    # SQLite connection).
    cursors = {
        "objects": None if full else store.get_max_objects_updated_at(),
        "spectra": None if full else store.get_max_spectra_updated_at(),
        # The walk's own recorded cursor, not the mirror's newest row: deploys
        # and on-demand intermediate pulls also write the mirror, and their
        # timestamps would skip rows other reducers registered meanwhile. An
        # index with no recorded cursor walks storage in full once.
        "storage": None if full else store.get_storage_sync_cursor(),
        "photometry": None if full else store.get_max_photometry_updated_at(),
        "line_fits": None if full else store.get_max_line_fits_updated_at(),
    }

    # 0. A full walk starts from the nightly snapshot when there is one; the
    #    walk below then becomes the catch-up from the snapshot's watermark.
    boot = None
    if full or all(c is None for c in cursors.values()):
        pending = None                    # a full walk supersedes any pending catch-up
        if use_snapshot:
            boot = _bootstrap_from_snapshot(api, store, meta_dir, sync_ts,
                                            use_bars, show_progress)
            if boot is None:
                # A failed bootstrap may have loaded rows; the live walk's purge
                # boundary must postdate them.
                sync_ts = datetime.now(timezone.utc).isoformat()
            else:
                pending = _bootstrap_state(store)
    if pending is not None:
        cursors = {key: pending["started_at"] for key in cursors}

    # 1. Fetch all four catalogs concurrently (network only).
    fetched = _fetch_all_concurrent(api, cursors, use_bars, show_progress)

    # 2. Apply to the local store serially (single-threaded SQLite connection),
    #    in few transactions: each costs several round trips on a network drive.
    #    Deletions first: the objects step ends by comparing counts with the
    #    server.
    with store.writing():
        dropped = _apply_deletions(store, deleted)
        obj_count, obj_purged, incremental, needs_full_sync = _apply_objects(
            store, fetched["objects"], cursors["objects"], sync_ts
        )
        spec_count, spec_purge, spec_incremental = _apply_spectra(
            store, fetched["spectra"], cursors["spectra"], sync_ts
        )
        storage_count, storage_purged, storage_orphaned = _apply_storage(
            store, fetched["storage"], cursors["storage"], sync_ts
        )
    # An incremental walk never returns the older rows of a kind this client
    # has only now begun to mirror: fetch those kinds whole, once. (A full walk
    # or a snapshot bootstrap with its catch-up already covers every kind.)
    if pending is None and cursors["storage"] is not None:
        new_kinds = _newly_mirrored_types(store)
        if new_kinds:
            new_rows, _total, _deleted = api.fetch_all_storage(
                updated_since=None, product_types=new_kinds)
            storage_count += store.upsert_storage_objects(new_rows)
    with store.writing():
        phot_count, phot_purged = _apply_photometry(
            store, fetched["photometry"], cursors["photometry"], sync_ts
        )
        lines_count, lines_purged = _apply_line_fits(
            store, fetched["line_fits"], cursors["line_fits"], sync_ts
        )

    # 2b. A snapshot bootstrap finishes only now, after its catch-up: first the
    #     rows hard-deleted since the snapshot's watermark (the catch-up cannot
    #     return a row that no longer exists), then the purge.
    if pending is not None:
        deleted = api.get_sync_deletions(pending["started_at"])
        if deleted is None:
            # The server no longer journals back to this snapshot (a catch-up
            # resumed days later), so rows hard-deleted since it cannot be
            # found. Do not keep a catalog that cannot be vouched for: walk
            # live now, which purges everything the server no longer has.
            _set_bootstrap_state(store, {"phase": "loading"})
            if show_progress:
                print("  Catalog snapshot too old to verify; fetching live.", file=sys.stderr)
            return sync_metadata(api, store, meta_dir, show_progress=show_progress,
                                 full=True, use_snapshot=False,
                                 server_version=server_version)
        dropped = _apply_deletions(store, deleted)
        purged = _purge_after_bootstrap(store, pending["purge_ts"])
        dropped = {key: dropped[key] + purged[key] for key in dropped}
        # The catch-up's count check ran before the purge; redo it on the
        # purged mirror.
        server_total = fetched["objects"][1]
        local_total = store._conn.execute("SELECT COUNT(*) FROM objects").fetchone()[0]
        needs_full_sync = server_total > 0 and local_total != server_total
        store.set_meta("snapshot_id", str(pending["snapshot_id"]))
        store.set_meta("snapshot_started_at", pending["started_at"])
    obj_purged += dropped["objects"]
    storage_purged += dropped["storage"]
    phot_purged += dropped["photometry"]
    lines_purged += dropped["line_fits"]
    if dropped["spectra"]:
        spec_purge = spec_purge or {}
        spec_purge["purged_spectra"] = spec_purge.get("purged_spectra", 0) + dropped["spectra"]
    storage_orphaned = list(storage_orphaned) + dropped["orphaned_files"]
    # Every walk that got here completed: nothing left to recover.
    with store.writing():
        _set_bootstrap_state(store, None)
        store.set_meta(_DELETIONS_META,
                       (datetime.fromisoformat(sync_ts) - _DELETIONS_OVERLAP).isoformat())
        store.set_storage_sync_cursor(
            _next_storage_cursor(cursors["storage"], fetched["storage"][0]))
        store.set_meta(_MIRRORED_META, json.dumps(sorted(MIRRORED_PRODUCT_TYPES)))
        _record_catalog_model(store, catalog_model)

    # 3. Sync tag metadata (single request), then export CSVs.
    tags_count = _sync_tags(api, store, show_progress)

    export_catalogs(store, meta_dir)

    # 4. Detect stale local files (only the server's copy moved, via the mirror)
    stale = store.get_stale_objects()

    obs_set = set(store.get_synced_observations())

    result = {
        "observations": len(obs_set),
        "objects": obj_count,
        "objects_purged": obj_purged,
        "spectra": spec_count,
        "storage_objects": storage_count,
        "storage_purged": storage_purged,
        "photometry": phot_count,
        "photometry_purged": phot_purged,
        "line_fits": lines_count,
        "line_fits_purged": lines_purged,
        "tags": tags_count,
        "stale_count": len(stale),
        "stale_files": stale,
        "incremental": incremental and spec_incremental and pending is None,
        "needs_full_sync": needs_full_sync,
    }
    if pending is not None:
        result["snapshot_id"] = pending["snapshot_id"]
    if spec_purge and spec_purge.get("purged_spectra"):
        result["purged_spectra"] = spec_purge["purged_spectra"]
    if storage_orphaned:
        result["orphaned_files"] = storage_orphaned

    return result


def refresh_storage_scope(
    api, store,
    *,
    product_types: List[str],
    observations: Optional[List[str]] = None,
    fields: Optional[List[str]] = None,
    show_progress: bool = False,
) -> dict:
    """Bring one slice of the storage mirror up to date, non-incrementally.

    ``campfire sync`` mirrors finals only (``MIRRORED_PRODUCT_TYPES``); the
    intermediate kinds are fetched here, for the observations / fields a
    pull that names them in ``--products`` is about to act on, so a user who never pulls
    intermediates never pages through them. The walk is a full one for the
    slice (no ``updated_since``), after which mirror rows in the same slice the
    server no longer returned are purged — the same tree-shaped reconciliation
    a full sync does, restricted to (product kinds x scope).

    Returns ``{"rows": n, "purged": n, "orphaned_files": [...]}``.
    """
    sync_ts = datetime.now(timezone.utc).isoformat()
    pbar, callback = _make_progress(
        show_progress and sys.stderr.isatty(), "obj", "Intermediates",
    )
    try:
        rows, _total, _deleted = api.fetch_all_storage(
            updated_since=None, on_page_complete=callback,
            product_types=list(product_types),
            observations=list(observations) if observations else None,
            fields=list(fields) if fields else None,
        )
    finally:
        if pbar is not None:
            pbar.close()

    n = store.upsert_storage_objects(rows)
    res = store.purge_stale_storage_objects(
        sync_ts, product_types=list(product_types),
        observations=list(observations) if observations else None,
        fields=list(fields) if fields else None,
    )
    return {"rows": n, "purged": res["purged"], "orphaned_files": res["orphaned_files"]}


def _download_and_verify_key(
    obj: dict,
    download_url: str,
    products_dir: Path,
    download_session: requests.Session,
) -> dict:
    """Download one storage object, verify its hash, return local-state dict.

    The destination is derived from the object's storage key via the shared
    layout contract (``products_relpath``), so every product type lands in the
    same tree the pipeline writes and deploy reads (``products/nirspec/<obs>/…``).

    Compressed products (nircam_mosaic FITS, a ``.fits.gz`` key) are gzipped in
    the bucket but stored *plain* on disk: the stream is decompressed on the way
    in, so the local tree is uniformly uncompressed and the bytes we write+hash
    are the decompressed content — matching the registry ``content_hash`` /
    ``size_bytes`` (both describe the plain ``.fits``). ``products_relpath``
    already strips the ``.gz`` from the destination path.

    A planned row (``storage.pull_plan``) carries the stat its destination had
    when it was judged replaceable: a file that changed since (a reduction
    running meanwhile) is kept, and the download fails. A ``forced`` row's file
    is set aside.
    """
    from .config import products_relpath
    from .storage.pull_plan import local_stat, same_stat, set_aside
    from campfire_layout import is_compressed_key

    key = obj["storage_key"]
    rel = products_relpath(key)
    local_path = products_dir / rel
    local_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = local_path.with_name(local_path.name + ".tmp")

    # Decompress in-flight for a gzipped object. We stored it with content-type
    # application/gzip (NOT Content-Encoding: gzip), so requests does not
    # transparently inflate it — iter_content yields the raw gzip bytes and this
    # decompressor is the only inflate in the path.
    decompressor = (zlib.decompressobj(16 + zlib.MAX_WBITS)
                    if is_compressed_key(key) else None)

    expected = obj.get("content_hash")
    try:
        response = download_session.get(download_url, stream=True, timeout=300)
        response.raise_for_status()

        hasher = hashlib.sha256()
        with open(tmp_path, "wb") as f:
            for chunk in response.iter_content(chunk_size=65536):
                if decompressor is not None:
                    chunk = decompressor.decompress(chunk)
                    if not chunk:
                        continue
                f.write(chunk)
                hasher.update(chunk)
            if decompressor is not None:
                tail = decompressor.flush()
                if tail:
                    f.write(tail)
                    hasher.update(tail)
                if not decompressor.eof:
                    # a gzip stream cut short: no hash may be there to catch it
                    raise zlib.error("the gzip stream ended before its end of stream")

        computed_hash = f"sha256:{hasher.hexdigest()}"

        # Only verify against authoritative sha256: hashes (etag: rows are
        # provisional bucket metadata, not a content digest).
        if expected and expected.startswith("sha256:") and computed_hash != expected:
            tmp_path.unlink()
            raise DownloadError(
                f"Hash mismatch for {key}: expected {expected}, got {computed_hash}"
            )

        if "local_stat" in obj:
            if not same_stat(local_stat(local_path), obj["local_stat"]):
                tmp_path.unlink()
                raise DownloadError("the file on this machine changed during the pull; kept")
            if obj["status"] == "forced":
                set_aside(local_path, obj["local_file_hash"])
        tmp_path.rename(local_path)
        st = local_path.stat()
        return {
            "storage_key": key,
            "local_path": str(local_path.relative_to(products_dir)),
            "local_file_hash": computed_hash,
            "local_file_size": st.st_size,
            "local_file_mtime": st.st_mtime,
        }
    except DownloadError:
        raise
    except (requests.RequestException, zlib.error) as e:
        if tmp_path.exists():
            tmp_path.unlink()
        raise DownloadError(f"Failed to download {key}: {e}")


#: How often a download records the files it finished.
RECORD_EVERY_S = 5.0


def download_objects(
    api_client,
    observations: List[str],
    product_types: List[str],
    store,
    products_dir: Path,
    max_workers: int = 4,
    dry_run: bool = False,
    download_session: Optional[requests.Session] = None,
    gratings: Optional[List[str]] = None,
    fields: Optional[List[str]] = None,
    filters: Optional[List[str]] = None,
    dr: Optional[str] = None,
    tiles: Optional[List[str]] = None,
    stale_only: bool = False,
    force: bool = False,
    plan=None,
) -> dict:
    """Download storage objects for the given observations/fields + product types.

    The single, product-type-agnostic download engine: plan locally from the
    storage_objects mirror, presign the to-download set, fetch in parallel,
    verify ``content_hash``, and record local state. Files changed on this
    machine since they were last downloaded or pushed are kept, and counted in
    ``kept``; ``force`` sets them aside and replaces them
    (``storage.pull_plan``). *plan* is a :class:`~campfire.storage.pull_plan.PullPlan`
    the caller already made, and stands for the selection. ``fields`` selects
    field-scoped NIRCam rows (``observation IS NULL``); ``filters`` narrows those
    to specific NIRCam filters and ``tiles`` their mosaics to specific tiles. Used for NIRSpec finals, intermediates, and
    NIRCam alike. With ``dr=<tag>`` (``campfire pull spec --dr``) the store is the
    release's, the urls are the release's archived copies, and the verified
    ``content_hash`` is the hash of those bytes (the release store carries it).
    A release tree holds the release's bytes and nothing else, so any other file
    in it is replaced.
    """
    from .storage.pull_plan import PullPlan, plan_pull

    if plan is None:
        pending = store.get_pending_objects(
            observations=list(observations),
            product_types=list(product_types),
            gratings=gratings,
            fields=list(fields) if fields else None,
            filters=list(filters) if filters else None,
            tiles=list(tiles) if tiles else None,
            stale_only=stale_only,
            unconfirmed=force,
        )
        plan = PullPlan(fetch=pending) if dr else plan_pull(store, pending, products_dir, force=force)
    to_download = plan.rows

    stats = {
        "to_download": len(to_download),
        "download_bytes": sum(r.get("size_bytes") or 0 for r in to_download),
        "downloaded": 0,
        "failed": 0,
        "unauthorized": 0,
        "kept": len(plan.kept),
        "by_observation": {obs: len(rows) for obs, rows in plan.fetch.items()},
    }

    if dry_run or not to_download:
        return stats

    products_dir.mkdir(parents=True, exist_ok=True)

    keys = [r["storage_key"] for r in to_download]
    urls = api_client.presign_keys(keys, dr=dr) if dr else api_client.presign_keys(keys)
    fetchable = [r for r in to_download if r["storage_key"] in urls]
    stats["unauthorized"] = len(to_download) - len(fetchable)

    dl_session = download_session or create_download_session(max_workers)

    # Shared transfer harness: workers only touch the network/disk; the
    # bookkeeping runs on this thread (the SQLite store is single-threaded),
    # every few seconds: a write costs many round trips on a network drive.
    from .storage.transfer import run_transfers

    done: List[dict] = []
    recorded_at = time.monotonic()

    def _record(obj: dict, result: dict) -> None:
        nonlocal recorded_at
        done.append(result)
        if time.monotonic() - recorded_at > RECORD_EVERY_S:
            store.mark_objects_synced(done)
            done.clear()
            recorded_at = time.monotonic()

    def _report(obj: dict, e: Exception) -> None:
        tqdm.write(f"  Failed: {obj['storage_key']}: {e}")

    try:
        result = run_transfers(
            fetchable,
            lambda r: _download_and_verify_key(
                r, urls[r["storage_key"]], products_dir, dl_session),
            max_workers=max_workers,
            desc="Downloading",
            label=lambda r: r["storage_key"],
            on_success=_record,
            on_failure=_report,
        )
    finally:                        # an interrupted run resumes after its last file
        if done:
            store.mark_objects_synced(done)
    stats["downloaded"] = result.succeeded
    stats["failed"] = result.failed

    return stats


def format_size(size_bytes: int) -> str:
    """Format byte count as human-readable string."""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    elif size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    else:
        return f"{size_bytes / (1024 * 1024 * 1024):.2f} GB"
