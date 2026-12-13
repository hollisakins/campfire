"""The release bundle: the one small archive of a release a reader keeps.

A release's products are large (a field's mosaics, a catalog's spectra) and
stay in the archive, one copy each. Everything else that makes the release a
release fits in a few tens of megabytes, and is what this builds::

    campfire-<tag>/
        README.md            the release's written page (and its figures beside it)
        docs/*.md            the documentation pages the release keeps
        docs/data-model.md   every table and column (data-model.json: the same, for a program)
        CITATION.txt, .bib   how to cite it
        LICENSE.txt          CC BY 4.0
        release.json         what it is: name, version, dates, DOI, authors, counts
        tables/*.ecsv, .fits its catalog tables (the public programs) and its file
                             list: path, address, size and sha256 of every product
        download.sh          fetches the products with curl, verified against the file list
        SHA256SUMS           the sha256 of every file above

The tables are those of the release's data model (``campfire/model.json``,
read through ``campfire.model``), in its order: each made from the export rows
of a stream (exploded, grouped or widened as the model says) or by a builder
(``BUILDERS``). Each table is written twice, as ECSV (``dr_ecsv.py``) and as a
FITS binary table (``dr_fits.py``), from the same declaration. Each ECSV is also uploaded on its own, gzipped, beside the bundle
(``dr/<tag>/bundle/<sha16>/<tag>_<table>.ecsv.gz``) and recorded with it: the
release page's Download buttons hand those out.

It is what is deposited for a DOI, and with it the release no longer depends
on the site: the file list names every product, its address and its hash, and
``SHA256SUMS`` covers the file list, so one hash (the bundle's) anchors every
byte of the release.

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
import os
import tarfile
from datetime import datetime, timezone

from campfire_layout import LayoutError, is_compressed_key, parse_key

from .cite import release_citation
from .dr import IMAGING_INSTRUMENTS, is_mosaic_manifest, release_label
from .dr_draft import RecordsNotFrozen, program_tables, public_programs, shutter_rows
from .dr_pz import band_rows, pz_rows
from . import model as M
from .dr_ecsv import (UnknownKeys, data_model_json, data_model_markdown, data_model_version, ecsv_text, parse_json_lines,
                      table_values, undocumented)
from .dr_fits import fits_bytes
from .dr_page import asset_name, page_prefix

PUBLIC_SCOPE = 'public'
LICENSE_ID = 'CC-BY-4.0'
LICENSE_URL = 'https://creativecommons.org/licenses/by/4.0/'
#: Where a release's files download from, signed out: ``<base>/<the release's
#: copy's key>``, a key of the archive's public pool (``public/<sha256>/<relpath>``).
DOWNLOAD_BASE = 'https://download.campfire-jwst.org'
#: The first client version that reads each data model. A release names it in
#: its install line, so the line is a fact of the release's data model and not
#: of the client that happened to build the bundle (the bundle's bytes do not
#: change with a client release). 2.0.0 is the first that reads a bundle of
#: the primary data model (1.0.0 reads the export files of before).
CLIENT_VERSION = {'spectroscopy': '2.0.0', 'imaging-field': '2.0.0'}


def install_line(model: str) -> str:
    """How a reader installs a client that opens a release of *model*."""
    return f"pip install campfire-jwst=={CLIENT_VERSION[model]}"


_COLUMNS = ('tag,state,components,counts,frozen_at,published_at,doi,notes,known_issues,page_md,'
            'scope,field,version_label,authors,dr_format_version,bundle')
#: What every bundle's README ends with: where the data files are, and what
#: outlives them.
FILES_NOTE = '''## Getting the files

The data files of this release are served by CAMPFIRE. `sh download.sh` fetches
them from the addresses in `tables/files.ecsv` and checks each against its
sha256. The large files of an old release may be retired; its tables,
documentation and checksums remain.
'''


class BundleError(ValueError):
    """The bundle cannot be built (what is missing is in the message)."""


def bundle_name(tag: str) -> str:
    return f"campfire-{tag}"


def bundle_key(tag: str, sha256_hex: str) -> str:
    return f"dr/{tag}/bundle/{sha256_hex[:16]}/{bundle_name(tag)}.tar.gz"


def fetch_bundle_release(client, tag: str) -> dict:
    """The release as its bundle states it. Before publication the bundle
    already carries the publication date: the one planned in the release's
    publish record (``dr_deposits``), which ``dr_publish`` then stamps, so the
    bundle that is deposited with the DOI is byte for byte the one served
    afterwards. ``deposit`` is that record when the caller may read it."""
    try:
        rows = (client.table('dr_releases').select(_COLUMNS + ',doi_rehearsal').eq('tag', tag).limit(1)
                .execute().data) or []
    except Exception as e:  # noqa: BLE001 - a server from before rehearsal DOIs
        msg = str(getattr(e, 'message', None) or e)
        if getattr(e, 'code', None) != '42703' and 'does not exist' not in msg:
            raise
        rows = client.table('dr_releases').select(_COLUMNS).eq('tag', tag).limit(1).execute().data or []
    if not rows:
        raise BundleError(f"no release {tag}")
    release = dict(rows[0])
    try:
        d = (client.table('dr_deposits').select('provider,sandbox,doi,bundle_sha256,planned_published_at,deposited_at')
             .eq('tag', tag).limit(1).execute().data) or []
    except Exception:  # noqa: BLE001 - a server from before publish records, or not an admin
        d = []
    if d:
        release['deposit'] = d[0]
        if not release.get('published_at') and d[0].get('planned_published_at'):
            release['published_at'] = d[0]['planned_published_at']
    return release


def bundle_tables(client, release: dict) -> list[dict]:
    """The export files the bundle reads: ``[{stream, parts, rows}]``,
    ``parts`` the files a stream is read from (``[{storage_key, sha256}]``).
    The ``public`` file of each stream for the NIRSpec catalog; for a field
    release the file list of each of its components (one per instrument),
    which make one stream. A stream the data model does not make tables from
    (an export of an older release) is refused: export it again."""
    ledger = (client.table('dr_exports').select('stream,partition,storage_key,sha256,rows,state')
              .eq('tag', release['tag']).execute().data) or []
    field = release.get('field')
    components = {c for c in release.get('components') or [] if c.split('/', 1)[0] in IMAGING_INSTRUMENTS}
    want = (lambda r: r['stream'] == 'manifest' and r['partition'] in components) if field else \
           (lambda r: r['partition'] == PUBLIC_SCOPE)
    kept = [r for r in ledger if want(r)]
    not_ready = [r['stream'] for r in kept if r.get('state') != 'ready' or not r.get('storage_key')]
    if not_ready:
        raise BundleError(f"the export of {release['tag']} is not complete ({', '.join(sorted(not_ready))}); "
                          f"finish `campfire dr export` first")
    if not kept:
        raise BundleError(f"{release['tag']} has no export file to bundle (run `campfire dr export` first)")
    missing = sorted(components - {r['partition'] for r in kept}) if field else []
    if missing:
        raise BundleError(f"{release['tag']} has no file list for {', '.join(missing)} (run `campfire dr export` first)")
    known = M.streams(_model_name(release))
    odd = sorted({r['stream'] for r in kept} - set(known))
    if odd:
        raise BundleError(f"the export of {release['tag']} has streams the data model does not read ({', '.join(odd)}); "
                          f"export it again (`campfire dr export`)")
    out: dict[str, dict] = {}
    for r in sorted(kept, key=lambda r: (r['stream'], r['partition'])):
        t = out.setdefault(r['stream'], {'stream': r['stream'], 'parts': [], 'rows': 0})
        t['parts'].append({'storage_key': r['storage_key'], 'sha256': r.get('sha256')})
        t['rows'] += int(r.get('rows') or 0)
    return list(out.values())


def download_base() -> str:
    """The address the file list's URLs start with (``CAMPFIRE_DR_DOWNLOAD_BASE``
    overrides it, for a rehearsal against another host)."""
    return (os.environ.get('CAMPFIRE_DR_DOWNLOAD_BASE') or DOWNLOAD_BASE).rstrip('/')


def _stored_gzipped(key: str) -> bool:
    """True when the frozen hash of *key* is not the hash of its download: a
    file the layout stores gzipped (a mosaic). A file that is a ``.gz`` itself
    (a gzipped reference catalog) is stored as frozen. A ``.gz`` key the
    layout does not know is taken as gzipped: its frozen hash is never
    offered as a checksum."""
    if not key.endswith('.gz'):
        return False
    try:
        parse_key(key)
    except (LayoutError, ValueError):
        return True
    return is_compressed_key(key)


def file_rows(rows: list[dict], base: str | None = None) -> list[dict]:
    """The file list a reader gets, from the manifest's export rows: each
    file's path within the release, its address, and the size and sha256 of
    the bytes as they download. Sorted by path.

    A stamped FITS downloads as its stamped copy (``stamped_hash``). A mosaic
    is stored gzipped while its frozen hash is of the uncompressed image, so
    its download checksum is the one the byte pass recorded
    (``delivered_hash``), or empty; a file that is itself a ``.gz`` (a gzipped
    reference catalog) downloads as frozen. A file whose copy is not made yet has
    neither address nor checksum. A gzipped file also carries its frozen hash,
    the hash of the file once decompressed (``decompressed_sha256``): what a
    client that decompresses on the way in (``campfire pull --dr``) verifies.

    Each row also names its instrument (from its component: ``nirspec``, or
    the imaging instrument of ``<instrument>/<field>``), and a mosaic's file
    says of each mosaic it is (``mosaics``; an epoch that is the full mosaic
    under another name is a second entry) which telescope it is from."""
    base = (base or download_base()).rstrip('/')
    out = []
    for r in rows:
        key = r.get('storage_key') or ''
        stamped = r.get('byte_state') == 'stamped'
        compressed = _stored_gzipped(key)
        archived = r.get('byte_state') in ('copied', 'stamped')      # before the copy exists, nothing downloads
        sha = r.get('delivered_hash') or (r.get('stamped_hash') if stamped else
                                          r.get('content_hash') if archived and not compressed else None)
        size = r.get('delivered_size_bytes')
        head = str(r.get('component') or '').split('/', 1)[0]
        instrument = head if head == 'nirspec' or head in IMAGING_INSTRUMENTS else None
        mosaics = [{**m, 'field': m.get('field') or r.get('field'),
                    'telescope': IMAGING_INSTRUMENTS.get(m.get('instrument') or '', {}).get('telescope')}
                   for m in r.get('mosaics') or []]
        out.append({**r, 'instrument': instrument, **({'mosaics': mosaics} if mosaics else {}),
                    'path': key.removeprefix('data/products/'),
                    # only the public pool is served signed out
                    'url': f"{base}/{r['archive_key']}" if (r.get('archive_key') or '').startswith('public/') else None,
                    'size_bytes': size if size is not None else r.get('size_bytes'),
                    'sha256': (sha or '').removeprefix('sha256:') or None,
                    'stamped': stamped,
                    # what a gzipped file is once decompressed: its frozen hash
                    'decompressed_sha256': ((r.get('content_hash') or '').removeprefix('sha256:') or None)
                    if compressed else None})
    return sorted(out, key=lambda r: r['path'])


def mosaic_input_rows(s3, bucket: str, file_list: list[dict]) -> list[dict]:
    """The rows of ``mosaic_inputs``: one per exposure of each mosaic, read
    from the release's copy of every mosaic manifest in *file_list* (the rows
    of :func:`file_rows`). Each manifest is checked against its sha256 first.
    A manifest whose copy is not made is an error: the table would be short."""
    out = []
    for f in file_list:
        if not is_mosaic_manifest(f.get('product_type')):      # every instrument's: <instrument>_mosaic_manifest
            continue
        if not f.get('archive_key') or not f.get('sha256'):
            raise BundleError(f"the release's copy of {f['path']} is not made (finish `campfire dr archive` first)")
        data = s3.get_object(Bucket=bucket, Key=f['archive_key'])['Body'].read()
        if hashlib.sha256(data).hexdigest() != f['sha256']:
            raise BundleError(f"{f['archive_key']} does not match the hash the manifest records")
        m = json.loads(data)
        for e in m.get('inputs') or []:
            # the declared facts of an input only: a manifest also keeps the pipeline's own bookkeeping
            e = {k: e.get(k) for k in ('filename', 'visit', 'detector', 'date_obs', 'program', 'cal_ver', 'crds_ctx')}
            out.append({**e, 'instrument': m.get('instrument') or f.get('instrument'),
                        'field': m.get('field') or f.get('field'), 'tile': m.get('tile'), 'filter': m.get('filter'),
                        'pixel_scale': m.get('pixel_scale'), 'epoch': m.get('epoch') or None,
                        'mosaic_pipeline_version': m.get('pipeline_version'), 'manifest_path': f['path']})
    return sorted(out, key=lambda r: tuple(str(r.get(k) or '') for k in
                                           ('instrument', 'field', 'tile', 'filter', 'pixel_scale', 'epoch', 'filename')))


def mosaic_program_ids(ecsv: bytes) -> list[str]:
    """The program IDs of a ``mosaic_inputs`` table (its ``program_id``
    column), each once, numbers in order and without leading zeros."""
    import csv
    lines = [line for line in ecsv.decode('utf-8').split('\n') if line and not line.startswith('#')]
    found = {(r.get('program_id') or '').strip() for r in csv.DictReader(io.StringIO('\n'.join(lines)))} - {''}
    found = {str(int(v)) if v.isdigit() else v for v in found}      # "02561" in a header is program 2561
    return sorted(found, key=lambda v: (not v.isdigit(), int(v) if v.isdigit() else 0, v))


def download_script(release: dict) -> str:
    """``download.sh``: fetch the release's products with ``curl`` alone, from
    the addresses in ``tables/files.ecsv``, each verified against its sha256.
    It resumes, takes a subset, and fails on an HTTP error."""
    return f"""#!/bin/sh
