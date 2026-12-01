#!/usr/bin/env python3
"""Sync the release-table declarations and the ECSV fixture into web/.

Copies python/campfire/dr_tables.json to web/lib/dr-tables.json, and rewrites
the expected ECSV text of every case in web/lib/dr-ecsv.fixture.json from its
rows with the Python writer (campfire/dr_ecsv.py). The web writer
(web/lib/dr-ecsv.ts) is tested against that text, so run this after changing
the declarations or the Python writer, then make the web tests pass.

    python scripts/sync_dr_tables.py
"""
import json
import shutil
from pathlib import Path

from campfire import dr_ecsv

WEB_LIB = Path(__file__).resolve().parents[1] / 'web' / 'lib'
META_RELEASE = 'nirspec-v1.0'


def main() -> None:
    shutil.copyfile(dr_ecsv.SCHEMA_PATH, WEB_LIB / 'dr-tables.json')
    path = WEB_LIB / 'dr-ecsv.fixture.json'
    cases = json.loads(path.read_text(encoding='utf-8'))
    for stream, case in cases.items():
        case['ecsv'] = dr_ecsv.to_ecsv(stream, case['rows'], {'release': META_RELEASE, 'table': dr_ecsv.table_name(stream)})
    path.write_text(json.dumps(cases, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f"synced {WEB_LIB / 'dr-tables.json'} and {path} ({len(cases)} tables)")


if __name__ == '__main__':
    main()
