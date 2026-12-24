"""SQLite-based local store for CAMPFIRE metadata and sync state.

The database (``$CAMPFIRE_ROOT/meta/campfire.db``) mirrors the catalog streams
of ``/api/v1/sync/*`` and records which files are on this machine and which
this machine pushed (``storage_objects``).

Six tables are the catalog model's (``campfire.model``, catalog surface):
``objects``, ``spectra``, ``line_fits``, ``lines``, ``catalog_matches`` and
``photometry``. Their columns are the model's, in the model's order and with
its types (:data:`MIRROR_ONLY` adds the mirror's own bookkeeping, and
:data:`NOT_SYNCED` leaves out the model columns no sync stream carries). List
columns hold JSON text (``model.sqlite_value`` / ``model.sqlite_read``). The
wire rows stay nested: a line-fit row carries its lines as ``{line: record}``,
a cross-match its bands as ``photometry.bands``; the upserts flatten them into
``lines`` and long ``photometry`` with ``model.shape`` / ``model.project`` and
replace a fit's lines, or a match's bands, as a set.

Every row carries its keys as the catalog does: ``<thing>_id`` is the integer
key and ``<thing>_name`` the text name. ``object_id`` on spectra, lines,
cross-matches and photometry is read from the wire row when it carries one,
else resolved here through ``objects.object_name``
(:meth:`LocalStore.resolve_object_ids`). ``storage_objects`` and the tag
tables are hand-written and keyed on names (``spectrum_name``,
``object_name``).

A database of another schema version (or another catalog model version) is
not opened (:class:`SchemaMismatchError`). :func:`rebuild_store` rebuilds it,
carrying across what only this machine knows (``storage_objects``' ``local_*``
and ``pushed_*`` bookkeeping); the sync cursors start over, so the next sync is
a full one.

Several processes may use one database, on several hosts when it is on a network
drive (#575):

- It is never in WAL mode, which works on one host only. One that an older
  client left in WAL mode is converted when it is opened.
- It is opened read-only, which can never damage it.
- Everything written goes through :meth:`LocalStore.writing`: one transaction,
  on a second connection, under the lock of :mod:`campfire.db.lock`.
"""

import functools
import math
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

from campfire import model as _model
from campfire.db.lock import write_lock
from campfire.exceptions import IndexBusy
from campfire.modality import client_product_types


# Schema version — bump when tables change. A database at another version is
# rebuilt by `rebuild_store` (storage bookkeeping carried, the catalog re-synced).
#   v6 (epic #210): storage_objects is now the single download/availability
#   layer. The spectra table holds science metadata only; file keys, hashes, and
#   local-download bookkeeping moved to the storage_objects mirror.
#   v7: storage_objects.filter — per-filter NIRCam scope column (mirrors the
#   server registry), so `campfire pull im --filters` scopes without key parsing.
#   v8 (storage unification): storage_objects.sci_dq_hash mirrors the server's
#   science-only NIRCam identity, and the pushed_* columns carry the PUSH-side
#   bookkeeping (`campfire push` / deploy dedup) — the mirror now serves both
#   transfer directions.
SCHEMA_VERSION = 15  # 15: storage_objects.synced_hash; 14: the six catalog tables from campfire.model (<thing>_id integer keys, <thing>_name names; lines and long photometry tables; lists as JSON); 13: spectra.filter (#683); 12: line_fits / catalog_matches table names; 11: objects.needs_review; 10: spectra.science_hash; 9: line_fits

#: ``_meta`` key holding the catalog model version the six model tables were built from.
MODEL_VERSION_META = "mirror_model_version"

#: How long SQLite waits for another process on this host to finish a commit.
BUSY_TIMEOUT_MS = 30_000


def _model_version() -> str:
    major, minor = _model.catalog_version()
    return f"{major}.{minor}"


# Product-type classes the client download engine understands. Finals are the
# default download set; --intermediate adds the canonical spectrum-exposures.
# Both are layout-mirrored (have a local relpath), so the same engine places
# them. Widen these tuples as more product types become client-fetchable.
#
# Both are read from the product vocabulary (campfire.modality), so an
# instrument added there is mirrored and fetchable with no edit here: today
# ("nirspec_spec", "nircam_mosaic", "miri_mosaic") are the finals. The mosaics
# of every imaging instrument are finals; what a mosaic was built from (its
# manifest, the alignment catalog) is pulled with it but is an intermediate,
# so the catalog sync never mirrors it. When a kind joins the finals, an
# existing local index walks it once in full on its next sync
# (sync._newly_mirrored_types); the server's snapshot builder keeps the same
# list (web/app/api/cron/sync-snapshot/route.ts).
FINAL_PRODUCT_TYPES = client_product_types(final=True)
INTERMEDIATE_PRODUCT_TYPES = client_product_types(final=False)
DOWNLOADABLE_PRODUCT_TYPES = FINAL_PRODUCT_TYPES + INTERMEDIATE_PRODUCT_TYPES

#: ``_meta`` key holding the catalog sync's storage-walk cursor
#: (:meth:`LocalStore.get_storage_sync_cursor`).
STORAGE_SYNC_CURSOR_META = "storage_sync_cursor"


# ---------------------------------------------------------------------------
# The six catalog-model tables
# ---------------------------------------------------------------------------

#: The mirrored model tables, in the order they are created.
MODEL_TABLES = ("objects", "spectra", "line_fits", "lines", "catalog_matches", "photometry")

#: Model columns that no sync stream carries, left out of the mirror table
#: (with the reason). The streams are the RPCs behind /api/v1/sync/*:
#: get_objects_for_sync, get_spectra_for_sync, get_line_fits_for_sync (lines
#: through lines_jsonb_of) and get_photometry_for_sync (bands through
#: bands_jsonb_of).
NOT_SYNCED: Dict[str, Dict[str, str]] = {
    "objects": {
        "observations": "not on /sync/objects; a query by observation goes through the spectra",
        "filters": "not on /sync/objects",
        "redshift_source": "not on /sync/objects",
        "redshift_auto_spectrum_id": "not on /sync/objects",
        "reviewed_spectrum_ids": "not on /sync/objects",
    },
    "spectra": {
        "chi2_min": "not on /sync/spectra",
        "confidence": "not on /sync/spectra",
    },
    "line_fits": {
        "spectrum_science_hash": "not on /sync/lines (stale_spectrum is computed from it on the server)",
    },
    "lines": {},
    "catalog_matches": {
        "programs": "not on /sync/photometry (the object's programs are on objects)",
        "ra": "not on /sync/photometry",
        "dec": "not on /sync/photometry",
    },
    "photometry": {},
}

#: The mirror's own columns beside the model's, ``(name, model type)``: what
#: the sync rows carry and the client reads that is not a model column, and
#: the sync bookkeeping (``_synced_at``, the purge boundary of a full sync).
MIRROR_ONLY: Dict[str, List[Tuple[str, str]]] = {
    "objects": [
        ("member_target_names", "list<string>"),  # search; the tag of a member target
        ("last_data_change_at", "timestamp"),
        ("needs_review", "bool"),                 # the server's badge flag (`staleness=True`)
        ("version", "int64"),                     # provenance files record it
        ("is_active", "bool"),
        ("created_at", "timestamp"),
        ("updated_at", "timestamp"),              # the objects stream's cursor
        ("_synced_at", "timestamp"),
    ],
    "spectra": [
        ("created_at", "timestamp"),
        ("updated_at", "timestamp"),              # the spectra stream's cursor
        ("_synced_at", "timestamp"),
    ],
    "line_fits": [
        ("field", "string"),                      # lines.csv / query_lines carry it
        ("current_object_name", "string"),        # the spectrum's object now (lines.object_id)
        ("object_version", "int64"),
        ("created_at", "timestamp"),
        ("updated_at", "timestamp"),              # the line-fit stream's cursor
        ("_synced_at", "timestamp"),
    ],
    "lines": [],
    "catalog_matches": [
        ("object_name", "string"),                # the wire's object key (object_id is resolved from it)
        ("created_at", "timestamp"),
        ("updated_at", "timestamp"),              # the photometry stream's cursor
        ("_synced_at", "timestamp"),
    ],
    "photometry": [
        ("wav", "float64"),                       # Photometry.wavelength, the band order
        ("wav_min", "float64"),
        ("wav_max", "float64"),
    ],
}

#: Values a missing (or null) wire value takes, as the upserts always did.
_FILL: Dict[str, dict] = {
    "objects": {"is_active": True, "needs_review": False, "has_photometry": False,
                "n_targets": 0, "n_spectra": 0, "redshift_quality": 0},
    "spectra": {"dq_flags": 0},
    "line_fits": {"stale_redshift": False, "stale_spectrum": False},
    "catalog_matches": {"has_pz": False},
}

#: Text names that are unique in their table beside the integer key.
_UNIQUE_NAME = {"objects": "object_name", "spectra": "spectrum_name"}

#: Secondary indexes of the model tables.
_INDEXES = {
    "objects": ["field", "redshift", "redshift_quality", "is_active"],
    "spectra": ["target_name", "object_id", "object_name", "observation", "grating", "filter",
                "crds_context", "cfpipe_version"],
    "line_fits": ["target_name", "observation", "fit_object_name"],
    "lines": ["object_id"],
    "catalog_matches": ["object_id", "object_name"],
    "photometry": ["object_id"],
}


def table_columns(table: str) -> List[Tuple[str, str]]:
    """The columns of mirror table *table*, ``(name, model type)``: the model's
    catalog columns in order (less :data:`NOT_SYNCED`), then :data:`MIRROR_ONLY`."""
    skip = NOT_SYNCED[table]
    cols = [(c.name, c.type) for c in _model.columns(table, _model.CATALOG) if c.name not in skip]
    return cols + list(MIRROR_ONLY[table])


def _model_table_ddl(table: str) -> str:
    key = _model.key(table)
    lines = []
    for name, type_ in table_columns(table):
        decl = f"    {name} {_model.sqlite_type(type_)}"
        if key == [name] and type_ == "int64":
            decl += " PRIMARY KEY"
        elif _UNIQUE_NAME.get(table) == name:
            decl += " UNIQUE NOT NULL"
        lines.append(decl)
    if len(key) > 1:
        lines.append(f"    PRIMARY KEY ({', '.join(key)})")
    sql = f"CREATE TABLE IF NOT EXISTS {table} (\n" + ",\n".join(lines) + "\n);\n"
    for col in _INDEXES.get(table, []):
        sql += f"CREATE INDEX IF NOT EXISTS idx_{table}_{col} ON {table}({col});\n"
    return sql


# Export column sets (meta/*.csv and the query_lines table).
OBJECT_EXPORT_COLUMNS = [
    "object_id", "object_name", "field", "ra", "dec",
    "redshift", "redshift_auto", "redshift_inspected", "redshift_quality",
    "n_targets", "n_spectra",
    "programs", "gratings", "member_target_names",
    "max_snr", "max_exposure_time",
    "has_photometry", "photo_z", "photo_z_err_lo", "photo_z_err_hi",
    "last_inspected_at", "last_inspected_by",
    "last_data_change_at", "needs_review",
]

# The provenance block (cfpipe_version, crds_context, cal_version, date_obs,
# reduced_at) is carried verbatim from the FITS primary header through the
# catalog so a flux value can be traced to its exact pipeline version + CRDS
# context without opening FITS.
SPECTRA_EXPORT_COLUMNS = [
    "spectrum_id", "spectrum_name", "target_name", "object_id", "object_name",
    "grating", "filter", "fits_path",
    "file_hash", "science_hash", "file_size", "signal_to_noise", "exposure_time",
    "cfpipe_version", "crds_context", "cal_version", "date_obs", "reduced_at",
    "redshift_auto", "dq_flags",
    "program_slug", "observation", "field", "local_path",
]

