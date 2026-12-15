"""The proprietary part of a pulled release: a member's programs frozen with it.

A data release is its public data (``dr_store.py``: the bundle, citable and
verified against its checksums). The same freeze also holds the programs that
were proprietary then. A signed-in member reads those in the portal through
the release's snapshot (``/snapshots/<tag>``, schema ``snap_<tag>``, rows under
the live tables' row rules over the programs public at the freeze: a program
proprietary then is read by its members only, even after it is made public,
and membership is today's), with the "Include proprietary data" switch on the
release's pages. A pull gives the
same rows and no others, through the same path: the snapshot routes
(``/api/v1/dr/<tag>/snapshot`` and ``.../snapshot/<table>``) run
``snapshot_summary`` / ``snapshot_query`` as the caller, so the database's row
rules decide what comes back.

What is fetched (:func:`fetch_part`): the programs of the snapshot this account
reads that are not among the release's public programs (``P``: the programs
proprietary at the freeze it is a member of). A snapshot is only for an
account with such a membership (or an admin): for anyone else the routes
answer 404, as for no snapshot, and the pull is the release alone. Then
their rows:

    programs, observations, spectra, targets, manifest   program_slug in P
    objects                                              of those targets
    line_fits, lines                                     of those spectra
    shutters                                             of those targets

(No photometry: a release and the proprietary data beside it carry none.)

Kept as fetched, one gzipped JSON Lines file per table, beside the bundle::

    dr/<tag>/proprietary/<table>.jsonl.gz
    dr/<tag>/proprietary/fetched.json    what was fetched: when, the programs, the rows
                                         and sha256 of each file, the snapshot's totals

These rows have no public checksum: ``fetched.json`` records what this pull
received, so a later rebuild checks the files against it (that they are the
files this machine fetched), not against anything the server signed.

:func:`part_rows` turns the snapshot's rows (the live tables' columns,
``workspace/1``) into rows of the release's tables, as the release builder does
with the same frozen rows: the spectrum's object and field from its target, a
fit's spectrum name, target, grating, program and observation from its
spectrum, a line's spectrum name and fitted object from its fit, an
observation's pointings numbered as
``dr_draft.program_tables`` numbers them, and the file list through
``dr_bundle.file_rows``. Columns are then the release's own (the store writes
the columns of the release's data model and nothing else). Not given to a
member, because the snapshot does not hold them: ``objects.filters`` and
``objects.redshift_source``.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from .exceptions import AuthenticationError, DRLoadError

PART_DIR = 'proprietary'
FETCHED = 'fetched.json'
#: The snapshot tables fetched, in fetch order (a table's rows select those of the next).
TABLES = ('programs', 'observations', 'spectra', 'targets', 'manifest', 'objects', 'line_fits', 'lines',
          'shutters')
#: Columns of the snapshot's rows the release has no use for (the spectra's thumbnails are large).
_DROP = {'thumbnail_svg_fnu', 'thumbnail_svg_flambda', 'search_text'}
#: Values per ``in`` node, at most; each node is also held to the encoded
#: size of ``deploy.url_batches`` (the tree travels in the URL, and a tree is
#: at most 20 kB).
CHUNK = 400
PAGE = 1000


def part_dir(root: Path) -> Path:
    return Path(root) / PART_DIR


def has_part(root: Path) -> bool:
    return (part_dir(root) / FETCHED).exists()


def read_fetched(root: Path) -> Optional[dict]:
    p = part_dir(root) / FETCHED
    return json.loads(p.read_text(encoding='utf-8')) if p.exists() else None


# ---------------------------------------------------------------------------
# fetching
# ---------------------------------------------------------------------------

def _get(session, tag: str, path: str, params: Optional[dict] = None):
    """The route's JSON answer, or None for a 404: no sealed snapshot, or none
    for this account (the only answer that means "nothing for this caller").
    A refused credential raises, as does any other failure, so a kept part is
    never removed on an answer that says nothing about the caller's programs.
    The body of a failed answer is not shown (this module has no debug output)."""
    resp = session.get(path, params=params, timeout=120)
    if resp.status_code == 404:
        return None
    if resp.status_code == 401:
        raise AuthenticationError("Invalid or expired token. Run 'campfire login' to re-authenticate.")
    if resp.status_code == 403:
        # the snapshot routes never answer 403 (a non-member gets 404): a proxy's refusal, not the database's
        raise AuthenticationError(f"Access denied while fetching proprietary data for release {tag}.")
    if resp.status_code != 200:
        raise DRLoadError(f"Could not fetch proprietary data for release {tag} ({resp.status_code}).")
    return resp.json()


def _unexpected(tag: str) -> DRLoadError:
    return DRLoadError(f"The server sent an unexpected answer while sending proprietary data for release {tag}. "
                       f"Run the pull again.")


def _pages(session, tag: str, table: str, tree: Optional[dict]) -> list[dict]:
    """Every row of *table* the caller reads that *tree* selects, page by page."""
    rows: list[dict] = []
    after = None
    while True:
        params = {'limit': str(PAGE)}
        if tree is not None:
            params['q'] = json.dumps(tree, separators=(',', ':'))
        if after is not None:
            params['after'] = json.dumps(after, separators=(',', ':'))
        page = _get(session, tag, f'/dr/{tag}/snapshot/{table}', params)
        if page is None:
            raise DRLoadError(f"The server stopped responding while sending proprietary data for release {tag}. "
                              f"Run the pull again.")
        if not isinstance(page, dict) or not isinstance(page.get('rows'), list):
            raise _unexpected(tag)   # not a page: never taken as "no more rows"
        rows += [{k: v for k, v in r.items() if k not in _DROP} for r in page['rows']]
        after = page.get('next')
        if after is None or not page['rows']:
            return rows


def _in(session, tag: str, table: str, col: str, values) -> list[dict]:
    from .deploy.url_batches import MAX_FILTER_BYTES, encoded_len
    values = sorted({v for v in values if v is not None}, key=str)
    batches: list[list] = [[]]
    used = 0
    for v in values:
        n = encoded_len(v)
        if batches[-1] and (len(batches[-1]) >= CHUNK or used + n > MAX_FILTER_BYTES):
            batches.append([])
            used = 0
        batches[-1].append(v)
        used += n
    out: list[dict] = []
    for batch in batches:
        if batch:
            out += _pages(session, tag, table, {'col': col, 'op': 'in', 'v': batch})
    return out


def proprietary_programs(summary: dict, public: set[str]) -> list[str]:
    """The programs of the caller's snapshot that the public release does not hold."""
    return sorted({p.get('slug') for p in summary.get('programs') or [] if p.get('slug') and p['slug'] not in public})


