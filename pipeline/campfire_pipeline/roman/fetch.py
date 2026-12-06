"""Fetch Roman WFI Level 2 files from a public S3 bucket into ``raw/romanwfi/``.

The archive holds one ``*_cal.asdf`` per detector per exposure (about 200 MB)
and beside each a ``*_wcs.asdf`` of 50 kB with the same metadata and WCS. A
WFI exposure is eighteen detectors over 0.28 square degrees, and a field is
usually a small part of that, so the selection reads the sidecars first and
downloads only the detectors whose footprint (``s_region``) touches one of the
field's tiles. A field without tiles takes every file its globs select.

Files land in ``raw/romanwfi/<program>/<filter>/``, the layout ``ingest``
reads. Listing and download are anonymous HTTPS; nothing here needs ``boto3``
or ``roman_datamodels`` (the sidecar's footprint is read from its YAML header
as text).
"""

import fnmatch
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

from campfire_pipeline.common.io import log
from campfire_pipeline.roman.exposure import parse_l2_name

DEFAULT_BUCKET = 'stpubdata'
_NS = '{http://s3.amazonaws.com/doc/2006-03-01/}'
_SREGION_RE = re.compile(rb's_region:\s*[\'"]?\s*POLYGON\s+ICRS\s+([-+.\deE\s]+)')
_TIMEOUT = 120


def _url(bucket, key=''):
    return f'https://{bucket}.s3.amazonaws.com/{urllib.parse.quote(key)}'


def list_keys(bucket, prefix):
    """``[(key, size)]`` of every object under *prefix* (paginated)."""
    out, token = [], None
    while True:
        query = {'list-type': '2', 'prefix': prefix, 'max-keys': '1000'}
        if token:
            query['continuation-token'] = token
        url = _url(bucket) + '?' + urllib.parse.urlencode(query)
        with urllib.request.urlopen(url, timeout=_TIMEOUT) as resp:
            root = ET.fromstring(resp.read())
        for item in root.iter(f'{_NS}Contents'):
            out.append((item.findtext(f'{_NS}Key'),
                        int(item.findtext(f'{_NS}Size') or 0)))
        if root.findtext(f'{_NS}IsTruncated') != 'true':
            return out
        token = root.findtext(f'{_NS}NextContinuationToken')


def sidecar_footprint(data):
    """Footprint ``[(ra, dec), ...]`` from the bytes of a ``*_wcs.asdf``
    sidecar (or of the head of a ``*_cal.asdf``), or ``None`` if it carries
    none. The ``s_region`` string is read from the YAML header as text; YAML
    may fold it over several lines."""
    m = _SREGION_RE.search(data)
    if not m:
        return None
    try:
        values = [float(v) for v in m.group(1).split()]
    except ValueError:
        return None
    if len(values) < 6 or len(values) % 2:
        return None
    return list(zip(values[0::2], values[1::2]))


def _read_head(bucket, key, nbytes=262144):
    req = urllib.request.Request(_url(bucket, key),
                                 headers={'Range': f'bytes=0-{nbytes - 1}'})
    with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
        return resp.read()


def _overlaps(footprint, tile_polygons):
    from shapely.geometry import Polygon
    poly = Polygon(footprint)
    return any(poly.intersects(t) for t in tile_polygons)


def tile_polygons(field):
    """The field's tiles as shapely polygons on the sky (empty: no tiles)."""
    from shapely.geometry import Polygon
    return [Polygon(field.get_tile_corners(name)) for name in field.tiles]


def select(keys, field, filters=None, bucket=DEFAULT_BUCKET, n_threads=8,
           read_head=_read_head):
    """The Level 2 keys of *keys* that belong to *field*: named by its file
    globs (minus its skip list), in one of *filters*, and overlapping one of
    its tiles. Returns ``[(key, size, filter, program)]``."""
    filters = [f.lower() for f in (filters or field.filters)]
    sizes = dict(keys)
    wanted = []
    for key, size in keys:
        name = os.path.basename(key)
        parts = parse_l2_name(name)
        if parts is None or parts['filter'] not in filters:
            continue
        if not any(fnmatch.fnmatch(name, p + '*') for p in field.files):
            continue
        if any(fnmatch.fnmatch(name, p + '*') for p in field.skip):
            continue
        # the raw tree names a program without its leading zeros
        wanted.append((key, size, parts['filter'],
                       str(int(parts['program']))))
    tiles = tile_polygons(field)
    if not tiles or not wanted:
        return wanted

    def footprint_of(item):
        key = item[0]
        sidecar = key.removesuffix('_cal.asdf') + '_wcs.asdf'
        data = read_head(bucket, sidecar if sidecar in sizes else key)
        return sidecar_footprint(data)

    with ThreadPoolExecutor(max_workers=n_threads) as pool:
        footprints = list(pool.map(footprint_of, wanted))
    kept = []
    for item, footprint in zip(wanted, footprints):
        # a file whose footprint cannot be read is kept, not silently dropped
        if footprint is None or _overlaps(footprint, tiles):
            kept.append(item)
    log(f"fetch: {len(kept)} of {len(wanted)} detector files overlap the "
        f"field's tiles")
    return kept


def _download(bucket, key, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + '.part'
    try:
        with urllib.request.urlopen(_url(bucket, key),
                                    timeout=_TIMEOUT) as resp, \
                open(tmp, 'wb') as out:
            while True:
                chunk = resp.read(1 << 22)
                if not chunk:
                    break
                out.write(chunk)
        os.replace(tmp, dest)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return dest


def fetch(field, prefix, bucket=DEFAULT_BUCKET, filters=None, dry_run=False,
          n_threads=4):
    """Download the field's Level 2 files found under ``s3://bucket/prefix``.
    Returns the local paths (existing files of the right size are kept)."""
    # List under each glob's literal start: a program's directory holds
    # hundreds of thousands of objects, a visit's a few hundred.
    starts = sorted({re.split(r'[*?\[]', p, maxsplit=1)[0]
                     for p in field.files})
    starts = [s for s in starts
              if not any(s != t and s.startswith(t) for t in starts)]
    keys = sorted({k for start in starts
                   for k in list_keys(bucket, prefix + start)})
    log(f"fetch: {len(keys)} objects under s3://{bucket}/{prefix} "
        f"matching {starts}")
    chosen = select(keys, field, filters=filters, bucket=bucket)
    total = sum(size for _, size, _, _ in chosen)
    todo, paths = [], []
    for key, size, filt, program in chosen:
        dest = os.path.join(field.raw_root, program, filt,
                            os.path.basename(key))
        paths.append(dest)
        if not (os.path.exists(dest) and os.path.getsize(dest) == size):
            todo.append((key, dest))
    log(f"fetch: {len(chosen)} files ({total / 1e9:.1f} GB) selected, "
        f"{len(todo)} to download")
    if dry_run:
        for key, _ in todo:
            log(f"  would download {os.path.basename(key)}")
        return paths
    with ThreadPoolExecutor(max_workers=n_threads) as pool:
        for dest in pool.map(lambda kd: _download(bucket, *kd), todo):
            log(f"  downloaded {os.path.basename(dest)}")
    return paths
