"""Object-store upload transport, built on the shared ``campfire.storage`` core.

Two upload modes, selected by the resolved deploy auth mode — NOT by a silent
fallback (issue #250):

1. **Presigned URLs** (``login`` mode, the default): request batch presigned
   PutObject URLs from the CAMPFIRE web API and upload straight to the store. No
   object-store write credentials on the client — just ``campfire login``. If the
   presign endpoint is unavailable the upload FAILS loudly; it never silently
   drops to direct-boto3 (that silent switch was the footgun #250 removed).

2. **Direct boto3** (``service_role`` / ``local`` mode): an explicit opt-in that
   uses object-store credentials from the deploy config. Also the mechanism the
   maintenance paths (``remove`` / ``reconcile`` / ``registry copy``) use for the
   LIST / HEAD / DELETE / cross-bucket-COPY operations that presigned PutObject
   URLs structurally cannot express.

Destinations are explicit: **data products live on OSN** under canonical keys;
map tiles are the sole R2 exception (CDN edge). ``backend`` is therefore a
REQUIRED argument on the upload entry points — encoding an ``'r2'`` default
was the "surely this deploys to R2" trap.

Transport details shared with the download side via ``campfire.storage``:
pooled sessions with retry (PUT is idempotent, so it retries safely),
just-in-time presign batches sized by total bytes (URLs are minted per batch
immediately before that batch transfers, and each batch is capped at
``PRESIGN_BATCH_MAX_BYTES`` so it finishes well inside the 1-hour presign TTL
even on a slow uplink), and per-item success callbacks that run on the calling
thread (safe for registry/mirror bookkeeping mid-transfer).
"""

import gzip
import os
import shutil
import tempfile
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Callable, Iterator, NamedTuple, Optional

import requests as http_requests  # module-global: patchable seam for tests
from urllib.parse import urlparse

from tqdm import tqdm

from campfire_layout import is_compressed_key
from campfire.storage.session import create_transfer_session
from campfire.storage.transfer import run_transfers
from campfire.transient import retry_transient

# A returned presigned URL on this host means the web route signed R2, not OSN.
_R2_PRESIGN_HOST_FRAGMENT = 'r2.cloudflarestorage.com'

# gzip level for compressed products (nircam_mosaic FITS). Level 1 matches
# level 6's ratio on float32 FITS (the win is NaN-run collapse, not entropy
# coding) at ~40% less CPU — measured on a 55%-NaN f444w mosaic.
_GZIP_LEVEL = 1


def _task_bytes(task) -> int:
    """Local size of an upload task's file (0 if it vanished): the progress weight."""
    try:
        return task.local_path.stat().st_size
    except OSError:
        return 0


@contextmanager
def byte_progress(tasks, desc: str):
    """One progress bar counted in bytes over ``tasks``.

    Uploads report progress by bytes rather than files: a deploy mixes 10 kB
    JSON sidecars with 50 MB exposures, so a file count says little about how
    long is left. Sizes are the local (uncompressed) sizes; a file advances
    the bar when it lands.
    """
    bar = tqdm(total=sum(_task_bytes(t) for t in tasks), desc=desc,
               unit='B', unit_scale=True, unit_divisor=1024)
    try:
        yield bar
    finally:
        bar.close()


@contextmanager
def _upload_body(local_path: Path, *, compress: bool):
    """Yield the path whose bytes to PUT for ``local_path``.

    For a compressed product (a ``.fits.gz`` key — see
    ``campfire_layout.is_compressed_key``) this gzips ``local_path`` to a sibling
    temp file and yields that, removing it afterwards; otherwise it yields
    ``local_path`` unchanged. Compression is deterministic (``mtime=0``) so a
    re-deploy of an unchanged mosaic produces byte-identical output. A temp
    *file* (not an on-the-fly stream) is deliberate: it preserves a known
    Content-Length for the single-PUT presigned path (a streamed generator would
    force chunked transfer-encoding, which presigned S3/OSN PutObject rejects)
    and lets boto3's managed transfer multipart large mosaics.

    The registry still records the *uncompressed* content hash and size (the
    local plain ``.fits``), so identity/dedup/verify are unaffected by the gzip.
    """
    if not compress:
        yield local_path
        return
    fd, tmp_name = tempfile.mkstemp(
        dir=str(local_path.parent), prefix=local_path.name + '.', suffix='.gz.tmp')
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, 'wb') as raw, open(local_path, 'rb') as src:
            with gzip.GzipFile(fileobj=raw, mode='wb',
                               compresslevel=_GZIP_LEVEL, mtime=0) as gz:
                shutil.copyfileobj(src, gz, length=8 << 20)
        yield tmp
    finally:
        tmp.unlink(missing_ok=True)


