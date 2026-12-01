"""The release bundle: the one small archive of a release a reader keeps.

A release's products are large (a field's mosaics, a catalog's spectra) and
stay in the archive, one copy each. Everything else that makes the release a
release fits in a few tens of megabytes, and is what this builds::

    campfire-<tag>/
        README.md            the release's written page (and its figures beside it)
        docs/*.md            the documentation pages the release keeps
        CITATION.txt, .bib   how to cite it
        release.json         what it is: name, version, dates, DOI, authors, counts
        tables/*.ecsv        its catalog tables (the public programs) and its file
                             list, with a sha256 for every product
        download.sh          fetches the products, verified against the file list

The tables are ECSV (``dr_ecsv.py``): astropy reads them with units and types.
Each is also uploaded on its own, gzipped, beside the bundle
(``dr/<tag>/bundle/<sha16>/<tag>_<table>.ecsv.gz``) and recorded with it: the
release page's Download buttons hand those out.

It is what is deposited for a DOI, and with it the release no longer depends
on the site: the file list names every product and its hash.

A release is published as its **public** data, so the bundle holds the
tables of the ``public`` export files (``python/dr-format-v1.md``) and nothing of a
proprietary program. A field release has no programs: its bundle holds the
field's file list.

The archive is deterministic (sorted members, fixed times and owners), so the
same release content gives the same bytes and the same content-addressed key,
``dr/<tag>/bundle/<sha16>/campfire-<tag>.tar.gz``. It carries the page, the
docs and the citation, which stay editable after publication: rebuild it when
they change (``campfire dr bundle TAG``; ``dr page push`` does).
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import tarfile
from datetime import datetime, timezone

from .cite import release_citation
from .dr import release_label
from .dr_draft import public_programs
from .dr_ecsv import data_model_markdown, data_model_of, derived_tables, parse_json_lines, table_name, to_ecsv, undocumented
from .dr_page import asset_name, page_prefix

PUBLIC_SCOPE = 'public'
#: How the client is installed today: from the repository (it is not on PyPI,
#: and neither is campfire-layout, which it needs).
_REPO = 'git+https://github.com/hollisakins/campfire.git'
INSTALL = (f'pip install "campfire-layout @ {_REPO}#subdirectory=layout" '
           f'"campfire @ {_REPO}#subdirectory=python"')
_COLUMNS = ('tag,state,components,counts,frozen_at,published_at,doi,notes,known_issues,page_md,'
            'scope,field,version_label,authors,dr_format_version,bundle')


class BundleError(ValueError):
    """The bundle cannot be built (what is missing is in the message)."""


def bundle_name(tag: str) -> str:
    return f"campfire-{tag}"


def bundle_key(tag: str, sha256_hex: str) -> str:
    return f"dr/{tag}/bundle/{sha256_hex[:16]}/{bundle_name(tag)}.tar.gz"


def fetch_bundle_release(client, tag: str) -> dict:
    rows = client.table('dr_releases').select(_COLUMNS).eq('tag', tag).limit(1).execute().data or []
    if not rows:
        raise BundleError(f"no release {tag}")
    return rows[0]


def bundle_tables(client, release: dict) -> list[dict]:
    """The export files the bundle carries: ``[{stream, name, storage_key,
    sha256, rows}]``. The ``public`` file of each table for the NIRSpec
    catalog; the field's file list for a field release."""
    ledger = (client.table('dr_exports').select('stream,partition,storage_key,sha256,rows,state')
              .eq('tag', release['tag']).execute().data) or []
    field = release.get('field')
    want = (lambda r: r['stream'] == 'manifest' and r['partition'] == f'nircam/{field}') if field else \
           (lambda r: r['partition'] == PUBLIC_SCOPE)
    kept = [r for r in ledger if want(r)]
    not_ready = [r['stream'] for r in kept if r.get('state') != 'ready' or not r.get('storage_key')]
    if not_ready:
        raise BundleError(f"the export of {release['tag']} is not complete ({', '.join(sorted(not_ready))}); "
                          f"finish `campfire dr export` first")
    if not kept:
        raise BundleError(f"{release['tag']} has no export file to bundle (run `campfire dr export` first)")
    return [{'stream': r['stream'], 'name': f"tables/{table_name(r['stream'])}.ecsv",
             'storage_key': r['storage_key'], 'sha256': r.get('sha256'), 'rows': r.get('rows')}
            for r in sorted(kept, key=lambda r: r['stream'])]


