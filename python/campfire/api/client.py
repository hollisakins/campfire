"""Typed API endpoint methods for the CAMPFIRE REST API.

Centralizes all URL construction and response parsing. Used by both the
``Campfire`` client class and the CLI.
"""

import warnings
import json
import os
from typing import (
    Callable, Dict, Iterator, List, NamedTuple, Optional, Sequence, Tuple, Union,
)

from ..exceptions import (
    APIError,
    AuthenticationError,
    ClientTooOld,
    ReleasesOnly,
    DownloadError,
    NotFoundError,
    ValidationError,
)
from .session import APISession


class SyncStream(NamedTuple):
    """One fully walked /sync/* catalog.

    ``rows`` is every row the walk kept, ``total`` the server's accessible
    count for the stream (progress bars and the full-resync fallback), and
    ``deleted_ids`` the tombstones from the first page of an incremental walk:
    the integer ids of rows that changed since the cursor and are no longer
    visible to the caller (soft-deleted objects, revoked spectra, superseded
    registry rows). Empty on a full walk. A plain tuple, so ``rows, total, _ =``
    unpacking and ``stream[0]`` both work.
    """

    rows: List[dict]
    total: int
    deleted_ids: List[int]


#: Default page size for the /sync/* paginators. Overridable per run via the
#: ``CAMPFIRE_SYNC_PAGE_SIZE`` env var — larger pages cut the per-page fixed cost
#: (HTTP round-trip + server auth preamble + count-gating) at the price of wider
#: responses and higher peak memory. Clamped to a sane range. Each keyset page
#: is a dependent round trip (page N+1 needs page N's cursor), and the fixed
#: cost dominates the DB time (T2-F, #511: 42k objects in 15.5 s at 1000 rows
#: per page, 10.3 s at 5000), so the default sits at the top of the range where
#: a page still stays a few MB.
DEFAULT_SYNC_PAGE_SIZE = 5000

#: storage_objects rows are narrow (a key, hashes, sizes, scope columns), and
#: even mirrored finals-only the stream is the largest of the five, so it pages
#: larger still. Override with ``CAMPFIRE_SYNC_STORAGE_PAGE_SIZE``; absent
#: that, it tracks the shared ``CAMPFIRE_SYNC_PAGE_SIZE`` but never drops below
#: this floor.
DEFAULT_STORAGE_SYNC_PAGE_SIZE = 10000

#: Emission-line fit rows are the opposite: each carries every line's full
#: measurement set (~11 KB of JSON on average, up to ~30 KB), so a page at the
#: shared size was ~57 MB, built as one value on the database and relayed
#: through PostgREST and the Vercel function -- past Cloudflare's 100 s origin
#: timeout on a small instance (a 524 on `sync --full`, 2026-09-25). 250 rows
#: keep a page near 3 MB. Override with ``CAMPFIRE_SYNC_LINES_PAGE_SIZE``; the
#: shared ``CAMPFIRE_SYNC_PAGE_SIZE`` deliberately does not raise it.
DEFAULT_LINES_SYNC_PAGE_SIZE = 250

_MAX_SYNC_PAGE_SIZE = 50000

#: Read timeout for one /sync/* page. It must outlast the sync RPCs' own
#: 120 s statement_timeout: a client that gives up first leaves its query
#: running server-side, and a re-run stacks a second walk on top of the
#: orphaned one (the 2026-09-24 outage, where the client timed out at 60 s).
SYNC_READ_TIMEOUT = 150


def _snapshot_params(snapshot: Optional[int]) -> Optional[dict]:
    """``snapshot=<id>``: a sync route's extras walk for that snapshot."""
    return {"snapshot": str(snapshot)} if snapshot is not None else None

#: Page size for iter_objects / iter_spectra when the caller passes no ``limit``.
#: Measured on prod (T2-F, #511): the per-page DB cost is ~0.1 s for objects and
#: the rest of each round trip is route overhead + transfer, so fewer, larger
#: pages walk the catalog faster (42k objects: 15.5 s at 1000, 10.3 s at 5000,
#: 7.5 s at the 10000 route maximum). 5000 keeps a page under ~5 MB.
DEFAULT_ITER_PAGE_SIZE = 5000

#: Object names per ``POST /lists/members`` request. The route takes up to 1000;
#: each member row also bumps its object's ``updated_at`` through a row
#: trigger, so half that keeps one request well inside the database's
#: statement timeout.
TAG_EDIT_BATCH = 500


def _resolve_page_size(env_var: str, default: int) -> int:
    """Resolve a sync page size from ``env_var`` (or ``default``), clamped to range."""
    raw = os.environ.get(env_var)
    if not raw:
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    if val < 1:
        return default
    return min(val, _MAX_SYNC_PAGE_SIZE)


def _resolve_sync_page_size() -> int:
    """Resolve the shared /sync/* page size from ``CAMPFIRE_SYNC_PAGE_SIZE``."""
    return _resolve_page_size("CAMPFIRE_SYNC_PAGE_SIZE", DEFAULT_SYNC_PAGE_SIZE)