class UploadTask(NamedTuple):
    """Represents a file to be uploaded to the object store.

    ``expected_old_hash`` / ``new_hash`` are filled by the push planner
    (``campfire.storage.plan.plan_push``) for tasks that replace a registered
    object: the registry ``content_hash`` the plan was made against and the
    sha256 of the local bytes. The presign route uses them for its
    retain-on-supersede gate (drift check, true no-op skip). Both default to
    ``None`` so every discovery site keeps constructing tasks positionally.
    """
    local_path: Path
    r2_key: str
    content_type: str
    expected_old_hash: Optional[str] = None
    new_hash: Optional[str] = None


# ---------------------------------------------------------------------------
# Presigned URL mode
# ---------------------------------------------------------------------------

def _presign_upload_entry(t: UploadTask) -> dict:
    """One ``uploads[]`` element; the hash fields only when the planner set them."""
    entry = {'key': t.r2_key, 'content_type': t.content_type}
    old = getattr(t, 'expected_old_hash', None)
    new = getattr(t, 'new_hash', None)
    if old:
        entry['expected_old_hash'] = old
    if new:
        entry['new_hash'] = new
    return entry


# Max URLs per presign request -- the web route's hard cap. Since batching
# went size-aware this is only the count guard (a batch of tiny files, e.g.
# NIRSpec spectra or map tiles, tops out here); the TTL constraint is
# PRESIGN_BATCH_MAX_BYTES below.
PRESIGN_BATCH_SIZE = 500
# Byte budget per presign batch. Every URL in a batch is minted at the same
# instant with a 1-hour TTL, so the batch is also the unit that must finish
# inside that hour -- and transfer time scales with total bytes, not file
# count (25 NIRCam mosaics take far longer to push than 25 NIRSpec spectra,
# which is why a fixed file-count batch was the wrong knob). At 2.16 MB/s (a
# domestic asymmetric uplink) the old 500-file batches of ~42 MB products
# needed ~2.7 h and lost 438/552 files to expiry in one stroke; 1 GiB is
# ~8 min there, a comfortable margin, while a fast research link still gets
# large batches for its many-small-file pushes. A single file bigger than the
# budget forms its own batch: its URL is minted immediately before its PUT,
# and S3/OSN validate expiry when the request starts, so one long PUT never
# ages out mid-flight. `_PRESIGN_RETRY_ROUNDS` is the real safety net -- this
# just makes hitting it rare.
PRESIGN_BATCH_MAX_BYTES = 1 << 30
# Re-mint + retry rounds for a batch's stragglers. A URL that aged out is
# indistinguishable from a transient 5xx at this layer, and re-PUT is
# idempotent, so retrying with fresh URLs is safe either way.
_PRESIGN_RETRY_ROUNDS = 2


def iter_presign_batches(
    tasks: list[UploadTask],
    *,
    max_bytes: int = PRESIGN_BATCH_MAX_BYTES,
    max_files: int = PRESIGN_BATCH_SIZE,
) -> Iterator[list[UploadTask]]:
    """Split ``tasks`` into presign batches bounded by total bytes and count.

    Greedy, order-preserving accumulation: a task joins the current batch
    unless doing so would push it past ``max_bytes`` or ``max_files``, in
    which case the batch is yielded and a new one starts. A task larger than
    ``max_bytes`` on its own becomes a singleton batch (its URL is minted
    just-in-time, and expiry is checked when the PUT starts, so a single long
    upload is TTL-safe).

    Sizes come from the *local* file (compressed products upload a smaller
    gzipped body, so this overestimates -- the safe direction for a TTL
    budget). A file that cannot be stat'd counts as 0 bytes: the batcher's
    job is TTL budgeting, not existence checking -- the upload itself will
    report the missing file.
    """
    batch: list[UploadTask] = []
    batch_bytes = 0
    for task in tasks:
        try:
            size = task.local_path.stat().st_size
        except OSError:
            size = 0
        if batch and (batch_bytes + size > max_bytes or len(batch) >= max_files):
            yield batch
            batch, batch_bytes = [], 0
        batch.append(task)
        batch_bytes += size
    if batch:
        yield batch


