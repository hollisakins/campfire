"""
storage_objects registry — the shadow index of cloud storage (epic #210, F1).

Every object CAMPFIRE deploys to the data bucket gets one row here, keyed by its
canonical storage key (from the ``campfire_layout`` contract). The registry is
written by deploy (``build_registry_rows`` + ``upsert_storage_objects``, called
from the deploy hooks after a successful upload) and verified against the live
DB pointers and bucket contents by ``campfire verify --cloud``
(``cloud_reconcile_report``). The one-time A1/A2 migration machinery (backfill /
R2→OSN copy / prune, formerly the ``campfire deploy registry`` CLI subgroup)
was removed after the migrations completed (issue #371).

content_hash is scheme-prefixed: ``sha256:<hex>`` is authoritative (we hash the
local file we just uploaded); ``etag:<hex>`` is provisional, taken from an S3
``LIST``/``HEAD`` (no GET) by the retired migration-era backfill — the A1
copy+verify pass (#215) upgraded ``etag:`` → ``sha256:`` as it read the bytes.

Tiles are intentionally **not** registered per-object (decision F1-B): they stay
on R2, number in the tens of thousands per field/filter, and are already
byte-aggregated in ``map_layers.total_size_bytes`` (the budget RPC unions both).
"""

from __future__ import annotations

from campfire.deploy.url_batches import url_batches

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator, Optional

from tqdm import tqdm

from campfire_layout import (
    ARCHIVE_ROOT,
    KeyScheme,
    LayoutError,
    bucket_for,
    is_writable_key,
    key_for_parsed,
    parse_key,
    storage_key,
)
from campfire_layout.products import get as get_product

from campfire.deploy.r2 import UploadTask
from campfire.modality import exposure_types

# Supabase upsert batch size — matches batch_upsert_spectra.
UPSERT_BATCH = 500

# Dead products that must NOT be registered: rgb/sed static cutouts are superseded
# by the on-the-fly /api/v1/cutout API and aren't served anywhere. row_for_key skips
# them, so neither deploy nor backfill ever indexes them.
UNREGISTERED_PRODUCT_TYPES = frozenset({'rgb', 'sed'})


# ---------------------------------------------------------------------------
# Hashing — single implementation lives in campfire.storage.hashing; these
# names are re-exported here for the deploy-side callers (and tests) that
# import them from the registry module.
# ---------------------------------------------------------------------------

from campfire.storage.hashing import (  # noqa: E402  (re-export)
    default_hash_workers,
    hash_file,
    hash_files_parallel,
)
from campfire.storage.pull_plan import local_stat, same_stat  # noqa: E402


def normalize_sha256(file_hash: str | None) -> str | None:
    """Coerce a stored file hash to a single ``'sha256:<hex>'`` content_hash token.

    Deploy stores ``spectra.file_hash`` **already scheme-prefixed** (``sha256:<hex>``,
    from :func:`hash_file`), so a naive ``f"sha256:{file_hash}"`` would DOUBLE the
    prefix (``sha256:sha256:<hex>``) — which slips past the ``^(sha256|etag):``
    CHECK but then never matches a freshly-computed hash, breaking copy-verify and
    download-verify. Idempotent and defensive: collapses any number of leading
    ``sha256:`` prefixes to exactly one (so a pre-doubled value is repaired rather
    than propagated), prepends ``sha256:`` to a bare hex digest, and returns None
    for an empty value.
    """
    if not file_hash:
        return None
    h = file_hash.strip()
    while h.startswith('sha256:'):
        h = h[len('sha256:'):]
    return f"sha256:{h}" if h else None


def normalize_etag(etag: str | None) -> str | None:
    """Coerce an S3 ETag to a ``'etag:<hex>'`` content_hash token.

    S3 returns the ETag wrapped in double quotes (and multipart uploads append a
    ``-<partcount>`` suffix that is not an md5 — still fine as a provisional
    token). Returns None for a missing/empty ETag.
    """
    if not etag:
        return None
    cleaned = etag.strip().strip('"')
    if not cleaned:
        return None
    return f"etag:{cleaned}"


# ---------------------------------------------------------------------------
# Key → row mapping
# ---------------------------------------------------------------------------

# One current object per exposure: the kinds whose file name stem is the
# exposure's natural key (every imaging instrument's canonical exposure).
_EXPOSURE_REF_TYPES = frozenset(
    {'nirspec_spectrum_exposure', 'nirspec_rate'} | set(exposure_types()))


def _exposure_ref_for(product_type: str, filename: str) -> str | None:
    """Stable per-exposure reference for exposure-level intermediates (epic #210/#261).

    For ``nirspec_spectrum_exposure`` the canonical filename
    (``{root}_{nod}_nrs[12]_{source}.fits``) IS the natural unique exposure key, for
    ``nircam_exposure`` the JWST rootname (``jw..._nrc{a,b}{1-4,long}.fits``) is, and
    for ``nirspec_rate`` the rate rootname stem (``jw..._nrsN_rate``, one per
    exposure×detector) is, so the ref is the filename stem (drop ``.fits``). Backs
    the partial-unique ``(product_type, exposure_ref) WHERE status='active'`` registry
    contract (one current object per product/exposure). None for non-exposure products
    (their exposure_ref stays NULL; NULLs are distinct, so finals never collide).
    """
    if product_type in _EXPOSURE_REF_TYPES and filename.endswith('.fits'):
        return filename[: -len('.fits')]
    return None