LINE_FIT_EXPORT_COLUMNS = [
    "spectrum_name", "target_name", "fit_object_name", "grating", "observation", "program_slug", "field",
    "z_used", "z_source", "z_quality", "z_fit", "z_fit_err", "dv", "dv_err",
    "sigma_v", "sigma_v_err", "kin_source", "n_lines", "n_detected", "n_broad",
    "chi2", "dof", "fit_version", "cfpipe_version", "stale_redshift", "stale_spectrum",
    "fitted_at",
]

PHOTOMETRY_EXPORT_COLUMNS = [
    "object_id", "object_name", "field", "catalog_name", "catalog_id",
    "match_distance_arcsec",
    "photo_z", "photo_z_err_lo", "photo_z_err_hi",
]

#: The fields of one line in a fit's ``{line: record}`` map (``query_line_fits``).
_LINE_RECORD_SKIP = {"spectrum_id", "spectrum_name", "fit_object_name", "object_id", "line"}

#: The fields of one band in a match's ``bands`` (``get_photometry_for_object``).
_BAND_SKIP = {"match_id", "object_id"}


_HAND_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS _meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

-- storage_objects: local mirror of the server registry (epic #210). The single
-- local↔cloud availability layer for every product type and BOTH transfer
-- directions. Server columns mirror /api/v1/sync/storage (content_hash is the
-- server's authoritative whole-file hash; sci_dq_hash the science-only NIRCam
-- identity). The local_* columns track what's materialized on disk (pull side).
-- synced_hash is the content_hash this machine's copy last had in common with
-- the archive (its last download or push): the base that tells a file the
-- server moved from one changed here (campfire.storage.pull_plan). A copy whose
-- file changed since it was recorded has local_path but no local_file_hash
-- until something reads it. synced_at is when the copy was last known by its
-- bytes to be the archive's (downloaded, pushed or read); NULL on a copy taken
-- for the archive's by its size alone.
-- The pushed_* columns track what this machine last confirmed in the cloud
-- (push side: pushed_identity is the content identity — sci_dq for NIRCam
-- exposures, whole-file otherwise — at last successful push, pushed_mtime/size
-- the file stat at that moment, giving the rsync-style skip-without-rehashing
-- fast path). Both families are preserved across metadata refreshes, and
-- across a rebuild of the database (rebuild_store).
CREATE TABLE IF NOT EXISTS storage_objects (
    storage_key TEXT PRIMARY KEY,
    id INTEGER,
    backend TEXT,
    bucket TEXT,
    content_hash TEXT,
    sci_dq_hash TEXT,
    size_bytes INTEGER,
    content_type TEXT,
    product_type TEXT,
    instrument TEXT,
    status TEXT,
    observation TEXT,
    field TEXT,
    filter TEXT,
    spectrum_name TEXT,
    exposure_ref TEXT,
    deployment_id INTEGER,
    cfpipe_version TEXT,
    created_at TEXT,
    updated_at TEXT,
    local_path TEXT,
    local_file_hash TEXT,
    local_file_mtime REAL,
    local_file_size INTEGER,
    synced_hash TEXT,
    synced_at TEXT,
    pushed_identity TEXT,
    pushed_mtime REAL,
    pushed_size INTEGER,
    pushed_at TEXT,
    _synced_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_so_observation ON storage_objects(observation);
CREATE INDEX IF NOT EXISTS idx_so_product_type ON storage_objects(product_type);
CREATE INDEX IF NOT EXISTS idx_so_spectrum_name ON storage_objects(spectrum_name);
CREATE INDEX IF NOT EXISTS idx_so_obs_product ON storage_objects(observation, product_type);
CREATE INDEX IF NOT EXISTS idx_so_field_filter ON storage_objects(field, filter);

CREATE TABLE IF NOT EXISTS object_lists (
    id INTEGER PRIMARY KEY,
    slug TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    description TEXT,
    visibility TEXT DEFAULT 'private',
    is_system INTEGER DEFAULT 0,
    member_count INTEGER DEFAULT 0,
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS object_list_memberships (
    object_name TEXT NOT NULL,
    list_slug TEXT NOT NULL,
    PRIMARY KEY (object_name, list_slug)
);

CREATE INDEX IF NOT EXISTS idx_olm_list_slug ON object_list_memberships(list_slug);

CREATE TABLE IF NOT EXISTS sync_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    observation TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    files_downloaded INTEGER DEFAULT 0,
    files_skipped INTEGER DEFAULT 0,
    bytes_downloaded INTEGER DEFAULT 0,
    status TEXT DEFAULT 'in_progress'
);
"""


def schema_sql() -> str:
    """The DDL of the whole mirror."""
    return _HAND_SCHEMA_SQL + "\n".join(_model_table_ddl(t) for t in MODEL_TABLES)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _in(values) -> str:
    return ",".join("?" * len(values))


class SchemaMismatchError(Exception):
    """Raised when the on-disk schema version (or the catalog model version the
    tables were built from) doesn't match the code."""

    def __init__(self, db_path: Path, found_version, expected_version):
        self.db_path = db_path
        self.found_version = found_version
        self.expected_version = expected_version
        super().__init__(
            f"Local database schema version {found_version} does not match "
            f"expected version {expected_version}."
        )


def _carried_storage_rows(db_path: Path) -> List[dict]:
    """The ``storage_objects`` rows of an existing database that carry this
    machine's own state (``local_*`` or ``pushed_*``), whatever its schema
    version: read without the version check, a version-13 ``spectrum_id``
    (the spectrum's name there) taken as ``spectrum_name``. A database with
    no such table or columns carries nothing; one that cannot be read (locked,
    I/O error) raises, so a rebuild never replaces it with one that forgot
    this state."""
    if not db_path.exists():
        return []
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(storage_objects)")}
        marks = [f"{c} IS NOT NULL" for c in ("local_path", "pushed_identity") if c in cols]
        if not marks:
            return []
        rows = [dict(r) for r in conn.execute(
            f"SELECT * FROM storage_objects WHERE {' OR '.join(marks)}")]
    finally:
        conn.close()
    for r in rows:
        if "spectrum_name" not in r and "spectrum_id" in r:
            r["spectrum_name"] = r.pop("spectrum_id")
        # before version 15 no base was recorded: a copy on record as the
        # server's bytes has them as its base, any other has none
        if "synced_hash" not in r:
            if r.get("local_file_hash") == r.get("content_hash"):
                r["synced_hash"] = r.get("local_file_hash")
            r["synced_at"] = None       # nor whether its size alone said so
    return rows


def rebuild_store(db_path: Path) -> int:
    """Rebuild the mirror at *db_path* at this client's schema.

    The catalog tables start empty and every sync cursor with them (``_meta``
    is not carried), so the next sync is a full one. What only this machine
    knows is carried across: the ``storage_objects`` rows holding ``local_*``
    (files on disk) or ``pushed_*`` (files this machine pushed) bookkeeping,
    whole, so they keep their state when the full sync's storage walk returns
    their key again, and are purged by it like any row when it does not. The
    new database is built beside the old one and swapped in. Returns the
    number of rows carried."""
    db_path = Path(db_path)
    tmp = db_path.with_name(db_path.name + ".rebuild")
    with write_lock(db_path):
        carried = _carried_storage_rows(db_path)
        tmp.unlink(missing_ok=True)
        remove_side_files(tmp)
        fresh = LocalStore(tmp)
        try:
            cols = [r[1] for r in fresh._conn.execute("PRAGMA table_info(storage_objects)")]
            with fresh.writing():
                for r in carried:
                    names = [c for c in cols if c in r]
                    fresh._conn.execute(
                        f"INSERT OR REPLACE INTO storage_objects ({', '.join(names)}) VALUES ({_in(names)})",
                        [r[c] for c in names],
                    )
        finally:
            fresh.close()
        remove_side_files(db_path)
        os.replace(tmp, db_path)
    return len(carried)


def remove_side_files(db_path: Path) -> None:
    """Delete SQLite's files beside a database about to be replaced or deleted:
    one left behind would be applied to the next database of that name."""
    for suffix in ("-wal", "-shm", "-journal"):
        Path(f"{db_path}{suffix}").unlink(missing_ok=True)


def _open(db_path: Path, mode: str) -> sqlite3.Connection:
    return sqlite3.connect(f"{db_path.absolute().as_uri()}?mode={mode}", uri=True, timeout=0)


def _connect(db_path: Path, *, write: bool) -> sqlite3.Connection:
    conn = _open(db_path, "rwc" if write else "ro")
    if write:
        try:
            # keeps its journal file between transactions: the fastest mode but WAL
            conn.execute("PRAGMA journal_mode=PERSIST")
            conn.execute("PRAGMA journal_size_limit=1000000")
        except sqlite3.OperationalError:
            pass    # in WAL mode and open in another process: the next writer converts it
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    conn.row_factory = sqlite3.Row
    conn.create_function("COS", 1, math.cos)
    conn.create_function("SQRT", 1, math.sqrt)
    conn.create_function("RADIANS", 1, math.radians)
    conn.create_function("POWER", 2, math.pow)
    return conn


def writes(method):
    """A method that writes: runs inside :meth:`LocalStore.writing`."""
    @functools.wraps(method)
    def locked(self, *args, **kwargs):
        with self.writing():
            return method(self, *args, **kwargs)
    return locked


class LocalStore:
    """SQLite database manager for local CAMPFIRE metadata and sync state."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._cols = {t: table_columns(t) for t in MODEL_TABLES}
        self._types = {t: dict(cols) for t, cols in self._cols.items()}
        self._in_write = False
        self._reader: Optional[sqlite3.Connection] = None
        self._writer: Optional[sqlite3.Connection] = None
        self._inode: Optional[int] = None           # of the file they have open
        try:
            if not self._open_as_it_is():
                self._open_locked()
        except BaseException:
            self.close()
            raise

    def _open_as_it_is(self) -> bool:
        """Open the database for reading. False when that takes a writer: there
        is none yet, it is in WAL mode, a writer was killed in the middle of a
        transaction, or (on a drive that does not pass locks on) another host
        is in the middle of one."""
        if not self.db_path.exists():
            return False
        self._open_reader()
        try:
            if self._reader.execute("PRAGMA journal_mode").fetchone()[0] == "wal":
                return False
            self._init_schema()
        except sqlite3.DatabaseError:
            return False
        return True

    def _open_locked(self) -> None:
        self.close()                # an open reader would keep it in WAL mode
        try:
            with self.writing():
                self._init_schema()
        except (OSError, IndexBusy, sqlite3.OperationalError):
            if not self.db_path.exists():
                raise
            self._open_reader()     # not ours to write, or in use: read it as it is
            self._init_schema()

    @property
    def _conn(self) -> Optional[sqlite3.Connection]:
        return self._writer if self._in_write else self._reader

    def _open_reader(self) -> None:
        self._reader = _connect(self.db_path, write=False)
        self._inode = os.stat(self.db_path).st_ino

    @contextmanager
    def writing(self) -> Iterator["LocalStore"]:
        """One write transaction: ``self._conn`` can write inside it, and what
        was written is committed at the end, or not at all if an error leaves
        it. Waits while another process writes
        (:class:`~campfire.exceptions.IndexBusy` when that takes too long).

        Every method that writes opens one itself; open one around several
        calls to commit them together. Keep slow work (reading files, the
        network) outside: other processes wait."""
        if self._in_write:
            yield self
            return
        with write_lock(self.db_path):
            self._refresh()
            self._in_write = True
            try:
                yield self
                self._writer.commit()
            except BaseException:
                self._writer.rollback()
                raise
            finally:
                self._in_write = False
            if self._reader is None:
                self._open_reader()

    def _refresh(self) -> None:
        """Make the writer see what other hosts wrote. Opening the file is what
        makes an NFS client ask the server whether it changed; the connection
        then finds that out for itself. A file that was replaced
        (:func:`rebuild_store`) is opened again."""
        if self._writer is not None:
            _open(self.db_path, "rw").close()
            if os.stat(self.db_path).st_ino != self._inode:
                self.close()
        if self._writer is None:
            self._writer = _connect(self.db_path, write=True)
            inode = os.stat(self.db_path).st_ino
            if self._reader is not None and inode != self._inode:
                self._reader.close()
                self._reader = None
            self._inode = inode

    @classmethod
    def open_or_rebuild(cls, db_path: Path) -> "LocalStore":
        """The mirror at *db_path*; one of another schema is rebuilt first
        (:func:`rebuild_store`)."""
        try:
            return cls(db_path)
        except SchemaMismatchError:
            rebuild_store(db_path)
            return cls(db_path)

    def _has_meta(self) -> bool:
        return self._conn is not None and self._conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='_meta'"
        ).fetchone() is not None

    def _init_schema(self) -> None:
        if not self._has_meta():
            with self.writing():
                if not self._has_meta():        # another process may have just made it
                    self._conn.executescript(schema_sql())
                    self._conn.executemany(
                        "INSERT OR REPLACE INTO _meta (key, value) VALUES (?, ?)",
                        [("schema_version", str(SCHEMA_VERSION)), (MODEL_VERSION_META, _model_version())],
                    )
        version = self._get_schema_version()
        if version != SCHEMA_VERSION:
            raise SchemaMismatchError(self.db_path, version, SCHEMA_VERSION)
        built = self.get_meta(MODEL_VERSION_META)
        if built != _model_version():
            raise SchemaMismatchError(self.db_path, f"{version} (catalog model {built})",
                                      f"{SCHEMA_VERSION} (catalog model {_model_version()})")

    def _get_schema_version(self) -> int:
        try:
            return int(self.get_meta("schema_version") or 0)
        except ValueError:
            return 0

    def get_meta(self, key: str) -> Optional[str]:
        """Read a value from the ``_meta`` key/value table (None if absent)."""
        row = self._conn.execute(
            "SELECT value FROM _meta WHERE key = ?", (key,)
        ).fetchone()
        return row[0] if row else None

    @writes
    def set_meta(self, key: str, value: str) -> None:
        """Upsert a value into the ``_meta`` key/value table."""
        self._conn.execute(
            "INSERT OR REPLACE INTO _meta (key, value) VALUES (?, ?)", (key, str(value))
        )

    # -------------------------------------------------------------------------
    # Model tables: writing and reading rows
    # -------------------------------------------------------------------------
    @writes
    def _write(self, table: str, records: Iterable[dict]) -> int:
        """INSERT OR REPLACE *records* (dicts keyed by column) into *table*,
        each value stored as its column's type stores it."""
        cols = self._cols[table]
        fill = _FILL.get(table, {})
        sql = (f"INSERT OR REPLACE INTO {table} ({', '.join(n for n, _ in cols)}) "
               f"VALUES ({_in(cols)})")
        values = []
        for rec in records:
            row = []
            for name, type_ in cols:
                v = rec.get(name)
                if v is None and name in fill:
                    v = fill[name]
                row.append(_model.sqlite_value(type_, v))
            values.append(row)
        self._conn.executemany(sql, values)
        return len(values)

    def _read(self, table: str, row) -> dict:
        """A row of *table* (or a query over it) as a dict: list columns parsed,
        bool columns as bool, ``_synced_at`` dropped."""
        rec = dict(row)
        rec.pop("_synced_at", None)
        types = self._types[table]
        for k, v in rec.items():
            t = types.get(k)
            if t is not None:
                rec[k] = _model.sqlite_read(t, v)
        return rec

    @staticmethod
    def _records(table: str, wire_rows: List[dict], extra: Optional[Dict[str, object]] = None) -> List[dict]:
        """Wire rows as rows of *table*: the model columns (``model.shape`` then
        ``model.project``), plus the mirror-only columns read off the shaped
        rows, plus *extra* on every row."""
        shaped = _model.shape(table, wire_rows)
        projected = _model.project(table, shaped)
        mirror = [n for n, _ in MIRROR_ONLY[table]]
        out = []
        for s, p in zip(shaped, projected):
            rec = dict(p)
            for n in mirror:
                rec[n] = s.get(n)
            if extra:
                rec.update(extra)
            out.append(rec)
        return out

    @writes
    def resolve_object_ids(self) -> None:
        """Fill ``object_id`` where a row has none from the object's name: on
        spectra (``object_name``), cross-matches (``object_name``), lines (their
        fit's ``current_object_name``, the spectrum's object now) and long
        photometry (their match's). A wire row that carries ``object_id`` keeps
        it. Rows whose object is not mirrored stay empty."""
        for sql in ("""
            UPDATE spectra SET object_id =
                (SELECT o.object_id FROM objects o WHERE o.object_name = spectra.object_name)
             WHERE object_id IS NULL AND object_name IS NOT NULL;
            UPDATE catalog_matches SET object_id =
                (SELECT o.object_id FROM objects o WHERE o.object_name = catalog_matches.object_name)
             WHERE object_id IS NULL AND object_name IS NOT NULL;
            UPDATE lines SET object_id =
                (SELECT o.object_id FROM line_fits f JOIN objects o ON o.object_name = f.current_object_name
                  WHERE f.spectrum_id = lines.spectrum_id)
             WHERE object_id IS NULL;
            UPDATE photometry SET object_id =
                (SELECT m.object_id FROM catalog_matches m WHERE m.match_id = photometry.match_id)
             WHERE object_id IS NULL;
        """).split(";"):
            self._conn.execute(sql)

    # -------------------------------------------------------------------------
    # Objects
    # -------------------------------------------------------------------------
    @writes
    def upsert_objects(self, objects_data: List[dict]) -> int:
        """Insert or update objects from the /sync/objects endpoint.

        INSERT OR REPLACE: reconciliation on the server can rewrite either side
        of the (object_id, object_name) pair without touching the other (a
        sub-arcsec ra/dec shift renames the object but keeps its key), so a
        single ON CONFLICT clause can't catch the crossed case. There are no
        local-only columns on objects, so wholesale replacement is safe. The
        row's ``lists`` become its tag memberships.
        """
        now = _now()
        rows = list(objects_data)
        count = self._write("objects", self._records("objects", rows, {"_synced_at": now}))
        for obj in rows:
            name = obj.get("object_name")
            if not name:
                continue
            self._conn.execute(
                "DELETE FROM object_list_memberships WHERE object_name = ?", (name,))
            lists = obj.get("lists") or []
            if lists:
                self._conn.executemany(
                    "INSERT OR IGNORE INTO object_list_memberships (object_name, list_slug) VALUES (?, ?)",
                    [(name, slug) for slug in lists],
                )
        self.resolve_object_ids()
        return count

    def query_objects(
        self,
        fields: Optional[List[str]] = None,
        programs: Optional[List[str]] = None,
        gratings: Optional[List[str]] = None,
        observations: Optional[List[str]] = None,
        redshift_range: Optional[Tuple[float, float]] = None,
        redshift_quality: Optional[List[int]] = None,
        max_snr_range: Optional[Tuple[float, float]] = None,
        dq_flags: Optional[dict] = None,
        tags: Optional[List[str]] = None,
        inspected_only: Optional[bool] = None,
        staleness: Optional[bool] = None,
        has_photometry: Optional[bool] = None,
        search: Optional[str] = None,
        cone_search: Optional[Tuple[float, float, float]] = None,
        sort: str = "object_name",
        sort_dir: str = "asc",
        limit: Optional[int] = None,
        offset: int = 0,
        **kwargs,
    ) -> List[dict]:
        """Query objects from local SQLite store."""
        where = ["o.is_active = 1"]
        params: list = []

        if fields:
            where.append(f"o.field IN ({_in(fields)})")
            params.extend(fields)

        if programs:
            where.append(f"EXISTS (SELECT 1 FROM json_each(o.programs) WHERE value IN ({_in(programs)}))")
            params.extend(programs)

        if gratings:
            where.append(f"EXISTS (SELECT 1 FROM json_each(o.gratings) WHERE value IN ({_in(gratings)}))")
            params.extend(gratings)

        if observations:
            where.append(
                "EXISTS (SELECT 1 FROM spectra s WHERE s.object_id = o.object_id "
                f"AND s.observation IN ({_in(observations)}))"
            )
            params.extend(observations)

        if redshift_range:
            where.append("o.redshift >= ? AND o.redshift <= ?")
            params.extend(redshift_range)

        if redshift_quality:
            where.append(f"o.redshift_quality IN ({_in(redshift_quality)})")
            params.extend(redshift_quality)

        if max_snr_range:
            where.append("o.max_snr >= ? AND o.max_snr <= ?")
            params.extend(max_snr_range)

        if inspected_only is True:
            where.append("o.redshift_quality > 0")
        elif inspected_only is False:
            where.append("COALESCE(o.redshift_quality, 0) = 0")

        if staleness:
            # P3: the server-maintained badge flag.
            where.append("o.needs_review = 1")

        if has_photometry is True:
            where.append("o.has_photometry = 1")
        elif has_photometry is False:
            where.append("o.has_photometry = 0")

        if search:
            where.append("(o.object_name LIKE ? OR EXISTS "
                         "(SELECT 1 FROM json_each(o.member_target_names) WHERE value LIKE ?))")
            params.append(f"%{search}%")
            params.append(f"%{search}%")

        if tags:
            where.append(
                "o.object_name IN (SELECT object_name FROM object_list_memberships "
                f"WHERE list_slug IN ({_in(tags)}))"
            )
            params.extend(tags)

        # dq_flags: per-spectrum → EXISTS subquery
        if dq_flags:
            inc_any = getattr(dq_flags, "include_any", None) or (
                dq_flags.get("include_any", 0) if isinstance(dq_flags, dict) else 0
            )
            inc_all = getattr(dq_flags, "include_all", None) or (
                dq_flags.get("include_all", 0) if isinstance(dq_flags, dict) else 0
            )
            exclude = getattr(dq_flags, "exclude", None) or (
                dq_flags.get("exclude", 0) if isinstance(dq_flags, dict) else 0
            )
            if inc_any:
                where.append(
                    "EXISTS (SELECT 1 FROM spectra s WHERE s.object_id = o.object_id AND (s.dq_flags & ?) != 0)"
                )
                params.append(inc_any)
            if inc_all:
                where.append(
                    "EXISTS (SELECT 1 FROM spectra s WHERE s.object_id = o.object_id AND (s.dq_flags & ?) = ?)"
                )
                params.extend([inc_all, inc_all])
            if exclude:
                where.append(
                    "NOT EXISTS (SELECT 1 FROM spectra s WHERE s.object_id = o.object_id AND (s.dq_flags & ?) != 0)"
                )
                params.append(exclude)

        order_by_distance = False
        if cone_search:
            ra, dec, radius_arcsec = cone_search
            radius_deg = radius_arcsec / 3600.0
            cos_dec = math.cos(math.radians(dec))
            ra_margin = radius_deg / max(cos_dec, 0.01)
            where.append("o.ra BETWEEN ? AND ?")
            params.extend([ra - ra_margin, ra + ra_margin])
            where.append("o.dec BETWEEN ? AND ?")
            params.extend([dec - radius_deg, dec + radius_deg])
            order_by_distance = True

        where_sql = " AND ".join(where) if where else "1=1"

        allowed_sorts = {
            "object_name", "object_id", "field", "ra", "dec", "redshift", "redshift_quality",
            "n_targets", "n_spectra", "max_snr", "max_exposure_time",
            "photo_z", "updated_at",
        }
        if sort not in allowed_sorts:
            sort = "object_name"
        if sort_dir not in ("asc", "desc"):
            sort_dir = "asc"

        order_clause = f"o.{sort} {sort_dir}"
        if order_by_distance and sort == "object_name":
            order_clause = "distance ASC"

        if cone_search:
            ra, dec, _ = cone_search
            distance_expr = f"""
                SQRT(
                    POWER((o.ra - {ra}) * COS(RADIANS({dec})), 2) +
                    POWER(o.dec - {dec}, 2)
                ) AS distance
            """
        else:
            distance_expr = "NULL AS distance"

        sql = f"""
            SELECT o.*, {distance_expr}
            FROM objects o
            WHERE {where_sql}
            ORDER BY {order_clause}
        """
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params.extend([limit, offset])
        elif offset:
            sql += " LIMIT -1 OFFSET ?"
            params.append(offset)

        rows = self._conn.execute(sql, params).fetchall()

        cone_radius_deg = cone_search[2] / 3600.0 if cone_search else None
        results = []
        for row in rows:
            obj = self._read("objects", row)

            if not cone_search:
                obj.pop("distance", None)
            elif obj.get("distance") is not None and obj["distance"] > cone_radius_deg:
                continue

            for col in ("programs", "gratings", "member_target_names"):
                if obj.get(col) is None:
                    obj[col] = []

            results.append(obj)

        return results

    def count_objects(self, **filters) -> int:
        return len(self.query_objects(**filters))

    def get_object(self, object_name: str) -> Optional[dict]:
        """Single object by name, with embedded spectra (list of spectrum dicts) and tags."""
        row = self._conn.execute(
            "SELECT * FROM objects WHERE object_name = ?", (object_name,)
        ).fetchone()
        if not row:
            return None
        obj = self._read("objects", row)
        for col in ("programs", "gratings", "member_target_names"):
            if obj.get(col) is None:
                obj[col] = []

        spec_rows = self._conn.execute(
            "SELECT * FROM spectra WHERE object_id = ? ORDER BY spectrum_name", (obj["object_id"],)
        ).fetchall()
        obj["spectra"] = [self._read("spectra", s) for s in spec_rows]

        tag_rows = self._conn.execute(
            "SELECT list_slug FROM object_list_memberships WHERE object_name = ? ORDER BY list_slug",
            (object_name,),
        ).fetchall()
        obj["tags"] = [r["list_slug"] for r in tag_rows]

        return obj

    def _bands(self, match_ids: List[int]) -> Dict[int, List[dict]]:
        """``{match_id: [band rows in wavelength order]}`` from long photometry."""
        out: Dict[int, List[dict]] = {}
        for chunk in self._chunks(match_ids):
            rows = self._conn.execute(
                f"SELECT * FROM photometry WHERE match_id IN ({_in(chunk)}) "
                "ORDER BY match_id, wav IS NULL, wav, band",
                chunk,
            ).fetchall()
            for r in rows:
                rec = self._read("photometry", r)
                mid = rec["match_id"]
                out.setdefault(mid, []).append({k: v for k, v in rec.items() if k not in _BAND_SKIP})
        return out

    def get_photometry_for_object(self, object_name: str) -> Optional[dict]:
        """The (first) cross-match of an object, with its ``bands`` (the long
        photometry rows: band, flux, flux_err, wav, ..., in wavelength order)."""
        row = self._conn.execute(
            # Newest deploy wins when an object has rows from two catalog
            # releases (same choice as the web loader and
            # sync_photometry_to_objects). Rows deleted server-side are only
            # purged by `campfire sync --full`.
            "SELECT * FROM catalog_matches WHERE object_name = ? "
            "OR object_id = (SELECT object_id FROM objects WHERE object_name = ?) "
            "ORDER BY updated_at DESC, catalog_name DESC LIMIT 1",
            (object_name, object_name),
        ).fetchone()
        if not row:
            return None
        rec = self._read("catalog_matches", row)
        rec["bands"] = self._bands([rec["match_id"]]).get(rec["match_id"], [])
        return rec

    def get_max_objects_updated_at(self) -> Optional[str]:
        row = self._conn.execute(
            "SELECT MAX(updated_at) FROM objects"
        ).fetchone()
        return row[0] if row and row[0] else None

    @writes
    def purge_stale_objects(self, sync_timestamp: str) -> int:
        cursor = self._conn.execute(
            "DELETE FROM objects WHERE _synced_at < ?",
            (sync_timestamp,),
        )
        purged = cursor.rowcount
        return purged

    # -------------------------------------------------------------------------
    # Spectra
    # -------------------------------------------------------------------------
    @writes
    def upsert_spectra(self, spectra_data: List[dict]) -> int:
        """Insert or update spectra (science metadata) from /sync/spectra.

        File keys, hashes, and local-download state live in storage_objects
        (synced separately); ``fits_path`` in the payload is not stored. A
        spectrum renamed or re-keyed on the server replaces its old row
        (INSERT OR REPLACE on either unique column; spectra have no local-only
        columns).
        """
        count = self._write("spectra", self._records("spectra", list(spectra_data), {"_synced_at": _now()}))
        self.resolve_object_ids()
        return count

    def _spectra_select(self) -> str:
        """The spectra columns of a query, the file columns taken from the
        storage registry row (``so``) as they always were."""
        cols = [f"s.{n}" for n, _ in self._cols["spectra"]
                if n not in ("file_hash", "file_size", "_synced_at")]
        return ", ".join(cols) + """,
                   so.storage_key AS fits_path,
                   so.content_hash AS file_hash,
                   so.size_bytes AS file_size,
                   so.local_path AS local_path"""

    def query_spectra(
        self,
        fields: Optional[List[str]] = None,
        programs: Optional[List[str]] = None,
        gratings: Optional[List[str]] = None,
        observations: Optional[List[str]] = None,
        redshift_range: Optional[Tuple[float, float]] = None,
        redshift_quality: Optional[List[int]] = None,
        max_snr_range: Optional[Tuple[float, float]] = None,
        dq_flags: Optional[dict] = None,
        filters: Optional[List[str]] = None,
        crds_context: Optional[List[str]] = None,
        cfpipe_version: Optional[List[str]] = None,
        reduced_after: Optional[str] = None,
        tags: Optional[List[str]] = None,
        inspected_only: Optional[bool] = None,
        has_photometry: Optional[bool] = None,
        search: Optional[str] = None,
        cone_search: Optional[Tuple[float, float, float]] = None,
        sort: str = "spectrum_name",
        sort_dir: str = "asc",
        limit: Optional[int] = None,
        offset: int = 0,
        **kwargs,
    ) -> List[dict]:
        """Query spectra (flat, one row per spectrum) with object-level filters.

        Inspection state (redshift, redshift_quality, inspected_only) is
        resolved through the parent object via ``spectra.object_id =
        objects.object_id``.

        ``crds_context`` / ``cfpipe_version`` restrict to spectra reduced
        against the given CRDS pmap(s) / pipeline version(s); ``reduced_after``
        (an ISO-8601 string) keeps only spectra whose ``reduced_at`` is on or
        after it — letting a user carve a calibration-homogeneous subsample
        without opening any FITS.
        """
        where = ["(o.is_active IS NULL OR o.is_active = 1)"]
        params: list = []

        if fields:
            where.append(f"s.field IN ({_in(fields)})")
            params.extend(fields)

        if programs:
            where.append(f"s.program_slug IN ({_in(programs)})")
            params.extend(programs)

        if gratings:
            where.append(f"s.grating IN ({_in(gratings)})")
            params.extend(gratings)

        if filters:
            where.append(f"s.filter IN ({_in(filters)})")
            params.extend(filters)

        if observations:
            where.append(f"s.observation IN ({_in(observations)})")
            params.extend(observations)

        if redshift_range:
            where.append("o.redshift >= ? AND o.redshift <= ?")
            params.extend(redshift_range)

        if redshift_quality:
            where.append(f"o.redshift_quality IN ({_in(redshift_quality)})")
            params.extend(redshift_quality)

        if max_snr_range:
            where.append("s.signal_to_noise >= ? AND s.signal_to_noise <= ?")
            params.extend(max_snr_range)

        if crds_context:
            where.append(f"s.crds_context IN ({_in(crds_context)})")
            params.extend(crds_context)

        if cfpipe_version:
            where.append(f"s.cfpipe_version IN ({_in(cfpipe_version)})")
            params.extend(cfpipe_version)

        if reduced_after:
            where.append("s.reduced_at >= ?")
            params.append(reduced_after)

        if inspected_only is True:
            where.append("o.redshift_quality > 0")
        elif inspected_only is False:
            where.append("COALESCE(o.redshift_quality, 0) = 0")

        if has_photometry is True:
            where.append("o.has_photometry = 1")
        elif has_photometry is False:
            where.append("o.has_photometry = 0")

        if search:
            where.append("(s.spectrum_name LIKE ? OR s.target_name LIKE ?)")
            params.append(f"%{search}%")
            params.append(f"%{search}%")

        if tags:
            where.append(
                "s.object_name IN (SELECT object_name FROM object_list_memberships "
                f"WHERE list_slug IN ({_in(tags)}))"
            )
            params.extend(tags)

        if dq_flags:
            inc_any = getattr(dq_flags, "include_any", None) or (
                dq_flags.get("include_any", 0) if isinstance(dq_flags, dict) else 0
            )
            inc_all = getattr(dq_flags, "include_all", None) or (
                dq_flags.get("include_all", 0) if isinstance(dq_flags, dict) else 0
            )
            exclude = getattr(dq_flags, "exclude", None) or (
                dq_flags.get("exclude", 0) if isinstance(dq_flags, dict) else 0
            )
            if inc_any:
                where.append("(s.dq_flags & ?) != 0")
                params.append(inc_any)
            if inc_all:
                where.append("(s.dq_flags & ?) = ?")
                params.extend([inc_all, inc_all])
            if exclude:
                where.append("(s.dq_flags & ?) = 0")
                params.append(exclude)

        order_by_distance = False
        if cone_search:
            ra, dec, radius_arcsec = cone_search
            radius_deg = radius_arcsec / 3600.0
            cos_dec = math.cos(math.radians(dec))
            ra_margin = radius_deg / max(cos_dec, 0.01)
            where.append("o.ra BETWEEN ? AND ?")
            params.extend([ra - ra_margin, ra + ra_margin])
            where.append("o.dec BETWEEN ? AND ?")
            params.extend([dec - radius_deg, dec + radius_deg])
            order_by_distance = True

        where_sql = " AND ".join(where) if where else "1=1"

        allowed_sorts = {
            "spectrum_name": "s.spectrum_name",
            "spectrum_id": "s.spectrum_id",
            "target_name": "s.target_name",
            "object_name": "s.object_name",
            "object_id": "s.object_id",
            "grating": "s.grating",
            "filter": "s.filter",
            "field": "s.field",
            "observation": "s.observation",
            "signal_to_noise": "s.signal_to_noise",
            "exposure_time": "s.exposure_time",
            "redshift_auto": "s.redshift_auto",
            "redshift": "o.redshift",
            "redshift_quality": "o.redshift_quality",
            "ra": "o.ra",
            "dec": "o.dec",
        }
        sort_col = allowed_sorts.get(sort, "s.spectrum_name")
        if sort_dir not in ("asc", "desc"):
            sort_dir = "asc"
        order_clause = f"{sort_col} {sort_dir}"
        if order_by_distance and sort == "spectrum_name":
            order_clause = "distance ASC"

        if cone_search:
            ra, dec, _ = cone_search
            distance_expr = f"""
                SQRT(
                    POWER((o.ra - {ra}) * COS(RADIANS({dec})), 2) +
                    POWER(o.dec - {dec}, 2)
                ) AS distance
            """
        else:
            distance_expr = "NULL AS distance"

        # File info (key, hash, size, local availability) lives in storage_objects;
        # surface it on read via the spectrum's active nirspec_spec row so
        # callers (export, open_spectrum) keep seeing fits_path/local_path/file_hash.
        sql = f"""
            SELECT {self._spectra_select()},
                   o.redshift AS redshift,
                   o.redshift_quality AS redshift_quality,
                   o.ra AS ra,
                   o.dec AS dec,
                   {distance_expr}
            FROM spectra s
            LEFT JOIN objects o ON o.object_id = s.object_id
            LEFT JOIN storage_objects so
                   ON so.spectrum_name = s.spectrum_name
                  AND so.product_type = 'nirspec_spec'
                  AND so.status = 'active'
            WHERE {where_sql}
            ORDER BY {order_clause}
        """
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params.extend([limit, offset])
        elif offset:
            sql += " LIMIT -1 OFFSET ?"
            params.append(offset)

        rows = self._conn.execute(sql, params).fetchall()

        cone_radius_deg = cone_search[2] / 3600.0 if cone_search else None
        results = []
        for row in rows:
            rec = self._read("spectra", row)
            if not cone_search:
                rec.pop("distance", None)
            elif rec.get("distance") is not None and rec["distance"] > cone_radius_deg:
                continue
            results.append(rec)

        return results

    def count_spectra(self, **filters) -> int:
        return len(self.query_spectra(**filters))

    def get_spectrum(self, spectrum_name: str) -> Optional[dict]:
        """Single spectrum lookup by name (with file info joined in)."""
        row = self._conn.execute(
            f"""
            SELECT {self._spectra_select()}
            FROM spectra s
            LEFT JOIN storage_objects so
                   ON so.spectrum_name = s.spectrum_name
                  AND so.product_type = 'nirspec_spec'
                  AND so.status = 'active'
            WHERE s.spectrum_name = ?
            """,
            (spectrum_name,),
        ).fetchone()
        if not row:
            return None
        return self._read("spectra", row)

    def get_max_spectra_updated_at(self) -> Optional[str]:
        row = self._conn.execute(
            "SELECT MAX(updated_at) FROM spectra"
        ).fetchone()
        return row[0] if row and row[0] else None

    @writes
    def purge_stale_spectra(self, sync_timestamp: str) -> dict:
        """Delete spectra (science rows) not seen in the latest full sync.

        Orphaned local files are reported by purge_stale_storage_objects now
        (file/download state lives in storage_objects).
        """
        cursor = self._conn.execute(
            "DELETE FROM spectra WHERE _synced_at < ?",
            (sync_timestamp,),
        )
        purged = cursor.rowcount
        return {"purged_spectra": purged, "orphaned_files": []}

    # -------------------------------------------------------------------------
    # Distinct values / observation summaries (read from spectra)
    # -------------------------------------------------------------------------
    def get_distinct_values(self, column: str) -> list:
        """Return distinct values for a spectra column (for metadata queries)."""
        allowed = {"field", "observation", "grating", "program_slug"}
        if column not in allowed:
            return []
        rows = self._conn.execute(
            f"SELECT DISTINCT {column} FROM spectra ORDER BY {column}"
        ).fetchall()
        return [r[0] for r in rows if r[0]]

    def get_synced_observations(self) -> List[str]:
        rows = self._conn.execute(
            "SELECT DISTINCT observation FROM spectra ORDER BY observation"
        ).fetchall()
        return [r[0] for r in rows if r[0]]

    def get_observation_summary(self) -> List[dict]:
        """Per-observation summary with program, field, and finals download status.

        spectrum_count is the science catalog count; downloaded_count is how many
        of those finals are materialized locally, read from the storage_objects
        mirror (product_type='nirspec_spec').
        """
        rows = self._conn.execute(
            """
            SELECT
                s.observation,
                s.program_slug,
                s.field,
                COUNT(DISTINCT s.object_id) AS object_count,
                COUNT(*) AS spectrum_count,
                COUNT(CASE WHEN so.local_path IS NOT NULL THEN 1 END) AS downloaded_count
            FROM spectra s
            LEFT JOIN storage_objects so
                   ON so.spectrum_name = s.spectrum_name
                  AND so.product_type = 'nirspec_spec'
                  AND so.status = 'active'
            GROUP BY s.observation, s.program_slug, s.field
            ORDER BY s.observation
            """
        ).fetchall()
        return [dict(r) for r in rows]

    def get_last_synced_at(self) -> Optional[str]:
        row = self._conn.execute(
            "SELECT MAX(_synced_at) FROM objects"
        ).fetchone()
        return row[0] if row and row[0] else None

    # -------------------------------------------------------------------------
    # storage_objects mirror — the single download/availability layer
    # -------------------------------------------------------------------------
    @writes
    def upsert_storage_objects(self, rows: List[dict]) -> int:
        """Insert/update the local storage_objects mirror from /sync/storage.

        Preserves the local_* (pull) and pushed_* (push) bookkeeping on
        conflict — those track this machine's state and must survive a metadata
        refresh. ``content_hash`` is the server's authoritative whole-file hash
        (the staleness reference); ``sci_dq_hash`` the server's science-only
        NIRCam identity (the push-dedup reference).
        """
        now = datetime.now(timezone.utc).isoformat()
        count = 0
        for r in rows:
            self._conn.execute(
                """
                INSERT INTO storage_objects
                    (storage_key, id, backend, bucket, content_hash, sci_dq_hash,
                     size_bytes, content_type, product_type, instrument, status,
                     observation, field, filter, spectrum_name, exposure_ref,
                     deployment_id, cfpipe_version, created_at, updated_at, _synced_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(storage_key) DO UPDATE SET
                    id=excluded.id,
                    backend=excluded.backend,
                    bucket=excluded.bucket,
                    content_hash=excluded.content_hash,
                    sci_dq_hash=excluded.sci_dq_hash,
                    size_bytes=excluded.size_bytes,
                    content_type=excluded.content_type,
                    product_type=excluded.product_type,
                    instrument=excluded.instrument,
                    status=excluded.status,
                    observation=excluded.observation,
                    field=excluded.field,
                    filter=excluded.filter,
                    spectrum_name=excluded.spectrum_name,
                    exposure_ref=excluded.exposure_ref,
                    deployment_id=excluded.deployment_id,
                    cfpipe_version=excluded.cfpipe_version,
                    created_at=excluded.created_at,
                    updated_at=excluded.updated_at,
                    _synced_at=excluded._synced_at
                """,
                (
                    r.get("storage_key"),
                    r.get("id"),
                    r.get("backend"),
                    r.get("bucket"),
                    r.get("content_hash"),
                    r.get("sci_dq_hash"),
                    r.get("size_bytes"),
                    r.get("content_type"),
                    r.get("product_type"),
                    r.get("instrument"),
                    r.get("status"),
                    r.get("observation"),
                    r.get("field"),
                    r.get("filter"),
                    r.get("spectrum_name"),
                    r.get("exposure_ref"),
                    r.get("deployment_id"),
                    r.get("cfpipe_version"),
                    r.get("created_at"),
                    r.get("updated_at"),
                    now,
                ),
            )
            count += 1
        return count

    # ------------------------------------------------------------------
    # Push-side bookkeeping (`campfire push` / deploy dedup)
    # ------------------------------------------------------------------

    def get_storage_rows_by_keys(self, keys: List[str]) -> Dict[str, dict]:
        """Fetch mirror rows for specific storage keys → ``{storage_key: row}``.

        The push planner's read: candidate keys come from local discovery, and
        the returned rows carry both the server identities (content_hash /
        sci_dq_hash) and this machine's pushed_* fast-path state.
        """
        out: Dict[str, dict] = {}
        CHUNK = 500
        for i in range(0, len(keys), CHUNK):
            chunk = keys[i:i + CHUNK]
            ph = ",".join("?" * len(chunk))
            rows = self._conn.execute(
                f"SELECT * FROM storage_objects WHERE storage_key IN ({ph})",
                chunk,
            ).fetchall()
            for row in rows:
                d = dict(row)
                out[d["storage_key"]] = d
        return out

    @writes
    def mark_object_pushed(
        self,
        storage_key: str,
        identity: Optional[str],
        mtime: Optional[float],
        size: Optional[int],
    ) -> None:
        """Record that the local file for ``storage_key`` is confirmed in-cloud.

        ``identity`` is the content identity that was pushed
        (``campfire.storage.plan.pushed_record``); ``mtime``/``size`` are
        the file's stat at that moment — together they are the next run's
        skip-without-rehashing fast path. Also called for dedup-skipped files
        whose identity matched the cloud (refreshing the stat), so a
        science-identical re-save takes the fast path from then on.
        """
        now = datetime.now(timezone.utc).isoformat()
        self._conn.execute(
            """UPDATE storage_objects SET pushed_identity = ?, pushed_mtime = ?,
               pushed_size = ?, pushed_at = ? WHERE storage_key = ?""",
            (identity, mtime, size, now, storage_key),
        )

    def get_storage_sync_cursor(self) -> Optional[str]:
        """The incremental cursor for the catalog sync's storage walk: the
        newest server ``updated_at`` that walk has seen (None until one has
        completed, which makes the next walk a full one).

        Kept in ``_meta`` rather than taken as ``MAX(updated_at)`` over the
        mirror because the mirror has other writers: ``campfire deploy`` /
        ``push`` record the rows they register (with fresh server timestamps),
        and ``pull ... --products exposures`` indexes intermediates on demand. A cursor
        read off the mirror jumped past every row another reducer registered
        between this machine's last sync and its next deploy, and no later
        incremental walk ever returned them.
        """
        return self.get_meta(STORAGE_SYNC_CURSOR_META) or None

    def set_storage_sync_cursor(self, updated_at: Optional[str]) -> None:
        """Record the storage walk's cursor (see :meth:`get_storage_sync_cursor`)."""
        self.set_meta(STORAGE_SYNC_CURSOR_META, updated_at or "")

    @writes
    def purge_stale_storage_objects(
        self,
        sync_timestamp: str,
        product_types: Optional[List[str]] = None,
        observations: Optional[List[str]] = None,
        fields: Optional[List[str]] = None,
    ) -> dict:
        """Delete mirror rows not seen in the latest full walk of a slice.

        The slice is ``product_types`` x (``observations`` | ``fields``): the
        kinds and scope the walk actually asked the server for. Rows outside it
        were not offered for refresh and must not be purged — a catalog sync
        walks finals only, while the intermediates of an observation are
        refreshed by ``pull spec --products exposures`` for that observation alone.
        Unscoped (all None) purges every row the walk did not touch, the
        pre-slicing behaviour.

        Returns local files that are now orphaned (their registry row went away)
        so the caller can optionally clean them up.
        """
        where = ["_synced_at < ?"]
        params: list = [sync_timestamp]
        if product_types:
            ph = ",".join("?" * len(product_types))
            where.append(f"product_type IN ({ph})")
            params.extend(product_types)
        scope = []
        if observations:
            ph = ",".join("?" * len(observations))
            scope.append(f"observation IN ({ph})")
            params.extend(observations)
        if fields:
            ph = ",".join("?" * len(fields))
            scope.append(f"field IN ({ph})")
            params.extend(fields)
        if scope:
            where.append("(" + " OR ".join(scope) + ")")
        where_sql = " AND ".join(where)

        orphaned = self._conn.execute(
            f"""SELECT local_path FROM storage_objects
                WHERE {where_sql} AND local_path IS NOT NULL""",
            params,
        ).fetchall()
        orphaned_files = [r["local_path"] for r in orphaned]

        cursor = self._conn.execute(
            f"DELETE FROM storage_objects WHERE {where_sql}", params,
        )
        purged = cursor.rowcount
        return {"purged": purged, "orphaned_files": orphaned_files}

    @writes
    def drop_unmirrored_storage_rows(self, keep_types) -> int:
        """Delete mirror rows of product kinds the client never downloads.

        Older clients mirrored the whole registry — every spectrum's sidecars,
        previews and rate files. Nothing reads those rows locally, so they are
        dead weight in the mirror (and in ``verify``'s candidate set); a sync
        clears them once and keeps them out.

        Rows that carry this machine's own state are kept whatever their kind:
        ``campfire push`` caches the registry rows for the keys it pushes and
        records the push fast-path on them (``pushed_*``), and a deploy machine
        pushes sidecars and rate files too. Deleting those would cost the next
        push its stat fast-path — every sync, since push re-creates them.
        """
        keep = list(keep_types)
        ph = ",".join("?" * len(keep))
        cursor = self._conn.execute(
            f"""DELETE FROM storage_objects
                WHERE product_type NOT IN ({ph})
                  AND pushed_identity IS NULL
                  AND local_path IS NULL""",
            keep,
        )
        return cursor.rowcount

    # ------------------------------------------------------------------
    # Tombstones (incremental sync deletions)
    # ------------------------------------------------------------------
    @staticmethod
    def _chunks(ids, size: int = 500):
        ids = list(ids)
        for i in range(0, len(ids), size):
            yield ids[i:i + size]

    @writes
    def delete_objects_by_ids(self, ids) -> int:
        """Drop objects the server tombstoned (soft-deleted / un-published).

        Keyed on the server's integer ``object_id`` (the local PK). The
        object's list memberships and its photometry (cross-matches and their
        bands) go with it: the photometry stream carries no tombstones of its
        own (its rows follow the object), and an incremental sync never
        purges, so nothing else would remove them. Ids not present locally
        are ignored.
        """
        n = 0
        for chunk in self._chunks(ids):
            ph = _in(chunk)
            names = f"SELECT object_name FROM objects WHERE object_id IN ({ph})"
            self._conn.execute(
                f"DELETE FROM object_list_memberships WHERE object_name IN ({names})", chunk)
            matches = (f"SELECT match_id FROM catalog_matches "
                       f"WHERE object_id IN ({ph}) OR object_name IN ({names})")
            self._conn.execute(f"DELETE FROM photometry WHERE match_id IN ({matches})", chunk + chunk)
            self._conn.execute(
                f"DELETE FROM catalog_matches WHERE object_id IN ({ph}) OR object_name IN ({names})",
                chunk + chunk)
            n += self._conn.execute(
                f"DELETE FROM objects WHERE object_id IN ({ph})", chunk,
            ).rowcount
        return n

    @writes
    def delete_spectra_by_ids(self, ids) -> int:
        """Drop spectra the server tombstoned (revoked, or under a deleted object).

        Keyed on the integer ``spectrum_id``. Their emission-line fits and
        lines go with them (the line-fit stream carries no tombstones of its
        own; its rows follow the spectrum, and an incremental sync never
        purges).
        """
        n = 0
        for chunk in self._chunks(ids):
            ph = _in(chunk)
            self._conn.execute(f"DELETE FROM lines WHERE spectrum_id IN ({ph})", chunk)
            self._conn.execute(f"DELETE FROM line_fits WHERE spectrum_id IN ({ph})", chunk)
            n += self._conn.execute(
                f"DELETE FROM spectra WHERE spectrum_id IN ({ph})", chunk,
            ).rowcount
        return n

    @writes
    def delete_photometry_by_ids(self, ids) -> int:
        """Drop photometry cross-match rows the server hard-deleted (e.g. a
        catalog superseded by ``deploy photometry --supersede``), with their
        bands. Keyed on ``match_id``, so the rows that replaced them are left
        alone.
        """
        n = 0
        for chunk in self._chunks(ids):
            ph = _in(chunk)
            self._conn.execute(f"DELETE FROM photometry WHERE match_id IN ({ph})", chunk)
            n += self._conn.execute(
                f"DELETE FROM catalog_matches WHERE match_id IN ({ph})", chunk,
            ).rowcount
        return n

    @writes
    def delete_line_fits_by_spectrum_ids(self, spectrum_ids) -> int:
        """Drop emission-line fits the server hard-deleted, with their lines
        (keyed on the spectrum's integer id, the line-fit table's PK)."""
        n = 0
        for chunk in self._chunks(spectrum_ids):
            ph = _in(chunk)
            self._conn.execute(f"DELETE FROM lines WHERE spectrum_id IN ({ph})", chunk)
            n += self._conn.execute(
                f"DELETE FROM line_fits WHERE spectrum_id IN ({ph})", chunk,
            ).rowcount
        return n

    @writes
    def delete_storage_objects_by_ids(self, ids) -> dict:
        """Drop mirror rows the server tombstoned (superseded / revoked / their
        spectrum un-published). Keyed on the registry id column, so a key that
        was re-registered under a new row is left alone. Returns the same
        ``{"purged", "orphaned_files"}`` shape as the full-sync purge.
        """
        purged = 0
        orphaned: List[str] = []
        for chunk in self._chunks(ids):
            ph = ",".join("?" * len(chunk))
            rows = self._conn.execute(
                f"""SELECT local_path FROM storage_objects
                    WHERE id IN ({ph}) AND local_path IS NOT NULL""",
                chunk,
            ).fetchall()
            orphaned.extend(r["local_path"] for r in rows)
            purged += self._conn.execute(
                f"DELETE FROM storage_objects WHERE id IN ({ph})", chunk,
            ).rowcount
        return {"purged": purged, "orphaned_files": orphaned}

    def get_pending_objects(
        self,
        observations: Optional[List[str]] = None,
        product_types: Optional[List[str]] = None,
        gratings: Optional[List[str]] = None,
        fields: Optional[List[str]] = None,
        filters: Optional[List[str]] = None,
        tiles: Optional[List[str]] = None,
        stale_only: bool = False,
        unconfirmed: bool = False,
    ) -> Dict[str, List[dict]]:
        """Find storage objects not on this machine as the server has them,
        grouped by scope.

        A row is pending if it isn't materialized locally, or its local hash no
        longer matches the server's content_hash. Not all of it is to be
        downloaded: ``campfire.storage.pull_plan`` keeps the files changed on
        this machine. ``stale_only`` narrows to files on this machine whose
        server copy moved since the last download or push (or that have no
        such base on record). ``unconfirmed`` adds the files taken for the
        server's by their size alone, for a caller that reads them.
        ``gratings`` narrows NIRSpec
        finals (joined to the science spectrum); the registry has no grating
        column, so exposure-level intermediates are always included. ``filters``
        narrows per-filter NIRCam products against the typed ``filter`` scope
        column; rows without a filter (NIRSpec, field-level) are always included,
        mirroring the grating rule. ``fields`` selects field-scoped NIRCam rows
        (``observation IS NULL``); results are grouped by ``observation`` for
        NIRSpec and by ``field`` for NIRCam. ``tiles`` narrows NIRCam mosaics to
        the tiles their filenames name; other rows are not per-tile and pass.
        """
        where = ["so.status = 'active'"]
        params: list = []

        if product_types:
            ph = ",".join("?" * len(product_types))
            where.append(f"so.product_type IN ({ph})")
            params.extend(product_types)

        if filters:
            ph = ",".join("?" * len(filters))
            where.append(f"(so.filter IS NULL OR UPPER(so.filter) IN ({ph}))")
            params.extend(f.upper() for f in filters)

        # Scope: observations (NIRSpec) and/or fields (NIRCam, observation NULL).
        scope = []
        if observations:
            ph = ",".join("?" * len(observations))
            scope.append(f"so.observation IN ({ph})")
            params.extend(observations)
        if fields:
            ph = ",".join("?" * len(fields))
            scope.append(f"so.field IN ({ph})")
            params.extend(fields)
        if scope:
            where.append("(" + " OR ".join(scope) + ")")

        join = ""
        if gratings:
            join = "LEFT JOIN spectra sp ON sp.spectrum_name = so.spectrum_name"
            ph = ",".join("?" * len(gratings))
            where.append(f"(so.spectrum_name IS NULL OR UPPER(sp.grating) IN ({ph}))")
            params.extend(g.upper() for g in gratings)

        where.append(
            "(so.local_file_hash IS NULL OR "
            "(so.content_hash IS NOT NULL AND so.local_file_hash != so.content_hash)"
            + (" OR so.synced_at IS NULL" if unconfirmed else "") + ")"
        )
        if stale_only:
            where.append("so.local_path IS NOT NULL AND so.content_hash IS NOT so.synced_hash")
        where_sql = " AND ".join(where)

        rows = self._conn.execute(
            f"""
            SELECT so.storage_key, so.content_hash, so.size_bytes, so.product_type,
                   so.observation, so.field, so.filter, so.spectrum_name, so.exposure_ref,
                   so.local_path, so.local_file_hash, so.local_file_mtime, so.local_file_size,
                   so.synced_hash
            FROM storage_objects so
            {join}
            WHERE {where_sql}
            ORDER BY so.observation, so.field, so.storage_key
            """,
            params,
        ).fetchall()

        tile_set = set(tiles) if tiles else None
        from ..modality import tile_keeps
        result: Dict[str, List[dict]] = {}
        for row in rows:
            d = dict(row)
            # a mosaic's manifest carries the mosaic's name, so the same tile;
            # a field's alignment catalog names none and is always kept
            if tile_set is not None and not tile_keeps(
                    d["product_type"], d.get("field") or "",
                    d["storage_key"].rsplit("/", 1)[-1], tile_set):
                continue
            d["status"] = "new" if d["local_path"] is None else "updated"
            # NIRSpec rows key on observation; field-scoped NIRCam rows
            # (observation NULL) key on field.
            result.setdefault(d["observation"] or d.get("field"), []).append(d)
        return result

    def mark_object_synced(
        self,
        storage_key: str,
        local_path: str,
        local_file_hash: Optional[str],
        local_file_size: Optional[int] = None,
        local_file_mtime: Optional[float] = None,
    ) -> None:
        """Record that the file on disk is the archive's: downloaded, pushed,
        or found to be. ``local_file_hash`` becomes the base (``synced_hash``)
        a later pull compares with."""
        self.mark_objects_synced([{
            "storage_key": storage_key, "local_path": local_path, "local_file_hash": local_file_hash,
            "local_file_size": local_file_size, "local_file_mtime": local_file_mtime}])

    @writes
    def mark_objects_synced(self, rows) -> None:
        """:meth:`mark_object_synced` for many rows (dicts with ``storage_key``,
        ``local_path`` and the ``local_file_*`` values) in one transaction."""
        now = datetime.now(timezone.utc).isoformat()
        self._conn.executemany(
            """UPDATE storage_objects SET local_path = ?, local_file_hash = ?, synced_hash = ?,
               local_file_mtime = ?, local_file_size = ?, synced_at = ?
               WHERE storage_key = ?""",
            [(r["local_path"], r.get("local_file_hash"), r.get("local_file_hash"),
              r.get("local_file_mtime"), r.get("local_file_size"), now, r["storage_key"]) for r in rows],
        )

    @writes
    def mark_objects_changed(self, rows) -> None:
        """Record files that are not the archive's bytes (same dicts as
        :meth:`mark_objects_synced`). The base stays what it was;
        ``local_file_hash`` None is a file that changed and was not read."""
        self._conn.executemany(
            """UPDATE storage_objects SET local_path = ?, local_file_hash = ?,
               local_file_mtime = ?, local_file_size = ? WHERE storage_key = ?""",
            [(r["local_path"], r.get("local_file_hash"), r.get("local_file_mtime"),
              r.get("local_file_size"), r["storage_key"]) for r in rows],
        )

    _LOCAL_STATE_SELECT = """
        SELECT storage_key, observation, field, product_type, spectrum_name,
               local_path, content_hash AS server_hash, local_file_hash, synced_hash
        FROM storage_objects
        WHERE status = 'active' AND local_path IS NOT NULL AND content_hash IS NOT NULL
    """

    def get_stale_objects(self) -> List[dict]:
        """Files on this machine that only the server changed since they were
        downloaded or pushed: the ones a pull replaces."""
        rows = self._conn.execute(
            self._LOCAL_STATE_SELECT
            + " AND local_file_hash = synced_hash AND content_hash != synced_hash").fetchall()
        return [dict(r) for r in rows]

    def get_changed_objects(self) -> List[dict]:
        """Files changed on this machine since they were downloaded or pushed
        (or never either): the ones a pull keeps. ``server_moved`` marks those
        the server has another version of, too."""
        rows = self._conn.execute(
            self._LOCAL_STATE_SELECT
            + " AND (local_file_hash IS NULL OR (local_file_hash != content_hash"
              " AND local_file_hash IS NOT synced_hash))").fetchall()
        return [{**dict(r), "server_moved": r["server_hash"] != r["synced_hash"]} for r in rows]

    def verify_local_objects(
        self,
        products_dir: Path,
        observation: Optional[str] = None,
        product_types: Optional[List[str]] = None,
        show_progress: bool = False,
        *,
        observations: Optional[List[str]] = None,
        fields: Optional[List[str]] = None,
        deep: bool = False,
        max_workers: Optional[int] = None,
    ) -> dict:
        """Reconcile the storage_objects mirror's local state with the filesystem.

        Clears rows whose file vanished, notes files whose stat changed since
        they were recorded, and discovers already-present files (a fresh mirror
        after a schema bump — or a reducer tree the pipeline wrote — gets
        adopted into the ledger).
        Scoped to mirrored, downloadable product types, and optionally to
        ``observations`` (NIRSpec) / ``fields`` (field-scoped NIRCam rows).

        Cheap by design (rsync-style quick check): filesystem state comes from
        ONE bulk directory scan — candidate directories are derived from the
        keys and listed with ``os.scandir`` (READDIRPLUS-friendly, threaded
        across directories), so no per-file stat calls and, by default, **no
        file reads**. A file whose stat changed since it was recorded is kept on
        record as changed on this machine, its hash unknown: it may be a new
        reduction, and a pull reads it before deciding (a size match says
        little, FITS files are padded to whole blocks). A file not on record
        whose size matches the server's ``size_bytes`` ADOPTS the server
        ``content_hash`` — a presumption, not a verification, which a pull
        checks before it replaces the file; one of another size is recorded as
        changed.

        ``deep=True`` restores true content hashing (parallel) for files whose
        stat changed or that were newly discovered — the explicit paranoid mode
        behind ``campfire verify --deep``. Where hashing is load-bearing it
        happens elsewhere regardless: downloads stream-hash against
        ``content_hash``, a pull hashes every file it would replace, push
        hashes changed candidates for dedup identity, and ``drop-local``
        hashes every file before deleting it.

        Returns counts: ``cleared``, ``discovered``, ``changed`` (files that
        are not, or no longer known to be, the server's bytes) and ``rehashed``
        (files read, ``deep`` only).
        """
        import os as _os
        from concurrent.futures import ThreadPoolExecutor, as_completed

        from campfire_layout import LayoutError

        from ..config import products_relpath
        from ..storage.hashing import default_hash_workers, hash_files_parallel

        now = datetime.now(timezone.utc).isoformat()
        types = list(product_types or DOWNLOADABLE_PRODUCT_TYPES)
        type_ph = ",".join("?" * len(types))
        clauses = [f"product_type IN ({type_ph})", "status = 'active'"]
        params: list = list(types)
        obs_list = list(observations or ([observation] if observation else []))
        scope = []
        if obs_list:
            ph = ",".join("?" * len(obs_list))
            scope.append(f"observation IN ({ph})")
            params.extend(obs_list)
        if fields:
            ph = ",".join("?" * len(fields))
            scope.append(f"field IN ({ph})")
            params.extend(fields)
        if scope:
            clauses.append("(" + " OR ".join(scope) + ")")
        where = " AND ".join(clauses)

        rows = self._conn.execute(
            f"""SELECT storage_key, content_hash, size_bytes, local_path,
                       local_file_hash, local_file_mtime, local_file_size
                FROM storage_objects
                WHERE {where}""",
            params,
        ).fetchall()

        # Map each row to its canonical relpath (pure string work, no I/O) and
        # collect the parent directories — the whole candidate set lives in
        # ~(#observations + #field×filter) directories, so one listing per
        # directory replaces one stat per file.
        candidates: list = []  # (row, rel_path_str)
        dirs: set = set()
        for row in rows:
            rel = row["local_path"]
            if rel is None:
                try:
                    rel = products_relpath(row["storage_key"])
                except (LayoutError, ValueError):
                    continue
            candidates.append((row, rel))
            dirs.add(_os.path.dirname(rel))

        # --- One bulk scan: {relpath: (size, mtime)} for every regular file in
        # the candidate directories. scandir batches attributes per directory
        # (NFS READDIRPLUS / macOS getattrlistbulk); directories scan in a
        # thread pool so per-directory round-trips overlap.
        def _scan(rel_dir: str) -> list:
            out = []
            try:
                with _os.scandir(products_dir / rel_dir) as it:
                    for entry in it:
                        try:
                            if entry.is_file(follow_symlinks=False):
                                st = entry.stat(follow_symlinks=False)
                                out.append((f"{rel_dir}/{entry.name}" if rel_dir else entry.name,
                                            (st.st_size, st.st_mtime)))
                        except OSError:
                            continue
            except OSError:
                pass  # directory absent: every file in it is absent
            return out

        fs_stats: dict = {}
        dir_list = sorted(dirs)
        workers = max(1, min(max_workers or default_hash_workers(), len(dir_list) or 1))
        pbar = None
        if show_progress and dir_list:
            from tqdm import tqdm
            pbar = tqdm(total=len(dir_list), desc="Scanning local tree", unit="dir")
        try:
            with ThreadPoolExecutor(max_workers=workers) as ex:
                for fut in as_completed([ex.submit(_scan, d) for d in dir_list]):
                    fs_stats.update(fut.result())
                    if pbar:
                        pbar.update(1)
        finally:
            if pbar:
                pbar.close()

        # --- In-memory classification; written together at the end.
        rehashed = discovered = 0
        cleared: list = []  # (storage_key,)
        matched: list = []  # the server's bytes: rows for the UPDATE below
        changed: list = []
        to_hash: list = []  # deep mode: (row, rel, size, mtime, is_discovery)

        def _adoptable(row, size: int) -> bool:
            h = row["content_hash"]
            return (row["size_bytes"] is not None and size == row["size_bytes"]
                    and h is not None and h.startswith("sha256:"))

        for row, rel in candidates:
            stat = fs_stats.get(rel)
            tracked = row["local_path"] is not None

            if stat is None:
                if tracked:
                    # File vanished — clear the pull-side bookkeeping.
                    cleared.append((row["storage_key"],))
                continue

            size, mtime = stat
            if (
                tracked
                and row["local_file_mtime"] is not None
                and row["local_file_size"] is not None
                and abs(mtime - row["local_file_mtime"]) < 0.001
                and size == row["local_file_size"]
                and not (deep and row["local_file_hash"] is None)
            ):
                continue  # unchanged since last recorded — nothing to do

            # New file, or stat changed since recorded.
            if deep:
                to_hash.append((row, rel, size, mtime, not tracked))
                continue

            if not tracked and _adoptable(row, size):
                matched.append((rel, row["content_hash"], row["content_hash"], mtime, size, None,
                                row["storage_key"]))
                discovered += 1
            else:
                changed.append({"storage_key": row["storage_key"], "local_path": rel,
                                "local_file_mtime": mtime, "local_file_size": size})

        # --- deep mode: true content hashing, parallel, only what changed.
        if to_hash:
            hashes = hash_files_parallel(
                [products_dir / rel for _, rel, _, _, _ in to_hash],
                max_workers=max_workers,
                progress_desc="Hashing changed/discovered files" if show_progress else None,
            )
            for row, rel, size, mtime, is_discovery in to_hash:
                actual_hash = hashes[Path(products_dir / rel)][0]
                if actual_hash == row["content_hash"]:
                    matched.append((rel, actual_hash, actual_hash, mtime, size, now, row["storage_key"]))
                else:
                    changed.append({"storage_key": row["storage_key"], "local_path": rel,
                                    "local_file_hash": actual_hash,
                                    "local_file_mtime": mtime, "local_file_size": size})
                if is_discovery:
                    discovered += 1
                else:
                    rehashed += 1

        if cleared or matched or changed:
            with self.writing():
                self._conn.executemany(
                    """UPDATE storage_objects SET local_path = NULL,
                       local_file_hash = NULL, local_file_mtime = NULL,
                       local_file_size = NULL, synced_hash = NULL, synced_at = NULL
                       WHERE storage_key = ?""", cleared)
                self._conn.executemany(
                    """UPDATE storage_objects SET local_path = ?, local_file_hash = ?,
                       synced_hash = ?, local_file_mtime = ?, local_file_size = ?, synced_at = ?
                       WHERE storage_key = ?""", matched)
                self.mark_objects_changed(changed)
        return {"cleared": len(cleared), "rehashed": rehashed,
                "discovered": discovered, "changed": len(changed)}

    @writes
    def remove_observation_objects(self, observation: str) -> int:
        """Clear local-download state for all storage objects in an observation."""
        cursor = self._conn.execute(
            """UPDATE storage_objects
               SET local_path = NULL, local_file_hash = NULL,
                   local_file_mtime = NULL, local_file_size = NULL,
                   synced_hash = NULL, synced_at = NULL
               WHERE observation = ?""",
            (observation,),
        )
        count = cursor.rowcount
        return count

    def get_object_stats(
        self, observation: str, product_types: Optional[List[str]] = None
    ) -> dict:
        """Downloaded count + bytes for an observation's objects (optionally by type)."""
        clauses = ["local_path IS NOT NULL", "observation = ?", "status = 'active'"]
        params: list = [observation]
        if product_types:
            ph = ",".join("?" * len(product_types))
            clauses.append(f"product_type IN ({ph})")
            params.extend(product_types)
        row = self._conn.execute(
            f"""SELECT COUNT(*) AS synced_count, COALESCE(SUM(size_bytes), 0) AS total_bytes
                FROM storage_objects WHERE {' AND '.join(clauses)}""",
            params,
        ).fetchone()
        return dict(row) if row else {"synced_count": 0, "total_bytes": 0}

    def get_object_summary(self) -> List[dict]:
        """Per-observation finals/intermediates availability + local materialization.

        Drives `campfire status`. Counts active mirror rows by product class and
        how many are present on disk. Includes obs that have only intermediates
        (e.g. an admin's draft with no published finals).
        """
        rows = self._conn.execute(
            """
            SELECT
                observation,
                field,
                COUNT(CASE WHEN product_type IN ('nirspec_spec') THEN 1 END) AS finals_available,
                COUNT(CASE WHEN product_type IN ('nirspec_spec') AND local_path IS NOT NULL THEN 1 END) AS finals_local,
                COUNT(CASE WHEN product_type IN ('nirspec_spectrum_exposure') THEN 1 END) AS intermediates_available,
                COUNT(CASE WHEN product_type IN ('nirspec_spectrum_exposure') AND local_path IS NOT NULL THEN 1 END) AS intermediates_local,
                COALESCE(SUM(CASE WHEN local_path IS NOT NULL THEN size_bytes END), 0) AS local_bytes,
                COALESCE(SUM(size_bytes), 0) AS available_bytes
            FROM storage_objects
            WHERE status = 'active'
            GROUP BY observation, field
            ORDER BY observation
            """
        ).fetchall()
        return [dict(r) for r in rows]

    def get_last_sync(self, observation: str) -> Optional[str]:
        row = self._conn.execute(
            """SELECT completed_at FROM sync_log
               WHERE observation = ? AND status = 'completed'
               ORDER BY completed_at DESC LIMIT 1""",
            (observation,),
        ).fetchone()
        return row["completed_at"] if row else None

    @writes
    def log_sync_start(self, observation: str) -> int:
        cursor = self._conn.execute(
            "INSERT INTO sync_log (observation, started_at) VALUES (?, ?)",
            (observation, datetime.now(timezone.utc).isoformat()),
        )
        return cursor.lastrowid

    @writes
    def log_sync_complete(
        self, log_id: int, files_downloaded: int, files_skipped: int, bytes_downloaded: int
    ) -> None:
        self._conn.execute(
            """UPDATE sync_log SET completed_at = ?, files_downloaded = ?,
               files_skipped = ?, bytes_downloaded = ?, status = 'completed'
               WHERE id = ?""",
            (
                datetime.now(timezone.utc).isoformat(),
                files_downloaded,
                files_skipped,
                bytes_downloaded,
                log_id,
            ),
        )

    def find_local_path(self, spectrum_name: str) -> Optional[str]:
        """Return the relative local_path for a spectrum's final FITS if downloaded."""
        row = self._conn.execute(
            """SELECT local_path FROM storage_objects
               WHERE spectrum_name = ? AND product_type = 'nirspec_spec'
                 AND status = 'active' AND local_path IS NOT NULL""",
            (spectrum_name,),
        ).fetchone()
        return row["local_path"] if row else None

    # -------------------------------------------------------------------------
    # Tags
    # -------------------------------------------------------------------------
    @writes
    def replace_tags(self, tags_data: list) -> int:
        """Make the mirror's tags the server's. *tags_data* is every tag the
        account can see (``/sync/lists``), so a tag that is not in it was
        deleted or made private, and leaves with its memberships.

        Runs after the objects step, which has already written the memberships
        of every object whose tags changed (the server bumps a tag's objects
        when its slug or who sees it changes). What is left here under a slug
        no tag has any more was never bumped: the slug was changed on a server
        older than that rule. Those memberships follow their tag, matched by
        ``id``.
        """
        slugs = {t.get("id"): t.get("slug") for t in tags_data}
        in_use = set(slugs.values())
        renamed = []
        for row in self._conn.execute("SELECT id, slug FROM object_lists").fetchall():
            old, new = row["slug"], slugs.get(row["id"])
            if old in in_use:
                continue
            if new is not None:
                renamed += [(m["object_name"], new) for m in self._conn.execute(
                    "SELECT object_name FROM object_list_memberships WHERE list_slug = ?", (old,))]
            self._conn.execute("DELETE FROM object_list_memberships WHERE list_slug = ?", (old,))
        self._conn.executemany(
            "INSERT OR IGNORE INTO object_list_memberships (object_name, list_slug) VALUES (?, ?)", renamed)
        self._conn.execute("DELETE FROM object_lists")
        for tag in tags_data:
            self._insert_tag(tag, tag.get("member_count") or 0)
        return len(tags_data)

    @writes
    def save_tag(self, tag: dict) -> None:
        """Mirror one tag the server just created or edited (``cf.create_tag``
        / ``cf.edit_tag``). Its ``member_count`` is not part of the answer and
        stays what it was."""
        row = self._conn.execute(
            "SELECT member_count FROM object_lists WHERE id = ?", (tag["id"],)).fetchone()
        self._conn.execute("DELETE FROM object_lists WHERE id = ? OR slug = ?", (tag["id"], tag["slug"]))
        self._insert_tag(tag, (row["member_count"] or 0) if row else 0)

    @writes
    def delete_tag(self, slug: str) -> None:
        """Mirror a tag's deletion (``cf.delete_tag``)."""
        self._conn.execute("DELETE FROM object_list_memberships WHERE list_slug = ?", (slug,))
        self._conn.execute("DELETE FROM object_lists WHERE slug = ?", (slug,))

    def _insert_tag(self, tag: dict, member_count: int) -> None:
        self._conn.execute(
            """INSERT INTO object_lists
                   (id, slug, name, description, visibility, is_system,
                    member_count, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                tag.get("id"), tag.get("slug"), tag.get("name"), tag.get("description"),
                tag.get("visibility"), 1 if tag.get("is_system") else 0, member_count,
                tag.get("created_at"), tag.get("updated_at"),
            ),
        )

    def get_tags(self) -> List[dict]:
        rows = self._conn.execute(
            "SELECT * FROM object_lists ORDER BY is_system DESC, name"
        ).fetchall()
        return [dict(r) for r in rows]

    @writes
    def apply_tag_edit(self, slug: str, action: str, object_names: Iterable[str],
                       n_changed: int = 0) -> None:
        """Mirror a tag edit the server just accepted (``cf.tag_objects`` /
        ``cf.untag_objects``), so a local query by tag sees it before the next
        sync. *object_names* are the names the server found (changed or not);
        *n_changed* moves the tag's ``member_count``. Only objects in the
        mirror get a row. The next sync rewrites these objects' memberships
        from the server either way (the edit bumps their ``updated_at``).
        """
        names = list(object_names)
        if action == "add":
            self._conn.executemany(
                "INSERT OR IGNORE INTO object_list_memberships (object_name, list_slug) "
                "SELECT ?, ? WHERE EXISTS (SELECT 1 FROM objects WHERE object_name = ?)",
                [(name, slug, name) for name in names],
            )
            delta = n_changed
        elif action == "remove":
            self._conn.executemany(
                "DELETE FROM object_list_memberships WHERE object_name = ? AND list_slug = ?",
                [(name, slug) for name in names],
            )
            delta = -n_changed
        else:
            raise ValueError(f"unknown tag action {action!r}")
        if delta:
            self._conn.execute(
                "UPDATE object_lists SET member_count = MAX(0, COALESCE(member_count, 0) + ?) "
                "WHERE slug = ?",
                (delta, slug),
            )

    # -------------------------------------------------------------------------
    # Photometry (/sync/photometry): catalog_matches + long photometry
    # -------------------------------------------------------------------------
    @writes
    def upsert_photometry(self, records: List[dict]) -> int:
        """Insert or update cross-matches from /sync/photometry. Each wire row
        carries its bands nested (``photometry.bands``); they become the
        match's long ``photometry`` rows, replaced as a set so a band the
        server no longer has goes too. ``flux_unit`` stays on the wire
        (fluxes are uJy)."""
        rows = list(records)
        count = self._write("catalog_matches",
                            self._records("catalog_matches", rows, {"_synced_at": _now()}))
        ids = [r.get("match_id") for r in rows if r.get("match_id") is not None]
        for chunk in self._chunks(ids):
            self._conn.execute(f"DELETE FROM photometry WHERE match_id IN ({_in(chunk)})", chunk)
        self._write("photometry", self._records("photometry", rows))
        self.resolve_object_ids()
        return count

    def get_max_photometry_updated_at(self) -> Optional[str]:
        row = self._conn.execute(
            "SELECT MAX(updated_at) FROM catalog_matches"
        ).fetchone()
        return row[0] if row and row[0] else None

    @writes
    def purge_stale_photometry(self, sync_timestamp: str) -> int:
        cursor = self._conn.execute(
            "DELETE FROM catalog_matches WHERE _synced_at < ?",
            (sync_timestamp,),
        )
        purged = cursor.rowcount
        self._conn.execute(
            "DELETE FROM photometry WHERE match_id NOT IN (SELECT match_id FROM catalog_matches)")
        return purged

    def query_photometry(self) -> List[dict]:
        """Every cross-match, each with its ``bands`` (long rows in wavelength order)."""
        rows = self._conn.execute(
            "SELECT * FROM catalog_matches ORDER BY object_name, catalog_name"
        ).fetchall()
        results = [self._read("catalog_matches", r) for r in rows]
        bands = self._bands([r["match_id"] for r in results])
        for rec in results:
            rec["bands"] = bands.get(rec["match_id"], [])
        return results

    # -------------------------------------------------------------------------
    # Emission-line fits (/sync/lines): line_fits + lines
    # -------------------------------------------------------------------------
    @writes
    def upsert_line_fits(self, records: List[dict]) -> int:
        """Insert or update line fits from /sync/lines. Each wire row carries
        its lines nested (``{line: record}``); they become the fit's ``lines``
        rows, replaced as a set so a line a re-fit dropped goes too.
        ``lines.object_id`` is the line's own, else the fit row's, else
        resolved from the spectrum's object (``current_object_name``)."""
        rows = list(records)
        count = self._write("line_fits", self._records("line_fits", rows, {"_synced_at": _now()}))
        ids = [r.get("spectrum_id") for r in rows if r.get("spectrum_id") is not None]
        for chunk in self._chunks(ids):
            self._conn.execute(f"DELETE FROM lines WHERE spectrum_id IN ({_in(chunk)})", chunk)
        fit_object = {r.get("spectrum_id"): r.get("object_id") for r in rows}
        line_rows = self._records("lines", rows)
        for rec in line_rows:
            if rec.get("object_id") is None:
                rec["object_id"] = fit_object.get(rec.get("spectrum_id"))
        self._write("lines", line_rows)
        self.resolve_object_ids()
        return count

    def get_max_line_fits_updated_at(self) -> Optional[str]:
        row = self._conn.execute(
            "SELECT MAX(updated_at) FROM line_fits"
        ).fetchone()
        return row[0] if row and row[0] else None

    @writes
    def purge_stale_line_fits(self, sync_timestamp: str) -> int:
        cursor = self._conn.execute(
            "DELETE FROM line_fits WHERE _synced_at < ?",
            (sync_timestamp,),
        )
        purged = cursor.rowcount
        self._conn.execute(
            "DELETE FROM lines WHERE spectrum_id NOT IN (SELECT spectrum_id FROM line_fits)")
        return purged

    def query_line_fits(
        self,
        observations: Optional[List[str]] = None,
        gratings: Optional[List[str]] = None,
        programs: Optional[List[str]] = None,
        target_names: Optional[List[str]] = None,
        object_names: Optional[List[str]] = None,
        min_quality: Optional[int] = None,
        exclude_stale: bool = False,
    ) -> List[dict]:
        """Line-fit rows ordered by spectrum_name, each with its ``lines`` as
        the ``{line: record}`` map (rebuilt from the lines table).
        ``object_names`` are the objects the fitted redshift came from
        (``fit_object_name``)."""
        where, params = [], []
        if observations:
            where.append(f"observation IN ({_in(observations)})")
            params += list(observations)
        if gratings:
            where.append(f"grating IN ({_in(gratings)})")
            params += [g.upper() for g in gratings]
        if programs:
            where.append(f"program_slug IN ({_in(programs)})")
            params += list(programs)
        if target_names:
            where.append(f"target_name IN ({_in(target_names)})")
            params += list(target_names)
        if object_names:
            where.append(f"fit_object_name IN ({_in(object_names)})")
            params += list(object_names)
        if min_quality is not None:
            where.append("z_quality >= ?")
            params.append(int(min_quality))
        if exclude_stale:
            where.append("stale_redshift = 0 AND stale_spectrum = 0")
        sql = "SELECT * FROM line_fits"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY spectrum_name"
        results = [self._read("line_fits", r) for r in self._conn.execute(sql, params).fetchall()]
        lines: Dict[int, dict] = {}
        for chunk in self._chunks([r["spectrum_id"] for r in results]):
            for row in self._conn.execute(
                    f"SELECT * FROM lines WHERE spectrum_id IN ({_in(chunk)}) "
                    "ORDER BY spectrum_id, wave_rest IS NULL, wave_rest, line", chunk).fetchall():
                rec = self._read("lines", row)
                lines.setdefault(rec["spectrum_id"], {})[rec["line"]] = {
                    k: v for k, v in rec.items() if k not in _LINE_RECORD_SKIP}
        for rec in results:
            rec["lines"] = lines.get(rec["spectrum_id"], {})
        return results

    # -------------------------------------------------------------------------
    # Lifecycle
    # -------------------------------------------------------------------------
    def close(self) -> None:
        for conn in (self._reader, self._writer):
            if conn is not None:
                conn.close()
        self._reader = self._writer = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