def _get_presign_headers(config: dict) -> Optional[dict]:
    """Bearer auth headers for the presign endpoint, straight from the login
    ``TokenManager``; ``None`` when there is no usable login session.

    Authenticates directly against the stored OAuth session rather than gating on
    ``config['supabase']['supabase_token']`` (issue #250): the presign route wants
    the API access token, and coupling it to the Supabase token's presence is what
    let an ambient service-role key silently disable presigned uploads.
    """
    try:
        from campfire.api.session import resolve_base_url
        from campfire.auth.tokens import TokenManager
        tm = TokenManager(base_url=resolve_base_url())
        if not tm.is_oauth():
            return None
        access_token = tm.get_valid_token()
    except Exception:
        return None

    if not access_token:
        return None
    return {'Authorization': f'Bearer {access_token}'}


def _get_presign_base_url() -> str:
    """Get the web API base URL for presign requests."""
    from campfire.api.session import resolve_base_url
    return resolve_base_url()


def request_presigned_urls(
    config: dict,
    tasks: list[UploadTask],
    bucket: str = 'data',
    cache_control: Optional[str] = None,
    *,
    backend: str,
) -> Optional[dict[str, str]]:
    """
    Request presigned PutObject URLs from the web API in batches.

    Parameters
    ----------
    config : dict
        Deploy config (used for auth).
    tasks : list[UploadTask]
        Files to upload.
    bucket : str
        Bucket identifier: 'data' or 'tiles'.
    cache_control : str, optional
        Cache-Control header to set on uploaded objects.
    backend : str
        Storage backend to sign against — REQUIRED. 'osn' for data products
        (canonical keys, epic #210 / #216); 'r2' only for map tiles.

    Returns
    -------
    dict or None
        Mapping of r2_key → presigned URL, or None if presigning
        is not available (the caller decides how loudly to fail).
    """
    headers = _get_presign_headers(config)
    if not headers:
        return None

    base_url = _get_presign_base_url()
    presign_url = f"{base_url}/deploy/presign"

    all_urls: dict[str, str] = {}

    # Batch requests to stay within server limits
    for i in range(0, len(tasks), PRESIGN_BATCH_SIZE):
        batch = tasks[i:i + PRESIGN_BATCH_SIZE]
        payload = {
            'bucket': bucket,
            'backend': backend,
            'uploads': [_presign_upload_entry(t) for t in batch],
        }
        if cache_control:
            payload['cache_control'] = cache_control

        try:
            # A dropped connection (RemoteDisconnected, a reset, a timeout) is
            # retried: minting URLs changes nothing server-side, and the retain
            # gate the route runs registers before it copies, so a resend after a
            # lost answer is safe. An HTTP error status is an answer, not retried.
            resp = retry_transient(
                lambda p=payload: http_requests.post(
                    presign_url, json=p, headers=headers, timeout=30),
                what='presign request', log=print,
            )
            resp.raise_for_status()
            data = resp.json()
            all_urls.update(data['urls'])
        except Exception as e:
            print(f"  Warning: Presign request failed: {e}")
            return None

    return all_urls


def _assert_presigned_backend_osn(urls: dict[str, str]) -> None:
    """Fail loudly if OSN was requested but the web route returned R2-host URLs.

    A web deployment that predates OSN upload support ignores the ``backend``
    field and signs the R2 'data' bucket. Uploading there would land bytes in R2
    under canonical keys while the deploy registers ``backend='osn'`` — a silent
    divergence between what the registry points at (OSN) and where bytes live
    (R2). Refuse before any upload so the operator updates/redeploys the web app.
    """
    r2_signed = [
        key for key, url in urls.items()
        if _R2_PRESIGN_HOST_FRAGMENT in urlparse(url).netloc
    ]
    if r2_signed:
        raise RuntimeError(
            "Requested OSN presigned uploads but the deploy API returned R2 URLs "
            f"(e.g. {r2_signed[0]}). The web deployment predates OSN upload support "
            "(the /api/v1/deploy/presign route must accept backend='osn'). Update and "
            "redeploy the web app before deploying NIRSpec products to OSN."
        )