def _spectrum_name_for(filename: str) -> str | None:
    """Derive the owning spectrum's name from a spectrum-family filename.

    Mirrors the ``spectra.spectrum_name`` GENERATED column (strip the trailing
    ``_spec.fits``); spectrum JSON (``_spec.json``) belongs to the same spectrum.
    Returns None for products that aren't tied to a single spectrum (zfit, rgb,
    sed, photometry, nircam previews). The 1-D sidecar (``_spec_1d.json``,
    #508) belongs to its spectrum like the full JSON does.
    """
    for suffix in ('_spec.fits', '_spec_1d.json', '_spec.json'):
        if filename.endswith(suffix):
            return filename[: -len(suffix)]
    return None


def row_for_key(
    storage_key: str,
    *,
    backend: str,
    content_hash: str,
    size_bytes: int,
    content_type: str,
    deployment_id: Optional[int] = None,
    uploaded_by: Optional[str] = None,
    cfpipe_version: Optional[str] = None,
    status: str = 'active',
    bucket: Optional[str] = None,
    sci_dq_hash: Optional[str] = None,
    wcs_hash: Optional[str] = None,
    err_hash: Optional[str] = None,
    stored_size_bytes: Optional[int] = None,
    science_hash: Optional[str] = None,
) -> dict | None:
    """Build one ``storage_objects`` row dict from a storage key + integrity info.

    Resolves ``product_type``/scope from the key via the ``campfire_layout``
    contract — no ad-hoc parsing. Returns None for keys that should not be
    registered (tiles, dead rgb/sed products, or non-cloud products), so callers
    can ``filter(None)``.
    """
    parsed = parse_key(storage_key, bucket=bucket)
    if not parsed.is_live:
        # Archive rows (archive/<sha>/<relpath>) are registered by the server-side
        # retain / freeze steps with their own columns (P2). Building a live row
        # for one here would record the live product/scope under an archive key.
        raise LayoutError(f"row_for_key: '{storage_key}' is an archive key; not a live registry row")
    product_type = parsed.product_type
    obj_bucket = bucket or bucket_for(product_type)

    # Decision F1-B: tiles are not indexed per-object.
    if obj_bucket == 'tiles':
        return None

    # Dead products (rgb/sed) are never registered — single source of truth, so both
    # deploy hooks and backfill/orphan adoption skip them.
    if product_type in UNREGISTERED_PRODUCT_TYPES:
        return None

    spec = get_product(product_type)
    instrument = spec.instrument.value if spec.instrument is not None else None
    scope = parsed.scope

    # updated_at bumps on re-deploy so freshness is visible; created_at is left to
    # the column default (preserved across the on-conflict update — it is not in
    # the payload).
    now_iso = datetime.now(timezone.utc).isoformat()

    return {
        'backend': backend,
        'bucket': obj_bucket,
        'storage_key': storage_key,
        'content_hash': content_hash,
        # Science-only change-detection digest (epic #261, N1). Only NIRCam
        # canonical exposures carry one today; None leaves the column NULL.
        'sci_dq_hash': sci_dq_hash,
        # The rest of the same change-detection identity: a re-aligned exposure
        # has identical SCI/DQ pixels and a different WCS, one whose variances
        # were refitted differs in ERR and VAR_* alone, and without these
        # neither ever reaches the cloud. NULL for everything that compares on
        # the whole-file hash.
        'wcs_hash': wcs_hash,
        'err_hash': err_hash,
        # Science-content hash (P0b, NIRSpec FITS finals and line-fit products):
        # the identity that survives the DR stamp and CMPFRTIM reruns. NULL for
        # everything else; see campfire_pipeline.metadata.science_hash.
        'science_hash': science_hash,
        'size_bytes': int(size_bytes),
        # Bytes as stored in the bucket for transport-compressed products
        # (gzipped mosaic FITS); NULL = stored verbatim (== size_bytes, which
        # stays the LOGICAL uncompressed size the sync engine's dedup and stat
        # fast-path compare against local plain files).
        'stored_size_bytes': stored_size_bytes,
        'content_type': content_type,
        'product_type': product_type,
        'instrument': instrument,
        'status': status,
        'observation': scope.obs,
        'field': scope.field,
        # Typed scope column for per-filter NIRCam products (mosaic/exposure/
        # expmap/previews); None for NIRSpec and field-level products. Lets the
        # registry + download plan scope by filter without parsing keys.
        'filter': scope.filt,
        'spectrum_name': _spectrum_name_for(parsed.filename),
        # Exposure-level intermediates (nirspec_spectrum_exposure) carry a stable
        # exposure_ref (filename stem) backing the partial-unique registry contract;
        # finals/previews leave it NULL (NULLs are distinct, so they never collide).
        'exposure_ref': _exposure_ref_for(product_type, parsed.filename),
        'deployment_id': deployment_id,
        'cfpipe_version': cfpipe_version,
        'uploaded_by': uploaded_by,
        'updated_at': now_iso,
    }