def fetch_tables(session, tag: str, programs: list[str]) -> dict[str, list[dict]]:
    """The snapshot rows of *programs* this caller reads, per snapshot table."""
    t: dict[str, list[dict]] = {}
    for name in ('programs', 'observations', 'spectra', 'targets', 'manifest'):
        t[name] = _pages(session, tag, name, {'col': 'program_slug', 'op': 'in', 'v': programs})
    # an object's programs are not queryable in a snapshot: the objects of those targets
    t['objects'] = _in(session, tag, 'objects', 'object_id', [x.get('object_id') for x in t['targets']])
    spectrum_ids = [s.get('spectrum_id') for s in t['spectra']]
    t['line_fits'] = _in(session, tag, 'line_fits', 'spectrum_id', spectrum_ids)
    t['lines'] = _in(session, tag, 'lines', 'spectrum_id', spectrum_ids)
    t['shutters'] = _in(session, tag, 'shutters', 'target_name', [x.get('target_name') for x in t['targets']])
    return t


def _gz(rows: list[dict]) -> bytes:
    import io
    raw = io.BytesIO()
    with gzip.GzipFile(filename='', fileobj=raw, mode='wb', compresslevel=6, mtime=0) as gz:
        for r in rows:
            gz.write(json.dumps(r, separators=(',', ':'), ensure_ascii=False, sort_keys=True).encode('utf-8'))
            gz.write(b'\n')
    return raw.getvalue()


def write_part(root: Path, tag: str, tables: dict[str, list[dict]], programs: list[str], summary: dict,
               frozen_at: Optional[str]) -> dict:
    """Keep the fetched rows under ``<root>/proprietary/`` (replacing the
    previous part as a whole) and return what ``fetched.json`` records."""
    root = Path(root)
    tmp = root / (PART_DIR + '.part')
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    files = {}
    for name in TABLES:
        data = _gz(tables.get(name) or [])
        (tmp / f'{name}.jsonl.gz').write_bytes(data)
        files[name] = {'rows': len(tables.get(name) or []), 'sha256': 'sha256:' + hashlib.sha256(data).hexdigest()}
    record = {'tag': tag, 'fetched_at': datetime.now(timezone.utc).isoformat(), 'release_frozen_at': frozen_at,
              'programs': programs, 'files': files,
              # what the snapshot itself says this account reads (every program, public ones included)
              'snapshot_totals': summary.get('totals') or {},
              'checks': 'the files are checked against this record; the rows have no checksum the server signed'}
    (tmp / FETCHED).write_text(json.dumps(record, indent=2, sort_keys=True), encoding='utf-8')
    old = root / (PART_DIR + '.old')
    shutil.rmtree(old, ignore_errors=True)
    if part_dir(root).exists():
        os.replace(part_dir(root), old)
    os.replace(tmp, part_dir(root))
    shutil.rmtree(old, ignore_errors=True)
    return record


def remove_part(root: Path) -> None:
    shutil.rmtree(part_dir(root), ignore_errors=True)


