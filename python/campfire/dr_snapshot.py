"""The snapshot of a release: the frozen catalog of every program, for members.

A public release (``dr_index.py``, ``rel_<tag>``) holds the public programs and
is rebuilt from its files. The snapshot, ``snap_<tag>``, is the whole catalog
as it stood at the freeze, proprietary programs included, readable by
signed-in members under the live site's program rules. The database copies it
from the frozen rows (``dr_snapshot_build``).

Once the frozen rows are deleted a snapshot exists nowhere else, and no
public file can rebuild it, so it has a **dump**: every table as JSON Lines,
gzipped, in the data bucket under ``dr/<tag>/snapshot/`` (never under
``public/``: it holds proprietary rows)::

    dr/<tag>/snapshot/<sha16>/<table>.jsonl.gz   first line: {table, key, rows, columns}
                                                then one row per line
    dr/<tag>/snapshot/dump.json                  {tag, tables: {<table>: {storage_key, sha256, rows}}}

``dump.json`` sits at a fixed key so a restore finds the dump when the
database has forgotten the snapshot. The files are deterministic: the same
snapshot dumps to the same bytes and keys. ``restore_snapshot`` puts a dump
back, sealed under the same rules.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json

PAGE_ROWS = 500
LOAD_ROWS = 500


class SnapshotError(ValueError):
    """The snapshot cannot be built, dumped or restored as asked."""


def dump_index_key(tag: str) -> str:
    return f"dr/{tag}/snapshot/dump.json"


def snapshot_status(client, tag: str) -> dict | None:
    """The registry row of *tag*'s snapshot (``dr_index_schemas``), or None."""
    rows = (client.table('dr_index_schemas').select('tag,kind,schema_name,data_model,state,tables,source,sealed_at')
            .eq('tag', tag).eq('kind', 'snapshot').limit(1).execute().data) or []
    return rows[0] if rows else None


def _same_instant(a, b) -> bool:
    """Whether two timestamps the database returned name the same moment
    (their text can differ: `+00:00` or `Z`, trailing zeros)."""
    from datetime import datetime
    try:
        return (datetime.fromisoformat(str(a).replace('Z', '+00:00'))
                == datetime.fromisoformat(str(b).replace('Z', '+00:00')))
    except ValueError:
        return str(a) == str(b)


def snapshot_is_stale(client, tag: str, have: dict) -> bool:
    """Whether a sealed snapshot was copied from an earlier freeze of *tag*
    than the release's current one. A re-freeze drops the snapshot itself
    (``dr_enqueue_freeze``); this catches one that outlived it anyway. A
    snapshot restored from its dump records no freeze and is never stale."""
    source = have.get('source') or {}
    if source.get('from') != 'frozen rows' or not source.get('frozen_at'):
        return False
    rows = client.table('dr_releases').select('frozen_at').eq('tag', tag).limit(1).execute().data or []
    frozen_at = rows[0].get('frozen_at') if rows else None
    return bool(frozen_at) and not _same_instant(source['frozen_at'], frozen_at)


def build_snapshot(client, tag: str, *, rebuild: bool = False) -> dict:
    """Copy the frozen rows of *tag* into its snapshot schema and seal it. A
    sealed snapshot is left alone (``current: True``) unless ``rebuild``, or
    unless it was copied from an earlier freeze of the tag: that one is
    replaced, since it holds rows the release no longer has."""
    have = snapshot_status(client, tag)
    if have and have.get('state') == 'sealed':
        rebuild = rebuild or snapshot_is_stale(client, tag, have)
        if not rebuild:
            return {'tag': tag, 'schema': have['schema_name'], 'current': True,
                    'rows': {t['name']: t.get('rows') for t in have.get('tables') or []}}
        client.rpc('dr_index_drop', {'p_tag': tag, 'p_kind': 'snapshot'}).execute()
    return client.rpc('dr_snapshot_build', {'p_tag': tag}).execute().data


def drop_snapshot(client, tag: str) -> list[str]:
    return client.rpc('dr_index_drop', {'p_tag': tag, 'p_kind': 'snapshot'}).execute().data or []


def _gzip(data: bytes) -> bytes:
    raw = io.BytesIO()
    with gzip.GzipFile(filename='', fileobj=raw, mode='wb', compresslevel=6, mtime=0) as gz:
        gz.write(data)
    return raw.getvalue()


def _line(obj) -> bytes:
    return (json.dumps(obj, separators=(',', ':'), ensure_ascii=False) + '\n').encode('utf-8')


