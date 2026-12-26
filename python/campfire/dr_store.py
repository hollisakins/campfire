"""The local store of a data release.

A release the reader pulled lives under ``$CAMPFIRE_ROOT/dr/<tag>/``::

    release.json                      what the release is (the files route's answer and the
                                      bundle's release.json), the bundle kept, loaded_at
    README.md                         the citation sentence and the facts behind it
    bundle/campfire-<tag>.tar.gz      the release bundle as fetched (``dr_bundle.py``)
    meta/campfire.db                  the release store, built from the kept bundle
    products/<relpath>                the bytes (``campfire pull spec --dr``)

A release is its public tables, and the bundle carries them: every table as
ECSV, the data model they follow (``docs/data-model.json``), the release's
record (``release.json``) and the sha256 of every file (``SHA256SUMS``). A
release's data needs an account: the server serves it to any signed-in
account (and signed out only where it serves a release's data signed out).
A pulled release is opened, verified and read with no account and no network.

:func:`load_release` asks the files route for the release's record (with
the caller's credentials; a signed-out request where the server serves a
release's data signed out), which names the bundle with its address and full sha256 to
whoever it answers (an admin, for a release not yet published). A server
from before that answer is asked the bundle route, whose redirect's key
names the first 16 hex digits of the sha256. A kept bundle that matches is
not fetched again, a fetched one is checked against the hash, and every
member is then checked against ``SHA256SUMS``.

The store (:class:`ReleaseStore`) is derived from the kept bundle and nothing
else. Its tables are the release's own: the tables and columns of the
release's data model as the bundle states it, never today's ``model.json``,
so a release keeps the columns of its day. The client's queries
(``Campfire(dr=tag)``) are the live mirror's (``LocalStore``), so the tables
they read also carry the mirror's own columns (``MIRROR_ONLY``), filled from
the release's tables where they can be: an object's target names from its
spectra, a fit's field from its spectrum. A release carries no photometry: the
store has no cross-match or band table (``LIVE_ONLY_TABLES``) and its objects
no photometry columns, and the client refuses a photometry filter on a
release. The ``files`` table becomes the
``storage_objects`` the byte pull plans from (its ``content_hash`` is the
sha256 of the bytes a reader downloads) and ``release_manifest`` (each file's
address, stamp state and hashes), which the byte pull, ``campfire identify``
and ``campfire provenance check`` read.

A store records the layout it was built with (:data:`STORE_LAYOUT`). One built
by another client is rebuilt from the kept bundle when it is opened, offline;
the one piece of state that is not derived, which products are on disk
(``storage_objects.local_*``), is carried across. A release of a data model
this client does not read is refused with both names.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from .api.session import APISession
from .db.store import (_HAND_SCHEMA_SQL, _INDEXES, MIRROR_ONLY, MODEL_TABLES, LocalStore, SchemaMismatchError,
                       remove_side_files, table_columns, writes)
from .db.lock import write_lock
from . import model as _model
from .exceptions import DRLoadError

DR_DIRNAME = 'dr'
FORMAT_VERSIONS = (1,)
#: The layout of the release store this client builds. A store of another
#: layout is rebuilt from the kept bundle when it is opened: 1 = the tables of
#: the bundle under the release's data model (stores built from the per-stream
#: export files before it have no layout and no kept bundle).
STORE_LAYOUT = 1
_TAG_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$')
_LAYOUT_META = 'release_store_layout'
_COLUMNS_META = 'release_columns'
#: Tables of the store that are not the release's.
#: The column that tells the two parts of a store apart (a store holding a member's part).
PART_COLUMN = 'release_part'
PUBLIC, PROPRIETARY = 'public', 'proprietary'
#: The store of the release with the member's proprietary part (``meta/campfire.db`` is the release alone).
FULL_DB = 'campfire-proprietary.db'
_OWN_TABLES = {'_meta', 'storage_objects', 'object_lists', 'object_list_memberships', 'sync_log', 'release_manifest'}
#: The mirror's tables a release never has (its photometry is the live catalog's only).
LIVE_ONLY_TABLES = ('catalog_matches', 'photometry')

_RELEASE_MANIFEST_SQL = """
CREATE TABLE IF NOT EXISTS release_manifest (
    storage_key TEXT PRIMARY KEY,
    path TEXT,
    component TEXT,
    program_slug TEXT,
    field TEXT,
    product_type TEXT,
    spectrum_name TEXT,
    content_hash TEXT,
    science_hash TEXT,
    size_bytes INTEGER,
    archive_key TEXT,
    byte_state TEXT,
    stamped_hash TEXT,
    url TEXT
);
CREATE INDEX IF NOT EXISTS idx_rm_spectrum_name ON release_manifest(spectrum_name);
CREATE INDEX IF NOT EXISTS idx_rm_product_type ON release_manifest(product_type);
"""


def release_dir(data_dir: Path, tag: str) -> Path:
    """``<data_dir>/dr/<tag>`` (the tag is validated: it names a directory)."""
    if not _TAG_RE.match(tag or ''):
        raise DRLoadError(f"invalid release tag {tag!r}")
    return Path(data_dir) / DR_DIRNAME / tag


def bundle_path(root: Path, tag: str) -> Path:
    """Where the release's bundle is kept: ``<root>/bundle/campfire-<tag>.tar.gz``."""
    return Path(root) / 'bundle' / f'campfire-{tag}.tar.gz'


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_release_json(root: Path) -> Optional[dict]:
    p = Path(root) / 'release.json'
    if not p.exists():
        return None
    with open(p, encoding='utf-8') as f:
        return json.load(f)


