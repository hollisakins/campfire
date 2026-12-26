"""What each mosaic in the cloud was built from, as database rows.

A mosaic's manifest file names the exposures it was drizzled from and the
``wcs_hash`` each had. A deploy records that (``mosaic_manifests``,
``mosaic_inputs``) under the hash of the manifest file, for every manifest whose
local bytes are the ones in the cloud. ``catalog.mosaic_inputs`` shows the rows
of the manifest that is active there and joins the WCS each exposure was
drizzled with (``exposure_wcs``).

An exposure re-aligned after its mosaic was built, and before either was
deployed, has lost that WCS: its row then has none. The newer one is never
shown in its place; :func:`without_wcs` counts them for the deploy to say so.
"""
from __future__ import annotations

import hashlib
import json

from campfire_layout import parse_key

#: What an input of a manifest is called there -> its column in ``mosaic_inputs``.
INPUT_COLUMNS = {
    'filename': 'filename', 'wcs_hash': 'wcs_hash', 'visit': 'visit', 'detector': 'detector', 'date_obs': 'date_obs',
    'program': 'program_id', 'cal_ver': 'calibration_software_version', 'crds_ctx': 'calibration_context',
}
_WCS_KEY = 'instrument, field, filter, filename, wcs_hash'


def manifest_rows(storage_key: str, data: bytes) -> tuple[dict, list[dict]]:
    """``(mosaic_manifests row, its mosaic_inputs rows)`` of a manifest file.
    Raises ``ValueError`` for one that does not name its mosaic."""
    m = json.loads(data)
    pk = parse_key(storage_key)      # what an older manifest does not name
    m['instrument'] = m.get('instrument') or pk.product_type.removesuffix('_mosaic_manifest')
    m['field'], m['filter'] = m.get('field') or pk.scope.field, m.get('filter') or pk.scope.filt
    lacking = [k for k in ('instrument', 'field', 'tile', 'filter', 'pixel_scale') if not m.get(k)]
    if lacking:
        raise ValueError(f"{storage_key} does not name its {', '.join(lacking)}")
    digest = f'sha256:{hashlib.sha256(data).hexdigest()}'
    head = {'manifest_hash': digest, 'storage_key': storage_key,
            **{k: m[k] for k in ('instrument', 'field', 'tile', 'filter', 'pixel_scale')},
            'epoch': m.get('epoch') or '', 'pipeline_version': m.get('pipeline_version')}
    inputs = {e['filename']: {'manifest_hash': digest, **{column: e.get(key) for key, column in INPUT_COLUMNS.items()}}
              for e in m.get('inputs') or []}
    return head, list(inputs.values())


def insert_manifests(client, records: list[tuple[dict, list[dict]]], batch_size: int = 500) -> None:
    """Record manifests (:func:`manifest_rows`). One already there is skipped:
    its hash is that of the file, so it cannot say anything else."""
    for table, rows, key in (('mosaic_manifests', [head for head, _ in records], 'manifest_hash'),
                             ('mosaic_inputs', [r for _, inputs in records for r in inputs], 'manifest_hash,filename')):
        for i in range(0, len(rows), batch_size):
            client.table(table).upsert(rows[i:i + batch_size], on_conflict=key, ignore_duplicates=True).execute()


def active_hashes(client, storage_keys: list[str], batch_size: int = 100) -> dict[str, str]:
    """``{storage_key: content_hash}`` of the files the cloud holds."""
    out = {}
    for i in range(0, len(storage_keys), batch_size):
        rows = (client.table('storage_objects').select('storage_key, content_hash')
                .in_('storage_key', storage_keys[i:i + batch_size]).eq('root', 'live').eq('status', 'active')
                .execute().data) or []
        out.update({r['storage_key']: r['content_hash'] for r in rows})
    return out


def record_deployed(client, tasks) -> list[tuple[dict, list[dict]]]:
    """Record the manifests among *tasks* (upload tasks) that are in the cloud
    byte for byte; returns them. A local manifest that was held back (its mosaic
    did not change, or failed to upload) describes no mosaic in the cloud."""
    hashes = active_hashes(client, [t.r2_key for t in tasks])
    records = []
    for task in tasks:
        if task.r2_key not in hashes:
            continue
        data = task.local_path.read_bytes()
        if f'sha256:{hashlib.sha256(data).hexdigest()}' == hashes[task.r2_key]:
            records.append(manifest_rows(task.r2_key, data))
    insert_manifests(client, records)
    return records


def input_wcs(client, records, columns: str = _WCS_KEY) -> dict[tuple, dict]:
    """The ``exposure_wcs`` rows of the inputs of *records*, by
    :func:`wcs_key`. Reading them later gives the same: a row never changes."""
    wanted: dict[tuple, set] = {}
    for head, inputs in records:
        for r in inputs:
            key = wcs_key(head, r)
            if key[-1]:
                wanted.setdefault(key[:3], set()).add(key[3])
    out = {}
    for (instrument, field, filt), names in sorted(wanted.items()):
        names = sorted(names)
        for i in range(0, len(names), 100):
            # by name: an exposure has a row per solution, few enough for one page
            rows = (client.table('exposure_wcs').select(columns).eq('instrument', instrument).eq('field', field)
                    .eq('filter', filt).in_('filename', names[i:i + 100]).limit(1000).execute().data) or []
            if len(rows) == 1000:
                raise RuntimeError(f'too many WCS solutions of {instrument} {field} {filt} for one page')
            out.update({(r['instrument'], r['field'], r['filter'], r['filename'], r['wcs_hash']): r for r in rows})
    return out


def wcs_key(head: dict, row: dict) -> tuple:
    """The ``exposure_wcs`` key of one input of a manifest."""
    return (head['instrument'], head['field'], head['filter'], row['filename'].removesuffix('.fits'), row.get('wcs_hash'))


def without_wcs(client, records) -> list[str]:
    """The exposures of *records* whose drizzled WCS is not recorded, each once."""
    have = input_wcs(client, records)
    return sorted({r['filename'] for head, inputs in records for r in inputs if wcs_key(head, r) not in have})