def download_script(release: dict) -> str:
    """``download.sh``: fetch the release's products with the CAMPFIRE client,
    which names them by the release's version and verifies each against the
    file list. A script and not a list of links: the links are signed for an
    hour, and this file is kept for years."""
    tag, field = release['tag'], release.get('field')
    pull = f"campfire pull im --field {field} --dr {tag}" if field else f"campfire pull spec --all --dr {tag}"
    return f"""#!/bin/sh
# {release_label(release)}: download every product of the release.
#
# Needs the CAMPFIRE client (Python 3.11+) and an account on the portal:
#     {INSTALL}
#     campfire login
#
# Files land under $CAMPFIRE_ROOT/dr/{tag}/ (set CAMPFIRE_ROOT to choose where),
# each checked against the hash in tables/files.ecsv. Re-running resumes.
set -e
if ! command -v campfire >/dev/null 2>&1; then
    echo "The CAMPFIRE client is not installed. Run:" >&2
    echo '    {INSTALL}' >&2
    exit 1
fi
exec {pull} "$@"
"""


def release_record(release: dict, tables: list[dict], programs: list[dict] = ()) -> dict:
    """``release.json``: the facts of the release, for a reader and a script.
    *programs* (a NIRSpec release): its public programs with their JWST
    program ids (``dr_draft.public_programs``)."""
    counts = release.get('counts') or {}
    field = release.get('field')
    facts = (counts.get('by_component') or {}).get(f'nircam/{field}') if field else counts.get('public')
    return {
        'tag': release['tag'], 'name': release_label(release), 'scope': release.get('scope'),
        'field': field, 'version': release.get('version_label'),
        'published_at': release.get('published_at'), 'frozen_at': release.get('frozen_at'),
        'doi': release.get('doi'), 'authors': release.get('authors') or [],
        'format_version': release.get('dr_format_version'),
        'contents': facts or {},
        'programs': list(programs),
        'jwst_program_ids': sorted({i for p in programs for i in p.get('jwst_program_ids') or []}),
        'tables': [{'file': t['name'], 'sha256': t['sha256'], 'rows': t['rows']} for t in tables],
    }


def _mtime(release: dict) -> int:
    when = release.get('published_at') or release.get('frozen_at')
    try:
        return int(datetime.fromisoformat(str(when).replace('Z', '+00:00')).timestamp())
    except (TypeError, ValueError):
        return 0


def assemble(release: dict, members: dict[str, bytes]) -> bytes:
    """The bundle's bytes from ``{path within the bundle: content}``.
    Deterministic: sorted members, one time (the publication's), no owner."""
    root, mtime = bundle_name(release['tag']), _mtime(release)
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode='w', format=tarfile.PAX_FORMAT) as tar:
        for path in sorted(members):
            data = members[path]
            info = tarfile.TarInfo(f"{root}/{path}")
            info.size, info.mtime = len(data), mtime
            info.mode = 0o755 if path.endswith('.sh') else 0o644
            info.uid = info.gid = 0
            info.uname = info.gname = ''
            tar.addfile(info, io.BytesIO(data))
    out = io.BytesIO()
    with gzip.GzipFile(filename='', fileobj=out, mode='wb', compresslevel=6, mtime=0) as gz:
        gz.write(raw.getvalue())
    return out.getvalue()


def collect_members(client, s3, bucket: str, release: dict) -> dict[str, bytes]:
    """Everything the bundle holds, read from the database and the bucket."""
    tag = release['tag']
    missing = undocumented()
    if missing:       # the release's data model must describe every column it publishes
        raise BundleError(f"columns without a description or unit in dr_tables.json: {', '.join(missing)}")
    tables = bundle_tables(client, release)
    for t in tables:      # each export file (JSON Lines), written as the ECSV table a reader opens
        data = s3.get_object(Bucket=bucket, Key=t['storage_key'])['Body'].read()
        want = (t.get('sha256') or '').removeprefix('sha256:')
        if want and hashlib.sha256(data).hexdigest() != want:
            raise BundleError(f"{t['storage_key']} does not match the hash the ledger records")
        rows = parse_json_lines(gzip.decompress(data))
        t['ecsv'] = to_ecsv(t['stream'], rows, {'release': tag, 'table': table_name(t['stream']),
                                               'data_model': data_model_of(t['stream'])}).encode('utf-8')
        t['rows'], t['sha256'] = len(rows), 'sha256:' + hashlib.sha256(t['ecsv']).hexdigest()
        t['derived'] = []
        for key in derived_tables(t['stream']):      # e.g. the emission lines of the line fits, one row each
            ecsv = to_ecsv(key, rows, {'release': tag, 'table': table_name(key), 'data_model': data_model_of(key)}).encode('utf-8')
            t['derived'].append({'stream': key, 'name': f"tables/{table_name(key)}.ecsv", 'ecsv': ecsv,
                                 'rows': sum(1 for line in ecsv.decode('utf-8').split('\n') if line and not line.startswith('#')) - 1,
                                 'sha256': 'sha256:' + hashlib.sha256(ecsv).hexdigest()})
    tables = [x for t in tables for x in (t, *t.pop('derived'))]
    cite = release_citation(release)
    programs = [] if release.get('field') else public_programs(client, tag)
    members: dict[str, bytes] = {
        'README.md': ((release.get('page_md') or f"# {release_label(release)}\n").rstrip('\n') + '\n').encode('utf-8'),
        'CITATION.txt': (cite['text'] + '\n').encode('utf-8'),
        'CITATION.bib': (cite['bibtex'] + '\n').encode('utf-8'),
        'release.json': (json.dumps(release_record(release, tables, programs), indent=2, sort_keys=True, default=str) + '\n').encode('utf-8'),
        'download.sh': download_script(release).encode('utf-8'),
    }
    docs = (client.table('dr_docs').select('slug,markdown,position').eq('tag', tag).order('position').execute().data) or []
    for d in docs:
        members[f"docs/{d['slug']}.md"] = (d['markdown'].rstrip('\n') + '\n').encode('utf-8')
    figures = (client.table('dr_manifest').select('storage_key').eq('tag', tag).eq('component', 'page').execute().data) or []
    for f in figures:
        key = f['storage_key']
        if key.startswith(page_prefix(tag)):
            members[asset_name(tag, key)] = s3.get_object(Bucket=bucket, Key=key)['Body'].read()
    for t in tables:
        members[t['name']] = t['ecsv']
    # the data model the tables follow: every column with its type, unit and description
    members['docs/data-model.md'] = (data_model_markdown('imaging-field' if release.get('field') else 'spectroscopy') + '\n').encode('utf-8')
    return members