def pulled_releases(data_dir: Path) -> list[dict]:
    """The records (``release.json``) of the releases on this machine, newest
    published first."""
    records = []
    for path in sorted((Path(data_dir) / DR_DIRNAME).glob('*/release.json')):
        try:
            record = read_release_json(path.parent)
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and record.get('tag') == path.parent.name:
            records.append(record)
    return sorted(records, key=lambda r: str(r.get('published_at') or ''), reverse=True)


def newest_pulled(data_dir: Path) -> Optional[str]:
    """The newest published spectroscopic release on this machine, or None."""
    return next((r['tag'] for r in pulled_releases(data_dir)
                 if r.get('published_at') and (r.get('scope') or 'nirspec') == 'nirspec'), None)


# ---------------------------------------------------------------------------
# sessions: a release's data needs an account, unless the server serves it
# signed out
# ---------------------------------------------------------------------------

#: What a command says when a release's data is asked for with no login and
#: the server answers that it needs an account (a 401).
NOT_LOGGED_IN_RELEASES = "Not logged in. Data releases need a CAMPFIRE account."


class SignedOutSession(APISession):
    """An ``APISession`` with no credentials: what reads a published release
    on a machine with no login. The release routes answer it only where the
    server serves a release's data signed out; otherwise a 401, which the
    commands turn into :data:`NOT_LOGGED_IN_RELEASES`."""

    def _load_credentials(self) -> None:
        self._token_manager = None
        self._auth_type = None
        self._auth_token = None

    def _update_auth_header(self) -> None:
        self._session.headers.pop('Authorization', None)


def has_credentials(base_url: str) -> bool:
    """Whether this machine holds a login for *base_url*."""
    from .auth.tokens import TokenManager
    return TokenManager(base_url).has_credentials()


def site_url(base_url: str) -> str:
    """The site a ``.../api/v1`` base url belongs to."""
    base = base_url.rstrip('/')
    return base[:-len('/api/v1')] if base.endswith('/api/v1') else base


# ---------------------------------------------------------------------------
# data models
# ---------------------------------------------------------------------------

def check_data_model(data_model: Optional[str], tag: str, install: Optional[str] = None) -> str:
    """*data_model* (``spectroscopy/1``) when this client reads it, else a
    :class:`DRLoadError` naming the release's model and the client's."""
    known = _model.models()
    name, _, version = str(data_model or '').partition('/')
    if name in known and version.isdigit() and int(version) == known[name]:
        return f'{name}/{known[name]}'
    reads = ', '.join(f'{m}/{v}' for m, v in sorted(known.items()))
    hint = f" ({install})" if install else " (update campfire-jwst)"
    raise DRLoadError(f"release {tag} is data model {data_model or 'unknown'}; this client reads {reads}{hint}")


# ---------------------------------------------------------------------------
# the bundle
# ---------------------------------------------------------------------------

def bundle_members(data: bytes, tag: str) -> dict[str, bytes]:
    """The files of a bundle archive, each checked against its ``SHA256SUMS``
    (every member listed, every listed file present), its ``release.json``
    naming *tag*."""
    from .dr_index import read_bundle
    try:
        members = read_bundle(data)
    except Exception as e:  # noqa: BLE001 - a damaged archive
        raise DRLoadError(f"the bundle of release {tag} is not a readable archive: {e}") from e
    sums = members.get('SHA256SUMS')
    if sums is None:
        raise DRLoadError(f"the bundle of release {tag} has no SHA256SUMS")
    listed: dict[str, str] = {}
    for line in sums.decode('utf-8').splitlines():
        if line.strip():
            digest, _, path = line.partition('  ')
            listed[path] = digest.strip()
    for path, data_ in members.items():
        if path == 'SHA256SUMS':
            continue
        if path not in listed:
            raise DRLoadError(f"the bundle of release {tag}: {path} is not in SHA256SUMS")
        if _sha256_hex(data_) != listed[path]:
            raise DRLoadError(f"the bundle of release {tag}: {path} does not match SHA256SUMS")
    missing = sorted(set(listed) - set(members))
    if missing:
        raise DRLoadError(f"the bundle of release {tag} lacks {', '.join(missing[:5])}")
    try:
        record = json.loads(members['release.json'])
        json.loads(members['docs/data-model.json'])
    except (KeyError, ValueError) as e:
        raise DRLoadError(f"the bundle of release {tag} has no readable {e}") from e
    if record.get('tag') != tag:
        raise DRLoadError(f"the bundle fetched for release {tag} is the bundle of {record.get('tag')!r}")
    return members