def _resolve_storage_sync_page_size() -> int:
    """Resolve the /sync/storage page size.

    ``CAMPFIRE_SYNC_STORAGE_PAGE_SIZE`` pins storage precisely when set. Absent
    that, storage tracks the shared ``CAMPFIRE_SYNC_PAGE_SIZE`` but is floored at
    ``DEFAULT_STORAGE_SYNC_PAGE_SIZE`` — so it is always at least as large as the
    other streams, and larger by default.
    """
    raw = os.environ.get("CAMPFIRE_SYNC_STORAGE_PAGE_SIZE")
    if raw:
        return _resolve_page_size(
            "CAMPFIRE_SYNC_STORAGE_PAGE_SIZE", DEFAULT_STORAGE_SYNC_PAGE_SIZE
        )
    return max(_resolve_sync_page_size(), DEFAULT_STORAGE_SYNC_PAGE_SIZE)


def _resolve_lines_sync_page_size() -> int:
    """Resolve the /sync/lines page size (``CAMPFIRE_SYNC_LINES_PAGE_SIZE``)."""
    return _resolve_page_size("CAMPFIRE_SYNC_LINES_PAGE_SIZE", DEFAULT_LINES_SYNC_PAGE_SIZE)


def _build_query_params(
    programs: Optional[List[Union[int, str]]] = None,
    fields: Optional[List[str]] = None,
    gratings: Optional[List[str]] = None,
    observations: Optional[List[str]] = None,
    redshift_range: Optional[Tuple[float, float]] = None,
    redshift_quality: Optional[List[int]] = None,
    max_snr_range: Optional[Tuple[float, float]] = None,
    do_not_use: Optional[bool] = None,
    tags: Optional[List[str]] = None,
    inspected_only: Optional[bool] = None,
    has_photometry: Optional[bool] = None,
    search: Optional[str] = None,
    cone_search: Optional[Tuple[float, float, float]] = None,
    limit: int = 1000,
    offset: int = 0,
    sort: str = "object_name",
    sort_dir: str = "asc",
    cursor: Optional[str] = None,
    count: Optional[bool] = None,
    q: Optional[dict] = None,
) -> dict:
    """Build query parameters dict from filter arguments.

    ``q`` is a predicate tree (Catalog Read Model phase 3): a dict such as
    ``{"and": [{"col": "redshift", "op": "gt", "v": 4.9}, {"exists": "lines",
    "where": [{"col": "line", "op": "eq", "v": "CIII1908"}, {"col": "snr",
    "op": "gte", "v": 5}]}]}``, sent as JSON. It selects the rows in place of
    the filter arguments (which the server ignores when ``q`` is given); the
    paging, sort, ``search`` and the line / band display arguments still apply.
    The server rejects a tree that names anything outside its whitelist with a
    400 that says what.

    Pagination (T2-F, #511): ``cursor`` is the opaque ``next_cursor`` returned
    in the previous page's ``pagination`` block and is the preferred way to
    page — each page costs the same regardless of depth. ``offset`` is the
    deprecated positional form (the server still honours it for one release
    and answers with a ``Deprecation`` header); it is only sent when non-zero
    and never alongside a cursor. ``count`` forces the total row count on or
    off; left ``None`` the server counts on the first (cursor-less) page and
    skips the second full pass on cursor pages.
    """
    params: Dict[str, Union[str, int, float]] = {
        "limit": limit,
        "sort": sort,
        "sort_dir": sort_dir,
    }
    if cursor:
        params["cursor"] = cursor
    elif offset:
        params["offset"] = offset
    if count is not None:
        params["count"] = "true" if count else "false"

    if programs:
        params["programs"] = ",".join(str(p) for p in programs)
    if fields:
        params["fields"] = ",".join(fields)
    if gratings:
        params["gratings"] = ",".join(gratings)
    if observations:
        params["observations"] = ",".join(observations)
    if redshift_range:
        params["redshift_min"] = redshift_range[0]
        params["redshift_max"] = redshift_range[1]
    if max_snr_range:
        params["max_snr_min"] = max_snr_range[0]
        params["max_snr_max"] = max_snr_range[1]
    if redshift_quality:
        params["redshift_quality"] = ",".join(str(q) for q in redshift_quality)

    if do_not_use is not None:
        params["do_not_use"] = "true" if do_not_use else "false"

    if tags:
        params["lists"] = ",".join(tags)

    if inspected_only is not None:
        params["inspected_only"] = "true" if inspected_only else "false"
    if has_photometry is not None:
        params["has_photometry"] = "true" if has_photometry else "false"
    if search:
        params["search"] = search
    if cone_search:
        ra, dec, radius_arcsec = cone_search
        params["ra"] = ra
        params["dec"] = dec
        params["radius"] = radius_arcsec
    if q is not None:
        params["q"] = json.dumps(q, separators=(",", ":"))

    return params