# {release_label(release)}: download the products of the release.
#
#     sh download.sh                         every file
#     sh download.sh 'nirspec/ceers1/*'      the files whose path matches (shell pattern)
#     sh download.sh -n '*_spec.fits'        list what would be downloaded
#
# Needs curl, and sha256sum or shasum. Files land beside this script at their
# path in the release (tables/files.ecsv lists them). A file already there with
# the right sha256 is skipped, a partial download resumes, and a file whose
# sha256 does not match is reported and counted as failed.
here=$(cd "$(dirname "$0")" && pwd)
list="$here/tables/files.ecsv"
dry=
[ "$1" = "-n" ] && {{ dry=1; shift; }}
pattern="${{1:-*}}"
[ -f "$list" ] || {{ echo "missing $list" >&2; exit 2; }}
command -v curl >/dev/null 2>&1 || {{ echo "curl is needed" >&2; exit 2; }}
if command -v sha256sum >/dev/null 2>&1; then sum() {{ sha256sum "$1" | cut -d' ' -f1; }}
elif command -v shasum >/dev/null 2>&1; then sum() {{ shasum -a 256 "$1" | cut -d' ' -f1; }}
else echo "sha256sum or shasum is needed" >&2; exit 2; fi

done_n=0; skipped=0; failed=0; header=
# the first four columns of the file list are path, url, size_bytes, sha256
while IFS=, read -r path url size sha rest; do
    case "$path" in '#'*|'') continue ;; esac
    [ -z "$header" ] && {{ header=1; continue; }}
    case "$path" in $pattern) ;; *) continue ;; esac
    if [ -n "$dry" ]; then echo "$path"; continue; fi
    if [ -z "$url" ]; then echo "no address for $path" >&2; failed=$((failed + 1)); continue; fi
    out="$here/$path"
    if [ -f "$out" ] && [ -n "$sha" ] && [ "$(sum "$out")" = "$sha" ]; then skipped=$((skipped + 1)); continue; fi
    mkdir -p "$(dirname "$out")"
    if ! curl -fL --retry 3 -C - -sS -o "$out.part" "$url"; then
        # a complete .part answers 416 on resume: start that file over once
        rm -f "$out.part"
        if ! curl -fL --retry 3 -sS -o "$out.part" "$url"; then
            echo "failed: $path" >&2; failed=$((failed + 1)); continue
        fi
    fi
    if [ -n "$sha" ] && [ "$(sum "$out.part")" != "$sha" ]; then
        echo "sha256 mismatch: $path" >&2; rm -f "$out.part"; failed=$((failed + 1)); continue
    fi
    mv "$out.part" "$out"; done_n=$((done_n + 1))