def read_kept_bundle(root: Path, tag: str, sha256: Optional[str] = None) -> dict[str, bytes]:
    """The members of the bundle kept under *root*, checked (against *sha256*,
    ``sha256:<hex>``, when given, and against its own ``SHA256SUMS``)."""
    path = bundle_path(root, tag)
    if not path.exists():
        raise DRLoadError(f"release {tag} has no bundle on this machine; run `campfire pull spec --dr {tag}`")
    data = path.read_bytes()
    if sha256 and 'sha256:' + _sha256_hex(data) != sha256:
        raise DRLoadError(f"the kept bundle of release {tag} is not the one it was loaded from; "
                          f"run `campfire pull spec --dr {tag}`")
    return bundle_members(data, tag)


def _bundle_location(session, tag: str) -> str:
    """Where the bundle of *tag* is served (the bundle route's redirect)."""
    resp = session.get(f"{site_url(session.base_url)}/api/dr/bundle?tag={tag}", timeout=60,
                       allow_redirects=False)
    if resp.status_code == 404:
        raise DRLoadError(f"release {tag} has no bundle you may read (not published, or its bundle is not built)")
    if resp.status_code not in (301, 302, 303, 307, 308) or not resp.headers.get('Location'):
        resp.raise_for_status()
        raise DRLoadError(f"the bundle route answered {resp.status_code} for release {tag}, not a redirect")
    return resp.headers['Location']


def _bundle_sha16(location: str, tag: str) -> str:
    """The sha256 prefix the bundle's key names (``dr/<tag>/bundle/<sha16>/campfire-<tag>.tar.gz``)."""
    from urllib.parse import unquote, urlparse
    m = re.search(rf'/dr/{re.escape(tag)}/bundle/([0-9a-f]{{16}})/campfire-{re.escape(tag)}\.tar\.gz$',
                  unquote(urlparse(location).path))
    if not m:
        raise DRLoadError(f"the bundle of release {tag} is served from an address that names no hash: {location}")
    return m.group(1)


def _default_fetch(url: str, dest: Path) -> None:
    """Stream a presigned url to *dest* (a plain GET: the url carries its auth)."""
    import requests
    with requests.get(url, stream=True, timeout=300) as r:
        r.raise_for_status()
        with open(dest, 'wb') as f:
            for chunk in r.iter_content(chunk_size=1 << 20):
                f.write(chunk)


# ---------------------------------------------------------------------------
# the store
# ---------------------------------------------------------------------------

class ReleaseStoreOutdated(SchemaMismatchError):
    """The release store was built by another client (another layout)."""


def _key_scope(storage_key: str) -> dict:
    """What the layout reads off a key: the NIRCam filter (so ``pull --dr
    --filters`` narrows mosaics as a live pull does), observation and field.
    Empty for a key the layout does not know."""
    try:
        from campfire_layout import parse_key
        pk = parse_key(storage_key)
    except Exception:  # noqa: BLE001 - not a layout key: nothing to read
        return {}
    sc = pk.scope
    return {'filter': getattr(sc, 'filt', None), 'observation': getattr(sc, 'obs', None),
            'field': getattr(sc, 'field', None)}


def storage_key_of(path: str) -> str:
    """The storage key of a file of the release from its path in the release
    (the file list writes a key under ``data/products/`` without that prefix)."""
    key = 'data/products/' + path
    try:
        from campfire_layout import parse_key
        parse_key(key)
    except Exception:  # noqa: BLE001 - not a products key: the path is the key
        return path
    return key


def _compressed(key: str) -> bool:
    try:
        from campfire_layout import is_compressed_key
        return bool(is_compressed_key(key))
    except Exception:  # noqa: BLE001
        return False