def build_registry_rows(
    tasks: Iterable[UploadTask],
    *,
    backend: str,
    deployment_id: Optional[int] = None,
    uploaded_by: Optional[str] = None,
    cfpipe_version: Optional[str] = None,
    succeeded_keys: Optional[set[str]] = None,
    sci_dq_hashes: Optional[dict[str, str]] = None,
    wcs_hashes: Optional[dict[str, str]] = None,
    err_hashes: Optional[dict[str, str]] = None,
    max_workers: Optional[int] = None,
    precomputed: Optional[dict[str, tuple[str, int]]] = None,
    stored_sizes: Optional[dict[str, int]] = None,
) -> list[dict]:
    """Build ``storage_objects`` rows for the objects an upload actually landed.

    For each :class:`UploadTask` whose ``r2_key`` is in ``succeeded_keys`` (or
    all, if ``succeeded_keys`` is None), hashes the local file and maps the key
    to a row via :func:`row_for_key`. Tiles and non-cloud products are skipped.

    The whole-file hashing runs across a thread pool (``max_workers``, default
    :func:`default_hash_workers`) — for a field's worth of exposures this
    registration read is I/O-bound and was a serial bottleneck after upload.

    ``sci_dq_hashes`` optionally supplies a precomputed ``sha256:<hex>`` science-only
    digest per storage key (NIRCam exposures, epic #261) — the ``content_hash`` is
    still the whole-file sha256, but ``sci_dq_hash`` carries the science-only digest
    that change-detection compares against. ``wcs_hashes`` and ``err_hashes`` supply
    the digests that go with it; together they are the exposure identity
    (``campfire.storage.plan``).

    ``precomputed`` optionally supplies ``{r2_key: ('sha256:<hex>', size)}``
    whole-file digests already computed upstream (the push planner hashes
    changed files to decide the upload, ``PushPlan.sending`` the rest) — those
    files are not re-read here. A file that a reduction can rewrite meanwhile
    must come with its hash: what is read here may not be what was uploaded.
    """
    sci_dq_hashes = sci_dq_hashes or {}
    wcs_hashes = wcs_hashes or {}
    err_hashes = err_hashes or {}
    precomputed = precomputed or {}
    stored_sizes = stored_sizes or {}
    selected: list[tuple[UploadTask, Path]] = []
    for task in tasks:
        if succeeded_keys is not None and task.r2_key not in succeeded_keys:
            continue
        local = Path(task.local_path)
        if not local.exists():
            continue
        selected.append((task, local))

    hashed = hash_files_parallel(
        (local for task, local in selected if task.r2_key not in precomputed),
        max_workers=max_workers,
    )

    rows: list[dict] = []
    for task, local in selected:
        content_hash, size_bytes = precomputed.get(task.r2_key) or hashed[local]
        row = row_for_key(
            task.r2_key,
            backend=backend,
            content_hash=content_hash,
            size_bytes=size_bytes,
            content_type=task.content_type,
            deployment_id=deployment_id,
            uploaded_by=uploaded_by,
            cfpipe_version=cfpipe_version,
            sci_dq_hash=sci_dq_hashes.get(task.r2_key),
            wcs_hash=wcs_hashes.get(task.r2_key),
            err_hash=err_hashes.get(task.r2_key),
            stored_size_bytes=stored_sizes.get(task.r2_key),
            science_hash=_science_hash_for(task.r2_key, local),
        )
        if row is not None:
            rows.append(row)
    return rows


#: Product types whose registry row carries a science-content hash (P0b).
SCIENCE_HASH_PRODUCT_TYPES = frozenset({'nirspec_spec', 'nirspec_lines'})


def _science_hash_for(key: str, local: Path) -> Optional[str]:
    """Science hash for NIRSpec FITS products, None otherwise (or when the
    pipeline package is not installed, which the base client install allows)."""
    try:
        product_type = parse_key(key).product_type
    except LayoutError:
        return None
    if product_type not in SCIENCE_HASH_PRODUCT_TYPES:
        return None
    try:
        from campfire_pipeline.metadata.science_hash import science_hash
    except ImportError:
        return None
    try:
        return science_hash(local)
    except Exception as e:  # noqa: BLE001 — a bad FITS must not abort registration
        print(f"  Warning: no science hash for {key}: {e}")
        return None


def set_active_deployment(client, keys: list[str], deployment_id: int) -> int:
    """Point active registry rows at a deployment without re-uploading (epic #261).

    Re-deploying a NIRCam field records a NEW deployment, but exposures/mosaics whose
    bytes are unchanged are dedup-skipped (not re-registered), so their rows would
    keep the PRIOR deployment_id — and thus its (possibly draft) visibility. This
    re-points those skipped rows to the current deployment so a publish or re-deploy
    flips the whole field's visibility consistently. Chunked; returns keys touched.
    """
    if not keys:
        return 0
    for chunk in url_batches(keys):
        (client.table('storage_objects')
         .update({'deployment_id': deployment_id})
         .in_('storage_key', chunk).eq('status', 'active').execute())
    return len(keys)


def cloud_mosaic_keys(client, field: str, instrument: str) -> set[str]:
    """The storage keys of the field's mosaics the cloud holds for
    *instrument*: every tile, filter, pixel scale and epoch, draft or
    published (a draft mosaic names its catalog too; a revoked one is in no
    release). An epoch that is another mosaic under a second name shares its
    key."""
    out: set[str] = set()
    page = 1000
    for start in range(0, 1_000_000, page):
        rows = (client.table('mosaics').select('file_path')
                .eq('field', field).eq('instrument', instrument)
                .neq('deploy_status', 'revoked')
                .order('mosaic_id').range(start, start + page - 1).execute().data) or []
        out.update(r['file_path'] for r in rows if r.get('file_path'))
        if len(rows) < page:
            break
    return out


