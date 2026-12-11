#!/usr/bin/env python
"""Regenerate ``pipeline/campfire_pipeline/data/roman_skycells.json`` from the
Roman sky map in CRDS.

The sky map (``roman_wfi_skycells_<NNNN>.asdf``, 1.3 GB) tessellates the sky
into 4058 projection regions, each a TAN projection about its own tangent
point, cut into 5000 x 5000 cells of 55 mas that overlap their neighbours by
100 pixels. Everything about a cell follows from its name and its region (see
``campfire_pipeline/imaging/skycells.py``), so only the region table (block 0
of the file, 357 kB) is read, with two HTTP range requests, and written out.

    python scripts/sync_roman_skycells.py            # the pinned file
    python scripts/sync_roman_skycells.py --check    # verify cells against it

``--check`` reads the cell tables of 15 regions (the poles among them), in
both map versions, and
verifies the derived tangent point and reference pixel of every cell in them.
"""

import argparse
import json
import re
import struct
import sys
import urllib.request
from pathlib import Path

import numpy as np

SKYMAP = 'roman_wfi_skycells_0002.asdf'
URL = f'https://stpubdata.s3.amazonaws.com/roman/crds/references/roman/{SKYMAP}'
# Version 1 of the map: the same regions, the cells laid out mirrored
# (campfire_pipeline/imaging/skycells.py). --check verifies both.
URLS = {1: URL.replace('_0002.asdf', '_0001.asdf'), 2: URL}
OUT = (Path(__file__).resolve().parent.parent / 'pipeline' / 'campfire_pipeline'
       / 'data' / 'roman_skycells.json')

REGION_DTYPE = np.dtype([
    ('index', '<i4'), ('ra_tangent', '<f8'), ('dec_tangent', '<f8'),
    ('ra_min', '<f8'), ('ra_max', '<f8'), ('dec_min', '<f8'),
    ('dec_max', '<f8'), ('orientat', '<f4'), ('x_tangent', '<f8'),
    ('y_tangent', '<f8'), ('nx', '<i4'), ('ny', '<i4'),
    ('skycell_start', '<i4'), ('skycell_end', '<i4')])
CELL_DTYPE = np.dtype(
    [('name', '<U16'), ('ra_center', '<f8'), ('dec_center', '<f8'),
     ('orientat', '<f4'), ('x_tangent', '<f8'), ('y_tangent', '<f8')]
    + [(f'{c}_corn{k}', '<f8') for k in range(1, 5) for c in ('ra', 'dec')])
_BLOCK_MAGIC = b'\xd3BLK'


def _get(start, stop, url=URL):
    req = urllib.request.Request(url, headers={'Range': f'bytes={start}-{stop - 1}'})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read()


def _block(head, offset):
    """``(data_start, used_size)`` of the ASDF block whose magic is at *offset*."""
    header_size = struct.unpack('>H', head[offset + 4:offset + 6])[0]
    header = head[offset + 6:offset + 6 + header_size]
    _flags, compression, _alloc, used, _data = struct.unpack('>I4sQQQ', header[:32])
    if compression.strip(b'\x00'):
        raise RuntimeError(f'compressed block ({compression!r}) not supported')
    return offset + 6 + header_size, used


def read_tables(head_bytes=1_500_000, url=URL):
    """The region table, and where the cell table starts in the file."""
    head = _get(0, head_bytes, url)
    if b'nxy_skycell: 5000' not in head or b'pixel_scale: 0.055' not in head \
            or b'skycell_border_pixels: 100' not in head:
        raise RuntimeError('the sky map no longer has 5000-pixel cells of 55 mas '
                           'with a 100-pixel border: the derivation needs review')
    start0, used0 = _block(head, head.index(_BLOCK_MAGIC))
    if used0 % REGION_DTYPE.itemsize:
        raise RuntimeError('region table size does not match its row layout')
    if start0 + used0 + 64 > len(head):
        raise RuntimeError('increase head_bytes')
    regions = np.frombuffer(head[start0:start0 + used0], dtype=REGION_DTYPE)
    start1, _ = _block(head, head.index(_BLOCK_MAGIC, start0 + used0))
    return regions, start1


