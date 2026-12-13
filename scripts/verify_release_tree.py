#!/usr/bin/env python3
"""
Check a downloaded data release, using nothing of CAMPFIRE.

Point it at an unpacked release bundle (``campfire-<tag>/``), before or after
its products were downloaded beside it, each at its ``path`` in
``tables/files.ecsv``. It checks, with the standard library and astropy alone:

* every file of the bundle against ``SHA256SUMS``;
* every table in both formats (``tables/*.ecsv`` and ``*.fits``): readable,
  the same columns and row count;
* every product listed in ``tables/files.ecsv`` that is on disk: its size and
  sha256, and the ``CMPFRDR`` card of a stamped FITS.

Exit status 0 when nothing is wrong. Products not downloaded are counted, not
errors, unless ``--complete`` is given.

Usage:
    python scripts/verify_release_tree.py campfire-nirspec-v1.0 [--complete]
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import warnings
from pathlib import Path


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for piece in iter(lambda: f.read(8 << 20), b''):
            h.update(piece)
    return h.hexdigest()


def text(value) -> str:
    """A table cell as text; a missing value is ''."""
    import numpy as np
    return '' if value is np.ma.masked else str(value)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('tree', type=Path)
    ap.add_argument('--complete', action='store_true', help='a product missing on disk is an error')
    args = ap.parse_args()
    from astropy.io import fits
    from astropy.table import Table

    root, problems = args.tree, []
    for line in (root / 'SHA256SUMS').read_text().splitlines():
        sha, name = line.split('  ', 1)
        if not (root / name).is_file():
            problems.append(f'{name}: listed in SHA256SUMS, missing')
        elif sha256_of(root / name) != sha:
            problems.append(f'{name}: sha256 does not match SHA256SUMS')
    print(f"bundle: {len((root / 'SHA256SUMS').read_text().splitlines())} files checked against SHA256SUMS")

    for ecsv in sorted((root / 'tables').glob('*.ecsv')):
        t = Table.read(ecsv, format='ascii.ecsv')
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')          # a missing boolean reads as False, with a warning
            f = Table.read(ecsv.with_suffix('.fits'), hdu=1)
        if t.colnames != f.colnames or len(t) != len(f):
            problems.append(f'tables/{ecsv.stem}: the ECSV and the FITS differ')
        print(f"  {ecsv.stem:<12} {len(t):>7} rows {len(t.colnames):>4} columns")

    files = Table.read(root / 'tables' / 'files.ecsv', format='ascii.ecsv')
    ok = stamped = absent = unverifiable = 0
    for r in files:
        path, sha = root / text(r['path']), text(r['sha256'])
        if not path.is_file():
            absent += 1
            if args.complete:
                problems.append(f"{r['path']}: not downloaded")
            continue
        if not sha:
            unverifiable += 1
            problems.append(f"{r['path']}: the file list gives no sha256")
            continue
        if path.stat().st_size != int(r['size_bytes']) or sha256_of(path) != sha:
            problems.append(f"{r['path']}: size or sha256 does not match the file list")
            continue
        ok += 1
        if r['stamped']:
            if not fits.getheader(path).get('CMPFRDR'):
                problems.append(f"{r['path']}: stamped, but its header has no CMPFRDR")
            stamped += 1
    print(f"products: {ok} verified ({stamped} stamped), {absent} not downloaded, {unverifiable} without a checksum")
    for p in problems[:50]:
        print(f"  ✗ {p}")
    if len(problems) > 50:
        print(f"  … and {len(problems) - 50} more")
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