def supersede_unused_align_catalogs(client, field: str, keep_keys: set[str], *,
                                    product_type: str = 'nircam_align_catalog') -> int:
    """Mark a field's live alignment catalog copies outside *keep_keys* as
    superseded; returns how many. *product_type* is one instrument's
    ``<instrument>_align_catalog``: another instrument's copies are not touched.

    A copy is named by its content (``astrom_cat_<sha12>_<name>``), so a field
    re-aligned to another catalog registers a new key and the old row would
    stay active for good; a release freeze takes every active field row. The
    bytes stay in the bucket, and releases that already froze the old copy keep
    their archived one. A key that comes back is registered active again.

    A copy a release has frozen and not archived yet is left active: the byte
    pass reads a member from its live row, and a superseded row is no source
    (the same reason a deploy copies such an object before overwriting it,
    ``deploy/retain.py``; nothing is overwritten here, so nothing is copied).
    The next whole-field deploy after that release is archived retires it. If
    the server cannot say what releases still need, nothing is superseded.
    """
    resp = (client.table('storage_objects')
            .select('id, storage_key, content_hash')
            .eq('field', field).eq('product_type', product_type)
            .eq('root', 'live').eq('status', 'active')
            .execute())
    stale = [r for r in (resp.data or []) if r['storage_key'] not in keep_keys]
    if not stale:
        return 0
    from campfire.deploy.retain import required_hashes
    try:
        needed = required_hashes(client, [r['content_hash'] for r in stale if r.get('content_hash')])
    except Exception:  # noqa: BLE001 - superseding is tidying; never worth stranding a release
        return 0
    ids = [r['id'] for r in stale if r.get('content_hash') not in needed]
    if ids:
        (client.table('storage_objects')
         .update({'status': 'superseded'})
         .in_('id', ids).eq('status', 'active').execute())
    return len(ids)


def backfill_exposure_digests(client, entries: list[tuple[str, str, dict]], *,
                              progress: bool = False) -> int:
    """Fill in the digests that legacy exposure rows lack.

    ``entries`` is ``PushPlan.backfill``: keys whose cloud object is byte-identical
    to the local file (whole-file sha256 == the row's ``content_hash``), so the
    local digests describe the cloud copy too. Writing them costs no transfer and
    completes the row's exposure identity, so the *next* push compares on all of
    it.

    Guarded with the ``content_hash`` the proof was made for and ``IS NULL``, so
    this can only ever fill a hole: a row another reducer has since re-uploaded
    is left alone rather than being stamped with ours. One request per exposure
    (each has digests of its own), once in the life of a row. Returns the number
    of rows written.
    """
    written = 0
    for key, content_hash, digests in tqdm(entries, desc='Completing exposure rows', unit='row',
                                           disable=not progress):
        q = (client.table('storage_objects').update(digests)
             .eq('storage_key', key).eq('status', 'active').eq('content_hash', content_hash))
        for column in digests:
            q = q.is_(column, 'null')
        written += len(q.execute().data or [])
    return written


def lacks_err_hash(exc: Exception) -> bool:
    """Whether *exc* is the answer of a server without ``storage_objects.err_hash``:
    its migration arrives with a release, and a client from ``dev`` is ahead of it.
    Such a push works without the column."""
    return getattr(exc, 'code', None) in ('42703', 'PGRST204') and 'err_hash' in str(exc)


def fetch_active_content_hashes(client, keys: list[str]) -> dict[str, str]:
    """Return ``{storage_key: content_hash}`` for the active registry rows among *keys*.

    The whole-file change-detection read for the NIRCam mosaic dedup (epic #261,
    N2): deploy skips re-uploading a mosaic whose bytes are unchanged. Only rows
    with an authoritative ``sha256:`` hash are returned (a provisional ``etag:``
    can't be compared to a fresh local sha256, so those always re-upload).
    """
    if not keys:
        return {}
    out: dict[str, str] = {}
    for chunk in url_batches(keys):
        resp = (
            client.table('storage_objects')
            .select('storage_key, content_hash')
            .in_('storage_key', chunk)
            .eq('status', 'active')
            .execute()
        )
        for r in (resp.data or []):
            h = r.get('content_hash')
            if h and h.startswith('sha256:'):
                out[r['storage_key']] = h
    return out


def fetch_active_sci_dq_hashes(client, keys: list[str]) -> dict[str, str]:
    """Return ``{storage_key: sci_dq_hash}`` for the active registry rows among *keys*.

    The change-detection read for the NIRCam exposure dedup (epic #261, N1): deploy
    compares each candidate exposure's local ``sha256(SCI+DQ)`` against the stored
    digest and skips the upload when they match. Only rows that both exist and carry
    a non-NULL ``sci_dq_hash`` are returned, so a first-time deploy (or a legacy row
    with no digest) always re-uploads. Chunked to keep the ``in_`` filter small.
    """
    if not keys:
        return {}
    out: dict[str, str] = {}
    for chunk in url_batches(keys):
        resp = (
            client.table('storage_objects')
            .select('storage_key, sci_dq_hash')
            .in_('storage_key', chunk)
            .eq('status', 'active')
            .execute()
        )
        for r in (resp.data or []):
            if r.get('sci_dq_hash'):
                out[r['storage_key']] = r['sci_dq_hash']
    return out


class ExposureHeldByRelease(RuntimeError):
    """An exposure's current registry row is one a data release still needs."""