def fetch_part(session, tag: str, root: Path, public_programs, *, frozen_at: Optional[str] = None,
               log: Optional[Callable[[str], None]] = None) -> Optional[dict]:
    """Fetch the caller's proprietary part of *tag* into *root* and return its
    ``fetched.json`` record; None (and no part kept) when the release has no
    snapshot or the caller reads no program of it beyond *public_programs*."""
    summary = _get(session, tag, f'/dr/{tag}/snapshot')
    # only a 404 or a summary that lists the caller's programs says "nothing
    # for this caller"; any other answer leaves the kept data as it is
    if summary is not None and not (isinstance(summary, dict) and isinstance(summary.get('programs'), list)):
        raise _unexpected(tag)
    programs = proprietary_programs(summary, set(public_programs)) if summary else []
    if not programs:
        remove_part(root)
        return None
    if log:
        log(f"  Fetching proprietary data for release {tag} "
            f"({len(programs)} program{'' if len(programs) == 1 else 's'})...")
    tables = fetch_tables(session, tag, programs)
    return write_part(root, tag, tables, programs, summary, frozen_at)


# ---------------------------------------------------------------------------
# reading
# ---------------------------------------------------------------------------

def read_part(root: Path) -> tuple[dict, dict[str, list[dict]]]:
    """``(fetched.json, {snapshot table: rows})`` of the kept part, each file
    checked against the record."""
    record = read_fetched(root)
    if record is None:
        raise DRLoadError(f"No proprietary data for this release has been pulled into {root}.")
    tables = {}
    for name in TABLES:
        p = part_dir(root) / f'{name}.jsonl.gz'
        want = (record.get('files') or {}).get(name) or {}
        data = p.read_bytes() if p.exists() else None
        if data is None or 'sha256:' + hashlib.sha256(data).hexdigest() != want.get('sha256'):
            raise DRLoadError(f"{p} is not the file this machine fetched; run `campfire pull spec --dr {root.name}`")
        tables[name] = [json.loads(line) for line in gzip.decompress(data).decode('utf-8').splitlines() if line.strip()]
    return record, tables


def part_rows(t: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """The snapshot's rows of a part as rows of the release's tables (under
    the release's column names; the store keeps the columns its data model
    has). See the module docstring for what is joined from where."""
    from .dr_bundle import file_rows
    from .dr_draft import _POINTING_KEYS, _flat_footprint

    target = {x['target_name']: x for x in t.get('targets') or [] if x.get('target_name')}
    obj = {o['object_id']: o for o in t.get('objects') or [] if o.get('object_id') is not None}
    spectra = []
    for s in t.get('spectra') or []:
        tg = target.get(s.get('target_name')) or {}
        o = obj.get(tg.get('object_id')) or {}
        spectra.append({**s, 'object_id': tg.get('object_id'), 'object_name': o.get('object_name'),
                        'field': tg.get('field') or o.get('field')})
    spectrum = {s['spectrum_id']: s for s in spectra}
    fits = []
    for f in t.get('line_fits') or []:
        s = spectrum.get(f.get('spectrum_id')) or {}
        fits.append({**f, **{k: s.get(k) for k in ('spectrum_name', 'target_name', 'grating', 'program_slug',
                                                    'observation')}})
    fit = {f['spectrum_id']: f for f in fits}
    lines = [{**x, 'spectrum_name': (spectrum.get(x.get('spectrum_id')) or {}).get('spectrum_name'),
              'fit_object_name': (fit.get(x.get('spectrum_id')) or {}).get('fit_object_name')}
             for x in t.get('lines') or []]
    observations, pointings = [], []
    for o in t.get('observations') or []:
        ps = o.get('pointings') if isinstance(o.get('pointings'), list) else []
        observations.append({**o, 'n_pointings': len(ps) if isinstance(o.get('pointings'), list) else None})
        for i, p in enumerate(ps, start=1):
            pointings.append({**{k: p.get(k) for k in _POINTING_KEYS}, 'observation': o.get('observation'),
                              'pointing_id': i, 'footprint': _flat_footprint(p.get('footprint'))})
    pids: dict[str, set] = {}
    for o in observations:
        if o.get('jwst_program_id') is not None:
            pids.setdefault(o.get('program_slug'), set()).add(o['jwst_program_id'])
    programs = [{**p, 'jwst_program_ids': sorted(pids.get(p.get('program_slug'), ()))} for p in t.get('programs') or []]
    shaped = {'objects': list(obj.values()), 'spectra': spectra, 'line_fits': fits, 'lines': lines,
              'programs': programs,
              'observations': observations, 'pointings': pointings, 'shutters': list(t.get('shutters') or []),
              'files': file_rows(list(t.get('manifest') or []))}
    # each value at the key the model reads it from (a pointing's msametid is its msa_metadata_id), and
    # the mirror's own columns the client's queries read
    from . import model as _model
    from .db.store import MIRROR_ONLY
    out = {}
    for table, rows in shaped.items():
        own = [n for n, _ in MIRROR_ONLY.get(table, [])]
        out[table] = [{**{k: r.get(k) for k in own if k in r}, **p} for r, p in zip(rows, _model.project(table, rows, _model.RELEASE))]
    return out