def _upload_to_presigned_url(
    session, url: str, local_path: Path, content_type: str, *, compress: bool = False,
) -> Optional[int]:
    """Upload a single file to a presigned PutObject URL via a pooled session.

    The shared session gives each worker a persistent connection (one TCP+TLS
    handshake per thread, not per file) and retries transient failures —
    presigned PutObject is idempotent, so a retried PUT can only converge.

    ``compress`` gzips the body first (compressed products only); the presign was
    minted for the ``.fits.gz`` key with a matching ``application/gzip``
    Content-Type, so the header stays consistent with the signed request.

    Returns the **stored** byte count for a compressed upload (the gzipped
    body actually PUT — the registry's ``stored_size_bytes``), or None for a
    verbatim upload (stored bytes == the logical ``size_bytes``).
    """
    with _upload_body(local_path, compress=compress) as body:
        stored_size = body.stat().st_size if compress else None
        with open(body, 'rb') as f:
            resp = session.put(
                url,
                data=f,
                headers={'Content-Type': content_type},
                timeout=300,
            )
            resp.raise_for_status()
    return stored_size


def upload_files_presigned(
    urls: dict[str, str],
    tasks: list[UploadTask],
    max_workers: int = 12,
    desc: str = 'Uploading',
    succeeded_out: Optional[set[str]] = None,
    *,
    session=None,
    on_success: Optional[Callable[[UploadTask], None]] = None,
    stored_sizes_out: Optional[dict[str, int]] = None,
    progress: Optional[tqdm] = None,
    guard: Callable = nullcontext,
) -> tuple[int, int, list[str]]:
    """
    Upload files using presigned URLs.

    Parameters
    ----------
    urls : dict
        Mapping of r2_key → presigned URL.
    tasks : list[UploadTask]
        Files to upload (must match keys in urls).
    max_workers : int
        Parallel upload threads.
    desc : str
        Progress bar description.
    succeeded_out : set[str], optional
        If given, the ``r2_key`` of each successfully-uploaded object is added to
        this set. Lets the caller register only objects that actually landed
        (write-after-success) without changing the return arity.
    session : requests.Session, optional
        Pooled transfer session to reuse across batches. Created per-call when
        omitted.
    on_success : callable, optional
        ``on_success(task)`` runs on the calling thread as each upload lands —
        safe for single-threaded bookkeeping (registry batches, the local
        mirror) *during* the transfer, which is what makes an interrupted push
        resumable at file granularity.
    progress : tqdm, optional
        A byte-counted bar owned by the caller (see :func:`byte_progress`),
        shared across batches. One is made per call when omitted.
    guard : callable, optional
        See :func:`upload_files_parallel`.

    Returns
    -------
    tuple
        (success_count, failure_count, list_of_failure_messages)
    """
    runnable = [t for t in tasks if t.r2_key in urls]
    if not runnable:
        return 0, 0, []

    if session is None:
        session = create_transfer_session(max_workers, methods=("GET", "PUT"))

    def _success(task: UploadTask, result) -> None:
        # Stored-byte capture must precede on_success: the registration
        # flusher may build this task's registry row inside that callback.
        if stored_sizes_out is not None and result is not None:
            stored_sizes_out[task.r2_key] = result
        if succeeded_out is not None:
            succeeded_out.add(task.r2_key)
        if on_success is not None:
            on_success(task)

    def _upload(t: UploadTask):
        with guard(t):
            return _upload_to_presigned_url(
                session, urls[t.r2_key], t.local_path, t.content_type,
                compress=is_compressed_key(t.r2_key))

    def _run(bar):
        return run_transfers(
            runnable,
            _upload,
            max_workers=max_workers,
            desc=desc,
            label=lambda t: t.local_path.name,
            on_success=_success,
            progress=bar,
            weight=_task_bytes,
        )

    if progress is None:
        with byte_progress(runnable, desc) as bar:
            result = _run(bar)
    else:
        result = _run(progress)
    return result.succeeded, result.failed, result.failures