def main():
    sys.path.insert(0, str(OUT.parent.parent.parent))
    from campfire_pipeline.imaging import skycells

    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--check', action='store_true',
                    help='verify the derivation on the cells of a few regions')
    args = ap.parse_args()
    regions, cells_start = read_tables()

    if args.check:
        tables = {v: read_tables(url=u) for v, u in URLS.items()}
        for k in REGION_DTYPE.names:
            if not np.array_equal(tables[1][0][k], regions[k]):
                raise RuntimeError(f'the version 1 and 2 region tables differ '
                                   f'in {k}: the shared JSON no longer holds')
        rng = np.random.default_rng(0)
        picks = list(rng.choice(len(regions), 12, replace=False))
        picks += [int(np.argmin(np.abs(regions['dec_tangent'] - 90))),
                  int(np.argmin(np.abs(regions['dec_tangent'] + 90))),
                  int(np.flatnonzero(regions['index'] == 1916)[0])]
        n = 0
        for version, (_, start) in sorted(tables.items()):
            for i in picks:
                r = regions[i]
                a, b = int(r['skycell_start']), int(r['skycell_end'])
                cells = np.frombuffer(_get(start + a * CELL_DTYPE.itemsize,
                                           start + b * CELL_DTYPE.itemsize,
                                           URLS[version]), dtype=CELL_DTYPE)
                for c in cells:
                    name = str(c['name'])
                    w = skycells.skycell_wcs(name, version)
                    assert list(w.wcs.crval) == [float(r['ra_tangent']),
                                                 float(r['dec_tangent'])], c
                    # the map's x_tangent / y_tangent are 0-based crpix
                    assert abs(w.wcs.crpix[0] - 1 - c['x_tangent']) < 1e-6, c
                    assert abs(w.wcs.crpix[1] - 1 - c['y_tangent']) < 1e-6, c
                    corners = np.array(skycells.skycell_corners(name, version))
                    table = np.array([(c[f'ra_corn{k}'], c[f'dec_corn{k}'])
                                      for k in range(1, 5)])
                    d = corners - table
                    d[:, 0] = (d[:, 0] + 180) % 360 - 180
                    d[:, 0] *= np.cos(np.radians(table[:, 1]))
                    assert np.abs(d).max() * 3.6e6 < 1.0, (version, name, d)
                n += len(cells)
        print(f'checked {n} cells in {len(picks)} regions of map versions 1 '
              'and 2: crpix exact, corners within 1 mas')
        return

    if not np.all(regions['orientat'] == 0):
        raise RuntimeError('a projection region has a non-zero orientation')
    table = {
        'source': SKYMAP,
        'pixel_scale_arcsec': 0.055,
        'nxy': 5000,
        'border': 100,
        # The box is the region's share of the sky (ra_min > ra_max across RA
        # 0; RA 0-360 at a pole); its edge cells reach past it.
        'columns': ['prefix', 'ra_tangent', 'dec_tangent',
                    'ra_min', 'ra_max', 'dec_min', 'dec_max'],
        'regions': [
            [skycells.region_prefix(r['ra_tangent'], r['dec_tangent']),
             float(r['ra_tangent']), float(r['dec_tangent']),
             float(r['ra_min']), float(r['ra_max']),
             float(r['dec_min']), float(r['dec_max'])]
            for r in regions],
    }
    prefixes = [row[0] for row in table['regions']]
    if len(set(prefixes)) != len(prefixes):
        raise RuntimeError('two projection regions share a name prefix')
    OUT.write_text(json.dumps(table, separators=(',', ':')) + '\n')
    print(f'wrote {OUT} ({len(prefixes)} regions, {OUT.stat().st_size / 1e3:.0f} kB)')


if __name__ == '__main__':
    main()