def build_bundle(client, s3, bucket: str, tag: str, *, out_path=None, upload: bool = True, log=None) -> dict:
    """Build the bundle of *tag*; upload and record it unless ``upload`` is
    off (then *out_path* receives it). Returns ``{tag, storage_key, sha256,
    size_bytes, members, uploaded, removed_key, tables}``."""
    say = log or (lambda m: None)
    release = fetch_bundle_release(client, tag)
    members = collect_members(client, s3, bucket, release)
    data = assemble(release, members)
    sha = hashlib.sha256(data).hexdigest()
    key = bundle_key(tag, sha)
    result = {'tag': tag, 'storage_key': key, 'sha256': f'sha256:{sha}', 'size_bytes': len(data),
              'members': sorted(members), 'uploaded': False, 'removed_key': None}
    if out_path is not None:
        with open(out_path, 'wb') as f:
            f.write(data)
    if not upload:
        return result
    # each table on its own (gzip, the same bytes for the same table), beside the bundle
    rows_of = {t['file']: t.get('rows') for t in json.loads(members['release.json'])['tables']}
    standalone, tables = {}, {}
    for path in sorted(members):
        if not (path.startswith('tables/') and path.endswith('.ecsv')):
            continue
        name = path[len('tables/'):-len('.ecsv')]
        raw = io.BytesIO()
        with gzip.GzipFile(filename='', fileobj=raw, mode='wb', compresslevel=6, mtime=0) as gz:
            gz.write(members[path])
        tsha = hashlib.sha256(raw.getvalue()).hexdigest()
        tkey = f"dr/{tag}/bundle/{tsha[:16]}/{tag}_{name}.ecsv.gz"
        standalone[tkey] = raw.getvalue()
        tables[name] = {'storage_key': tkey, 'sha256': f'sha256:{tsha}', 'size_bytes': len(raw.getvalue()),
                        'rows': rows_of.get(path)}
    result['tables'] = tables
    recorded = release.get('bundle') or {}
    have = {n: (t or {}).get('storage_key') for n, t in (recorded.get('tables') or {}).items()}
    if recorded.get('storage_key') == key and have == {n: t['storage_key'] for n, t in tables.items()}:
        say(f"  the bundle of {tag} is current ({len(data):,} bytes)")
        return result
    for tkey, body in standalone.items():
        s3.put_object(Bucket=bucket, Key=tkey, Body=body, ContentType='application/gzip')
    s3.put_object(Bucket=bucket, Key=key, Body=data, ContentType='application/gzip')
    resp = client.rpc('dr_bundle_set', {'p_tag': tag, 'p_bundle': {
        'storage_key': key, 'sha256': f'sha256:{sha}', 'size_bytes': len(data), 'tables': tables}}).execute()
    out = resp.data if isinstance(resp.data, dict) else {}
    removed = out.get('removed_key')
    if isinstance(removed, str) and removed.startswith(f"dr/{tag}/bundle/") and removed != key:
        s3.delete_object(Bucket=bucket, Key=removed)
        result['removed_key'] = removed
    for old in out.get('removed_tables') or []:
        if isinstance(old, str) and old.startswith(f"dr/{tag}/bundle/") and old not in standalone:
            s3.delete_object(Bucket=bucket, Key=old)
    result['uploaded'] = True
    say(f"  bundle of {tag}: {len(members)} files, {len(data):,} bytes")
    return result