# ---------------------------------------------------------------------------
# Direct boto3 mode (explicit service-role / local opt-in)
# ---------------------------------------------------------------------------

def get_r2_client(config: dict):
    """Create a boto3 S3 client for the ``data`` storage backend.

    Endpoint/region/addressing-style come from config via the per-purpose
    backend factory (defaults to Cloudflare R2). Name kept for backward
    compatibility with existing importers.
    """
    from campfire.deploy.backend import make_client_for
    return make_client_for(config, 'data')


def download_to_path(client, bucket: str, key: str, dest_path: Path) -> None:
    """Download a single object to a local path via boto3 (managed, multipart).

    The backend-agnostic GET counterpart to :func:`upload_to_r2` — used by the
    R2->OSN copy (epic #210 / #215) to stream a source object to a temp file
    before hashing and re-uploading. ``client``/``bucket`` are whatever the
    caller resolved (R2 'data' source for the copy).
    """
    client.download_file(bucket, key, str(dest_path))


def delete_r2_prefix(r2_client, bucket: str, prefix: str, before_page=None) -> int:
    """Delete all objects under a prefix. Returns number deleted.

    *before_page(n)*, when given, runs before each page's ``delete_objects``
    request and may raise to stop the delete (``deploy remove`` re-checks its
    deploy lease there).
    """
    deleted = 0
    paginator = r2_client.get_paginator('list_objects_v2')
    for n, page in enumerate(paginator.paginate(Bucket=bucket, Prefix=prefix), start=1):
        objects = page.get('Contents', [])
        if not objects:
            continue
        if before_page is not None:
            before_page(n)
        keys = [{'Key': obj['Key']} for obj in objects]
        r2_client.delete_objects(Bucket=bucket, Delete={'Objects': keys})
        deleted += len(keys)
    return deleted


def upload_to_r2(
    client,
    bucket: str,
    local_path: Path,
    r2_key: str,
    content_type: str | None = None,
    cache_control: str | None = None,
    *,
    compress: bool = False,
) -> Optional[int]:
    """Upload a single file via boto3 (any S3-compatible backend).

    ``compress`` gzips the body first (compressed products only); the caller's
    ``content_type`` should already be ``application/gzip`` for those. Returns
    the stored (gzipped) byte count for a compressed upload, else None.
    """
    extra_args = {}
    if content_type:
        extra_args['ContentType'] = content_type
    if cache_control:
        extra_args['CacheControl'] = cache_control

    with _upload_body(local_path, compress=compress) as body:
        stored_size = body.stat().st_size if compress else None
        client.upload_file(
            str(body),
            bucket,
            r2_key,
            ExtraArgs=extra_args or None,
        )
    return stored_size


def upload_files_direct(
    client,
    bucket: str,
    tasks: list[UploadTask],
    max_workers: int = 12,
    desc: str = 'Uploading',
    succeeded_out: Optional[set[str]] = None,
    *,
    cache_control: Optional[str] = None,
    on_success: Optional[Callable[[UploadTask], None]] = None,
    stored_sizes_out: Optional[dict[str, int]] = None,
    progress: Optional[tqdm] = None,
    guard: Callable = nullcontext,
) -> tuple[int, int, list[str]]:
    """
    Upload multiple files via boto3 in parallel with progress bar.

    ``succeeded_out``, if given, collects the ``r2_key`` of each landed object;
    ``on_success(task)`` runs on the calling thread per landed object;
    ``progress`` is a caller-owned byte bar (one is made when omitted);
    ``guard`` is described at :func:`upload_files_parallel`.

    Returns
    -------
    tuple
        (success_count, failure_count, list_of_failure_messages)
    """
    if not tasks:
        return 0, 0, []

    def _success(task: UploadTask, result) -> None:
        if stored_sizes_out is not None and result is not None:
            stored_sizes_out[task.r2_key] = result
        if succeeded_out is not None:
            succeeded_out.add(task.r2_key)
        if on_success is not None:
            on_success(task)

    def _upload(t: UploadTask):
        with guard(t):
            return upload_to_r2(client, bucket, t.local_path, t.r2_key,
                                t.content_type, cache_control,
                                compress=is_compressed_key(t.r2_key))

    def _run(bar):
        return run_transfers(
            tasks,
            _upload,
            max_workers=max_workers,
            desc=desc,
            label=lambda t: t.local_path.name,
            on_success=_success,
            progress=bar,
            weight=_task_bytes,
        )

    if progress is None:
        with byte_progress(tasks, desc) as bar:
            result = _run(bar)
    else:
        result = _run(progress)
    return result.succeeded, result.failed, result.failures