class ReleaseStore(LocalStore):
    """The store of one pulled release: a ``LocalStore`` (so the client's
    queries run on it unchanged) whose tables are defined by the release's
    data model, built from the kept bundle (:meth:`build`). Opening a store of
    another layout raises :class:`ReleaseStoreOutdated` (``open_store``
    rebuilds it)."""

    def __init__(self, db_path: Path, *, _tables: Optional[list] = None):
        self._building = _tables
        super().__init__(Path(db_path))

    def _init_schema(self) -> None:
        has_meta = self._has_meta()
        if self._building is not None:
            if has_meta:
                raise DRLoadError(f"{self.db_path} exists: a release store is built into a new file")
            with self.writing():
                self._create(self._building)
        else:
            layout = self.get_meta(_LAYOUT_META) if has_meta else None
            if layout != str(STORE_LAYOUT):
                raise ReleaseStoreOutdated(self.db_path, f"release store layout {layout}",
                                           f"release store layout {STORE_LAYOUT}")
            self._cols = {t: [tuple(c) for c in cols]
                          for t, cols in json.loads(self.get_meta(_COLUMNS_META) or '{}').items()}
        self._types = {t: dict(cols) for t, cols in self._cols.items()}

    def _create(self, tables: list) -> None:
        """The tables of the store: the release's (with the mirror's own
        columns on those the queries read), the mirror's tables it lacks as
        the mirror has them (never the photometry ones), and the store's own."""
        self._conn.executescript(_HAND_SCHEMA_SQL + _RELEASE_MANIFEST_SQL)
        cols: dict[str, list] = {}
        keys: dict[str, list] = {}
        for t in tables:
            if t['name'] in _OWN_TABLES:
                raise DRLoadError(f"the release has a table named {t['name']}, which the store keeps for itself")
            c = [(x['name'], x['type']) for x in t['columns']]
            have = {n for n, _ in c}
            c += [(n, ty) for n, ty in MIRROR_ONLY.get(t['name'], []) if n not in have]
            cols[t['name']], keys[t['name']] = c, list(t.get('key') or [])
        for name in MODEL_TABLES:
            if name not in cols and name not in LIVE_ONLY_TABLES:
                cols[name], keys[name] = table_columns(name), _model.key(name)
        for name, c in cols.items():
            decl = [f'"{n}" {_model.sqlite_type(ty)}' for n, ty in c]
            if keys[name]:
                decl.append('PRIMARY KEY (' + ', '.join(f'"{k}"' for k in keys[name]) + ')')
            self._conn.execute(f'CREATE TABLE "{name}" (' + ', '.join(decl) + ')')
            present = {n for n, _ in c}
            for col in _INDEXES.get(name, []):
                if col in present:
                    self._conn.execute(f'CREATE INDEX "idx_{name}_{col}" ON "{name}"("{col}")')
        self._cols = cols
        self._conn.executemany("INSERT OR REPLACE INTO _meta (key, value) VALUES (?, ?)",
                               [(_LAYOUT_META, str(STORE_LAYOUT)),
                                (_COLUMNS_META, json.dumps({t: [list(x) for x in c] for t, c in cols.items()}))])

    @writes
    def _write(self, table: str, records, *, replace: bool = True) -> int:
        """``LocalStore._write`` with the column names quoted: a release's
        tables are named by its data model, a wide table's columns by its bands.
        With ``replace=False`` a row whose key is already there is left alone."""
        from .db.store import _FILL
        cols = self._cols[table]
        fill = _FILL.get(table, {})
        sql = (f'INSERT OR {"REPLACE" if replace else "IGNORE"} INTO "{table}" (' + ', '.join(f'"{n}"' for n, _ in cols) + ') '
               f"VALUES ({','.join('?' * len(cols))})")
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

    def _has(self, table: str, *columns: str) -> bool:
        return table in self._types and all(c in self._types[table] for c in columns)

    @classmethod
    def build(cls, db_path: Path, members: dict[str, bytes], *, tag: str, bundle_sha256: str) -> tuple['ReleaseStore', dict]:
        """A new store at *db_path* from a verified bundle's *members*:
        ``(store, {table: rows})``."""
        from .dr_index import IndexBuildError, index_tables
        record = json.loads(members['release.json'])
        try:
            data_model, tables = index_tables(members)
        except IndexBuildError as e:
            raise DRLoadError(f"the bundle of release {tag}: {e}") from e
        check_data_model(data_model, tag, record.get('install'))
        store = cls(db_path, _tables=tables)
        try:
            counts = {}
            with store.writing():
                for t in tables:
                    floats = [c['name'] for c in t['columns'] if c['type'] == 'float64']
                    rows = t['records']
                    for r in rows:
                        for c in floats:      # the index loader spells a non-finite float as text
                            if isinstance(r.get(c), str):
                                r[c] = float(r[c])
                    counts[t['name']] = store._write(t['name'], rows)
                store._derive(record)
                store.set_meta('release_tag', tag)
                store.set_meta('release_bundle', bundle_sha256)
                store.set_meta('release_data_model', data_model)
                store.set_meta('release_loaded_at', datetime.now(timezone.utc).isoformat())
        except BaseException:
            store.close()
            raise
        return store, counts

    def _derive(self, record: dict) -> None:
        """The mirror's own columns the queries read, from the release's
        tables, then the file tables (``storage_objects``, ``release_manifest``)."""
        x = self._conn.execute
        if self._has('objects', 'member_target_names') and self._has('spectra', 'target_name', 'object_id'):
            x("""UPDATE objects SET member_target_names = (
                     SELECT json_group_array(target_name) FROM (
                         SELECT DISTINCT s.target_name FROM spectra s
                          WHERE s.object_id = objects.object_id AND s.target_name IS NOT NULL
                          ORDER BY s.target_name))""")
        if self._has('line_fits', 'field', 'current_object_name') and self._has('spectra', 'field', 'object_name'):
            x("""UPDATE line_fits SET
                     field = (SELECT s.field FROM spectra s WHERE s.spectrum_id = line_fits.spectrum_id),
                     current_object_name = (SELECT s.object_name FROM spectra s
                                             WHERE s.spectrum_id = line_fits.spectrum_id)""")
        if self._has('files', 'path'):
            self._load_files(record)

    def _load_files(self, record: dict) -> None:
        """``storage_objects`` and ``release_manifest`` from the ``files`` table.
        A file downloads as the bytes its ``sha256`` names (a stamped copy's
        when stamped); a gzipped file (a mosaic) lands decompressed, so the
        store carries the frozen hash of the decompressed file
        (``decompressed_sha256``), which the download engine checks after
        decompressing."""
        base = str(((record.get('files') or {}).get('download_base')) or '').rstrip('/')
        spectra = {}
        if self._has('spectra', 'spectrum_name', 'observation', 'field', 'file_hash'):
            spectra = {r['spectrum_name']: dict(r) for r in self._conn.execute(
                "SELECT spectrum_name, observation, field, file_hash FROM spectra")}
        storage, manifest = [], []
        for f in self._conn.execute('SELECT * FROM files'):
            f = dict(f)
            key = storage_key_of(f['path'])
            sha = f"sha256:{f['sha256']}" if f.get('sha256') else None
            stamped = bool(f.get('stamped'))
            s = spectra.get(f.get('spectrum_name')) or {}
            ks = _key_scope(key)
            url = f.get('url') or None
            if _compressed(key):
                # it lands decompressed: verified against the frozen hash of the decompressed file
                sha = f"sha256:{f['decompressed_sha256']}" if f.get('decompressed_sha256') else None
            storage.append({
                'storage_key': key, 'content_hash': sha,
                'size_bytes': f.get('size_bytes'), 'product_type': f.get('product_type'),
                'instrument': f.get('instrument'), 'status': 'active',
                'observation': s.get('observation') or ks.get('observation'),
                'field': f.get('field') or s.get('field') or ks.get('field'),
                'filter': ks.get('filter'), 'spectrum_name': f.get('spectrum_name'),
            })
            manifest.append((
                key, f['path'], f.get('component'), f.get('program_slug'), f.get('field'), f.get('product_type'),
                f.get('spectrum_name'),
                (s.get('file_hash') if stamped else sha),
                f.get('science_hash') or None, f.get('size_bytes'),
                url[len(base) + 1:] if url and base and url.startswith(base + '/') else None,
                'stamped' if stamped else ('copied' if url else None),
                sha if stamped else None, url))
        self.upsert_storage_objects(storage)
        self._conn.executemany(
            """INSERT OR REPLACE INTO release_manifest
               (storage_key, path, component, program_slug, field, product_type, spectrum_name, content_hash,
                science_hash, size_bytes, archive_key, byte_state, stamped_hash, url)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", manifest)

    @writes
    def add_part(self, rows: dict[str, list[dict]], record: dict, fetched: dict) -> dict:
        """Add a member's proprietary part (``dr_member.part_rows``) to the
        store: each table that receives rows gains a ``release_part`` column,
        ``public`` on the release's rows and ``proprietary`` on the part's. An
        object the release also holds takes the part's row (its aggregates
        cover the member's spectra, as the snapshot browser shows it); a row of
        any other table the release already holds is kept as the release's.
        Returns ``{table: rows added}``."""
        counts = {}
        for table, recs in rows.items():
            if table not in self._cols:
                continue
            if PART_COLUMN not in self._types[table]:
                self._conn.execute(f'ALTER TABLE "{table}" ADD COLUMN "{PART_COLUMN}" TEXT DEFAULT \'public\'')
                self._cols[table] = list(self._cols[table]) + [(PART_COLUMN, 'string')]
                self._types[table] = dict(self._cols[table])
            before = self._conn.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
            self._write(table, [{**r, PART_COLUMN: PROPRIETARY} for r in recs], replace=(table == 'objects'))
            after = self._conn.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
            counts[table] = (len(recs) if table == 'objects' else after - before)
        self._derive(record)
        self.set_meta(_COLUMNS_META, json.dumps({t: [list(x) for x in c] for t, c in self._cols.items()}))
        self.set_meta('release_part_fetched_at', fetched.get('fetched_at') or '')
        self.set_meta('release_part_programs', json.dumps(fetched.get('programs') or []))
        return counts

    def get_photometry_for_object(self, object_name: str) -> Optional[dict]:
        """None: a release carries no photometry."""
        return None

    def query_objects(self, **filters) -> list[dict]:
        if filters.get('sort') not in self._types.get('objects', {}):
            filters['sort'] = 'object_name'      # a sort the release has no column for (photo_z)
        return super().query_objects(**filters)

    def part_programs(self) -> list[str]:
        """The proprietary programs this store holds beside the release (none for the release alone)."""
        return json.loads(self.get_meta('release_part_programs') or '[]')

    def file_urls(self, keys) -> dict[str, str]:
        """``{storage_key: address}`` of the files among *keys* the release
        serves at a public address (its public pool)."""
        out: dict[str, str] = {}
        keys = list(keys)
        for chunk in self._chunks(keys):
            for r in self._conn.execute(
                    f"SELECT storage_key, url FROM release_manifest WHERE storage_key IN ({','.join('?' * len(chunk))}) "
                    "AND url IS NOT NULL", chunk):
                out[r[0]] = r[1]
        return out

    def held_programs(self) -> list[str]:
        """The programs whose spectra the release holds."""
        if not self._has('spectra', 'program_slug'):
            return []
        return [r[0] for r in self._conn.execute(
            "SELECT DISTINCT program_slug FROM spectra WHERE program_slug IS NOT NULL ORDER BY program_slug")]


class ReleaseFiles:
    """What the download engine asks for urls (``presign_keys``). With *api*
    (a signed-in client), every file through the release-aware presign
    (``?dr=<tag>``), which answers only the release's archived copies the
    caller may read (the public release's and the proprietary data they have
    access to): the urls it returns are fetched with no credential. Without
    one (no login), a file of the public release from the release's own
    address (its public pool), which the server answers signed out only
    where it serves a release's data signed out."""

    def __init__(self, store: ReleaseStore, api=None):
        self._store = store
        self._api = api

    def presign_keys(self, keys, dr: Optional[str] = None) -> dict[str, str]:
        keys = list(keys)
        if self._api is not None and dr:
            return dict(self._api.presign_keys(keys, dr=dr))
        return self._store.file_urls(keys)


def _carry_local_state(db_path: Path) -> list[dict]:
    """The ``storage_objects.local_*`` rows of an existing store (what is on
    disk), read without any layout check so a store of another client still
    yields them. A store without that table carries nothing; one that cannot
    be read raises, so a rebuild never forgets what is on disk."""
    import sqlite3
    if not db_path.exists():
        return []
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(storage_objects)")}
        want = ("storage_key", "local_path", "local_file_hash", "local_file_size", "local_file_mtime")
        if not {"storage_key", "local_path"} <= cols:
            return []
        rows = conn.execute(
            f"SELECT {', '.join(c if c in cols else f'NULL AS {c}' for c in want)} "
            "FROM storage_objects WHERE local_path IS NOT NULL").fetchall()
        return [dict(r) for r in rows]
    except sqlite3.OperationalError:
        raise                # locked, I/O: the state is there and was not read
    except sqlite3.DatabaseError:
        return []            # not a database: nothing to carry, the rebuild replaces it
    finally:
        conn.close()


def _rebuild(root: Path, tag: str, members: dict[str, bytes], bundle_sha256: str, *,
             part: Optional[tuple[dict, dict]] = None) -> dict:
    """Build a store fresh beside the old one and swap it in, carrying
    ``local_*``; a failed build leaves the previous store. Without *part*, the
    release's store (``meta/campfire.db``) from the bundle's *members*; with
    *part* (``(fetched.json, {table: rows})`` of ``dr_member.read_part``), the
    store of the release with that proprietary part (``meta/{FULL_DB}``).
    Returns the row counts (the part's under ``proprietary``)."""
    db_path = root / 'meta' / ('campfire.db' if part is None else FULL_DB)
    (root / 'meta').mkdir(parents=True, exist_ok=True)
    with write_lock(db_path):
        return _rebuild_locked(root, db_path, tag, members, bundle_sha256, part)


def _rebuild_locked(root: Path, db_path: Path, tag: str, members: dict[str, bytes], bundle_sha256: str,
                    part: Optional[tuple[dict, dict]]) -> dict:
    # what is on disk: the two stores share the products/ tree
    local_state = _carry_local_state(root / 'meta' / 'campfire.db') + _carry_local_state(root / 'meta' / FULL_DB)
    tmpdir = Path(tempfile.mkdtemp(prefix='campfire-db-', dir=root / 'meta'))
    try:
        fresh, counts = ReleaseStore.build(tmpdir / 'campfire.db', members, tag=tag, bundle_sha256=bundle_sha256)
        try:
            if part is not None:
                from .dr_member import part_rows
                fetched, tables = part
                counts = {**counts, 'proprietary': fresh.add_part(part_rows(tables), json.loads(members['release.json']),
                                                                  fetched)}
            # one row per key (the two stores share most keys), one transaction
            fresh.mark_objects_synced({r['storage_key']: r for r in local_state}.values())
        finally:
            fresh.close()
        remove_side_files(db_path)
        os.replace(tmpdir / 'campfire.db', db_path)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return counts


def _kept_bundle(root: Path, tag: str, rec: dict) -> tuple[dict, str]:
    sha = (rec.get('bundle') or {}).get('sha256')
    if not sha and not bundle_path(root, tag).exists():
        raise DRLoadError(f"the store of release {tag} was built by an older client from files this client no "
                          f"longer reads; run `campfire pull spec --dr {tag}` once to rebuild it")
    members = read_kept_bundle(root, tag, sha)
    return members, sha or 'sha256:' + _sha256_hex(bundle_path(root, tag).read_bytes())


def _current(db_path: Path, bundle_sha: Optional[str], fetched_at: Optional[str]) -> Optional[ReleaseStore]:
    """The store at *db_path* when it is of this layout and built from that
    bundle (and that part), else None."""
    if not db_path.exists():
        return None
    try:
        store = ReleaseStore(db_path)
    except ReleaseStoreOutdated:
        return None
    if ((bundle_sha and store.get_meta('release_bundle') != bundle_sha)
            or (fetched_at is not None and store.get_meta('release_part_fetched_at') != fetched_at)):
        store.close()
        return None
    return store


def open_store(root: Path, *, public_only: bool = False) -> ReleaseStore:
    """The store of the release under *root*: with the member's proprietary
    part when this machine holds one (``dr_member``), the release alone with
    *public_only* or when it holds none. A store built by another client
    (another layout), or from another bundle or part, is rebuilt first from
    the kept files, with no network; a release whose data model this client
    does not read is refused (``DRLoadError``)."""
    from .dr_member import has_part, read_fetched, read_part
    root = Path(root)
    tag = root.name
    rec = read_release_json(root) or {}
    if rec.get('data_model'):
        check_data_model(rec['data_model'], tag, rec.get('install'))
    bundle_sha = (rec.get('bundle') or {}).get('sha256')
    if not public_only and has_part(root):
        fetched = read_fetched(root) or {}
        store = _current(root / 'meta' / FULL_DB, bundle_sha, fetched.get('fetched_at') or '')
        if store is not None:
            return store
        members, sha = _kept_bundle(root, tag, rec)
        _rebuild(root, tag, members, sha, part=read_part(root))
        return ReleaseStore(root / 'meta' / FULL_DB)
    db_path = root / 'meta' / 'campfire.db'
    store = _current(db_path, None, None)
    if store is not None:
        return store
    members, sha = _kept_bundle(root, tag, rec)
    _rebuild(root, tag, members, sha)
    return ReleaseStore(db_path)


def sync_local_state(src: ReleaseStore, dst: ReleaseStore) -> None:
    """Record on *dst* the files *src* knows are on disk (the two stores of a
    release share its products/ tree)."""
    dst.mark_objects_synced(
        dict(r) for r in src._conn.execute(
            "SELECT storage_key, local_path, local_file_hash, local_file_size, local_file_mtime "
            "FROM storage_objects WHERE local_path IS NOT NULL").fetchall())


# ---------------------------------------------------------------------------
# loading
# ---------------------------------------------------------------------------

@dataclass
class ReleaseLoadReport:
    tag: str
    fetched: list = field(default_factory=list)   # what was downloaded ('bundle')
    kept: list = field(default_factory=list)      # already on disk and verified
    rebuilt: bool = False
    counts: dict = field(default_factory=dict)
    #: the member's proprietary part fetched by this load: ``{programs, counts, fetched_at}``, or None
    part: Optional[dict] = None

    def as_dict(self) -> dict:
        return {'tag': self.tag, 'fetched': self.fetched, 'kept': self.kept,
                'rebuilt': self.rebuilt, 'counts': self.counts, 'part': self.part}


#: What the local ``release.json`` keeps of the files route's answer.
_RECORD_KEYS = ('tag', 'scope', 'field', 'version_label', 'state', 'format_version', 'components', 'counts',
                'frozen_at', 'published_at', 'doi', 'concept_doi', 'doi_rehearsal', 'authors', 'notes',
                'known_issues', 'complete', 'programs')
#: What it takes from the bundle's own ``release.json`` (the files route's
#: answer wins where both say something: authors stay editable after publication).
_BUNDLE_KEYS = ('name', 'data_model', 'install', 'license', 'license_url', 'scope', 'field', 'frozen_at',
                'published_at', 'doi', 'doi_rehearsal', 'authors')


def load_release(session, tag: str, *, data_dir: Optional[Path] = None,
                 fetch: Optional[Callable[[str, Path], None]] = None,
                 log: Optional[Callable[[str], None]] = None, proprietary: bool = True) -> ReleaseLoadReport:
    """Fetch (or verify) the bundle of *tag* and build the release store from
    it. *session* is signed out or the caller's (``SignedOutSession`` /
    ``APISession``). Idempotent: a kept bundle that is still the served one is
    not fetched again, and the store is rebuilt only when the bundle changed
    or the store is of another layout. With a signed-in *session* (and
    *proprietary*), the caller's proprietary part of the release is fetched
    again too (``dr_member.fetch_part``) and the store holding both is built;
    signed out, or with ``proprietary=False``, a part kept from an earlier
    pull is left as it is. Returns what was done."""
    from .config import resolve_data_dir
    from .dr import fetch_files

    data_dir = Path(data_dir) if data_dir else resolve_data_dir()
    root = release_dir(data_dir, tag)
    import requests
    try:
        info = fetch_files(session, tag)
    except requests.HTTPError as e:
        if e.response is not None and e.response.status_code == 401:
            raise DRLoadError(f"{NOT_LOGGED_IN_RELEASES} Run: campfire login" if isinstance(session, SignedOutSession)
                              else f"release {tag}: the server refused your login (campfire login)") from e
        raise
    except RuntimeError as e:
        raise DRLoadError(str(e)) from e
    fmt = info.get('format_version')
    if fmt not in FORMAT_VERSIONS:
        raise DRLoadError(f"release {tag} is export format version {fmt!r}; this client reads "
                          f"{', '.join(str(v) for v in FORMAT_VERSIONS)} (update campfire)")
    recorded = info.get('bundle')
    if 'bundle' in info and not recorded:
        raise DRLoadError(f"release {tag} has no bundle yet (it is not built)")
    if isinstance(recorded, dict) and recorded.get('url') and str(recorded.get('sha256') or '').startswith('sha256:'):
        # the files route names the bundle with its full sha256
        location, want = recorded['url'], str(recorded['sha256'])[len('sha256:'):]

        def matches(data: bytes) -> bool:
            return _sha256_hex(data) == want
    else:
        # a server from before: the bundle route's redirect, whose key names the first 16 hex digits
        location = _bundle_location(session, tag)
        want = _bundle_sha16(location, tag)

        def matches(data: bytes) -> bool:
            return _sha256_hex(data).startswith(want)

    report = ReleaseLoadReport(tag=tag)
    kept = bundle_path(root, tag)
    data = kept.read_bytes() if kept.exists() else None
    if data is not None and matches(data):
        report.kept.append('bundle')
        tmp = None
    else:
        kept.parent.mkdir(parents=True, exist_ok=True)
        tmp = kept.with_name(kept.name + '.part')
        try:
            (fetch or _default_fetch)(location, tmp)
            data = tmp.read_bytes()
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        if not matches(data):
            raise DRLoadError(f"the bundle of release {tag} does not match the hash the server gives for it")
        members = bundle_members(data, tag)
        record = json.loads(members['release.json'])
        data_model = check_data_model(record.get('data_model'), tag, record.get('install'))
    except BaseException:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        raise
    if tmp is not None:
        os.replace(tmp, kept)
        report.fetched.append('bundle')
        if log:
            log(f"  fetched the bundle ({len(data)} bytes)")
    bundle_sha256 = 'sha256:' + _sha256_hex(data)
    (root / 'products').mkdir(parents=True, exist_ok=True)

    db_path = root / 'meta' / 'campfire.db'
    store = None
    if db_path.exists():
        try:
            store = ReleaseStore(db_path)
        except ReleaseStoreOutdated:
            store = None
        else:
            if store.get_meta('release_bundle') != bundle_sha256 or store.get_meta('release_tag') != tag:
                store.close()
                store = None
    if store is None:
        report.counts = _rebuild(root, tag, members, bundle_sha256)
        report.rebuilt = True
    else:
        store.close()
        report.counts = dict((read_release_json(root) or {}).get('counts_loaded') or {})

    meta = {k: record.get(k) for k in _BUNDLE_KEYS}
    meta.update({k: info.get(k) for k in _RECORD_KEYS if info.get(k) is not None or k not in meta})
    meta['tag'] = tag
    meta['data_model'] = data_model
    meta['bundle'] = {'sha256': bundle_sha256, 'size_bytes': len(data), 'path': str(kept.relative_to(root))}
    meta['loaded_at'] = datetime.now(timezone.utc).isoformat()
    meta['store_layout'] = STORE_LAYOUT
    meta['counts_loaded'] = report.counts
    s = ReleaseStore(db_path)
    try:
        meta['held_programs'] = s.held_programs()
        tmp = root / 'release.json.part'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(meta, f, indent=2, sort_keys=True)
        os.replace(tmp, root / 'release.json')
    finally:
        s.close()
    _write_readme(root, meta, log)

    if proprietary and not isinstance(session, SignedOutSession):
        from .dr_member import fetch_part, read_part
        fetched = fetch_part(session, tag, root, meta['held_programs'], frozen_at=meta.get('frozen_at'), log=log)
        if fetched is None:
            (root / 'meta' / FULL_DB).unlink(missing_ok=True)
            remove_side_files(root / 'meta' / FULL_DB)
        else:
            counts = _rebuild(root, tag, members, bundle_sha256, part=read_part(root))
            report.part = {'programs': fetched['programs'], 'counts': counts.get('proprietary') or {},
                           'fetched_at': fetched['fetched_at']}
        _write_readme(root, meta, log)       # the proprietary data as now kept (or no longer)
    return report


def _write_readme(root: Path, meta: dict, log: Optional[Callable[[str], None]]) -> None:
    """The citation sentence at the top of the tree, as ``campfire cite`` /
    ``Campfire(dr=tag).cite()`` gives it: with the proprietary data kept on
    this machine when there is any (``cite.with_part`` on the store of both,
    whichever pull left it there), else the release alone. A courtesy, never
    a reason to fail a load."""
    from .cite import versions_from_store, with_part, write_readme
    from .dr_member import has_part
    try:
        store = open_store(root) if has_part(root) else ReleaseStore(root / 'meta' / 'campfire.db')
        try:
            release = with_part(meta, store) if store.part_programs() else meta
            write_readme(root, release, versions_of=lambda progs: versions_from_store(store, progs))
        finally:
            store.close()
    except Exception as e:  # noqa: BLE001
        if log:
            log(f"  (README not written: {e})")