def supersede_exposure_conflicts(client, rows: list[dict]) -> dict[str, int]:
    """Retire the active rows another key holds for the exposures in *rows*.

    The registry keeps one current object per ``(product_type, exposure_ref)``
    (``idx_storage_objects_product_exposure_active``), but the ref is the JWST
    filename stem and carries no observation. A re-reduction deployed under a new
    observation name (a rename, a split) re-uploads the same exposures under new
    keys while the old observation is still live -- the window
    ``deploy rename-migrate`` needs -- and its registry upsert would violate the
    index. The incoming row is the current one, so the other key's row is marked
    ``superseded``: its bytes stay where they are (nothing collects superseded
    objects), and ``deploy remove`` of the old observation deletes them with the
    rest of its live rows, whatever their status.

    A row a data release has frozen and not archived yet is never superseded (the
    byte pass reads a member from its live row; see :func:`supersede_align_catalog`).
    That raises :class:`ExposureHeldByRelease` instead, as does a server that cannot
    say what releases need. Returns ``{observation: rows superseded}``.
    """
    wanted: dict[str, dict[str, tuple]] = {}
    for r in rows:
        ref = r.get('exposure_ref')
        if ref:
            wanted.setdefault(r['product_type'], {})[ref] = (
                r.get('backend'), r.get('bucket'), r['storage_key'])
    stale: list[dict] = []
    for product_type, refs in wanted.items():
        for chunk in url_batches(sorted(refs)):
            resp = (client.table('storage_objects')
                    .select('id, backend, bucket, storage_key, exposure_ref, observation, content_hash')
                    .eq('product_type', product_type).eq('status', 'active')
                    .in_('exposure_ref', chunk)
                    .execute())
            stale.extend(
                row for row in (resp.data or [])
                if (row['backend'], row['bucket'], row['storage_key']) != refs[row['exposure_ref']])
    if not stale:
        return {}
    from campfire.deploy.retain import required_hashes
    try:
        needed = required_hashes(client, [r['content_hash'] for r in stale if r.get('content_hash')])
    except Exception as exc:  # noqa: BLE001 - surfaced as the refusal below
        raise ExposureHeldByRelease(
            f"{len(stale)} exposure file(s) are registered under another key and the server could "
            f"not say whether a data release still needs them ({exc}); nothing was superseded") from exc
    held = [r for r in stale if r.get('content_hash') in needed]
    if held:
        obs = sorted({r.get('observation') or '?' for r in held})
        raise ExposureHeldByRelease(
            f"{len(held)} exposure file(s) this deploy re-registers are held by a data release "
            f"through observation(s) {', '.join(obs)} (first: {held[0]['storage_key']}). "
            "Wait until the release's byte pass has archived them, then re-run the deploy")
    for chunk in url_batches([r['id'] for r in stale]):
        (client.table('storage_objects')
         .update({'status': 'superseded'})
         .in_('id', chunk).eq('status', 'active').execute())
    out: dict[str, int] = {}
    for r in stale:
        out[r.get('observation') or '?'] = out.get(r.get('observation') or '?', 0) + 1
    return out


def upsert_storage_objects(client, rows: list[dict], batch_size: int = UPSERT_BATCH) -> int:
    """Upsert registry rows keyed on ``(backend, bucket, storage_key)``.

    Idempotent: a re-deploy of the same key overwrites the existing row in place
    (stable legacy keys ⇒ no supersede churn in F1). An exposure another key
    still holds is taken over first (:func:`supersede_exposure_conflicts`).
    Returns rows written.
    """
    if not rows:
        return 0
    from campfire.transient import retry_transient
    for i in range(0, len(rows), batch_size):
        batch = rows[i:i + batch_size]
        taken = supersede_exposure_conflicts(client, batch)
        for obs, n in sorted(taken.items()):
            print(f"  Took over {n} exposure file(s) registered to {obs} (marked superseded)")
        # postgrest-py retries only GET/HEAD, so a POST written into a pooled
        # HTTP/2 connection the server already closed (e.g. one left idle at the
        # deploy's "Proceed?" prompt) surfaced as "Server disconnected" and
        # aborted the deploy mid-upload. The upsert is idempotent on its
        # conflict key, so resending it is safe.
        def upsert(rows):
            retry_transient(
                lambda: client.table('storage_objects').upsert(
                    rows, on_conflict='backend,bucket,storage_key'
                ).execute(),
                what='registry upsert', log=print,
            )
        try:
            upsert(batch)
        except Exception as e:  # noqa: BLE001 - re-raised unless it is the column
            if not lacks_err_hash(e):
                raise
            upsert([{k: v for k, v in r.items() if k != 'err_hash'} for r in batch])
    return len(rows)


# ---------------------------------------------------------------------------
# Reconciliation (the coverage gate) — pure set logic, unit-testable
# ---------------------------------------------------------------------------

class ReconcileReport:
    """Result of comparing live DB pointers, registry rows, and bucket objects."""

    def __init__(self, missing: set[str], dangling: set[str], orphans: set[str],
                 adoptable: set[str], unregistered_archive: Optional[set[str]] = None):
        self.missing = missing      # live pointer with no registry row (coverage gap)
        self.dangling = dangling    # registry row whose key is absent from the bucket
        self.orphans = orphans      # bucket key with no registry row
        self.adoptable = adoptable  # orphans that parse to a known product (insertable)
        # Orphans under archive/: a retain that copied the bytes but never
        # registered them (P2). Drift, like dangling; never adopted as live.
        self.unregistered_archive = unregistered_archive if unregistered_archive is not None else set()

    @property
    def covered(self) -> bool:
        """True when every live pointer has a registry row (the F1 gate)."""
        return not self.missing

    def summary(self) -> str:
        return (
            f"coverage: {'OK' if self.covered else 'GAP'} "
            f"(missing={len(self.missing)}, dangling={len(self.dangling)}, "
            f"orphans={len(self.orphans)}, adoptable={len(self.adoptable)}, "
            f"unregistered_archive={len(self.unregistered_archive)})"
        )


def canonical_key_for(legacy_key: str) -> str:
    """Derive the CANONICAL storage key for an existing (legacy) key.

    ``parse_key`` resolves product_type/scope/filename for either scheme, then
    ``storage_key(..., scheme=CANONICAL)`` rebuilds the canonical (``data/`` +
    relpath) form. Raises ``LayoutError`` for unknown/unsafe keys.
    """
    pk = parse_key(legacy_key)
    # key_for_parsed honours the parsed root: an archive key is already its own
    # canonical form and must never collapse onto the live key (P1).
    return key_for_parsed(pk, scheme=KeyScheme.CANONICAL)