def _handle_response_error(response, context: str = "") -> None:
    """Raise appropriate exception for non-200 responses."""
    if response.status_code == 426:
        # APISession raises this itself; kept here for sessions that don't.
        raise ClientTooOld.from_response(response)
    if response.status_code == 401:
        raise AuthenticationError(
            "Invalid or expired token. Run 'campfire login' to re-authenticate."
        )
    elif response.status_code == 403:
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, dict) and body.get("code") == "releases_only":
            raise ReleasesOnly(body.get("error") or "This account reads the data releases only.")
        raise AuthenticationError(f"Access denied{': ' + context if context else ''}")
    elif response.status_code == 404:
        raise NotFoundError(context or "Resource not found")
    elif response.status_code != 200:
        raise APIError(f"API error: {response.status_code} - {response.text}")


class APIClient:
    """Typed methods for every CAMPFIRE /api/v1/ endpoint.

    Parameters
    ----------
    session : APISession
        An authenticated session to use for requests.
    """

    def __init__(self, session: APISession):
        self._session = session
        self._page_size = _resolve_sync_page_size()
        self._storage_page_size = _resolve_storage_sync_page_size()
        self._lines_page_size = _resolve_lines_sync_page_size()

    # ------------------------------------------------------------------
    # Objects
    # ------------------------------------------------------------------
    def query_objects(self, **filters) -> Tuple[List[dict], dict]:
        """Query objects with filters.

        Returns
        -------
        tuple of (list[dict], dict)
            (objects_list, pagination_dict)
        """
        filters.setdefault("sort", "object_name")
        params = _build_query_params(**filters)
        response = self._session.get("/objects", params=params)
        _handle_response_error(response)
        data = response.json()
        return data.get("data", []), data.get("pagination", {})

    def iter_objects(self, **filters) -> Iterator[dict]:
        """Auto-paginating iterator over all matching objects.

        Follows the server's ``next_cursor`` (keyset pagination, T2-F/#511):
        the first request has no cursor and carries the total count, every
        later request passes the previous page's cursor and skips the count,
        so a full catalog walk is O(N) rather than O(N²/page).
        """
        yield from self._iter_cursor_pages(self.query_objects, filters)

    def _iter_cursor_pages(
        self, query: Callable[..., Tuple[List[dict], dict]], filters: dict
    ) -> Iterator[dict]:
        """Shared cursor walk for iter_objects / iter_spectra.

        A server that does not return ``next_cursor`` (an empty ``pagination``
        block, or ``next_cursor: null``) ends the walk after the page it gave,
        so the loop can never spin on a stale endpoint.
        """
        filters.pop("offset", None)
        filters.pop("cursor", None)
        filters.pop("count", None)
        filters["limit"] = filters.get("limit", DEFAULT_ITER_PAGE_SIZE)
        cursor: Optional[str] = None
        while True:
            filters["cursor"] = cursor
            rows, pagination = query(**filters)
            yield from rows
            cursor = pagination.get("next_cursor")
            if not cursor or not rows:
                break

    def fetch_all_objects(
        self,
        updated_since: Optional[str] = None,
        on_page_complete: Optional[Callable[[int, int], None]] = None,
        snapshot: Optional[int] = None,
    ) -> "SyncStream":
        """Fetch all objects via the lightweight /sync/objects endpoint.

        ``snapshot`` walks the extras of that sync snapshot instead (see
        :meth:`get_sync_snapshot`).
        """
        return self._paginate_sync_endpoint(
            "/sync/objects", "object_name", updated_since, on_page_complete,
            extra_params=_snapshot_params(snapshot),
        )

    # ------------------------------------------------------------------
    # Spectra
    # ------------------------------------------------------------------
    def query_spectra(self, **filters) -> Tuple[List[dict], dict]:
        """Query spectra (flat, one row per spectrum) with filters.

        Returns
        -------
        tuple of (list[dict], dict)
            (spectra_list, pagination_dict)
        """
        filters.setdefault("sort", "spectrum_name")
        params = _build_query_params(**filters)
        response = self._session.get("/spectra/list", params=params)
        _handle_response_error(response)
        data = response.json()
        return data.get("data", []), data.get("pagination", {})

    def iter_spectra(self, **filters) -> Iterator[dict]:
        """Auto-paginating iterator over all matching spectra.

        Cursor walk — see :meth:`iter_objects`.
        """
        yield from self._iter_cursor_pages(self.query_spectra, filters)

    def fetch_all_spectra(
        self,
        updated_since: Optional[str] = None,
        on_page_complete: Optional[Callable[[int, int], None]] = None,
        snapshot: Optional[int] = None,
    ) -> "SyncStream":
        """Fetch all spectra via the /sync/spectra endpoint."""
        return self._paginate_sync_endpoint(
            "/sync/spectra", "spectrum_name", updated_since, on_page_complete,
            extra_params=_snapshot_params(snapshot),
        )

    # ------------------------------------------------------------------
    # SQL
    # ------------------------------------------------------------------
    def sql(self, query: str) -> dict:
        """Run one SELECT as the caller (``POST /api/v1/sql``) and return the
        answer: ``{"catalog", "columns": [{"name", "type"}], "rows": [[...]],
        "truncated"}``. The server stops a query itself; the timeout here only
        outlasts it."""
        response = self._session.post("/sql", json={"sql": query}, timeout=60)
        if response.status_code in (400, 408, 413, 429, 503):
            try:
                body = response.json()
            except ValueError:
                body = {}
            message = body.get("error") or f"API error: {response.status_code}"
            if body.get("hint"):
                message += f" ({body['hint']})"
            raise (APIError if response.status_code in (429, 503) else ValidationError)(message)
        _handle_response_error(response, "this server has no SQL endpoint" if response.status_code == 404 else "")
        return response.json()

    # ------------------------------------------------------------------
    # Metadata / observations
    # ------------------------------------------------------------------
    def get_metadata(self) -> dict:
        """Get available filter options (programs, fields, gratings, observations)."""
        response = self._session.get("/metadata")
        _handle_response_error(response)
        return response.json()

    def get_observations(self) -> List[dict]:
        """List observations with aggregate stats."""
        response = self._session.get("/observations", timeout=30)
        _handle_response_error(response)
        return response.json().get("observations", [])

    def fetch_manifest(self, obs_name: str) -> dict:
        """Fetch the download manifest for an observation."""
        response = self._session.get(
            f"/observations/{obs_name}/manifest", timeout=60
        )
        if response.status_code == 404:
            raise NotFoundError(
                f"Observation '{obs_name}' not found or you don't have access"
            )
        _handle_response_error(response)
        return response.json()

    # ------------------------------------------------------------------
    # Storage registry (the client download/availability layer)
    # ------------------------------------------------------------------
    def fetch_all_storage(
        self,
        updated_since: Optional[str] = None,
        on_page_complete: Optional[Callable[[int, int], None]] = None,
        product_types: Optional[Sequence[str]] = None,
        observations: Optional[Sequence[str]] = None,
        fields: Optional[Sequence[str]] = None,
        snapshot: Optional[int] = None,
    ) -> "SyncStream":
        """Fetch the storage_objects mirror via /sync/storage (program-scoped).

        Paginates with the larger storage page size (``_storage_page_size``) since
        storage_objects is the biggest sync catalog. Cursor is the integer ``id``
        (storage_key is not uniquely constrained alone; see the RPC).

        ``product_types`` narrows the walk to those product kinds (the client
        mirrors only what it can download — finals by default); ``observations``
        / ``fields`` narrow it to a scope (their union), for a per-selection
        refresh such as the intermediates of one observation. The same filters
        are re-applied to the rows received, so a server that does not know a
        filter yet (the window between a web deploy and its migration) still
        yields exactly the requested rows.
        """
        extra: Dict[str, str] = {}
        if product_types:
            extra["product_types"] = ",".join(product_types)
        if observations:
            extra["observations"] = ",".join(observations)
        if fields:
            extra["fields"] = ",".join(fields)

        row_filter = None
        if extra:
            kinds = set(product_types or ())
            obs_set = set(observations or ())
            field_set = set(fields or ())

            def row_filter(r: dict) -> bool:
                if kinds and r.get("product_type") not in kinds:
                    return False
                if obs_set or field_set:
                    return (r.get("observation") in obs_set
                            or r.get("field") in field_set)
                return True

        return self._paginate_sync_endpoint(
            "/sync/storage", "id", updated_since, on_page_complete,
            page_size=self._storage_page_size,
            extra_params={**extra, **(_snapshot_params(snapshot) or {})} or None,
            row_filter=row_filter,
        )

    def presign_keys(self, keys: List[str], dr: Optional[str] = None) -> Dict[str, str]:
        """Get signed download URLs for storage keys the caller may access.

        Returns ``{key: url}``; keys the server declines to authorize are simply
        absent from the result. Batches of up to 200 keys per request. With
        ``dr=<tag>`` the urls are the release's archived copies of those keys
        (``?dr=`` on the presign route, P6c-2); a member the release does not
        hold archived is absent like an unauthorized key.
        """
        urls: Dict[str, str] = {}
        path = "/storage/presign" + (f"?dr={dr}" if dr else "")
        for start in range(0, len(keys), 200):
            batch = keys[start:start + 200]
            response = self._session.post(
                path, json={"keys": batch}, timeout=60
            )
            _handle_response_error(response, "presigning storage keys")
            urls.update(response.json().get("urls", {}))
        return urls

    def list_releases(self) -> List[dict]:
        """The data releases the caller may read (``GET /api/v1/dr``, P5-2):
        published ones, every state past its freeze for admins."""
        response = self._session.get("/dr", timeout=30)
        _handle_response_error(response, "listing data releases")
        return list(response.json().get("releases", []))

    def whoami(self) -> dict:
        """The caller (``GET /api/v1/auth/whoami``): user, admin flag,
        ``reads_live`` (False: the account reads the data releases; absent from
        an older server, which serves the live catalog to every account) and,
        since P5-3, ``latest_dr`` (the newest published data release, or None) and
        ``access_fingerprint`` (a hash of the caller's program set)."""
        response = self._session.get("/auth/whoami", timeout=15)
        _handle_response_error(response, "whoami")
        return dict(response.json())

    def release_files(self, tag: str) -> dict:
        """The record of a data release with the export files the caller may
        read (``GET /api/v1/dr/<tag>/files``): what ``campfire pull spec --dr``
        loads and what ``campfire cite`` reads when the release is not pulled."""
        response = self._session.get(f"/dr/{tag}/files", timeout=60)
        _handle_response_error(response, f"release {tag}")
        return dict(response.json())

    def identify_files(self, files: List[dict]) -> List[dict]:
        """What the archive knows about files by their bytes (``POST
        /api/v1/identify``, P5-2). ``files`` is a list of ``{"sha256":
        "sha256:<hex>", "science_hash": "sha256:<hex>" | None}``; one result
        per input, in order, each with ``live``, ``releases`` and ``collected``
        lists (see ``identify_files`` in the schema). Batches of 200."""
        results: List[dict] = []
        for start in range(0, len(files), 200):
            batch = files[start:start + 200]
            response = self._session.post("/identify", json={"files": batch}, timeout=60)
            _handle_response_error(response, "identifying files")
            results.extend(response.json().get("results", []))
        return results

    def edit_tag_members(self, tag: str, action: str, object_names: List[str]) -> dict:
        """Add objects to, or remove them from, one of the caller's own tags
        (``POST /api/v1/lists/members``). ``action`` is ``"add"`` or
        ``"remove"``; one request holds at most :data:`TAG_EDIT_BATCH` names.

        Returns ``{"list": {"slug", "name"}, "action", "changed", "unchanged",
        "conflict", "not_found"}``; the four lists partition the names sent
        (``conflict``: not tagged, another object at the same position holds
        the tag). The server refuses a tag the caller does not own, and names
        one the caller cannot see like an unknown one.
        """
        response = self._session.post(
            "/lists/members",
            json={"list": tag, "action": action, "object_names": list(object_names)},
            timeout=60,
        )
        return self._tag_answer(response, tag, "editing tags")

    def create_tag(self, name: str, slug: Optional[str] = None, description: Optional[str] = None,
                   visibility: str = "private") -> dict:
        """Create a tag owned by the caller (``POST /api/v1/lists``) and return
        it: ``{"id", "slug", "name", "description", "visibility", ...}``.
        Without *slug* the server derives ``{username}/{name}``."""
        body = {"name": name, "visibility": visibility}
        if slug is not None:
            body["slug"] = slug
        if description is not None:
            body["description"] = description
        response = self._session.post("/lists", json=body, timeout=60)
        return self._tag_answer(response, slug or name, "creating tags")["list"]

    def edit_tag(self, tag: str, **changes) -> dict:
        """Change the ``name``, ``description`` or ``visibility`` of one of the
        caller's own tags (``PATCH /api/v1/lists``) and return the tag."""
        response = self._session.request("PATCH", "/lists", json={"list": tag, **changes}, timeout=60)
        return self._tag_answer(response, tag, "editing tags")["list"]

    def delete_tag(self, tag: str, force: bool = False) -> int:
        """Delete one of the caller's own tags (``DELETE /api/v1/lists``) and
        return how many objects it held. Without *force* the server refuses a
        tag that still holds objects."""
        params = {"list": tag, **({"force": "true"} if force else {})}
        response = self._session.request("DELETE", "/lists", params=params, timeout=60)
        return int(self._tag_answer(response, tag, "deleting tags").get("members") or 0)

    @staticmethod
    def _tag_answer(response, tag: str, doing: str) -> dict:
        """The JSON of an accepted tag write, or the server's refusal (its
        ``code``) as the exception that fits."""
        if response.status_code in (200, 201):
            return dict(response.json())
        try:
            body = response.json()
        except ValueError:
            body = None
        body = body if isinstance(body, dict) else {}
        code = body.get("code")
        if code == "list_not_found":
            raise NotFoundError(
                f"No tag {tag!r} that you can see (cf.get_tags() lists them)"
            )
        if code == "not_owner":
            raise ValidationError(
                f"Tag {tag!r} is not yours: the API edits only tags you own. "
                f"Edit it in the portal."
            )
        if code == "not_empty":
            n = body.get("members")
            raise ValidationError(
                f"Tag {tag!r} still holds {n} object{'' if n == 1 else 's'}. "
                f"Pass force=True to delete it all the same."
            )
        if code == "cannot_comment":
            raise AuthenticationError("This account cannot edit tags")
        if code == "group_account":
            raise AuthenticationError("A group account cannot create tags")
        if code in ("bad_request", "slug_taken"):
            raise ValidationError(body.get("error") or "Invalid tag edit")
        if response.status_code in (404, 405) and code is None:
            # no JSON code: the route itself is missing
            raise APIError(f"This server does not support {doing} yet")
        _handle_response_error(response, f"{doing} ({tag})")
        return {}

    def get_version(self) -> dict:
        """The server's ``/version`` answer: ``{latest, minimum,
        enforced_minimum, catalog_model?: {major, minor}}`` (the route needs
        no sign-in; the session's header is harmless)."""
        response = self._session.get("/version", timeout=5)
        _handle_response_error(response, "fetching the server version")
        return response.json()

    def get_storage_budget(self) -> Optional[dict]:
        """Fetch the global storage budget (admin-only). Returns None if forbidden."""
        response = self._session.get("/storage/budget", timeout=30)
        if response.status_code == 403:
            return None
        _handle_response_error(response, "fetching storage budget")
        return response.json()

    def _paginate_sync_endpoint(
        self,
        path: str,
        cursor_key: str,
        updated_since: Optional[str] = None,
        on_page_complete: Optional[Callable[[int, int], None]] = None,
        page_size: Optional[int] = None,
        extra_params: Optional[dict] = None,
        row_filter: Optional[Callable[[dict], bool]] = None,
    ) -> "SyncStream":
        """Keyset-paginate through a /sync/* endpoint.

        Walks forward with a cursor on ``cursor_key`` — the endpoint's unique,
        btree-indexed ordering column (e.g. ``"object_name"``, ``"spectrum_name"``,
        ``"match_id"`` or ``"id"``). Each page sends the previous page's last value as
        ``after``, so the server seeks the index instead of scanning ``offset``
        rows first: O(log N + limit) per page instead of O(offset + limit). This
        keeps deep ``--full`` sync pages flat as the catalog grows (issue #103).

        ``page_size`` overrides the shared per-client page size for endpoints that
        want a different one (e.g. the larger storage page); defaults to
        ``self._page_size``. ``extra_params`` are sent with every page (scope
        filters); ``row_filter`` drops rows the caller did not ask for — the
        safety net for a server that ignores a scope parameter it does not know
        yet (the deploy window between a web build and its migration).

        Returns a :class:`SyncStream`: ``(rows, total_accessible_count,
        deleted_ids)``. Endpoints that carry no ``total_accessible_count`` field
        (photometry) fall back to ``pagination.total`` so callers still see a
        real count instead of a false 0. ``deleted_ids`` are the tombstones the
        server attaches to the first page of an incremental walk (rows that
        changed since ``updated_since`` and are no longer visible to the
        caller); empty on a full walk and on servers that predate them.
        """
        page_size = page_size or self._page_size
        all_items: List[dict] = []
        deleted_ids: List[int] = []
        total_accessible_count = 0
        total = 0
        fetched = 0
        cursor = None
        first_page = True
        while True:
            self._session._ensure_valid_token()
            # Only request counts on the first page; the server skips the
            # count CTEs when include_counts=false, saving a full scan per
            # subsequent page.
            params: dict = {
                "limit": page_size,
                "include_counts": "true" if first_page else "false",
            }
            if extra_params:
                params.update(extra_params)
            if cursor is not None:
                params["after"] = cursor
            if updated_since:
                params["updated_since"] = updated_since
            response = self._session.get(path, params=params, timeout=SYNC_READ_TIMEOUT)
            _handle_response_error(response, f"fetching {path}")
            data = response.json()
            items = data.get("data", [])
            if first_page:
                total = data.get("pagination", {}).get("total", 0)
                total_accessible_count = (
                    data["total_accessible_count"]
                    if "total_accessible_count" in data
                    else total
                )
                deleted_ids = list(data.get("deleted_ids") or [])
                first_page = False
            if not items:
                break
            # The cursor advances on the raw page (the server's ordering), the
            # filter applies only to what is kept.
            cursor = items[-1][cursor_key]
            kept = [r for r in items if row_filter(r)] if row_filter else items
            all_items.extend(kept)
            fetched += len(kept)
            if on_page_complete:
                on_page_complete(fetched, total)
            # A short page means the server has no more matching rows: stop
            # without an extra empty round-trip. An exactly-full final page
            # falls through and the next request returns an empty page (handled
            # by the `not items` break above).
            if len(items) < page_size:
                break
        return SyncStream(all_items, total_accessible_count, deleted_ids)

    # ------------------------------------------------------------------
    # Spectrum JSON / redshift fit
    # ------------------------------------------------------------------
    def get_spectrum_data(self, spectrum_name: str) -> dict:
        """Fetch spectrum JSON data for plotting."""
        response = self._session.get(
            "/spectrum", params={"spectrum_name": spectrum_name}
        )
        _handle_response_error(
            response, f"No spectrum found for {spectrum_name}"
        )
        return response.json()

    def get_redshift_fit_data(self, spectrum_name: str) -> dict:
        """Fetch redshift fitting results for plotting."""
        response = self._session.get(
            "/redshift-fit", params={"spectrum_name": spectrum_name}
        )
        _handle_response_error(
            response, f"No redshift fit data found for {spectrum_name}"
        )
        return response.json()

    def get_signed_url(self, fits_path: str) -> str:
        """Get a signed download URL for a FITS file."""
        response = self._session.get("/spectra", params={"path": fits_path})
        _handle_response_error(response, f"File not found: {fits_path}")

        data = response.json()
        url = data.get("url")
        if not url:
            raise DownloadError("No download URL returned from API")
        return url

    def get_cutout(
        self,
        object_name: str,
        size: Optional[int] = None,
        fov: float = 5.0,
    ) -> bytes:
        """Fetch a PNG cutout image for an object.

        Parameters
        ----------
        object_name : str
            The object's name (objects.object_name).
        size : int, optional
            Output size in pixels. Defaults to native resolution for the
            requested FOV. Maximum 2048.
        fov : float, optional
            Field of view in arcseconds (default 5).
        """
        params: Dict[str, Union[str, int, float]] = {
            "object_name": object_name,
            "fov": fov,
        }
        if size is not None:
            params["size"] = size
        response = self._session.get("/cutout", params=params, timeout=30)
        _handle_response_error(response, f"Cutout for {object_name}")
        return response.content

    def get_fits_cutout(
        self,
        field: str,
        ra: float,
        dec: float,
        fov: float = 10.0,
        bands: Optional[List[str]] = None,
        scale: Optional[float] = None,
    ) -> bytes:
        """Fetch a science FITS cutout from a field's FitsGL tile pyramid.

        A direct crop of the tiles at the requested (default native) pyramid
        level — no resampling, no stretch. Multi-extension FITS: one float32
        IMAGE extension per band (EXTNAME = band), each carrying the level's
        WCS. Pixels are the display pyramid's RICE-quantized values
        (~0.03% photometry-faithful; flagged in the FITS headers).

        Parameters
        ----------
        field : str
            Field name (must have a deployed FitsGL dataset).
        ra, dec : float
            ICRS centre in degrees.
        fov : float, optional
            Square field of view in arcseconds (default 10, max 600).
        bands : list of str, optional
            Band subset (e.g. ``["f277w", "f444w"]``). Default: every band.
        scale : float, optional
            Output pixel scale in arcsec/px — selects a coarser pyramid level
            for wide fields. Default: native.
        """
        params: Dict[str, Union[str, int, float]] = {
            "field": field, "ra": ra, "dec": dec, "fov": fov,
        }
        if bands:
            params["bands"] = ",".join(bands)
        if scale is not None:
            params["scale"] = scale
        response = self._session.get("/cutout/fits", params=params, timeout=120)
        _handle_response_error(response, f"FITS cutout at ({ra}, {dec}) in {field}")
        return response.content

    def get_cutout_figure(
        self,
        field: str,
        ra: float,
        dec: float,
        fov: float = 10.0,
        bands: Optional[List[str]] = None,
        size: int = 300,
        cols: Optional[int] = None,
        stretch: str = "linear",
        colormap: str = "gray",
        scaling: str = "snr",
        snr_range: Optional[Tuple[float, float]] = None,
        rgb: Optional[Union[bool, str, Sequence[str]]] = None,
        rgb_stretch: Optional[str] = None,
        shutters: bool = False,
    ) -> bytes:
        """Fetch a multi-band cutout figure PNG (one labeled panel per band).

        Parameters
        ----------
        field : str
            Field name (must have a deployed FitsGL dataset).
        ra, dec : float
            ICRS centre in degrees.
        fov : float, optional
            Square field of view in arcseconds (default 10, max 600).
        bands : list of str, optional
            Band subset; default every band, in deployed inventory order.
        size : int, optional
            Panel edge in pixels (default 300, max 1024).
        cols : int, optional
            Panels per row (default: all in one row).
        stretch : str, optional
            One of ``linear`` (default), ``log``, ``sqrt``, ``asinh``.
        colormap : str, optional
            e.g. ``gray`` (default), ``viridis``, ``magma``, ``inferno``.
        scaling : str, optional
            Single-band panel limits: ``snr`` (default) sets black/white at
            ``snr_range`` σ about each cutout's own sky level (σ from the
            MAD of the panel, so every band reads alike), or ``percentile``
            for robust 0.5–99.5% cuts.
        snr_range : (float, float), optional
            The SNR window in σ; default ``(-5, 8)``.
        rgb : bool, str or list of str, optional
            Append an RGB composite panel: ``True`` for the dataset's default
            view (the map's weighted trilogy mix when the producer declared
            one), ``"rainbow"`` for every band wavelength-ordered blue→red
            (or ``"rainbow:f115w,f200w,f444w"`` over a band list), or three
            band names ``[r, g, b]``. When ``rgb`` is given and ``bands`` is
            not, the figure is the composite alone.
        rgb_stretch : str, optional
            Composite transfer: ``trilogy`` (each band on its own precomputed
            levels, as the map) or ``linear``/``log``/``sqrt``/``asinh`` over
            one shared range. Default: trilogy when the dataset carries the
            stats, else asinh.
        shutters : bool, optional
            Overlay the NIRSpec MSA shutter footprints in view.
        """
        params: Dict[str, Union[str, int, float]] = {
            "field": field, "ra": ra, "dec": dec, "fov": fov,
            "size": size, "stretch": stretch, "colormap": colormap,
        }
        if bands:
            params["bands"] = ",".join(bands)
        if cols is not None:
            params["cols"] = cols
        if scaling != "snr":
            params["scaling"] = scaling
        if snr_range is not None:
            params["snr_lo"], params["snr_hi"] = snr_range
        if rgb is True:
            params["rgb"] = "auto"
        elif isinstance(rgb, str):
            params["rgb"] = rgb
        elif rgb:
            params["rgb"] = ",".join(rgb)
        if rgb_stretch is not None:
            params["rgb_stretch"] = rgb_stretch
        if shutters:
            params["shutters"] = "1"
        response = self._session.get("/cutout/figure", params=params, timeout=120)
        _handle_response_error(response, f"Cutout figure at ({ra}, {dec}) in {field}")
        return response.content

    def fetch_all_photometry(
        self,
        updated_since: Optional[str] = None,
        on_page_complete: Optional[Callable[[int, int], None]] = None,
        snapshot: Optional[int] = None,
    ) -> "SyncStream":
        """Fetch all photometry records via the /sync/photometry endpoint.

        Keyset cursor is the integer ``match_id`` (catalog_matches PK). The
        endpoint carries no accessible count, so the second return element is
        ``pagination.total`` (the shared paginator's fallback); the internal
        caller ignores it, but it's kept accurate for direct callers.
        """
        return self._paginate_sync_endpoint(
            "/sync/photometry", "match_id", updated_since, on_page_complete,
            extra_params=_snapshot_params(snapshot),
        )

    def fetch_all_line_fits(
        self,
        updated_since: Optional[str] = None,
        on_page_complete: Optional[Callable[[int, int], None]] = None,
        snapshot: Optional[int] = None,
    ) -> "SyncStream":
        """Fetch all emission-line fits via the /sync/lines endpoint.

        One record per spectrum (``spectrum_id`` keyset cursor) with the
        per-line measurements as a nested ``lines`` dict.

        A server that predates the endpoint (404) yields an empty catalog
        rather than failing the whole sync: the other four streams are
        unaffected and the line catalog simply stays empty until the server
        is upgraded.
        """
        try:
            return self._paginate_sync_endpoint(
                "/sync/lines", "spectrum_id", updated_since, on_page_complete,
                page_size=self._lines_page_size,
                extra_params=_snapshot_params(snapshot),
            )
        except NotFoundError:
            warnings.warn(
                "This CAMPFIRE server has no /sync/lines endpoint yet; the "
                "emission-line catalog was skipped.",
                stacklevel=2,
            )
            return SyncStream([], 0, [])

    def get_sync_snapshot(self) -> Optional[dict]:
        """The latest nightly sync catalog snapshot, or None to walk live.

        Returns the /sync/snapshot answer when it offers a snapshot:
        ``{snapshot_id, started_at, format_version, files: [{stream, url,
        sha256, size, rows}]}`` with presigned urls. None when the server has
        none for this caller (admins, none built yet, a program made private
        since the build) or predates the endpoint (404).
        """
        self._session._ensure_valid_token()
        response = self._session.get("/sync/snapshot", timeout=30)
        if response.status_code == 404:
            return None
        _handle_response_error(response, "fetching the sync snapshot")
        data = response.json()
        return data if data.get("available") else None

    def get_sync_deletions(self, since: str) -> Optional[Dict[str, List[int]]]:
        """Ids hard-deleted from the synced tables after ``since``, per stream.

        ``{"objects": [...], "spectra": [...], "storage": [...], "photometry":
        [...], "line_fits": [...]}``. None when the server no longer journals
        that far back (410) or predates the endpoint (404).
        """
        self._session._ensure_valid_token()
        response = self._session.get("/sync/deletions", params={"since": since}, timeout=60)
        if response.status_code in (404, 410):
            return None
        _handle_response_error(response, "fetching sync deletions")
        return response.json().get("deleted", {})

    def fetch_tags(self) -> List[dict]:
        """Fetch all tag metadata via the /sync/lists endpoint."""
        self._session._ensure_valid_token()
        response = self._session.get("/sync/lists", timeout=30)
        _handle_response_error(response, "fetching tags")
        return response.json().get("data", [])

    def get_shutters(
        self,
        object_name: str,
        radius: float = 5.0,
    ) -> dict:
        """Fetch nearby shutter geometry for an object.

        Parameters
        ----------
        object_name : str
            The object's name. RA/Dec/field are looked up on the server.
        radius : float, optional
            Search radius in arcseconds (default 5).
        """
        params: Dict[str, Union[str, float]] = {
            "object_name": object_name,
            "fov": radius,
        }
        response = self._session.get("/shutters", params=params, timeout=30)
        _handle_response_error(response, "Shutter query")
        return response.json()
