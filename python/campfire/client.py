"""Main CAMPFIRE API client."""

import hashlib
import logging
import os
import sys
import warnings
from pathlib import Path
from typing import Iterable, Iterator, List, Optional, Sequence, Tuple, Union

import numpy as np
import requests
from astropy.table import Column, MaskedColumn, Table

from .api.client import APIClient
from .api.session import APISession
from .exceptions import CampfireError, DownloadError, DRModeError, NotFoundError, ValidationError
from .flags import RedshiftQuality
from .models import Object, SpectrumData

from ._version import __version__

logger = logging.getLogger(__name__)


def _safe_cache_path(cache_dir: Path, filename: str, key: str) -> Path:
    """Resolve a cache path and ensure it stays within cache_dir."""
    dest = (cache_dir / filename).resolve()
    if not str(dest).startswith(str(cache_dir.resolve())):
        raise ValueError(f"Invalid key produces unsafe cache path: {key!r}")
    return dest


class _NoRemote:
    """What a client that reads a release holds in place of the API client:
    every remote branch of the client reaches it and fails closed with the
    reason (a release never falls back to live). *api* is given by
    ``Campfire()`` when it reads a release: SQL runs on the server, which
    answers it from the newest one. *pulled* is False while the release is not
    on this machine."""

    def __init__(self, tag: str, api: Optional[APIClient] = None, pulled: bool = True):
        self._tag = tag
        self._pulled = pulled
        if api is not None:
            self.sql = api.sql

    def __getattr__(self, name):
        if name == "sql":
            raise DRModeError(f"SQL runs on the server, and Campfire(dr={self._tag!r}) reads this machine. "
                              f"Use Campfire().sql(...).")
        if not self._pulled:
            raise DRModeError(f"Data release {self._tag} is not on this machine yet. "
                              f"Run cf.sync() or `campfire sync` to fetch its catalog.")
        if name in ("query_objects", "query_spectra", "iter_objects", "iter_spectra"):
            raise DRModeError(f"Data release {self._tag} is read from this machine: "
                              f"remote=True and q= do not apply to it.")
        raise DRModeError(f"{name} is not available for data release {self._tag}, which is read from this machine.")


def _normalize_nirspec_filters(filters) -> Optional[List[str]]:
    """``filters=`` as an upper-cased list (``"f070lp"`` -> ``["F070LP"]``), or None."""
    if not filters:
        return None
    if isinstance(filters, str):
        filters = [filters]
    return [str(f).upper() for f in filters]


# Selection kwargs the list endpoints take as legacy parameters. A request
# carrying ``q`` ignores all of them (the tree selects in their place), so the
# filter can only travel as a tree node when none of these is set.
_LEGACY_SPECTRA_SELECTION = (
    "programs", "fields", "gratings", "observations", "redshift_range",
    "redshift_quality", "max_snr_range", "do_not_use", "tags", "inspected_only",
    "has_photometry", "cone_search",
)


def _plan_filter(q: Optional[dict], filters: Optional[List[str]], legacy: dict):
    """How ``filters=`` reaches a remote spectra query: ``(q, client_side)``.

    The list endpoints take no filter parameter; the tree is how a new
    dimension reaches them. With ``q`` given the node is ANDed onto it; with no
    legacy selection the node becomes ``q``; otherwise sending a tree would
    drop the legacy selection, so the filter is applied to the returned rows
    (``client_side`` True), like the provenance filters.
    """
    if not filters:
        return q, False
    node = {"col": "filter", "op": "in", "v": list(filters)}
    if q is not None:
        return {"and": [q, node]}, False
    if any(legacy.get(k) not in (None, [], ()) for k in _LEGACY_SPECTRA_SELECTION):
        return None, True
    return node, False


#: The numpy type of a Postgres one; any other is text, as Postgres writes it.
_SQL_DTYPES = {
    "smallint": "int64", "integer": "int64", "bigint": "int64",
    "real": "float64", "double precision": "float64", "numeric": "float64", "boolean": "bool",
}


def _sql_table(result: dict) -> Table:
    """The answer of ``POST /sql`` as a table. NULL is masked; an array or a
    JSON value stays a Python one. A name that repeats (``SELECT o.*, s.*``)
    gets a number."""
    table = Table(meta={"truncated": bool(result.get("truncated"))})
    rows = result["rows"]
    for i, column in enumerate(result["columns"]):
        name, n = column["name"], 1
        while name in table.colnames:
            n += 1
            name = f"{column['name']}_{n}"
        values = [row[i] for row in rows]
        dtype = _SQL_DTYPES.get(column["type"], "str")
        if column["type"].endswith("[]") or column["type"] in ("json", "jsonb"):
            data = np.empty(len(values), dtype=object)
            data[:] = values
            table[name] = Column(data)
            continue
        null = [v is None for v in values]
        convert, blank = {"str": (str, ""), "int64": (int, 0), "bool": (bool, False)}.get(dtype, (float, np.nan))
        data = np.array([blank if v is None else convert(v) for v in values], dtype=dtype)
        table[name] = MaskedColumn(data, mask=null) if any(null) else Column(data)
    return table


#: Rows per request of ``query_exposures``: about 2 kB each, and an answer holds 32 MB.
_EXPOSURE_PAGE = 5000


def _sql_literal(value: str) -> str:
    """A string as a SQL constant."""
    return "'" + str(value).replace("'", "''") + "'"