def _canonical_identity(key: str) -> str:
    """Scheme-invariant identity for a storage key: its CANONICAL form, or the key
    verbatim if it does not parse. A1 (#215) re-keyed migrated objects
    legacy→canonical while the denormalized DB pointers (spectra.fits_path,
    nircam_*) stayed legacy, so the vocabularies only line up under
    canonicalization. Non-layout / unsafe keys raise and are compared as-is."""
    try:
        return canonical_key_for(key)
    except Exception:
        return key


def compute_reconcile(
    live_pointers: Iterable[str],
    registry_keys: Iterable[str],
    bucket_keys: Optional[Iterable[str]] = None,
    *,
    danglable_keys: Optional[Iterable[str]] = None,
) -> ReconcileReport:
    """Classify the three storage vocabularies against each other **by canonical
    identity**, reporting the original keys.

    ``live_pointers`` = the union of denormalized DB storage keys
    (spectra.fits_path, mosaics.file_path, exposures png paths) — all
    LEGACY. ``registry_keys`` = storage_objects.storage_key (CANONICAL for objects
    A1 migrated to OSN; LEGACY for the rest). ``bucket_keys`` = actual object keys
    from a bucket LIST (optional; when None, dangling/orphan detection is skipped —
    coverage is still computed).

    #249: because A1 re-keyed migrated objects legacy→canonical while fits_path
    stayed legacy, a naïve set difference reports every migrated final as
    ``missing``. We collapse each key to its canonical identity for the set math
    (legacy + canonical duplicates of the same object coincide), then report the
    original keys so the operator sees the real fits_path / bucket key.

    NOTE: ``bucket_keys`` today comes from a single data-bucket (R2) LIST. Objects
    that live on OSN fall into two classes: (a) A1-migrated finals, whose legacy R2
    twin is still in the bucket, so canonicalizing keeps them covered; and (b) since
    #261/N1, **OSN-native** NIRCam FITS/expmaps with *no* R2 twin. A row in class (b)
    is absent from an R2 LIST by design, not because it's dangling — so ``dangling``
    is computed only over ``danglable_keys`` (the registry rows whose home is the
    LISTed backend; the caller passes the R2-backed subset). ``missing``/``orphans``
    still use the full ``registry_keys`` so A1 OSN rows keep covering their R2 twins.
    When R2 *data* is retired (deferred A2 work) and the LIST unions OSN, class (b)
    gets real dangling detection. ``danglable_keys=None`` ⇒ all registry keys are
    danglable (back-compat: the pre-N1 world where every object had an R2 presence).
    """
    # canonical identity -> original key, per vocabulary (last-writer-wins on a
    # legacy+canonical collision is fine: same logical object).
    live = {_canonical_identity(k): k for k in live_pointers if k}
    registry = {_canonical_identity(k): k for k in registry_keys if k}
    missing = {live[c] for c in (live.keys() - registry.keys())}

    if bucket_keys is None:
        return ReconcileReport(missing, set(), set(), set())

    bucket = {_canonical_identity(k): k for k in bucket_keys if k}
    danglable = (registry if danglable_keys is None
                 else {_canonical_identity(k): k for k in danglable_keys if k})
    dangling = {danglable[c] for c in (danglable.keys() - bucket.keys())}
    orphans = {bucket[c] for c in (bucket.keys() - registry.keys())}
    # Only LIVE keys may be adopted as active rows; archive objects without a
    # row are a failed retain, reported as orphans, never adopted (P1).
    adoptable = {k for k in orphans if is_writable_key(k)}
    # ...and called out by name (P2): the copy exists, the row does not.
    unregistered_archive = {k for k in orphans if k.startswith(f'{ARCHIVE_ROOT}/')}
    return ReconcileReport(missing, dangling, orphans, adoptable, unregistered_archive)


# ---------------------------------------------------------------------------
# DB / bucket helpers for the CLI commands
# ---------------------------------------------------------------------------

def _iter_rows(client, table: str, columns: str, *, order_by: str = 'id',
               page: int = 1000, filters: Optional[dict] = None,
               exclude: Optional[dict] = None) -> Iterator[dict]:
    """Keyset-page through a Supabase table, yielding row dicts.

    Range/offset pagination WITHOUT an ``ORDER BY`` is non-deterministic in
    Postgres: across pages rows silently repeat and others are skipped, so a full
    scan under-covers a large table (and the gap varies run-to-run). That under-
    coverage is why a backfill over ~50k spectra registered only a partial, shifting
    subset. Ordering by a unique key (the table's primary key: ``spectrum_id`` on
    spectra, ``mosaic_id`` on mosaics, ``id`` on exposures / storage_objects)
    makes the scan complete and repeatable.

    Since perf T2-F (#511) the walk is a *keyset* on ``order_by`` — each page
    asks for ``order_by > <last value>`` — instead of ``.range()`` offsets:
    a deep OFFSET page over the 665k-row ``storage_objects`` table cost ~2.6 s
    (the server re-reads and discards every earlier row) against ~8 ms for a
    PK seek, so a full walk went O(N²/page). ``order_by`` must be a unique
    column; ``filters`` are ``{column: value}`` equality predicates and
    ``exclude`` ``{column: value}`` inequality predicates, both pushed into
    the query so the server, not the client, does the narrowing. The cursor
    column is always fetched (it is added to ``columns`` if absent) and left
    on the yielded rows.
    """
    cols = [c.strip() for c in columns.split(',') if c.strip()]
    if order_by not in cols:
        cols.append(order_by)
    select = ', '.join(cols)
    last = None
    while True:
        q = client.table(table).select(select)
        for col, val in (filters or {}).items():
            q = q.eq(col, val)
        for col, val in (exclude or {}).items():
            q = q.neq(col, val)
        if last is not None:
            q = q.gt(order_by, last)
        resp = q.order(order_by).limit(page).execute()
        data = resp.data or []
        for row in data:
            yield row
        if len(data) < page:
            break
        last = data[-1][order_by]