done < "$list"
[ -n "$dry" ] && exit 0
echo "$done_n downloaded, $skipped already present, $failed failed"
[ "$failed" -eq 0 ]
"""


def license_text(release: dict) -> str:
    """``LICENSE.txt``: the data's license (CC BY 4.0), by reference to its legal text."""
    return f"""{release_label(release)}

The data of this release (its tables and data files) are licensed under the
Creative Commons Attribution 4.0 International license (CC BY 4.0):

    {LICENSE_URL}
    {LICENSE_URL}legalcode

You may share and adapt them for any purpose, provided you give credit. Give
it by citing the release as CITATION.txt says.

Not covered: measurements reproduced from external catalogs (the photometry
table) stay under the terms of their sources, named on the release page. The
CAMPFIRE software is licensed separately (MIT).
"""


def is_rehearsal(release: dict) -> bool:
    """Whether the release's DOI is a rehearsal one (a sandbox deposit)."""
    return bool(release.get('doi_rehearsal')) or str(release.get('doi') or '').startswith('10.5072/')


def release_record(release: dict, tables: list[dict], programs: list[dict] = (), files: dict | None = None) -> dict:
    """``release.json``: the facts of the release, for a reader and a script.
    *programs* (a NIRSpec release): its public programs with their JWST
    program ids (``dr_draft.public_programs``). *files*: the count and size
    of its file list."""
    counts = release.get('counts') or {}
    field = release.get('field')
    by_component = counts.get('by_component') or {}
    # a field release: the facts of each instrument it holds, under its component
    facts = ({c: by_component[c] for c in release.get('components') or [] if c in by_component}
             if field else counts.get('public'))
    return {
        'tag': release['tag'], 'name': release_label(release), 'scope': release.get('scope'),
        'field': field, 'version': release.get('version_label'),
        'published_at': release.get('published_at'), 'frozen_at': release.get('frozen_at'),
        'doi': release.get('doi'), 'authors': release.get('authors') or [],
        # a sandbox DOI: a rehearsal, not registered (absent on a real release)
        **({'doi_rehearsal': True} if is_rehearsal(release) else {}),
        'license': LICENSE_ID, 'license_url': LICENSE_URL,
        'format_version': release.get('dr_format_version'),
        'data_model': (lambda m: f"{m}/{data_model_version(m)}")('imaging-field' if field else 'spectroscopy'),
        # the client that opens this release (the first version that reads its data model)
        'install': install_line('imaging-field' if field else 'spectroscopy'),
        'contents': facts or {},
        'programs': list(programs),
        'jwst_program_ids': sorted({i for p in programs for i in p.get('jwst_program_ids') or []}),
        'tables': [{'file': t['name'], 'sha256': t['sha256'], 'rows': t['rows'],
                    'fits': t['name'][:-len('.ecsv')] + '.fits', 'fits_sha256': t.get('fits_sha256')} for t in tables],
        'files': files or {},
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


def _model_name(release: dict) -> str:
    """The data model of *release*: ``imaging-field`` for a field release, else ``spectroscopy``."""
    return 'imaging-field' if release.get('field') else 'spectroscopy'


_FIELD_COLUMNS = 'field,display_name,center_ra,center_dec,filters,tiles,epochs,jwst_program_ids,coverage_area_arcmin2'


def field_rows(client, tag: str, field: str) -> list[dict]:
    """The row of a field release's ``fields`` table: the field's record as it
    was frozen with the release (``dr_fields``), never the live one. A release
    frozen without it is re-frozen."""
    rows = (client.table('dr_fields').select(_FIELD_COLUMNS).eq('tag', tag).eq('field', field).limit(1)
            .execute().data) or []
    if not rows:
        raise BundleError(f"release {tag} was frozen without the record of field {field}; "
                          f"re-freeze it (`campfire dr freeze {tag}`)")
    return [{k: rows[0].get(k) for k in _FIELD_COLUMNS.split(',')}]


#: The builders a table's ``release.builder`` names: each takes what the bundle
#: has read (``_Context``) and returns the table's rows, or None when the
#: release has no such table (a NIRSpec release without photometry has no P(z)).
BUILDERS = {
    'dr_draft.program_tables': lambda ctx, name: ctx.program_tables()[name],
    'dr_draft.shutter_rows': lambda ctx, name: shutter_rows(ctx.client, ctx.tag),
    'dr_pz.band_rows': lambda ctx, name: band_rows(ctx.streams['catalog_matches'])
    if 'catalog_matches' in ctx.streams else None,
    'dr_pz.pz_rows': lambda ctx, name: pz_rows(ctx.s3, ctx.bucket, ctx.streams['catalog_matches'],
                                               ctx.streams.get('objects') or [])
    if 'catalog_matches' in ctx.streams else None,
    'dr_bundle.mosaic_input_rows': lambda ctx, name: mosaic_input_rows(ctx.s3, ctx.bucket, ctx.streams.get('manifest') or []),
    'dr_bundle.field_rows': lambda ctx, name: field_rows(ctx.client, ctx.tag, ctx.release['field']),
}


class _Context:
    """What the builders read: the release, the clients, and the export rows by stream."""

    def __init__(self, client, s3, bucket: str, release: dict, streams: dict[str, list[dict]]):
        self.client, self.s3, self.bucket, self.release, self.streams = client, s3, bucket, release, streams
        self.tag = release['tag']
        self._programs = None

    def program_tables(self) -> dict[str, list[dict]]:
        if self._programs is None:      # programs, observations and pointings come from one read
            try:
                self._programs = dict(zip(('programs', 'observations', 'pointings'), program_tables(self.client, self.tag)))
            except RecordsNotFrozen as e:
                raise BundleError(str(e)) from None
        return self._programs


def _table(tag: str, model: str, name: str, rows: list[dict]) -> dict:
    """One table of the bundle, ECSV and FITS, from the rows of its stream or builder."""
    meta = {'release': tag, 'table': name, 'data_model': model}
    try:
        columns, values = table_values(name, rows)
    except UnknownKeys as e:
        raise BundleError(str(e)) from None
    ecsv = ecsv_text(columns, values, meta).encode('utf-8')
    data = fits_bytes(name, columns, values, meta)
    return {'table': name, 'name': f'tables/{name}.ecsv', 'ecsv': ecsv, 'fits': data, 'rows': len(values),
            'sha256': 'sha256:' + hashlib.sha256(ecsv).hexdigest(),
            'fits_sha256': 'sha256:' + hashlib.sha256(data).hexdigest()}


def collect_members(client, s3, bucket: str, release: dict) -> dict[str, bytes]:
    """Everything the bundle holds, read from the database and the bucket."""
    tag = release['tag']
    model_name = _model_name(release)
    missing = undocumented(model_name)
    if missing:       # the release's data model must describe every column it publishes
        raise BundleError(f"the data model leaves these undocumented (model/model.json): {', '.join(missing)}")
    model = f"{model_name}/{data_model_version(model_name)}"
    file_facts: dict = {}
    streams: dict[str, list[dict]] = {}      # the export rows of each stream, which tables are made from
    for t in bundle_tables(client, release):
        rows = []
        for part in t['parts']:
            data = s3.get_object(Bucket=bucket, Key=part['storage_key'])['Body'].read()
            want = (part.get('sha256') or '').removeprefix('sha256:')
            if want and hashlib.sha256(data).hexdigest() != want:
                raise BundleError(f"{part['storage_key']} does not match the hash the ledger records")
            rows += parse_json_lines(gzip.decompress(data))
        if t['stream'] == 'manifest':      # the file list a reader gets: path, address, checksum as delivered
            rows = file_rows(rows)
            file_facts = {'count': len(rows), 'size_bytes': sum(int(r.get('size_bytes') or 0) for r in rows),
                          'download_base': download_base()}
        streams[t['stream']] = rows
    ctx = _Context(client, s3, bucket, release, streams)
    tables = []
    for name in M.release_tables(model_name):      # the data model's tables, in its order
        stream, builder = M.stream_of(name), M.builder_of(name)
        if stream:
            if stream not in streams:      # nothing exported (a release without photometry)
                continue
            rows = streams[stream]
        else:
            if builder not in BUILDERS:
                raise BundleError(f"table {name}: the data model names builder {builder!r}, which this client does not have")
            rows = BUILDERS[builder](ctx, name)
            if rows is None:
                continue
        tables.append(_table(tag, model, name, rows))
    cite = release_citation(release)
    programs = [] if release.get('field') else public_programs(client, tag)
    members: dict[str, bytes] = {
        'README.md': ((release.get('page_md') or f"# {release_label(release)}\n").rstrip('\n') + '\n\n'
                      + FILES_NOTE).encode('utf-8'),
        'CITATION.txt': (cite['text'] + '\n').encode('utf-8'),
        'CITATION.bib': (cite['bibtex'] + '\n').encode('utf-8'),
        'release.json': (json.dumps(release_record(release, tables, programs, file_facts), indent=2, sort_keys=True, default=str) + '\n').encode('utf-8'),
        'download.sh': download_script(release).encode('utf-8'),
        'LICENSE.txt': license_text(release).encode('utf-8'),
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
        members[t['name'][:-len('.ecsv')] + '.fits'] = t['fits']
    # the data model the tables follow: every column with its type, unit and description
    members['docs/data-model.md'] = (data_model_markdown(model_name) + '\n').encode('utf-8')
    members['docs/data-model.json'] = (json.dumps(data_model_json(model_name), indent=1, ensure_ascii=False) + '\n').encode('utf-8')
    members['SHA256SUMS'] = sha256sums(members).encode('utf-8')
    return members


def sha256sums(members: dict[str, bytes]) -> str:
    """``SHA256SUMS`` of the bundle's own files (``sha256sum -c`` reads it).
    It covers the file list, which carries the sha256 of every product."""
    return ''.join(f"{hashlib.sha256(members[p]).hexdigest()}  {p}\n" for p in sorted(members) if p != 'SHA256SUMS')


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
    if 'mosaic_inputs' in tables:
        # The programs behind a field release's mosaics, recorded with the table so that
        # what cites the release (its DOI record) names them without reading the bucket.
        tables['mosaic_inputs']['program_ids'] = mosaic_program_ids(members['tables/mosaic_inputs.ecsv'])
    result['tables'] = tables
    recorded = release.get('bundle') or {}
    said = lambda ts: {n: ((t or {}).get('storage_key'), (t or {}).get('program_ids')) for n, t in ts.items()}  # noqa: E731
    if recorded.get('storage_key') == key and said(recorded.get('tables') or {}) == said(tables):
        say(f"  the bundle of {tag} is current ({len(data):,} bytes)")
        return result
    # The bundle a DOI record holds is the one the release serves: once it is
    # deposited it is not replaced (dr_bundle_set refuses too). A page edited
    # later shows on the site; the deposited bundle keeps the page of its day.
    deposit = release.get('deposit') or {}
    if deposit.get('provider') == 'zenodo' and deposit.get('deposited_at') and deposit.get('bundle_sha256') != f'sha256:{sha}':
        result['kept_deposited'] = True
        result['storage_key'], result['sha256'] = recorded.get('storage_key'), recorded.get('sha256')
        say(f"  the bundle of {tag} is deposited with its DOI record and is kept as it is")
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