# ---------------------------------------------------------------------------
# Unified upload interface
# ---------------------------------------------------------------------------

def upload_files_parallel(
    config: dict,
    tasks: list[UploadTask],
    bucket_id: str = 'data',
    max_workers: int = 12,
    desc: str = 'Uploading',
    cache_control: Optional[str] = None,
    succeeded_out: Optional[set[str]] = None,
    *,
    backend: str,
    on_success: Optional[Callable[[UploadTask], None]] = None,
    stored_sizes_out: Optional[dict[str, int]] = None,
    guard: Callable = nullcontext,
) -> tuple[int, int, list[str]]:
    """
    Upload files to the object store, dispatching on the resolved deploy auth mode.

    This is the main entry point for all uploads. In ``login`` mode (the default)
    it uploads via presigned URLs ONLY — if presigning is unavailable it raises,
    rather than silently falling back to direct boto3 (the footgun #250 removed).
    In the explicit ``service_role`` / ``local`` modes it uploads directly with
    boto3 using local object-store credentials.

    Presigned URLs are minted **just-in-time per batch**, and batches are
    sized by total bytes (``PRESIGN_BATCH_MAX_BYTES``, with the web route's
    500-URL cap as the count guard), so a push that runs longer than the
    1-hour presign TTL never fails late files on signature expiry — however
    large or small the individual products are.

    Parameters
    ----------
    config : dict
        Deploy config.
    tasks : list[UploadTask]
        Files to upload.
    bucket_id : str
        'data' for data products, 'tiles' for map tiles.
    max_workers : int
        Parallel upload threads.
    desc : str
        Progress bar description.
    cache_control : str, optional
        Cache-Control header for uploaded objects.
    succeeded_out : set[str], optional
        If given, collects the ``r2_key`` of each successfully-uploaded object so
        the caller can register exactly what landed (used for storage_objects).
    backend : str
        Destination backend — REQUIRED, no default. 'osn' for all data products
        (canonical keys; epic #210 / #216). 'r2' is correct ONLY for map tiles.
    on_success : callable, optional
        ``on_success(task)`` runs on the calling thread as each upload lands —
        the hook for durable mid-transfer bookkeeping (per-batch registry
        writes, local-mirror updates).
    guard : callable, optional
        ``guard(task)`` is a context manager each upload runs inside, on its
        worker thread; one that raises fails that upload. An upload whose
        registry row comes from the files on disk passes ``PushPlan.sending``
        (``campfire.storage.plan``), so that a file rewritten meanwhile is
        never registered.

    Returns
    -------
    tuple
        (success_count, failure_count, list_of_failure_messages)
    """
    if not tasks:
        return 0, 0, []

    # Direct boto3 is an EXPLICIT opt-in (service-role / --local), never a silent
    # fallback. In login mode (default) uploads go only via presigned URLs.
    mode = config.get('supabase', {}).get('_auth_mode')
    if mode not in ('service_role', 'local'):
        # One byte-counted bar across every presign batch and retry round.
        with byte_progress(tasks, desc) as bar:
            session = create_transfer_session(max_workers, methods=("GET", "PUT"))
            total_success, total_failed = 0, 0
            all_failures: list[str] = []
            # Just-in-time presigning: mint each batch's URLs immediately before
            # that batch uploads so none can expire mid-run. Batches are bounded
            # by total bytes (the quantity the TTL actually races), not file
            # count.
            for batch in iter_presign_batches(tasks):
                urls = request_presigned_urls(
                    config, batch, bucket=bucket_id, cache_control=cache_control,
                    backend=backend,
                )
                if not urls:
                    raise RuntimeError(
                        "Presigned upload URLs are unavailable, and login-mode deploys "
                        "upload only via presigned URLs (no direct-S3 fallback — issue #250). "
                        "This usually means the login session expired or the deploy API is "
                        "unreachable. Re-run `campfire login`; or, for an unattended run, set "
                        "CAMPFIRE_DEPLOY_MODE=service-role with CAMPFIRE_S3_* credentials to "
                        "upload directly."
                    )
                # Guard against a web deployment that predates OSN upload support: an old
                # /deploy/presign ignores `backend` and signs R2, which would land bytes in
                # R2 under canonical keys while the registry records backend='osn' — silent
                # divergence. Refuse if we asked for OSN but got R2-host URLs.
                if backend == 'osn':
                    _assert_presigned_backend_osn(urls)
                # Re-mint and retry this batch's stragglers. On a slow uplink the
                # dominant failure is the presigned URL ageing out mid-batch, which
                # surfaces as a 5xx indistinguishable from a transient fault --
                # fresh URLs fix the former and cost nothing for the latter (PUT is
                # idempotent). Only unfinished tasks are retried, so `on_success`
                # never fires twice for the same file.
                pending, msgs = batch, []
                for attempt in range(1 + _PRESIGN_RETRY_ROUNDS):
                    if attempt:
                        bar.set_postfix_str(f'retry {attempt}')
                        urls = request_presigned_urls(
                            config, pending, bucket=bucket_id,
                            cache_control=cache_control, backend=backend,
                        )
                        if not urls:
                            break
                        if backend == 'osn':
                            _assert_presigned_backend_osn(urls)
                    landed: set[str] = set()
                    s, _f, msgs = upload_files_presigned(
                        urls, pending, max_workers=max_workers,
                        desc=desc, succeeded_out=landed, session=session,
                        on_success=on_success, stored_sizes_out=stored_sizes_out,
                        progress=bar, guard=guard,
                    )
                    total_success += s
                    if succeeded_out is not None:
                        succeeded_out |= landed
                    if not _f:
                        # The uploader is the authority on what failed; `landed` is
                        # only used to decide WHICH tasks to retry. Trusting it for
                        # "are we done" would re-upload everything against an
                        # implementation that reports success without populating it.
                        pending = []
                        break
                    pending = [t for t in pending if t.r2_key not in landed]
                    if not pending:
                        break
                total_failed += len(pending)
                all_failures.extend(msgs)
            return total_success, total_failed, all_failures

    # Explicit direct-boto3 upload via the per-purpose backend factory.
    from campfire.deploy.backend import (
        PURPOSE_SECTIONS, make_s3_client, resolve_backend,
    )

    if backend == 'osn':
        purpose = 'osn'
    else:
        purpose = 'tiles' if bucket_id == 'tiles' else 'data'
    if PURPOSE_SECTIONS[purpose] not in config:
        raise ValueError(
            f"No storage credentials available for the '{purpose}' backend. "
            "Run 'campfire login' to use presigned URLs, or provide storage "
            "credentials in deploy config."
        )

    # A present-but-incomplete section surfaces resolve_backend's specific
    # diagnostic (which key/endpoint is missing), not the generic message above.
    backend_cfg = resolve_backend(config, purpose)
    # Pool sized to the worker count: botocore's default pool (10) is smaller
    # than the thread pools used here, which silently serializes the excess.
    client = make_s3_client(backend_cfg, max_pool_connections=max(max_workers, 10))

    # Retain-on-supersede (P2, narrowed to frozen release members by P4e): the
    # presign route runs this gate for login-mode deploys; direct uploads never
    # reach it, so it runs here. Data products only — tiles and R2 are never
    # retained.
    if backend == 'osn' and bucket_id == 'data':
        from campfire.deploy.retain import retain_before_direct_upload
        from campfire.deploy.supabase import get_supabase_client
        retain_before_direct_upload(
            tasks, client=get_supabase_client(config), s3=client,
            bucket=backend_cfg.bucket,
        )

    return upload_files_direct(
        client, backend_cfg.bucket, tasks, max_workers=max_workers, desc=desc,
        succeeded_out=succeeded_out, cache_control=cache_control,
        on_success=on_success, stored_sizes_out=stored_sizes_out, guard=guard,
    )