def dump_snapshot(client, s3, bucket: str, tag: str, *, page_rows: int = PAGE_ROWS, log=None) -> dict:
    """Write the dump of *tag*'s sealed snapshot to the bucket and record it.
    Returns ``{tag, tables: {<table>: {storage_key, sha256, rows, size_bytes}}}``."""
    say = log or (lambda m: None)
    tables = client.rpc('dr_snapshot_describe', {'p_tag': tag}).execute().data
    out = {}
    for t in tables:
        body, n, offset = io.BytesIO(), 0, 0
        body.write(_line({'table': t['name'], 'key': t.get('key') or [], 'rows': t.get('rows'), 'columns': t['columns']}))
        while True:
            page = client.rpc('dr_snapshot_dump_page', {'p_tag': tag, 'p_table': t['name'], 'p_offset': offset,
                                                        'p_limit': page_rows}).execute().data or []
            for row in page:
                body.write(_line(row))
            n += len(page)
            offset += page_rows
            if len(page) < page_rows:
                break
        if t.get('rows') is not None and n != int(t['rows']):
            raise SnapshotError(f"{t['name']}: read {n} rows, the snapshot holds {t['rows']}")
        data = _gzip(body.getvalue())
        sha = hashlib.sha256(data).hexdigest()
        key = f"dr/{tag}/snapshot/{sha[:16]}/{t['name']}.jsonl.gz"
        s3.put_object(Bucket=bucket, Key=key, Body=data, ContentType='application/gzip')
        out[t['name']] = {'storage_key': key, 'sha256': f'sha256:{sha}', 'rows': n, 'size_bytes': len(data)}
        say(f"  {t['name']}: {n:,} rows, {len(data):,} bytes")
    record = {'tag': tag, 'tables': out}
    s3.put_object(Bucket=bucket, Key=dump_index_key(tag), Body=_line(record), ContentType='application/json')
    client.rpc('dr_snapshot_dump_set', {'p_tag': tag, 'p_dump': {n: {k: v for k, v in t.items() if k != 'size_bytes'}
                                                                 for n, t in out.items()}}).execute()
    return record


def read_dump_table(data: bytes, want_sha256: str | None = None) -> tuple[dict, list[dict]]:
    """``(header, rows)`` of one dump file, checked against *want_sha256*."""
    if want_sha256 and 'sha256:' + hashlib.sha256(data).hexdigest() != want_sha256:
        raise SnapshotError("a dump file does not match its recorded hash")
    lines = [line for line in gzip.decompress(data).decode('utf-8').split('\n') if line]
    if not lines:
        raise SnapshotError("an empty dump file")
    header = json.loads(lines[0])
    rows = [json.loads(line) for line in lines[1:]]
    if header.get('rows') is not None and len(rows) != int(header['rows']):
        raise SnapshotError(f"{header.get('table')}: the dump holds {len(rows)} rows, its header says {header['rows']}")
    return header, rows


def restore_snapshot(client, s3, bucket: str, tag: str, *, load_rows: int = LOAD_ROWS, log=None) -> dict:
    """Rebuild the snapshot schema of *tag* from its dump. Refused while a
    sealed snapshot exists (drop it first)."""
    say = log or (lambda m: None)
    try:
        record = json.loads(s3.get_object(Bucket=bucket, Key=dump_index_key(tag))['Body'].read())
    except Exception as e:  # noqa: BLE001
        raise SnapshotError(f"{tag} has no snapshot dump ({dump_index_key(tag)}): {e}") from e
    loaded = []
    for name, entry in record['tables'].items():
        data = s3.get_object(Bucket=bucket, Key=entry['storage_key'])['Body'].read()
        header, rows = read_dump_table(data, entry.get('sha256'))
        if header.get('table') != name:
            raise SnapshotError(f"{entry['storage_key']} holds table {header.get('table')}, not {name}")
        loaded.append((header, rows))
    declared = [{'name': h['table'], 'key': h.get('key') or [], 'rows': len(rows), 'columns': h['columns']} for h, rows in loaded]
    client.rpc('dr_snapshot_restore_begin', {'p_tag': tag, 'p_tables': declared,
                                             'p_source': {'dump_index': dump_index_key(tag)}}).execute()
    for header, rows in loaded:
        for i in range(0, len(rows), load_rows):
            client.rpc('dr_index_load', {'p_tag': tag, 'p_kind': 'snapshot', 'p_table': header['table'],
                                         'p_rows': rows[i:i + load_rows]}).execute()
        say(f"  {header['table']}: {len(rows):,} rows")
    sealed = client.rpc('dr_snapshot_restore_seal', {'p_tag': tag}).execute().data
    client.rpc('dr_snapshot_dump_set', {'p_tag': tag, 'p_dump': {n: {k: v for k, v in t.items() if k != 'size_bytes'}
                                                                 for n, t in record['tables'].items()}}).execute()
    return sealed