def live_pointers(client) -> dict[str, list[str]]:
    """Collect the live denormalized storage pointers, grouped by source table."""
    spectra = [r['fits_path'] for r in _iter_rows(client, 'spectra', 'fits_path', order_by='spectrum_id')
               if r.get('fits_path')]
    mosaics = [r['file_path'] for r in _iter_rows(client, 'mosaics', 'file_path', order_by='mosaic_id')
               if r.get('file_path')]
    exposures: list[str] = []
    for r in _iter_rows(client, 'exposures', 'png_path, full_png_path'):
        if r.get('png_path'):
            exposures.append(r['png_path'])
        if r.get('full_png_path'):
            exposures.append(r['full_png_path'])
    return {
        'spectra': spectra,
        'mosaics': mosaics,
        'exposures': exposures,
    }


def registry_keys(client, bucket: str = 'data', backend: str | None = None) -> list[str]:
    """All storage keys currently in the registry for a bucket.

    ``backend`` optionally restricts to one storage backend ('r2' | 'osn') — used by
    reconcile to compute dangling only over rows whose home is the LISTed backend
    (an OSN-native object can't be confirmed against an R2-only bucket LIST).

    The ``bucket`` / ``backend`` predicates are pushed into the query (T2-F,
    #511) — previously every row of the registry was fetched and filtered in
    Python — and the walk is a keyset on ``id``. ``collected`` archive rows
    are left out: a collected row describes an object whose bytes were
    deleted on purpose (P4e), so its absence from the bucket is not drift.
    """
    filters: dict = {'bucket': bucket}
    if backend is not None:
        filters['backend'] = backend
    return [
        r['storage_key']
        for r in _iter_rows(client, 'storage_objects', 'storage_key', filters=filters,
                            exclude={'status': 'collected'})
        if r.get('storage_key')
    ]


# ---------------------------------------------------------------------------
# delete-local interlock (epic #210, B4)
# ---------------------------------------------------------------------------

#: Skip reason of a local file whose bytes are not the cloud copy's.
DIFFERS_FROM_CLOUD = 'differs from the cloud copy'


class DeleteLocalPlan:
    """What ``drop-local`` would do, after the verified-in-cloud interlock.

    ``deletable`` holds only files whose sha256, computed for this plan, equals
    the ``content_hash`` of their active registry row: the cloud copy is
    byte-identical to what is about to be dropped. See :func:`plan_delete_local`.
    """

    def __init__(self):
        self.deletable: list[tuple] = []   # (local_path: Path, key, size_bytes)
        self.skipped: list[tuple] = []     # (local_path: Path, key, reason)
        self.absent: list[str] = []        # registered keys with no local file
        self._stats: dict[Path, tuple] = {}   # stat of each file before it was hashed

    @property
    def total_bytes(self) -> int:
        return sum(sz for _, _, sz in self.deletable)

    def record_stat(self, local: Path) -> None:
        """Remember the file's stat. Call it before hashing, never after: a
        rewrite in between must read as a change."""
        self._stats[local] = local_stat(local)

    def changed_since_hashed(self, local: Path) -> bool:
        """Whether the file was rewritten after it was verified. Hashing a field
        takes minutes, so the caller checks this right before each unlink."""
        return not same_stat(local_stat(local), self._stats[local])


def plan_delete_local(
    client, observation, products_root: Path, *,
    field: Optional[str] = None, bucket: str = 'data', progress: bool = False,
) -> DeleteLocalPlan:
    """Build a safe delete plan for a scope's local product files.

    Scope is an ``observation`` (NIRSpec) or a ``field`` (imaging, whose rows carry
    ``observation IS NULL``): pass exactly one. Enumerates that scope's *active
    registry rows* (objects known to be in the cloud), maps each to its local path
    via the layout contract, and clears only the files whose bytes match their row.
    Files with no registry row are never touched: they are not in the candidate set.

    Every candidate is read and hashed on every call. A registry row only says that
    *some* version of the file was deployed; a file re-reduced since then has the
    same key, and often the same size (FITS pads to whole blocks). Nothing cheaper
    proves a match:

    * The mirror's ``local_file_hash`` may have been adopted on a size match alone
      (``LocalStore.verify_local_objects``), or for an exposure on push's identity
      (``deploy.push._record_unchanged``), which is not its bytes (below).
    * Its ``pushed_*`` stat may be of a file rewritten while an older client's push
      ran, recorded with the hash of the version before it (#928).

    The comparison is the whole-file hash for imaging exposures too, although push
    dedups those on an identity that leaves out whatever is not science, WCS or
    errors (``campfire.storage.plan``). An exposure re-saved with the same identity
    is kept: it is not the file the cloud has.
    """
    from campfire.config import products_relpath

    scope = {'field': field} if field is not None else {'observation': observation}
    plan = DeleteLocalPlan()
    candidates: list[tuple] = []   # (local_path, key, registry sha256)
    # Paged: one request for a large scope stops at the server's row cap.
    for r in _iter_rows(client, 'storage_objects', 'storage_key, content_hash',
                        filters={'bucket': bucket, 'status': 'active', **scope}):
        key = r.get('storage_key')
        if not key:
            continue
        chash = r.get('content_hash') or ''
        local = Path(products_root) / products_relpath(key)
        if not local.exists():
            plan.absent.append(key)
            continue
        # An etag is provisional: there is no sha256 to compare the file with.
        if not chash.startswith('sha256:'):
            plan.skipped.append((local, key, 'registry hash is provisional (etag), not sha256'))
            continue
        plan.record_stat(local)
        candidates.append((local, key, chash))

    hashed = hash_files_parallel(
        (local for local, _key, _chash in candidates),
        progress_desc='Checking local files against the cloud' if progress else None,
    )
    for local, key, chash in candidates:
        local_hash, size = hashed[local]
        if local_hash == chash:
            plan.deletable.append((local, key, size))
        else:
            plan.skipped.append((local, key, DIFFERS_FROM_CLOUD))
    return plan


