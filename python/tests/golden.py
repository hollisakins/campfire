"""The golden fixture: a tiny release of each data model, checked in as files.

``tests/data/golden/<model>/`` is the unpacked bundle of a three-object
spectroscopy release and of an imaging release of one field with two
instruments (two NIRCam mosaics, one of them also an epoch under another name,
and one MIRI mosaic), built by the real builder
(``dr_bundle.collect_members``) from ``tests/data/golden/inputs.json`` (export
rows cut from the seed releases, and the mosaic manifest files).
Whatever reads a release as files (an index loader, a browser adapter, a
reader's script) is tested against these trees.

A change to what a release's files hold shows up as a diff here. After a
deliberate one, rebuild and commit the trees::

    python -m tests.golden --write          (from python/)
"""
from __future__ import annotations

import gzip
import io
import json
import os
import sys
from pathlib import Path

from campfire import dr_bundle

from .fakes import FakePostgrest

ROOT = Path(__file__).with_name('data') / 'golden'
RELEASES = {
    'spectroscopy': {
        'tag': 'nirspec-v0.1', 'state': 'published', 'scope': 'nirspec', 'field': None, 'version_label': 'v0.1',
        'components': ['nirspec'], 'counts': {'public': {'objects': 3, 'spectra': 4, 'programs': 3}},
        'frozen_at': '2026-12-01T00:00:00Z', 'published_at': '2026-12-02T00:00:00Z', 'doi': None,
        'authors': [{'name': 'CAMPFIRE Collaboration'}], 'dr_format_version': 1, 'bundle': None, 'notes': None,
        'known_issues': None,
        'page_md': '# Golden spectroscopy release\n\nThree objects of the seed, for tests. Not a data release.'},
    'imaging-field': {
        'tag': 'a2744-v0.1', 'state': 'published', 'scope': 'imaging', 'field': 'a2744', 'version_label': 'v0.1',
        'components': ['miri/a2744', 'nircam/a2744'],
        'counts': {'by_component': {'nircam/a2744': {'mosaics': 2}, 'miri/a2744': {'mosaics': 1}}},
        'frozen_at': '2026-12-01T00:00:00Z', 'published_at': '2026-12-02T00:00:00Z', 'doi': None,
        'authors': [{'name': 'CAMPFIRE Collaboration'}], 'dr_format_version': 1, 'bundle': None, 'notes': None,
        'known_issues': None,
        'page_md': '# Golden imaging release\n\nThree mosaics of the seed field, of two instruments, for tests. Not a data release.'},
}


class _S3:
    def __init__(self, objects: dict[str, bytes]):
        self.objects = objects

    def get_object(self, Bucket, Key):
        return {'Body': io.BytesIO(self.objects[Key])}


def fixture(model: str) -> tuple[dict, dict, dict[str, bytes]]:
    """What the golden release of *model* is built from: ``(release row,
    database tables, objects of the data bucket)``."""
    inputs = json.loads((ROOT / 'inputs.json').read_text(encoding='utf-8'))[model]
    release = dict(RELEASES[model])
    tag = release['tag']
    objects = {k: v.encode('utf-8') for k, v in (inputs.get('objects') or {}).items()}
    ledger = []
    for stream, rows in inputs['streams'].items():
        # a field release exports its file list per component (one per instrument)
        parts: dict[str, list] = {}
        for r in rows:
            parts.setdefault(r['component'] if release['field'] else 'public', []).append(r)
        for partition, mine in sorted(parts.items()):
            key = f"dr/{tag}/exports/{stream}/golden-{partition.replace('/', '_')}.jsonl.gz"
            objects[key] = gzip.compress(('\n'.join(json.dumps(r) for r in mine) + '\n').encode('utf-8'), mtime=0)
            ledger.append({'tag': tag, 'stream': stream, 'partition': partition, 'storage_key': key, 'sha256': None,
                           'rows': len(mine), 'state': 'ready'})
    tables = {'dr_releases': [release], 'dr_exports': ledger, 'dr_docs': [], 'dr_manifest': [],
              'dr_spectra': [], 'dr_observations': [], 'dr_programs': [], 'dr_shutters': [], **(inputs.get('tables') or {})}
    # the records frozen with the release are read by its tag (inputs.json leaves it out)
    for name in ('dr_observations', 'dr_programs', 'dr_shutters'):
        tables[name] = [{'tag': tag, **r} for r in tables[name]]
    return release, tables, objects


def build(model: str) -> dict[str, bytes]:
    """The files of the golden release of *model*: ``{path within the tree: bytes}``."""
    release, tables, objects = fixture(model)
    base = os.environ.pop('CAMPFIRE_DR_DOWNLOAD_BASE', None)      # the trees name the real download host
    try:
        return dr_bundle.collect_members(FakePostgrest(tables=tables), _S3(objects), 'data', release)
    finally:
        if base is not None:
            os.environ['CAMPFIRE_DR_DOWNLOAD_BASE'] = base


def write() -> None:
    for model in RELEASES:
        tree = ROOT / model
        members = build(model)
        for old in sorted(p for p in tree.rglob('*') if p.is_file()) if tree.exists() else []:
            if old.relative_to(tree).as_posix() not in members:
                old.unlink()
        for path, data in members.items():
            (tree / path).parent.mkdir(parents=True, exist_ok=True)
            (tree / path).write_bytes(data)
        print(f"{model}: {len(members)} files")


if __name__ == '__main__':
    if sys.argv[1:] == ['--write']:
        write()
    else:
        sys.exit(__doc__)