class Campfire:
    """CAMPFIRE Python API Client.

    Query and download NIRSpec spectroscopic data from the CAMPFIRE archive.
    Objects and spectra are the two primary query surfaces: ``query_objects``
    returns one row per sky position (with inspection state and aggregate
    properties) and ``query_spectra`` returns one row per spectrum (for
    download-level metadata).

    ``Campfire()`` reads the live catalog, or the newest data release for an
    account that reads the releases. When locally synced data is available
    (from ``campfire sync``), queries are served from the local SQLite database
    for speed. Otherwise a live client falls back to the remote API. Name the
    release in work you publish (``dr=``): the newest one changes.

    Authentication uses stored credentials from ``campfire login``.

    Parameters
    ----------
    base_url : str, optional
        Base URL for the API. Defaults to ``$CAMPFIRE_API_URL`` or the
        production CAMPFIRE server.
    data_dir : str or Path, optional
        Root data directory (contains ``products/`` and ``meta/``). Defaults
        to ``$CAMPFIRE_ROOT`` or ``~/campfire``.
    auto_refresh : bool, optional
        If True (default), automatically refresh OAuth tokens on expiry.
    dr : str, optional
        A data-release tag (``"DR2026.1"``). The client then reads that
        release's local store under ``<data_dir>/dr/<tag>/`` (pulled with
        ``campfire pull spec --dr``) and nothing else: no credentials are needed,
        and anything only the live service answers (a remote query, ``sync``,
        ``download``, cutouts) raises :class:`~campfire.DRModeError` instead
        of silently falling back. Tables carry ``meta["channel"] == "dr"`` and
        ``meta["release"]``; ``query_lines`` drops stale fits by default.
        When you have pulled the release's proprietary data to this machine
        (signed in, with access to programs that were proprietary when the
        release was frozen), it is read beside the public release; every row
        then says which it is from (``release_part``: ``public`` or
        ``proprietary``).
    public_only : bool, optional
        With ``dr``: read the public release only, even when proprietary data
        you have pulled is on this machine.

    Examples
    --------
    >>> from campfire import Campfire
    >>> cf = Campfire()
    >>> objects = cf.query_objects(programs=['ember-uds'], redshift_range=(2, 4))
    >>> spectra = cf.query_spectra(gratings=['PRISM'])
    """

    DEFAULT_BASE_URL = "https://campfire-jwst.org/api/v1"
    # class defaults so a client built without __init__ (tests) is a live one
    _dr: Optional[str] = None
    _by_default: bool = False   # the release was chosen for the account, not asked for
    _public_only: bool = False
    _release: Optional[dict] = None

    def __init__(
        self,
        base_url: Optional[str] = None,
        data_dir: Optional[Union[str, Path]] = None,
        auto_refresh: bool = True,
        dr: Optional[str] = None,
        public_only: bool = False,
    ):
        self._dr: Optional[str] = dr or None
        self._wcs_tables: dict = {}  # wcs_lookup_tables rows fetched so far, by table_id
        self._public_only = bool(public_only)
        self._release: Optional[dict] = None
        if self._dr:
            # a release is read offline: no session, no credentials, no live route
            self._api_session = None
            self._api = _NoRemote(self._dr)
            from .api.session import resolve_base_url
            self.base_url = resolve_base_url(base_url)
        else:
            self._api_session = APISession(base_url=base_url, auto_refresh=auto_refresh)
            self._api = APIClient(self._api_session)
            self.base_url = self._api_session.base_url

        from .config import resolve_data_dir
        self._data_dir = Path(data_dir).expanduser() if data_dir else resolve_data_dir()
        self._local = None
        self._products_dir: Optional[Path] = None
        self._meta_dir: Optional[Path] = None
        self._local_logged = False
        self._api_download_count = 0

        if self._dr:
            self._open_release()
        else:
            self._open_local_catalog(data_dir)

    def _open_release(self) -> None:
        """Open the release store under ``<data_dir>/dr/<tag>/`` or fail closed.
        A store built by another client is rebuilt from the kept bundle first,
        offline (``dr_store.open_store``)."""
        from .dr_store import bundle_path, open_store, read_release_json, release_dir
        from .exceptions import DRLoadError

        root = release_dir(self._data_dir, self._dr)
        db_path = root / "meta" / "campfire.db"
        if not db_path.exists() and not bundle_path(root, self._dr).exists():
            raise DRModeError(
                f"release {self._dr} is not on this machine ({db_path} is missing); "
                f"run `campfire pull spec --dr {self._dr}` first."
            )
        try:
            self._local = open_store(root, public_only=self._public_only)
        except DRLoadError as exc:
            raise DRModeError(str(exc)) from exc
        self._products_dir = root / "products"
        self._meta_dir = root / "meta"
        self._release = read_release_json(root) or {"tag": self._dr}

    def _open_newest_release(self) -> bool:
        """Read the newest data release instead of the live catalog, when that
        is what the account reads (``reads_live`` of ``/auth/whoami``; a server
        without it serves the live catalog to every account). With no
        connection, the newest release on this machine. The release on this
        machine is read until ``sync`` fetches a newer one. False for a client
        that reads the live catalog."""
        from .dr_store import newest_pulled, pulled_releases

        pulled = newest_pulled(self._data_dir)
        latest = None
        try:
            me = self._api.whoami()
        except requests.RequestException:
            if pulled is None:
                return False
        except (CampfireError, ValueError):
            return False       # the first query says what is wrong
        else:
            if me.get("reads_live") is not False:
                return False
            latest = (me.get("latest_dr") or {}).get("tag")
            if any(r["tag"] == latest for r in pulled_releases(self._data_dir)):
                pulled = latest    # one published after it may have been withdrawn
        if pulled is None and latest is None:
            raise DRModeError("No data release is published yet.")
        self._read_release(pulled or latest, pulled=pulled is not None)
        note = f"Reading data release {self._dr}."
        if pulled is None:
            note += " Its catalog is not on this machine yet: run cf.sync() or `campfire sync`."
        elif latest and latest != pulled:
            note += f" The newest is {latest}: cf.sync() or `campfire sync` fetches it."
        print(note, file=sys.stderr)
        return True

    def _read_release(self, tag: str, pulled: bool = True) -> None:
        """Make this ``Campfire()`` read *tag*."""
        if self._local is not None:
            self._local.close()
            self._local = None
        self._dr, self._by_default = tag, True
        self._release = {"tag": tag}
        self._api = _NoRemote(tag, api=APIClient(self._api_session), pulled=pulled)
        if pulled:
            self._open_release()

    def _open_local_catalog(self, data_dir: Optional[Union[str, Path]]) -> None:
        """Open the local SQLite catalog. Without one, an account that reads
        the data releases gets the newest (``_open_newest_release``), and
        anyone else a warning.

        Without a local catalog, queries fall back to the remote API and
        ``get_object`` returns no embedded spectra — a common source of
        confusion when ``$CAMPFIRE_ROOT`` points somewhere stale (e.g.
        a path that exists on another machine but not this one).
        """
        resolved = self._data_dir
        if data_dir:
            source = f"data_dir={str(data_dir)!r}"
        else:
            env = os.environ.get("CAMPFIRE_ROOT")
            source = f"$CAMPFIRE_ROOT={env!r}" if env else f"default {resolved}"

        db_path = resolved / "meta" / "campfire.db"
        reason: Optional[str] = None

        if not db_path.exists():
            reason = f"no campfire.db at {db_path} (from {source})"
        else:
            from .db.store import LocalStore, SchemaMismatchError
            try:
                self._local = LocalStore(db_path)
            except SchemaMismatchError as exc:
                reason = (
                    f"local catalog at {db_path} has schema v{exc.found_version}, "
                    f"client expects v{exc.expected_version} — "
                    f"run `campfire sync` to rebuild"
                )
            else:
                if self._local.has_catalog():
                    self._products_dir = resolved / "products"
                    self._meta_dir = resolved / "meta"
                else:
                    # a first sync that did not finish: its empty tables are not the catalog
                    self._local.close()
                    self._local = None
                    reason = f"the catalog at {db_path} was never synced"

        if self._local is None and not self._open_newest_release():
            warnings.warn(
                f"No local CAMPFIRE catalog ({reason}); "
                f"falling back to remote API. Some methods (e.g. "
                f"`get_object().spectra`) return less data over the API. "
                f"Run `campfire sync` to enable local-first queries.",
                stacklevel=3,
            )

    def _log_local_use(self) -> None:
        if self._local_logged or self._local is None:
            return
        self._local_logged = True
        last = self._local.get_last_synced_at()
        if last:
            from datetime import datetime, timezone
            try:
                synced = datetime.fromisoformat(last.replace("Z", "+00:00"))
                delta = datetime.now(timezone.utc) - synced
                if delta.days > 0:
                    ago = f"{delta.days}d ago"
                elif delta.seconds > 3600:
                    ago = f"{delta.seconds // 3600}h ago"
                else:
                    ago = f"{delta.seconds // 60}m ago"
                logger.info(f"Using local catalog (last synced {ago})")
            except (ValueError, TypeError):
                logger.info("Using local catalog")
        else:
            logger.info("Using local catalog")

    @property
    def is_local(self) -> bool:
        return self._local is not None

    @property
    def last_synced(self) -> Optional[str]:
        if self._local:
            return self._local.get_last_synced_at()
        return None

    @property
    def dr(self) -> Optional[str]:
        """The data-release tag this client reads, or ``None`` on live."""
        return self._dr

    @property
    def release(self) -> Optional[dict]:
        """The release's record (tag, state, DOI, counts, frozen_at, the files
        loaded; ``release.json`` of the local store), or ``None`` on live."""
        return dict(self._release) if self._release else None

    def _not_in_release(self, what: str) -> None:
        """Refuse what a release does not have. Imaging is a live product
        (cutouts are rendered from the live mosaics, never frozen), and the
        cutout cache under the data root is shared with live clients: a
        release client refuses before reading it."""
        if self._dr:
            raise DRModeError(f"Data release {self._dr} has no {what}.")

    def _refuse_live_filters(self, filters: dict) -> None:
        """A release carries no photometry and no tags, so a release client
        refuses to filter on them instead of answering as if no object had any."""
        if filters.get("has_photometry") is not None:
            self._not_in_release("photometry")
        if filters.get("tags"):
            self._not_in_release("tags")

    def cite(self, programs: Optional[Iterable[str]] = None) -> str:
        """The citation sentence for the release this client reads (design
        §4.5): the DOI, plus the proprietary programs among *programs*
        (default: every program held in the release) described with the
        pipeline versions they were reduced with. On live there is nothing to
        cite yet: generate a provenance file (``campfire provenance``)."""
        from .cite import LIVE_SENTENCE, cite_sentence, versions_from_store

        if not self._dr:
            return LIVE_SENTENCE
        from .cite import with_part
        release = self._release or {"tag": self._dr}
        store = self._local
        if store is not None and hasattr(store, "part_programs") and store.part_programs():
            # the proprietary rows are named on their own line, never cited through the DOI
            release = with_part(release, store)
        versions_of = (lambda progs: versions_from_store(store, progs)) if store is not None else None
        return cite_sentence(release, programs, versions_of=versions_of)

    def _stamp(self, table: Table) -> Table:
        """Every table says which channel answered it."""
        if self._dr:
            table.meta["channel"] = "dr"
            table.meta["release"] = self._dr
        else:
            table.meta["channel"] = "live"
        return table

    # -------------------------------------------------------------------------
    # Sync / download
    # -------------------------------------------------------------------------
    def sync(self, show_progress: bool = False, full: bool = False,
             use_snapshot: bool = True) -> dict:
        """Sync the objects + spectra catalog from the server.

        A full sync starts from the server's nightly catalog snapshot when it
        offers one; ``use_snapshot=False`` pages every row instead.

        For an account that reads the data releases, this fetches the catalog
        of the newest one and reads it from then on.
        """
        from .catalog_model import check_catalog_model
        from .sync import fetch_server_version, sync_metadata

        if self._by_default:
            return self._sync_release()
        if self._dr:
            raise DRModeError(
                f"a release is frozen: nothing to sync. `campfire pull spec --dr {self._dr}` "
                f"refreshes its local store."
            )
        if self._meta_dir is None:
            from .config import ensure_data_dir
            ensure_data_dir(self._data_dir)
            self._products_dir = self._data_dir / "products"
            self._meta_dir = self._data_dir / "meta"

        # the server's model is checked before a mirror of another schema is
        # rebuilt: a server this client cannot sync from leaves the mirror as it is
        server_version = fetch_server_version(self._api)
        check_catalog_model((server_version or {}).get("catalog_model"))

        if self._local is None:
            from .db.store import LocalStore
            # a mirror of another schema is rebuilt, keeping the record of
            # downloaded and pushed files; the sync below is then a full one
            self._local = LocalStore.open_or_rebuild(self._meta_dir / "campfire.db")

        return sync_metadata(
            self._api, self._local, self._meta_dir,
            show_progress=show_progress, full=full, use_snapshot=use_snapshot,
            server_version=server_version,
        )

    def _sync_release(self) -> dict:
        """``sync`` of a ``Campfire()`` that reads a release: the newest one."""
        from .dr_store import load_release

        me = APIClient(self._api_session).whoami()
        tag = (me.get("latest_dr") or {}).get("tag") or self._dr
        report = load_release(self._api_session, tag, data_dir=self._data_dir, proprietary=not self._public_only)
        if tag != self._dr:
            print(f"Reading data release {tag}.", file=sys.stderr)
        self._read_release(tag)
        return {"release": tag, "stale_count": 0,
                **{k: report.counts.get(k, 0) for k in ("observations", "objects", "spectra")}}

    def download(
        self,
        observations: Optional[List[str]] = None,
        programs: Optional[List[str]] = None,
        fields: Optional[List[str]] = None,
        gratings: Optional[List[str]] = None,
        stale_only: bool = False,
        max_workers: int = 4,
        show_progress: bool = True,
        force: bool = False,
    ) -> dict:
        """Download FITS files for matching spectra (final products).

        ``stale_only`` replaces the downloaded files the server has updated
        since. Files changed on this machine are kept, and counted in the
        returned ``kept``; ``force=True`` replaces them too and moves yours to
        ``.superseded/``.
        """
        from .api.session import create_download_session
        from .sync import download_objects
        from .db.store import FINAL_PRODUCT_TYPES

        if self._dr:
            raise DRModeError(
                f"the bytes of a release are pulled with `campfire pull spec --dr {self._dr}` "
                f"(verified against the release manifest), not downloaded here."
            )
        if self._local is None:
            raise ValidationError("No local catalog. Run cf.sync() first.")

        target_obs = set()

        if stale_only:
            pending = self._local.get_pending_objects(
                product_types=list(FINAL_PRODUCT_TYPES), stale_only=True)
            target_obs = {f["observation"] for rows in pending.values() for f in rows if f.get("observation")}
            if not target_obs:
                return {"downloaded": 0, "failed": 0, "bytes": 0, "kept": 0, "message": "All files up to date"}
        else:
            if observations:
                target_obs.update(observations)
            if programs:
                for prog in programs:
                    spectra = self._local.query_spectra(programs=[prog], limit=999999)
                    target_obs.update(s["observation"] for s in spectra if s.get("observation"))
            if fields:
                for fld in fields:
                    spectra = self._local.query_spectra(fields=[fld], limit=999999)
                    target_obs.update(s["observation"] for s in spectra if s.get("observation"))

            if not target_obs:
                raise ValidationError(
                    "Specify at least one of: observations, programs, fields, or stale_only=True"
                )

        # files changed, removed or added since the last sync
        self._local.verify_local_objects(
            self._products_dir, product_types=list(FINAL_PRODUCT_TYPES), observations=sorted(target_obs))

        dl_session = create_download_session(max_workers)
        self._api_session._ensure_valid_token()
        stats = download_objects(
            self._api,
            sorted(target_obs),
            list(FINAL_PRODUCT_TYPES),
            self._local,
            self._products_dir,
            max_workers=max_workers,
            download_session=dl_session,
            gratings=gratings,
            stale_only=stale_only,
            force=force,
        )
        return {
            "downloaded": stats.get("downloaded", 0),
            "failed": stats.get("failed", 0),
            "bytes": stats.get("download_bytes", 0),
            "kept": stats.get("kept", 0),
        }

    # -------------------------------------------------------------------------
    # Helpers
    # -------------------------------------------------------------------------
    @staticmethod
    def _normalize_quality(redshift_quality):
        if not redshift_quality:
            return redshift_quality
        return [
            int(RedshiftQuality(q)) if isinstance(q, str) else q
            for q in redshift_quality
        ]

    # -------------------------------------------------------------------------
    # Objects
    # -------------------------------------------------------------------------
    def query_objects(
        self,
        fields: Optional[List[str]] = None,
        programs: Optional[List[Union[int, str]]] = None,
        gratings: Optional[List[str]] = None,
        observations: Optional[List[str]] = None,
        redshift_range: Optional[Tuple[float, float]] = None,
        redshift_quality: Optional[List[Union[int, str]]] = None,
        max_snr_range: Optional[Tuple[float, float]] = None,
        do_not_use: Optional[bool] = None,
        tags: Optional[List[str]] = None,
        inspected_only: Optional[bool] = None,
        staleness: Optional[bool] = None,
        has_photometry: Optional[bool] = None,
        search: Optional[str] = None,
        cone_search: Optional[Tuple[float, float, float]] = None,
        limit: Optional[int] = None,
        offset: int = 0,
        sort: str = "object_name",
        sort_dir: str = "asc",
        remote: bool = False,
        cursor: Optional[str] = None,
        q: Optional[dict] = None,
    ) -> Table:
        """Query objects (cross-program grouped sky positions).

        ``do_not_use=True`` keeps objects with a spectrum marked do-not-use,
        ``False`` those with a spectrum that is not marked.

        Remote results are one page of at most ``limit`` rows. The returned
        table's ``meta["pagination"]`` carries ``total`` and ``next_cursor``;
        pass ``cursor=next_cursor`` (same filters and sort) for the following
        page, or use :meth:`iter_objects` to stream everything. ``offset`` is
        the deprecated positional form. Local (synced) queries ignore both and
        return every matching row.

        ``q`` is a predicate tree (Catalog Read Model phase 3), e.g.
        ``{"and": [{"col": "redshift", "op": "gt", "v": 4.9}, {"exists": "lines",
        "where": [{"col": "line", "op": "eq", "v": "CIII1908"}, {"col": "snr",
        "op": "gte", "v": 5}]}]}``. It selects the rows in place of the filter
        arguments and is evaluated by the server, so it always queries remotely.
        """
        self._refuse_live_filters({"has_photometry": has_photometry, "tags": tags})
        if fields:
            fields = [f.lower() for f in fields]
        if gratings:
            gratings = [g.upper() for g in gratings]
        if observations:
            observations = [o.lower() for o in observations]
        redshift_quality = self._normalize_quality(redshift_quality)

        # a predicate tree (q) is evaluated by the server, so it forces the remote path
        use_local = self._local is not None and not remote and q is None

        pagination: dict = {}
        if use_local:
            self._log_local_use()
            objects = self._local.query_objects(
                fields=fields,
                programs=[str(p) for p in programs] if programs else None,
                gratings=gratings,
                observations=observations,
                redshift_range=redshift_range,
                redshift_quality=redshift_quality,
                max_snr_range=max_snr_range,
                do_not_use=do_not_use,
                tags=tags,
                inspected_only=inspected_only,
                staleness=staleness,
                has_photometry=has_photometry,
                search=search,
                cone_search=cone_search,
                sort=sort,
                sort_dir=sort_dir,
                limit=limit,
                offset=offset,
            )
        else:
            remote_limit = limit if limit is not None else 1000
            objects, pagination = self._api.query_objects(
                programs=programs,
                fields=fields,
                gratings=gratings,
                observations=observations,
                redshift_range=redshift_range,
                redshift_quality=redshift_quality,
                max_snr_range=max_snr_range,
                do_not_use=do_not_use,
                tags=tags,
                inspected_only=inspected_only,
                has_photometry=has_photometry,
                search=search,
                cone_search=cone_search,
                limit=remote_limit,
                offset=offset,
                cursor=cursor,
                q=q,
                sort=sort,
                sort_dir=sort_dir,
            )

        if not use_local and pagination:
            total = pagination.get("total", 0)
            if total > len(objects) and pagination.get("next_cursor"):
                warnings.warn(
                    f"Query returned {len(objects)} of {total} matching objects. "
                    f"Use iter_objects() to stream all, pass "
                    f"cursor=table.meta['pagination']['next_cursor'] for the next page, "
                    f"or sync the catalog locally with cf.sync() for unlimited queries.",
                    stacklevel=2,
                )

        table = Table() if len(objects) == 0 else Table(rows=objects)
        if pagination:
            table.meta["pagination"] = pagination
        return self._stamp(table)

    def iter_objects(self, **filters) -> Iterator[dict]:
        """Iterate over all matching objects with automatic pagination."""
        remote = filters.pop("remote", False)
        # a predicate tree (q) is evaluated by the server, so it forces the remote path
        use_local = self._local is not None and not remote and filters.get("q") is None

        self._refuse_live_filters(filters)
        if use_local:
            self._log_local_use()
            if filters.get("redshift_quality"):
                filters["redshift_quality"] = self._normalize_quality(filters["redshift_quality"])
            filters.setdefault("limit", 999999)
            yield from self._local.query_objects(**filters)
            return

        yield from self._api.iter_objects(**filters)

    def get_object(self, object_name: str) -> Optional[Object]:
        """Return a single :class:`Object` (with spectra + photometry) by its name.

        Returns ``None`` if no object matches. The returned object's
        :attr:`Object.spectra` have ``.open()`` wired to this client for
        lazy FITS loading.
        """
        if self._local is not None:
            raw = self._local.get_object(object_name)
            if raw:
                return self._build_object(raw)
            if self._dr:
                return None
        # Remote fallback: search on the name (no spectra embedded, no photometry)
        objects, _ = self._api.query_objects(search=object_name, limit=1)
        for raw in objects:
            if raw.get("object_name") == object_name:
                return self._build_object(raw)
        return None

    def _build_object(self, raw: dict) -> Object:
        """Construct an :class:`Object` from a store dict, wiring opener + photometry."""
        photometry_record = None
        if self._local is not None:
            object_name = raw.get("object_name")
            if object_name:
                photometry_record = self._local.get_photometry_for_object(object_name)
        return Object.from_dict(
            raw,
            opener=self.open_spectrum,
            photometry_record=photometry_record,
        )

    # -------------------------------------------------------------------------
    # Spectra
    # -------------------------------------------------------------------------
    def query_spectra(
        self,
        fields: Optional[List[str]] = None,
        programs: Optional[List[Union[int, str]]] = None,
        gratings: Optional[List[str]] = None,
        observations: Optional[List[str]] = None,
        redshift_range: Optional[Tuple[float, float]] = None,
        redshift_quality: Optional[List[Union[int, str]]] = None,
        max_snr_range: Optional[Tuple[float, float]] = None,
        do_not_use: Optional[bool] = None,
        crds_context: Optional[Union[str, List[str]]] = None,
        cfpipe_version: Optional[Union[str, List[str]]] = None,
        reduced_after: Optional[str] = None,
        tags: Optional[List[str]] = None,
        inspected_only: Optional[bool] = None,
        has_photometry: Optional[bool] = None,
        search: Optional[str] = None,
        cone_search: Optional[Tuple[float, float, float]] = None,
        limit: Optional[int] = None,
        offset: int = 0,
        sort: str = "spectrum_name",
        sort_dir: str = "asc",
        remote: bool = False,
        cursor: Optional[str] = None,
        q: Optional[dict] = None,
        filters: Optional[Union[str, List[str]]] = None,
    ) -> Table:
        """Query spectra (flat, one row per spectrum) with object-level filters.

        ``filters`` narrows to NIRSpec filters (``"F070LP"``, ``"F100LP"``,
        ``"CLEAR"``, ...), the half of the disperser setup ``gratings`` does
        not name: G140M pairs with both F070LP and F100LP. Remotely it is
        evaluated by the server alone or with ``q``; combined with the other
        selection arguments it filters the returned page, like the
        provenance filters (:meth:`iter_spectra` stays exact).

        Inspection state (``redshift_range``, ``redshift_quality``,
        ``inspected_only``) is resolved through the parent object.

        ``do_not_use=False`` leaves out the spectra an inspector marked
        do-not-use (not to be used for measurements, whatever the redshift
        quality); ``True`` returns those alone.

        Remote results are one page; ``meta["pagination"]["next_cursor"]`` on
        the returned table feeds ``cursor=`` for the next page (see
        :meth:`query_objects`), or use :meth:`iter_spectra`.

        Provenance filters carve a calibration-homogeneous subsample without
        opening any FITS: ``crds_context`` and ``cfpipe_version`` accept a
        string or list of strings; ``reduced_after`` is an ISO-8601 string
        keeping only spectra reduced on or after it. These are evaluated in SQL
        against a synced local catalog (``cf.sync()``); on a remote query they
        filter the returned page client-side, so sync locally to filter the
        full catalog.
        """
        self._refuse_live_filters({"has_photometry": has_photometry, "tags": tags})
        if isinstance(crds_context, str):
            crds_context = [crds_context]
        if isinstance(cfpipe_version, str):
            cfpipe_version = [cfpipe_version]
        if fields:
            fields = [f.lower() for f in fields]
        if gratings:
            gratings = [g.upper() for g in gratings]
        filters = _normalize_nirspec_filters(filters)
        if observations:
            observations = [o.lower() for o in observations]
        redshift_quality = self._normalize_quality(redshift_quality)

        # a predicate tree (q) is evaluated by the server, so it forces the remote path
        use_local = self._local is not None and not remote and q is None

        pagination: dict = {}
        if use_local:
            self._log_local_use()
            spectra = self._local.query_spectra(
                fields=fields,
                programs=[str(p) for p in programs] if programs else None,
                gratings=gratings,
                observations=observations,
                redshift_range=redshift_range,
                redshift_quality=redshift_quality,
                max_snr_range=max_snr_range,
                do_not_use=do_not_use,
                filters=filters,
                crds_context=crds_context,
                cfpipe_version=cfpipe_version,
                reduced_after=reduced_after,
                tags=tags,
                inspected_only=inspected_only,
                has_photometry=has_photometry,
                search=search,
                cone_search=cone_search,
                sort=sort,
                sort_dir=sort_dir,
                limit=limit,
                offset=offset,
            )
        else:
            remote_limit = limit if limit is not None else 1000
            q, filter_client_side = _plan_filter(q, filters, {
                "programs": programs, "fields": fields, "gratings": gratings,
                "observations": observations, "redshift_range": redshift_range,
                "redshift_quality": redshift_quality, "max_snr_range": max_snr_range,
                "do_not_use": do_not_use, "tags": tags, "inspected_only": inspected_only,
                "has_photometry": has_photometry, "cone_search": cone_search,
            })
            spectra, pagination = self._api.query_spectra(
                programs=programs,
                fields=fields,
                gratings=gratings,
                observations=observations,
                redshift_range=redshift_range,
                redshift_quality=redshift_quality,
                max_snr_range=max_snr_range,
                do_not_use=do_not_use,
                tags=tags,
                inspected_only=inspected_only,
                has_photometry=has_photometry,
                search=search,
                cone_search=cone_search,
                limit=remote_limit,
                offset=offset,
                cursor=cursor,
                q=q,
                sort=sort,
                sort_dir=sort_dir,
            )
            # Provenance filters aren't server-side on the remote feed; apply
            # them to the returned page so the kwargs behave consistently.
            if crds_context or cfpipe_version or reduced_after:
                spectra = [
                    s for s in spectra
                    if (not crds_context or s.get("crds_context") in crds_context)
                    and (not cfpipe_version or s.get("cfpipe_version") in cfpipe_version)
                    and (not reduced_after or (s.get("reduced_at") or "") >= reduced_after)
                ]
            if filter_client_side:
                spectra = [s for s in spectra if (s.get("filter") or "").upper() in filters]

        if not use_local and pagination:
            total = pagination.get("total", 0)
            if total > len(spectra) and pagination.get("next_cursor"):
                warnings.warn(
                    f"Query returned {len(spectra)} of {total} matching spectra. "
                    f"Use iter_spectra() to stream all, pass "
                    f"cursor=table.meta['pagination']['next_cursor'] for the next page, "
                    f"or sync the catalog locally with cf.sync() for unlimited queries.",
                    stacklevel=2,
                )

        table = Table() if len(spectra) == 0 else Table(rows=spectra)
        if pagination:
            table.meta["pagination"] = pagination
        return self._stamp(table)

    def iter_spectra(self, **filters) -> Iterator[dict]:
        """Iterate over all matching spectra with automatic pagination."""
        remote = filters.pop("remote", False)
        nirspec_filters = _normalize_nirspec_filters(filters.pop("filters", None))
        # a predicate tree (q) is evaluated by the server, so it forces the remote path
        use_local = self._local is not None and not remote and filters.get("q") is None

        self._refuse_live_filters(filters)
        if use_local:
            self._log_local_use()
            if filters.get("redshift_quality"):
                filters["redshift_quality"] = self._normalize_quality(filters["redshift_quality"])
            filters.setdefault("limit", 999999)
            yield from self._local.query_spectra(filters=nirspec_filters, **filters)
            return

        q, filter_client_side = _plan_filter(filters.get("q"), nirspec_filters, filters)
        if q is not None:
            filters["q"] = q
        if not filter_client_side:
            yield from self._api.iter_spectra(**filters)
            return
        for row in self._api.iter_spectra(**filters):
            if (row.get("filter") or "").upper() in nirspec_filters:
                yield row

    def query_lines(
        self,
        observations: Optional[List[str]] = None,
        gratings: Optional[List[str]] = None,
        programs: Optional[List[Union[int, str]]] = None,
        target_names: Optional[List[str]] = None,
        object_names: Optional[List[str]] = None,
        min_quality: Optional[int] = None,
        exclude_stale: Optional[bool] = None,
        wide: bool = True,
    ) -> Table:
        """Query the emission-line catalog (local catalog only; run ``sync()`` first).

        One row per spectrum, measured at the inspected redshift by the
        pipeline's line fitter.

        Parameters
        ----------
        observations, gratings, programs, target_names, object_names : list, optional
            Filters. ``object_names`` are the names of the objects the
            redshift came from (``fit_object_name``).
        min_quality : int, optional
            Keep fits whose inspected quality is at least this (2 tentative,
            3 probable, 4 secure). The pipeline default already fits only >= 3.
        exclude_stale : bool, optional
            Drop fits whose inspected redshift or spectrum has changed since
            the fit (``stale_redshift`` / ``stale_spectrum``). Default ``False``
            on live, ``True`` on a release (``Campfire(dr=...)``): a release's
            stale flags are frozen with it, so a stale fit there is one the
            release itself calls superseded.
        wide : bool
            ``True`` (default): one column per line and quantity
            (``f_Halpha``, ``e_Halpha``, ``ew_Halpha``, ``ewe_Halpha``,
            ``flag_Halpha``, ...) exactly like ``meta/lines.csv``; fluxes in
            erg/s/cm2, equivalent widths rest-frame Angstrom, flags per
            :class:`campfire.flags.LineFlags`. ``False``: the per-line
            records stay nested in a ``lines`` column of dicts.

        Returns
        -------
        astropy.table.Table
        """
        from .db.export import line_columns_for, pivot_line_fit
        from .db.store import LINE_FIT_EXPORT_COLUMNS

        if self._local is None:
            raise ValidationError(
                "The emission-line catalog is served from the local catalog. "
                "Run cf.sync() (or `campfire sync`) first."
            )
        if exclude_stale is None:
            exclude_stale = bool(self._dr)
        if gratings:
            gratings = [g.upper() for g in gratings]
        records = self._local.query_line_fits(
            observations=observations,
            gratings=gratings,
            programs=[str(p) for p in programs] if programs else None,
            target_names=target_names,
            object_names=object_names,
            min_quality=min_quality,
            exclude_stale=exclude_stale,
        )
        # a release read with proprietary data says which each fit is from
        part = ["release_part"] if records and "release_part" in records[0] else []
        if wide:
            names = line_columns_for(records)
            rows = [{**pivot_line_fit(r, names), **{c: r.get(c) for c in part}} for r in records]
            columns = list(rows[0].keys()) if rows else list(LINE_FIT_EXPORT_COLUMNS)
        else:
            columns = list(LINE_FIT_EXPORT_COLUMNS) + part + ["lines"]
            rows = [{c: r.get(c) for c in columns} for r in records]
        table = Table(rows=rows, names=columns) if rows else Table(names=columns)
        table.meta["n_spectra"] = len(rows)
        return self._stamp(table)

    def sql(self, query: str) -> Table:
        """Run one ``SELECT`` on the server and return its rows.

        It reads what your account can read; the tables are listed under
        "SQL" in the documentation. A query may take 30 s and return 50,000
        rows: ``table.meta["truncated"]`` says that more matched. NULL is
        masked.

        Examples
        --------
        >>> cf.sql("SELECT object_name, redshift FROM objects WHERE redshift > 9")
        """
        if not isinstance(query, str) or not query.strip():
            raise ValidationError("query must be a SELECT statement")
        result = self._api.sql(query)
        table = _sql_table(result)
        if table.meta["truncated"]:
            warnings.warn(f"The query matched more rows than the {len(table)} returned.", stacklevel=2)
        catalog = result.get("catalog")
        table.meta["channel"] = "live" if catalog == "live" else "dr"
        if catalog and catalog != "live":
            table.meta["release"] = catalog
        return table

    def query_exposures(
        self,
        ra: Optional[float] = None,
        dec: Optional[float] = None,
        radius: float = 0.0,
        *,
        fields: Optional[Union[str, Sequence[str]]] = None,
        filters: Optional[Union[str, Sequence[str]]] = None,
        instruments: Optional[Union[str, Sequence[str]]] = None,
        include_excluded: bool = False,
    ) -> Table:
        """The calibrated imaging exposures that cover a position, or all of a
        field or filter, with their WCS.

        Parameters
        ----------
        ra, dec : float, optional
            A position in degrees (ICRS). Without one, every exposure of the
            other arguments is returned.
        radius : float
            Also return exposures that come within this many arcseconds of the
            position. 0 (the default) returns those whose image contains it.
        fields, filters, instruments : str or list of str, optional
            Only these, e.g. ``"uds"``, ``"f444w"``, ``"nircam"``.
        include_excluded : bool
            Also return the exposures that are left out of the mosaics.

        Returns
        -------
        Table
            One row per exposure, in the order of ``instrument``, ``field``,
            ``filter``, ``exposure``. The columns are those of the SQL table
            ``exposures``. An exposure without a recorded WCS has none of the
            WCS columns and is never found by position.

        Examples
        --------
        >>> t = cf.query_exposures(34.5, -5.2, filters="f444w")
        >>> wcs = cf.exposure_wcs(t[0])
        >>> x, y = wcs.all_world2pix(34.5, -5.2, 0)
        """
        self._not_in_release("list of imaging exposures")
        if (ra is None) != (dec is None):
            raise ValidationError("give both ra and dec, or neither")
        where = []
        if ra is not None:
            ra, dec, radius = float(ra), float(dec), float(radius)
            if not (np.isfinite(ra) and -90 <= dec <= 90 and 0 <= radius <= 3600):
                raise ValidationError("ra and dec are in degrees, and radius is 0 to 3600 arcseconds")
            where.append(f"footprint_distance(footprint, {ra!r}, {dec!r}) <= {radius / 3600!r}")
        elif radius:
            raise ValidationError("radius needs a position (ra, dec)")
        for column, values in (("field", fields), ("filter", filters), ("instrument", instruments)):
            if values is None:
                continue
            values = [values] if isinstance(values, str) else list(values)
            if not values:
                raise ValidationError(f"{column}s is an empty list")
            where.append(f"{column} IN ({', '.join(_sql_literal(str(v).lower()) for v in values)})")
        if not where:
            raise ValidationError("give a position, a field, a filter, or an instrument")
        if not include_excluded:
            where.append("excluded IS NOT TRUE")

        # In pages: a whole field can be more than one answer may hold.
        key = ("instrument", "field", "filter", "exposure")
        result, after = None, []
        while True:
            page = self._api.sql(f"SELECT * FROM exposures WHERE {' AND '.join(where + after)} "
                                 f"ORDER BY {', '.join(key)} LIMIT {_EXPOSURE_PAGE}")
            if result is None:
                result = page
            else:
                result["rows"].extend(page["rows"])
            if len(page["rows"]) < _EXPOSURE_PAGE:
                break
            names = [c["name"] for c in page["columns"]]
            last = [_sql_literal(page["rows"][-1][names.index(k)]) for k in key]
            after = [f"({', '.join(key)}) > ({', '.join(last)})"]
        table = _sql_table(result)
        table.meta["channel"] = "live"
        return table

    def exposure_wcs(self, row):
        """The ``astropy.wcs.WCS`` of a row of :meth:`query_exposures`, or of
        a ``mosaic_inputs`` table (SQL, or a release's), with its distortion.
        Pixels count from 0 when asked for with origin 0, as
        for any astropy WCS."""
        from .exposure_wcs import table_ids, to_wcs

        missing = [t for t in table_ids(row) if t not in self._wcs_tables]
        if missing:
            self._not_in_release("distortion tables for these exposures")
            found = self._api.sql("SELECT * FROM wcs_lookup_tables WHERE table_id IN "
                                  f"({', '.join(map(_sql_literal, missing))})")
            names = [c["name"] for c in found["columns"]]
            for values in found["rows"]:
                table = dict(zip(names, values))
                self._wcs_tables[table["table_id"]] = table
        return to_wcs(row, self._wcs_tables)

    def get_spectrum(self, spectrum_name: str) -> Optional[dict]:
        """Return a single spectrum row by its name."""
        if self._local is not None:
            row = self._local.get_spectrum(spectrum_name)
            if row:
                return row
            if self._dr:
                return None
        # Remote fallback: query by search on the name
        rows, _ = self._api.query_spectra(search=spectrum_name, limit=1)
        for row in rows:
            if row.get("spectrum_name") == spectrum_name:
                return row
        return None

    # -------------------------------------------------------------------------
    # Metadata
    # -------------------------------------------------------------------------
    def get_metadata(self) -> dict:
        """The catalog's metadata (programs, fields, gratings, observations);
        on a release, its record plus what the local store holds."""
        if self._dr and self._local is not None:
            meta = self.release or {}
            meta.update({
                "programs": [{"program_slug": p} for p in self._local.get_distinct_values("program_slug")],
                "fields": self._local.get_distinct_values("field"),
                "gratings": self._local.get_distinct_values("grating"),
                "observations": self._local.get_distinct_values("observation"),
            })
            return meta
        return self._api.get_metadata()

    def get_programs(self) -> Table:
        metadata = self.get_metadata()
        programs = metadata.get("programs", [])
        if len(programs) == 0:
            return self._stamp(Table())
        return self._stamp(Table(rows=programs))

    def get_fields(self) -> List[str]:
        return self.get_metadata().get("fields", [])

    def get_gratings(self) -> List[str]:
        return self.get_metadata().get("gratings", [])

    def get_observations(self) -> List[str]:
        return self.get_metadata().get("observations", [])

    def get_tags(self) -> Table:
        if self._local is not None:
            rows = self._local.get_tags()
        else:
            rows = self._api.fetch_tags()
        if not rows:
            return self._stamp(Table())
        return self._stamp(Table(rows=rows))

    def create_tag(self, name: str, *, slug: Optional[str] = None,
                   description: Optional[str] = None, visibility: str = "private") -> dict:
        """Create a tag. Objects are added with :meth:`tag_objects`.

        Parameters
        ----------
        name : str
            The tag's name, 2 to 100 characters.
        slug : str, optional
            The unique short name every other call takes: lowercase letters,
            numbers, hyphens and at most one slash. By default
            ``yourusername/name``, with a number appended if you have used it.
        description : str, optional
        visibility : str
            ``"private"`` (the default), ``"public_read"`` (everyone sees it)
            or ``"public_edit"`` (everyone may also tag objects with it).

        Returns
        -------
        dict
            The new tag: ``id``, ``slug``, ``name``, ``description``,
            ``visibility``, ... Its color, icon and shares are set in the
            portal.
        """
        self._refuse_release_tag_edit()
        if not isinstance(name, str) or not name.strip():
            raise ValidationError("name must be the new tag's name")
        tag = self._api.create_tag(name.strip(), slug=slug, description=description,
                                   visibility=visibility)
        self._mirror_tag_edit(tag["slug"], "save_tag", tag)
        return tag

    def edit_tag(self, tag: str, *, name: Optional[str] = None,
                 description: Optional[str] = None, visibility: Optional[str] = None) -> dict:
        """Change the name, description or visibility of one of your own tags,
        and return the tag. What is not given stays as it is; ``description=""``
        clears it. The slug, color, icon and shares are edited in the portal."""
        self._refuse_release_tag_edit()
        tag = self._tag_slug(tag)
        changes = {key: value for key, value in
                   (("name", name), ("description", description), ("visibility", visibility))
                   if value is not None}
        if not changes:
            raise ValidationError("Nothing to change: give a name, description or visibility")
        edited = self._api.edit_tag(tag, **changes)
        self._mirror_tag_edit(tag, "save_tag", edited)
        return edited

    def delete_tag(self, tag: str, *, force: bool = False) -> int:
        """Delete one of your own tags and return how many objects it held.

        A tag that still holds objects is refused unless ``force=True``. The
        objects stay; the list of which ones were tagged is deleted with the
        tag, for everyone who sees it, and cannot be brought back.
        """
        self._refuse_release_tag_edit()
        tag = self._tag_slug(tag)
        n = self._api.delete_tag(tag, force=force)
        self._mirror_tag_edit(tag, "delete_tag", tag)
        return n

    def tag_objects(self, tag: str, objects) -> dict:
        """Add objects to one of your own tags.

        Parameters
        ----------
        tag : str
            The tag's slug (``cf.get_tags()['slug']``). Only tags you created
            can be edited through the API; shared and community tags are
            edited in the portal.
        objects : str, iterable or Table
            Object names: one name, an iterable of names or :class:`Object`
            instances, or a table with an ``object_name`` column (what
            :meth:`query_objects` returns).

        Returns
        -------
        dict
            ``{"tag", "action", "changed", "unchanged", "conflict",
            "not_found"}``. ``changed`` are the names newly tagged,
            ``unchanged`` the ones that already were, ``not_found`` the names
            that are unknown or outside your access. ``conflict`` are names that
            were *not* tagged because another object at exactly the same
            position already carries the tag (rare). Tagging twice is harmless.
        """
        return self._edit_tag(tag, "add", objects)

    def untag_objects(self, tag: str, objects) -> dict:
        """Remove objects from one of your own tags. Arguments and the result
        are those of :meth:`tag_objects`; ``unchanged`` are the names that did
        not carry the tag."""
        return self._edit_tag(tag, "remove", objects)

    @staticmethod
    def _object_names(objects) -> List[str]:
        """The distinct object names in *objects*, in first-seen order."""
        if isinstance(objects, (str, Object)):
            objects = [objects]
        elif isinstance(objects, Table):
            if "object_name" not in objects.colnames:
                raise ValidationError("The table has no 'object_name' column")
            objects = objects["object_name"]
        names: List[str] = []
        seen = set()
        for item in objects:
            name = item.object_name if isinstance(item, Object) else item
            if not isinstance(name, str) or not name:
                raise ValidationError(f"Not an object name: {name!r}")
            name = str(name)  # numpy.str_ from a table column
            if name not in seen:
                seen.add(name)
                names.append(name)
        return names

    def _refuse_release_tag_edit(self) -> None:
        self._not_in_release("tags")

    @staticmethod
    def _tag_slug(tag) -> str:
        if not isinstance(tag, str) or not tag.strip():
            raise ValidationError("tag must be a tag slug")
        return tag.strip()

    def _mirror_tag_edit(self, tag: str, method: str, *args, **kwargs) -> None:
        """Repeat an edit the server accepted on the local store. The server
        holds it either way: a mirror that cannot take it now (another process
        is syncing) catches up at the next sync."""
        if self._local is None:
            return
        try:
            getattr(self._local, method)(*args, **kwargs)
        except Exception as exc:  # sqlite3.Error, mostly "database is locked"
            logger.warning(
                "Tag %r was edited on the server, but the local catalog was not updated (%s); "
                "run cf.sync() to pick it up.", tag, exc,
            )

    def _edit_tag(self, tag: str, action: str, objects) -> dict:
        self._refuse_release_tag_edit()
        tag = self._tag_slug(tag)
        names = self._object_names(objects)
        result = {"tag": tag, "action": action, "changed": [], "unchanged": [],
                  "conflict": [], "not_found": []}
        if not names:
            return result

        from .api.client import TAG_EDIT_BATCH

        for start in range(0, len(names), TAG_EDIT_BATCH):
            answer = self._api.edit_tag_members(tag, action, names[start:start + TAG_EDIT_BATCH])
            changed = list(answer.get("changed") or [])
            unchanged = list(answer.get("unchanged") or [])
            result["changed"].extend(changed)
            result["unchanged"].extend(unchanged)
            result["conflict"].extend(answer.get("conflict") or [])
            result["not_found"].extend(answer.get("not_found") or [])
            # Only changed + unchanged are memberships on the server.
            self._mirror_tag_edit(tag, "apply_tag_edit", tag, action, changed + unchanged,
                                  n_changed=len(changed))
        return result

    # -------------------------------------------------------------------------
    # Spectrum data (for plotting)
    # -------------------------------------------------------------------------
    def get_spectrum_data(self, spectrum_name: str) -> dict:
        """Fetch spectrum JSON data for plotting, by the spectrum's name."""
        return self._api.get_spectrum_data(spectrum_name)

    def get_redshift_fit_data(self, spectrum_name: str) -> dict:
        """Fetch redshift fitting results, by the spectrum's name."""
        return self._api.get_redshift_fit_data(spectrum_name)

    # -------------------------------------------------------------------------
    # Spectrum FITS access
    # -------------------------------------------------------------------------
    def open_spectrum(self, spectrum_name: str) -> SpectrumData:
        """Open a spectrum (identified by its name) as a SpectrumData.

        Looks up ``fits_path`` in the local store first, then the API if
        not synced. Downloaded files are cached in the managed data
        directory (when available) so subsequent calls are instant.
        """
        spec_info = self._resolve_spectrum_info(spectrum_name)
        fits_path = spec_info["fits_path"]
        grating = spec_info.get("grating", "")

        # Try local first
        if self._local and self._products_dir:
            from .config import products_relpath
            local_path = self._local.find_local_path(spectrum_name)
            if local_path is None and not self._dr:
                # a file the catalog has no record of (a reduction made here)
                # is opened too, never downloaded over
                local_path = products_relpath(fits_path)
            if local_path:
                full_path = self._products_dir / local_path
                if full_path.exists():
                    self._api_download_count = 0
                    return SpectrumData.from_fits(
                        str(full_path), spectrum_name=spectrum_name, grating=grating,
                    )

        if self._dr:
            raise DRModeError(
                f"spectrum {spectrum_name} of release {self._dr} is not on this machine; "
                f"run `campfire pull spec --dr {self._dr}` with its --obs."
            )

        self._api_download_count += 1
        if self._api_download_count == 3:
            import warnings
            warnings.warn(
                "Downloading spectra one at a time from the API. "
                "For bulk access, use cf.download() first, then open_spectrum() "
                "will read from local files.",
                stacklevel=2,
            )

        signed_url = self._api.get_signed_url(fits_path)
        filename = Path(fits_path).name

        if self._local and self._products_dir:
            from .config import products_relpath
            # Land the file where the pipeline writes and deploy reads it, via the
            # shared layout contract (products/nirspec/<obs>/…), not products/<obs>/.
            dest = self._products_dir / products_relpath(fits_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
        else:
            import tempfile
            dest = Path(tempfile.mkdtemp(prefix="campfire_")) / filename

        tmp_dest = dest.with_suffix(".tmp")
        sha256 = hashlib.sha256()
        file_size = 0

        try:
            with requests.get(signed_url, stream=True) as r:
                r.raise_for_status()
                tmp_dest.parent.mkdir(parents=True, exist_ok=True)
                with open(tmp_dest, "wb") as f:
                    for chunk in r.iter_content(chunk_size=65536):
                        f.write(chunk)
                        sha256.update(chunk)
                        file_size += len(chunk)
            tmp_dest.rename(dest)
        except requests.RequestException as e:
            tmp_dest.unlink(missing_ok=True)
            raise DownloadError(f"Failed to download spectrum: {e}")

        if self._local and self._products_dir:
            from .config import products_relpath
            local_rel_path = products_relpath(fits_path)
            st = dest.stat()
            # fits_path is the storage key for the final product, so record local
            # state directly on its storage_objects mirror row.
            self._local.mark_object_synced(
                storage_key=fits_path,
                local_path=local_rel_path,
                local_file_hash=f"sha256:{sha256.hexdigest()}",
                local_file_size=st.st_size,
                local_file_mtime=st.st_mtime,
            )

        return SpectrumData.from_fits(
            str(dest), spectrum_name=spectrum_name, grating=grating,
        )

    def _resolve_spectrum_info(self, spectrum_name: str) -> dict:
        """Resolve fits_path + observation + grating for a spectrum name."""
        if self._local is not None:
            row = self._local.get_spectrum(spectrum_name)
            if row:
                return row
            if self._dr:
                raise NotFoundError(f"Spectrum not found in data release {self._dr}: {spectrum_name}")

        rows, _ = self._api.query_spectra(search=spectrum_name, limit=5)
        for row in rows:
            if row.get("spectrum_name") == spectrum_name:
                return row

        raise NotFoundError(f"Spectrum not found: {spectrum_name}")

    # -------------------------------------------------------------------------
    # Imaging (cutouts + shutters)
    # -------------------------------------------------------------------------
    def get_cutout(
        self,
        object_name: str,
        size: Optional[int] = None,
        fov: float = 5.0,
        cache: bool = True,
    ) -> Path:
        """Download a cutout PNG for an object (by its name).

        Returns the path to the cached PNG file.
        """
        fov_str = format(fov, "g")
        size_tag = f"_s{size}" if size is not None else ""
        filename = f"{object_name}_fov{fov_str}{size_tag}.png"

        from .config import resolve_data_dir
        self._not_in_release("cutouts or shutter maps")
        cutouts = resolve_data_dir() / "cutouts"

        dest = _safe_cache_path(cutouts, filename, object_name)
        if cache and dest.exists():
            return dest

        png_data = self._api.get_cutout(object_name, size=size, fov=fov)

        cutouts.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".tmp")
        try:
            tmp.write_bytes(png_data)
            tmp.rename(dest)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

        return dest

    def get_fits_cutout(
        self,
        field: str,
        ra: float,
        dec: float,
        fov: float = 10.0,
        bands: Optional[List[str]] = None,
        scale: Optional[float] = None,
        cache: bool = True,
    ):
        """Download a science FITS cutout from a field's FitsGL tile pyramid.

        A direct crop of the tiles at the requested (default native) pyramid
        level — no resampling, no stretch. The returned ``HDUList`` has one
        float32 IMAGE extension per band (``EXTNAME`` = band, e.g.
        ``hdul['F444W']``), each carrying the pyramid level's WCS. Pixels are
        the display pyramid's RICE-quantized values (~0.03%
        photometry-faithful; flagged in the FITS headers).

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
        cache : bool, optional
            Reuse a previously downloaded file when present (default True).

        Returns
        -------
        astropy.io.fits.HDUList
            Opened from the cached file (memory-mapped).

        Examples
        --------
        >>> cf = Campfire()
        >>> hdul = cf.get_fits_cutout('cosmos', ra=150.1, dec=2.2, fov=6)
        >>> data, header = hdul['F444W'].data, hdul['F444W'].header
        """
        from astropy.io import fits

        band_tag = f"_{'-'.join(bands)}" if bands else ""
        scale_tag = f"_s{format(scale, 'g')}" if scale is not None else ""
        # repr() is the shortest lossless float text — rounded keys (e.g. .5f)
        # would silently alias nearby centres (~a native pixel at 1e-5 deg)
        # to the same cached cutout.
        filename = (
            f"{field}_{ra!r}_{dec!r}_fov{format(fov, 'g')}{band_tag}{scale_tag}.fits"
        )

        from .config import resolve_data_dir
        self._not_in_release("cutouts or shutter maps")
        cutouts = resolve_data_dir() / "cutouts"

        dest = _safe_cache_path(cutouts, filename, field)
        if cache and dest.exists():
            return fits.open(dest)

        fits_data = self._api.get_fits_cutout(
            field, ra, dec, fov=fov, bands=bands, scale=scale,
        )

        cutouts.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".tmp")
        try:
            tmp.write_bytes(fits_data)
            tmp.rename(dest)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

        return fits.open(dest)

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
        cache: bool = True,
    ) -> Path:
        """Download a multi-band cutout figure PNG (one labeled panel per band).

        Rendered server-side from the field's FitsGL pyramid with the same
        transfer functions as the web map; per-panel percentile stretch.
        Returns the path to the cached PNG.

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
        cache : bool, optional
            Reuse a previously downloaded file when present (default True).
        """
        band_tag = f"_{'-'.join(bands)}" if bands else ""
        cols_tag = f"_c{cols}" if cols is not None else ""
        if rgb is True:
            rgb_tag = "_rgb"
        elif isinstance(rgb, str):
            rgb_tag = f"_rgb-{rgb.replace(':', '-').replace(',', '-')}"
        elif rgb:
            rgb_tag = f"_rgb-{'-'.join(rgb)}"
        else:
            rgb_tag = ""
        scale_tag = f"_{scaling}"
        if scaling == "snr" and snr_range is not None:
            scale_tag += f"{format(snr_range[0], 'g')}_{format(snr_range[1], 'g')}"
        if rgb_tag and rgb_stretch:
            rgb_tag += f"-{rgb_stretch}"
        shutter_tag = "_shutters" if shutters else ""
        # repr() keys: lossless coordinates, no near-centre cache aliasing.
        filename = (
            f"{field}_{ra!r}_{dec!r}_fov{format(fov, 'g')}{band_tag}{rgb_tag}"
            f"_p{size}{cols_tag}_{stretch}{scale_tag}_{colormap}{shutter_tag}.png"
        )

        from .config import resolve_data_dir
        self._not_in_release("cutouts or shutter maps")
        cutouts = resolve_data_dir() / "cutouts"

        dest = _safe_cache_path(cutouts, filename, field)
        if cache and dest.exists():
            return dest

        png_data = self._api.get_cutout_figure(
            field, ra, dec, fov=fov, bands=bands, size=size, cols=cols,
            stretch=stretch, colormap=colormap, scaling=scaling, snr_range=snr_range,
            rgb=rgb, rgb_stretch=rgb_stretch, shutters=shutters,
        )

        cutouts.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".tmp")
        try:
            tmp.write_bytes(png_data)
            tmp.rename(dest)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

        return dest

    def get_shutters(
        self,
        object_name: str,
        fov: float = 5.0,
        cache: bool = True,
    ) -> dict:
        """Get shutter geometry near an object (by its name). Each shutter
        names the target it was opened for (``target_name``)."""
        import json
        from .config import resolve_data_dir

        fov_str = format(fov, "g")
        filename = f"{object_name}_fov{fov_str}_shutters.json"
        self._not_in_release("cutouts or shutter maps")
        cutouts = resolve_data_dir() / "cutouts"
        dest = _safe_cache_path(cutouts, filename, object_name)

        if cache and dest.exists():
            return json.loads(dest.read_text())

        result = self._api.get_shutters(object_name=object_name, radius=fov)

        if cache:
            cutouts.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(".tmp")
            try:
                tmp.write_text(json.dumps(result))
                tmp.rename(dest)
            except Exception:
                tmp.unlink(missing_ok=True)
                raise

        return result

    def get_shutters_region(
        self,
        object_name: str,
        fov: float = 5.0,
        output: Optional[Union[str, Path]] = None,
        cache: bool = True,
    ) -> Path:
        """Download nearby shutter geometry as a DS9 region (.reg) file.

        Member-spectrum slitlets are coloured green and labelled with their
        target name (``{observation}_{source_id}``); other nearby shutters
        are grey. Stuck-closed shutters are drawn red dashed.

        Parameters
        ----------
        object_name : str
            The object's name.
        fov : float, optional
            Search radius in arcseconds (default 5).
        output : str or Path, optional
            Destination path. Defaults to the cutout cache directory.
        cache : bool, optional
            Reuse a cached .reg file if present (default True).

        Returns
        -------
        Path
            Path to the written .reg file.
        """
        from .config import resolve_data_dir
        from .imaging import shutters_to_ds9_region

        fov_str = format(fov, "g")
        filename = f"{object_name}_fov{fov_str}_shutters.reg"

        self._not_in_release("cutouts or shutter maps")
        if output is not None:
            dest = Path(output)
        else:
            cutouts = resolve_data_dir() / "cutouts"
            dest = _safe_cache_path(cutouts, filename, object_name)

        if cache and dest.exists():
            return dest

        shutter_data = self.get_shutters(object_name, fov=fov, cache=cache)
        region_text = shutters_to_ds9_region(
            shutter_data, object_name=object_name,
            target_names=self._member_target_names(object_name),
        )

        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".tmp")
        try:
            tmp.write_text(region_text)
            tmp.rename(dest)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

        return dest

    def _member_target_names(self, object_name: str) -> List[str]:
        """The names of the object's member targets (what a shutter names),
        from the local catalog, else the API; empty when unknown."""
        if self._local is not None:
            raw = self._local.get_object(object_name)
            if raw:
                return list(raw.get("member_target_names") or [])
        try:
            objects, _ = self._api.query_objects(search=object_name, limit=1)
        except Exception:  # noqa: BLE001 - the highlight is a courtesy
            return []
        for raw in objects:
            if raw.get("object_name") == object_name:
                return [m.get("target_name") for m in raw.get("member_targets") or [] if m.get("target_name")]
        return []

    def plot_cutout(
        self,
        object_name: str,
        fov: float = 5.0,
        size: Optional[int] = None,
        shutters: Union[bool, str] = True,
        ax=None,
        **kwargs,
    ):
        """Plot a cutout image of an object (by its name) with optional
        vector shutter overlay; the shutters of its member targets are
        highlighted (``shutters="target"`` draws only those)."""
        from .imaging import plot_cutout

        path = self.get_cutout(object_name, size=size, fov=fov)

        shutter_data = None
        targets = None
        if shutters and shutters is not False:
            result = self.get_shutters(object_name, fov=fov)
            targets = set(self._member_target_names(object_name))
            if shutters == "target":
                result = {
                    **result,
                    "shutters": [
                        s for s in result["shutters"]
                        if s.get("target_name") in targets
                    ],
                }
            shutter_data = result

        return plot_cutout(
            path,
            shutters=shutter_data,
            target_names=targets,
            fov=fov,
            ax=ax,
            **kwargs,
        )