def _data_client_and_bucket(config: dict, *, max_pool_connections: Optional[int] = None):
    """Resolve a boto3 client + bucket name for the data backend (LIST/HEAD).

    Backfill/reconcile need to read object metadata, which the presigned-URL
    path can't do — so they require data-backend credentials.
    """
    from campfire.deploy.backend import make_s3_client, resolve_backend
    bcfg = resolve_backend(config, 'data')
    return (make_s3_client(bcfg, max_pool_connections=max_pool_connections),
            bcfg.bucket, bcfg.backend)


def _osn_client_and_bucket(config: dict, *, max_pool_connections: Optional[int] = None):
    """Resolve a boto3 client + bucket + label for the OSN data backend.

    Used by ``list_bucket_keys(purpose='osn')`` (the ``campfire verify --cloud``
    LIST). Requires the ``[r2_osn]`` config section (CAMPFIRE_S3_OSN_* env).
    The returned label is normally ``'osn'``.
    """
    from campfire.deploy.backend import make_s3_client, resolve_backend
    bcfg = resolve_backend(config, 'osn')
    return (make_s3_client(bcfg, max_pool_connections=max_pool_connections),
            bcfg.bucket, bcfg.backend)


def list_bucket_keys(config: dict, prefix: str = '', *, purpose: str = 'data') -> Iterator[str]:
    """Yield every object key under ``prefix`` in a data bucket (paginated).

    ``purpose`` selects the backend block: ``'data'`` (the legacy R2 data
    bucket) or ``'osn'`` (the OSN home of all current data products).
    """
    if purpose == 'osn':
        client, bucket, _ = _osn_client_and_bucket(config)
    else:
        client, bucket, _ = _data_client_and_bucket(config)
    token = None
    while True:
        kwargs = {'Bucket': bucket, 'Prefix': prefix}
        if token:
            kwargs['ContinuationToken'] = token
        resp = client.list_objects_v2(**kwargs)
        for obj in resp.get('Contents', []):
            yield obj['Key']
        if not resp.get('IsTruncated'):
            break
        token = resp.get('NextContinuationToken')


def cloud_reconcile_report(config: dict, client, *, include_buckets: bool = True) -> dict:
    """Multi-backend registry↔bucket↔DB verification (``campfire verify --cloud``).

    Three vocabularies are compared: the live denormalized DB pointers, the
    registry rows, and — per storage backend — the actual bucket contents.
    **OSN is the primary data bucket** (all current data products live there;
    map tiles are the sole R2 exception), so the OSN LIST is the one that
    verifies current products; the legacy R2 data-bucket LIST covers pre-#216
    remnants until A2 retires them. Each backend's ``dangling`` is computed
    only over registry rows homed on that backend.

    Returns a JSON-able dict; ``ok`` is False when live pointers lack registry
    rows (``missing``) or registry rows lack bucket objects (``dangling``) —
    the drift conditions a scheduled CI run should alarm on. A bucket whose
    credentials are unavailable is reported under ``errors`` and does NOT fail
    the report (coverage is still checked).
    """
    pointers = live_pointers(client)
    live = pointers['spectra'] + pointers['mosaics'] + pointers['exposures']
    reg_keys = registry_keys(client)

    base = compute_reconcile(live, reg_keys, None)
    report: dict = {
        'live_pointers': len({k for k in live if k}),
        'registry_rows': len(set(reg_keys)),
        'missing': sorted(base.missing),
        'backends': {},
        'errors': {},
    }

    if include_buckets:
        # (purpose, registry backend label) — OSN first: it is the data home.
        targets = [('osn', 'osn'), ('data', resolve_backend_label(config))]
        for purpose, label in targets:
            try:
                bucket_keys = list(list_bucket_keys(config, purpose=purpose))
            except Exception as e:
                report['errors'][label] = str(e)
                continue
            danglable = registry_keys(client, backend=label)
            rep = compute_reconcile(live, reg_keys, bucket_keys,
                                    danglable_keys=danglable)
            report['backends'][label] = {
                'bucket_objects': len(bucket_keys),
                'registry_rows': len(set(danglable)),
                'dangling': sorted(rep.dangling),
                'orphans': sorted(rep.orphans),
                'adoptable': sorted(rep.adoptable),
                'unregistered_archive': sorted(rep.unregistered_archive),
            }

    any_dangling = any(b['dangling'] for b in report['backends'].values())
    # An archive object with no row is registry<->bucket drift too (a retain
    # that did not finish); it fails the check like a dangling row does.
    any_unregistered_archive = any(b['unregistered_archive'] for b in report['backends'].values())
    report['ok'] = not report['missing'] and not any_dangling and not any_unregistered_archive
    return report


def resolve_backend_label(config: dict) -> str:
    """Data-backend label ('r2'|'osn') from config, defaulting to 'r2'.

    The presigned-URL deploy path has no local backend block; in F1 the data
    bucket is R2, so 'r2' is the correct fallback.
    """
    try:
        from campfire.deploy.backend import resolve_backend
        return resolve_backend(config, 'data').backend
    except Exception:
        return 'r2'
