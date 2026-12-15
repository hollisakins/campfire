"""Download Roman WFI Level 2 files from MAST: ``cfpipe download --instrument romanwfi``.

Files are found through MAST's Roman mission search (``astroquery.mast``
``MastMissions(mission='roman')``), not the CAOM catalog the JWST download
reads by default: at the first data release CAOM listed one visit of a
program whose every Level 2 exposure the mission search had. A search row is
one detector of one exposure (a "file set", e.g.
``r0106101001001007001_0006_wfi06_f146``) and carries its footprint, so a
cone (``--target``, ``--radius``), or a Roman sky cell named as the target,
selects detectors, not whole exposures. Only imaging is kept
(``f<NNN>`` elements; the grism, prism and darks are not reduced).

Files land in ``raw/romanwfi/<pid>/<filter>/``, the layout ``ingest`` reads,
with a ``manifest.ecsv`` per program as for NIRCam and MIRI. The selected
detectors' files are listed through the mission's ``list_products`` in
batches, checked so that none goes missing (``cal_products``), and
retrieved from the mission's ``retrieve_product`` endpoint by the shared
downloader, which skips files already on disk at the archive's size.
"""

import os
import re
from pathlib import Path

from campfire_layout import Scope, raw_path

from campfire_pipeline.roman.exposure import parse_l2_name

MISSION = 'roman'
SEARCH_URL = 'https://mast.stsci.edu/search/roman/api/v0.1'
RETRIEVE_URL = f'{SEARCH_URL}/retrieve_product'
# Generous: a program's search rows are one per detector per exposure plus
# the Level 3 sky cells, and a full cap means rows were left out.
QUERY_LIMIT = 50_000
_COLUMNS = ['fileSetName', 'optical_element', 'exposure_time', 's_region',
            'visit_start_time', 'exposure_type', 'filedate']
# Only science imaging. The search also lists wavefront-sensing exposures
# (WFI_WFSC: commissioning data through imaging filters, which romancal does
# not align to Gaia) and spectroscopy (WFI_SPECTRAL).
IMAGING_EXPOSURE_TYPE = 'WFI_IMAGE'
_IMAGING_FILTER_RE = re.compile(r'^f\d{3}$')


def _missions():
    from astroquery.mast import MastMissions
    return MastMissions(mission=MISSION)


def search(program_id, client=None):
    """The program's search rows (an astropy Table), or ``None``.

    The mission search's cone (``query_region``) is not used: combined with
    a program it returned rows from the whole program, up to its cap. The
    cone is applied to the rows' footprints instead (``touches``)."""
    client = client or _missions()
    rows = client.query_criteria(program=str(int(program_id)),
                                 limit=QUERY_LIMIT, select_cols=_COLUMNS)
    if len(rows) >= QUERY_LIMIT:
        raise RuntimeError(
            f'The Roman mission search returned {len(rows)} rows, the cap '
            'this download asks for: some were left out.')
    return rows if len(rows) else None


def resolve_target(target, radius_deg, skycell_version=2):
    """The area of one ``--target``: ``(ra0, dec0, shape)`` with *shape* a
    shapely geometry on the tangent plane at ``(ra0, dec0)``, in degrees.

    A Roman sky cell name (``149p03x33y40``) is that cell, read in sky map
    ``skycell_version``: the same name is a different cell in versions 1 and
    2, and archive coadds made before romancal 1.2.0 use version 1
    (``imaging/skycells.py``). A region prefix (``261p72``) is that region
    (:func:`region_area`). Anything else is a cone of *radius_deg* about
    ``"RA Dec"`` (degrees) or a resolvable name."""
    from shapely.geometry import Point, Polygon

    from campfire_pipeline.imaging import skycells
    if skycells.is_region(target):
        return region_area(target)
    if skycells.is_skycell(target):
        # Projected about its region's tangent point, the cell's own TAN
        # projection centre: averaging corner RAs fails across RA 0.
        ra0, dec0 = skycells.skycell_tile(target)['tangent_point']
        corners = skycells.skycell_corners(target, version=skycell_version)
        return ra0, dec0, Polygon(_project(corners, ra0, dec0))
    parts = str(target).replace(',', ' ').split()
    radec = None
    if len(parts) == 2:
        try:
            radec = float(parts[0]), float(parts[1])
        except ValueError:
            pass
    if radec is None:
        from astropy.coordinates import SkyCoord
        c = SkyCoord.from_name(target)
        radec = float(c.ra.deg), float(c.dec.deg)
    return radec[0], radec[1], Point(0.0, 0.0).buffer(radius_deg)


# A region's edge cells reach up to one cell (4800 pixels of 55 mas) past its
# box; a file reaching only those cells still belongs to the region.
REGION_PAD_DEG = 4800 * 0.055 / 3600


def region_area(prefix, pad_deg=REGION_PAD_DEG):
    """A projection region as ``resolve_target`` gives an area: its sky map
    box, drawn on the region's own tangent plane and grown by *pad_deg*."""
    import numpy as np
    from shapely.geometry import Polygon

    from campfire_pipeline.imaging import skycells
    ra0, dec0 = skycells.region_tangent_point(prefix)
    ra_min, ra_max, dec_min, dec_max = skycells.region_box(prefix)
    if ra_max <= ra_min:
        ra_max += 360.0
    if ra_max - ra_min >= 360.0:
        # a polar cap: the circle at its other declination
        edge = dec_min if dec0 > 0 else dec_max
        ra = np.linspace(0.0, 360.0, 361)
        corners = np.column_stack([ra, np.full_like(ra, edge)])
    else:
        n = 64  # lines of constant declination are curves on the plane
        ra = np.linspace(ra_min, ra_max, n)
        dec = np.linspace(dec_min, dec_max, n)
        corners = np.concatenate([
            np.column_stack([ra, np.full(n, dec_min)]),
            np.column_stack([np.full(n, ra_max), dec]),
            np.column_stack([ra[::-1], np.full(n, dec_max)]),
            np.column_stack([np.full(n, ra_min), dec[::-1]])])
    return ra0, dec0, Polygon(_project(corners, ra0, dec0)).buffer(pad_deg)


def footprint(s_region):
    """``[(ra, dec), ...]`` of an ``s_region`` ``POLYGON``, or ``None``."""
    tokens = str(s_region or '').split()
    if not tokens or tokens[0].upper() != 'POLYGON':
        return None
    values = []
    for tok in tokens[1:]:
        try:
            values.append(float(tok))
        except ValueError:
            continue  # the frame (ICRS)
    if len(values) < 6 or len(values) % 2:
        return None
    return list(zip(values[0::2], values[1::2]))


def _project(corners, ra0, dec0):
    """Gnomonic projection of *corners* about ``(ra0, dec0)``, in degrees,
    or ``None`` if a corner is on the far hemisphere."""
    import numpy as np
    ra, dec = np.radians(np.array(corners, dtype=float)).T
    a0, d0 = np.radians(ra0), np.radians(dec0)
    cosc = np.sin(d0) * np.sin(dec) + np.cos(d0) * np.cos(dec) * np.cos(ra - a0)
    if np.any(cosc <= 0):
        return None
    x = np.cos(dec) * np.sin(ra - a0) / cosc
    y = (np.cos(d0) * np.sin(dec)
         - np.sin(d0) * np.cos(dec) * np.cos(ra - a0)) / cosc
    return np.degrees(np.column_stack([x, y]))


def touches(s_region, areas):
    """True if the footprint touches one of *areas* (``resolve_target``'s
    output). A footprint that cannot be read is kept, not silently
    dropped."""
    from shapely.geometry import Polygon

    corners = footprint(s_region)
    if corners is None:
        return True
    for ra0, dec0, shape in areas:
        xy = _project(corners, ra0, dec0)
        if xy is not None and Polygon(xy).intersects(shape):
            return True
    return False


def select_filesets(rows, filters=None, areas=None, skipped=None,
                    rejected=None):
    """``{fileSetName: info}`` of the Level 2 science imaging detectors
    (``exposure_type`` WFI_IMAGE) among *rows*, in *filters* (all imaging
    filters when empty) and touching one of *areas* (``resolve_target``'s
    output; anywhere when empty). A dict passed as *skipped* counts the
    Level 2 imaging-filter rows of other exposure types, by type; one passed
    as *rejected* counts every row left out, by reason (:func:`_reasons`)."""
    wanted = {f.lower() for f in filters} if filters else None
    out = {}

    def reject(reason):
        if rejected is not None:
            rejected[reason] = rejected.get(reason, 0) + 1

    for row in rows:
        name = str(row['fileSetName'])
        parts = parse_l2_name(name + '_cal.asdf')
        if parts is None or not _IMAGING_FILTER_RE.match(parts['filter']):
            reject('not imaging (grism, prism or not Level 2)')
            continue
        exp_type = _str(row, 'exposure_type')
        if exp_type != IMAGING_EXPOSURE_TYPE:
            key = exp_type or 'unknown'
            if skipped is not None:
                skipped[key] = skipped.get(key, 0) + 1
            reject(f'{key}, not science imaging')
            continue
        if wanted is not None and parts['filter'] not in wanted:
            reject('in other filters')
            continue
        if areas and not touches(_str(row, 's_region'), areas):
            reject('outside the region')
            continue
        out[name] = {
            'fileSetName': name,
            'filter': parts['filter'],
            'detector': parts['detector'],
            's_region': _str(row, 's_region'),
            'date_obs': _str(row, 'visit_start_time'),
            'exposure_time': _float(row, 'exposure_time'),
            'filedate': _str(row, 'filedate'),
        }
    return out


def _str(row, col):
    try:
        v = row[col]
    except KeyError:
        return ''
    return '' if v is None or getattr(v, 'mask', False) is True else str(v)


def _float(row, col):
    try:
        return float(row[col])
    except (KeyError, TypeError, ValueError):
        return float('nan')


def cal_products(filesets, token=None, workers=4, max_rounds=3):
    """The ``*_cal.asdf`` products of *filesets* (``select_filesets``'s
    output) as the shared downloader's dicts: ``filename``, ``uri``,
    ``size``, plus ``filter`` and the fileset info for the manifest.

    Product lists come from the mission's ``list_products`` in parallel
    batches with retries (``list_products_batched``, as for JWST). The answer
    is checked per file set:

    * a file set the answer leaves out entirely (MAST can answer a batch
      short) is asked for again, up to *max_rounds* times, and if any is
      still missing this raises ``MastTransientError`` rather than download
      an incomplete selection;
    * a file set listed without a ``_cal.asdf`` is not calibrated yet (MAST
      holds some only as ``_uncal.asdf``; their search rows have no
      ``crds_context``), and is skipped with a count."""
    from campfire_pipeline.common.query import (
        MastTransientError, list_products_batched,
    )

    out = {}
    uncalibrated = set()
    missing = sorted(filesets)
    for _ in range(max_rounds):
        if not missing:
            break
        products = list_products_batched(
            [{'fileSetName': n} for n in missing], token=token,
            workers=workers, base_url=SEARCH_URL)
        listed = set()
        for p in products:
            listed.add(str(p.get('dataset') or str(p['uri']).split('/')[0]))
            filename = str(p['filename'])
            if not filename.endswith('_cal.asdf'):
                continue
            fs = filesets.get(filename.removesuffix('_cal.asdf'))
            if fs is None:
                continue
            out[filename] = {
                'filename': filename, 'uri': str(p['uri']),
                'size': int(p['size']), 'filter': fs['filter'],
                '_fileset': fs, '_retrieve_url': RETRIEVE_URL}
        uncalibrated |= {n for n in missing
                         if n in listed and n + '_cal.asdf' not in out}
        missing = [n for n in missing if n not in listed]
        if missing:
            print(f'  {len(missing)} file set(s) left out of the product '
                  'lists; asking again')
    if missing:
        shown = ', '.join(missing[:5]) + (' ...' if len(missing) > 5 else '')
        raise MastTransientError(
            f'MAST listed no products for {len(missing)} of {len(filesets)} '
            f'selected file sets after {max_rounds} rounds ({shown}). Re-run '
            'the download, or wait and retry when MAST is less loaded.')
    if uncalibrated:
        print(f'  {len(uncalibrated)} file set(s) have no _cal.asdf on MAST '
              '(not calibrated yet); skipped')
    return [out[k] for k in sorted(out)]


def _manifest_row(f):
    from datetime import datetime, timezone
    fs = f['_fileset']
    return {
        'filename': f['filename'],
        'fileSetName': fs['fileSetName'],
        'filter': fs['filter'],
        'detector': fs['detector'],
        's_region': fs['s_region'],
        'date_obs': fs['date_obs'],
        'exposure_time': fs['exposure_time'],
        'size_bytes': int(f['size']),
        'downloaded_at': datetime.now(timezone.utc).isoformat(
            timespec='seconds'),
    }


def _raw_root(download_dir):
    return Path(download_dir) / 'romanwfi'


def _needs_download(filesets, index):
    """The *filesets* to list and fetch: not on disk, unreadable on disk, or
    stale by MAST's ``filedate`` (sizes are compared once listed). The rest
    are current and need no product list."""
    from campfire_pipeline.roman.disk_index import UNREADABLE, is_stale
    out = {}
    for name, fs in filesets.items():
        row = index.get(name)
        if (row is None or row['exposure_type'] == UNREADABLE
                or is_stale(row, fs.get('filedate'), None)):
            out[name] = fs
    return out


def _fetch(filesets, index, download_dir, *, token=None, workers=4,
           dry_run=False, label='', failed=None):
    """List the products of *filesets* that need it (:func:`_needs_download`)
    and download what is missing or stale: a new file to
    ``<pid>/<filter>/``, a stale one in place, wherever it sits. The files
    that failed are appended to *failed*, for :func:`_retry_failed`."""
    from campfire_pipeline.common.query import download_files, format_size
    from campfire_pipeline.roman.disk_index import is_stale

    todo = _needs_download(filesets, index)
    current = len(filesets) - len(todo)
    files = cal_products(todo, token=token, workers=workers) if todo else []
    download_root = Path(download_dir)
    root = download_root.parent  # download_dir == $CAMPFIRE_ROOT/raw
    new, stale = [], []
    for f in files:
        name = f['filename'].removesuffix('_cal.asdf')
        pid = str(int(f['_fileset']['fileSetName'][1:6]))
        f['program_id'] = pid
        row = index.get(name)
        if row is None:
            f['_path'] = raw_path('romanwfi', Scope(pid=pid, filt=f['filter']),
                                  f['filename'], root=root)
            new.append(f)
        elif is_stale(row, f['_fileset'].get('filedate'), f['size']) \
                or row['exposure_type'] == 'unreadable':
            f['_path'] = Path(row['path'])
            stale.append(f)
        else:
            current += 1
    to_download = new + stale
    print(f'{label}{len(filesets)} Level 2 file(s): {current} current, '
          f'{len(new)} new, {len(stale)} stale on disk')
    if dry_run:
        for f in to_download:
            tag = 'new  ' if f in new else 'stale'
            print(f"  {tag} {f['filename']:60s}  {format_size(f['size']):>10s}")
        return 0
    if not to_download:
        return 0
    print(f"Downloading {len(to_download)} files "
          f"({format_size(sum(f['size'] for f in to_download))}) with "
          f"{workers} parallel stream{'s' if workers != 1 else ''}")
    errs = []
    download_files(to_download, token=token, workers=workers, desc='cal',
                   failed=errs)
    print(f'Complete: {len(to_download) - len(errs)} downloaded, '
          f'{len(errs)} failed')
    _write_manifests([f for f in to_download if f not in errs], download_root)
    if failed is not None:
        failed.extend(errs)
    return len(errs)


def _write_manifests(files, download_root):
    from campfire_pipeline.common.query import _write_manifest
    by_pid = {}
    for f in files:
        by_pid.setdefault(f['program_id'], []).append(_manifest_row(f))
    for pid, rows in by_pid.items():
        _write_manifest('ROMANWFI', Path(download_root), pid, rows)


RETRY_WAIT_S = 30


def _retry_failed(failed, download_dir, *, token=None, workers=4,
                  wait_s=None):
    """Try the files that failed once more, after the whole download, and
    print the ones that still fail. Returns how many still fail. A file
    that fails is never left in place of a whole one (``download_files``
    checks sizes), so a stale file that could not be replaced stays as it
    was, and a new one stays missing until the next run."""
    import time

    from campfire_pipeline.common.query import download_files
    if not failed:
        return 0
    if wait_s is None:          # read at call time, so RETRY_WAIT_S can be patched
        wait_s = RETRY_WAIT_S
    print(f'\nRetrying {len(failed)} failed file(s) in {wait_s} s...')
    time.sleep(wait_s)
    still = []
    download_files(failed, token=token, workers=workers, desc='retry',
                   failed=still)
    _write_manifests([f for f in failed if f not in still], download_dir)
    if still:
        print(f'\n{len(still)} file(s) failed twice and were not '
              'downloaded:')
        for f in sorted(still, key=lambda f: f['filename']):
            print(f"  {f['filename']}")
        print('Re-run the same command to try them again (files already '
              'current are skipped).')
    else:
        print(f'All {len(failed)} retried file(s) downloaded.')
    return len(still)


def download_roman_data(program_id, download_dir, filters=None, targets=None,
                        radius_arcmin=None, dry_run=False, token=None,
                        workers=4, client=None, skycell_version=2):
    """Download a program's Level 2 science imaging into
    ``{download_dir}/romanwfi/<pid>/<filter>/``, skipping files already on
    disk anywhere under ``romanwfi/`` and current, and replacing stale ones
    in place (``roman/disk_index.py``). Returns the number of files that
    failed. A sky-cell target is read in sky map ``skycell_version``
    (:func:`resolve_target`)."""
    from campfire_pipeline.common.io import log
    from campfire_pipeline.roman import disk_index

    client = client or _missions()
    pid = str(int(program_id))
    radius_deg = (radius_arcmin if radius_arcmin is not None else 3.0) / 60.0
    areas = [resolve_target(t, radius_deg, skycell_version)
             for t in targets or ()]
    rows = search(program_id, client=client)
    if rows is None:
        print(f'No Roman observations found for program {pid}.')
        return 0
    skipped = {}
    filesets = select_filesets(rows, filters, areas, skipped=skipped)
    print(f'{len(rows)} search rows, {len(filesets)} Level 2 imaging '
          'detector(s) selected')
    if skipped:
        print('Skipped, not science imaging: ' + ', '.join(
            f'{n} {t}' for t, n in sorted(skipped.items())))
    if not filesets:
        print('No Level 2 files found. Exiting.')
        return 0
    index = disk_index.scan(_raw_root(download_dir), log=log,
                            processes=workers)
    failed = []
    _fetch(filesets, index, download_dir, token=token, workers=workers,
           dry_run=dry_run, failed=failed)
    return _retry_failed(failed, download_dir, token=token, workers=workers)


def _matches(name, globs):
    from fnmatch import fnmatchcase
    return any(fnmatchcase(name, g if g.endswith('*') else g + '*')
               for g in globs)


def _field_filesets(field, rows, filters, rejected=None):
    """The file sets among search *rows* that the field would take: science
    imaging in *filters*, matching a `files` glob and no `skip` glob, and
    touching the field's region, or its tiles when it has none
    (``RomanField.membership_areas``, the test the field's membership
    applies on disk). *rejected* counts the rest by reason."""
    areas = field.membership_areas()
    filesets = select_filesets(rows, filters, areas, rejected=rejected)
    out = {}
    for n, fs in filesets.items():
        if not _matches(n, field.files):
            reason = 'not matching `files`'
        elif _matches(n, field.skip):
            reason = 'matching `skip`'
        else:
            out[n] = fs
            continue
        if rejected is not None:
            rejected[reason] = rejected.get(reason, 0) + 1
    return out


def _reasons(rejected):
    """``'4230 WFI_WFSC, not science imaging; 360 in other filters'``,
    largest first."""
    return '; '.join(f'{n} {r}' for r, n in
                     sorted(rejected.items(), key=lambda x: (-x[1], x[0])))


def _admits(field, pid):
    """True if a `files` glob can take files of program *pid*: one that
    names no program (``*``), or one that starts with it."""
    prefix = f'r{int(pid):05d}'
    return any(not field.pid_re.match(g) or g.startswith(prefix)
               for g in field.files)


def discover(field, client=None, filters=None):
    """``{program: {filter: n}}`` of the Level 2 science imaging MAST lists on
    the field's region (``search_region``), for the field's filters, before
    its globs."""
    client = client or _missions()
    rows = search_region(field.region, client=client)
    out = {}
    for fs in select_filesets(rows, filters or field.filters,
                              [region_area(field.region)]).values():
        pid = str(int(fs['fileSetName'][1:6]))
        by_filter = out.setdefault(pid, {})
        by_filter[fs['filter']] = by_filter.get(fs['filter'], 0) + 1
    return out


def search_region(prefix, client=None, pad_deg=REGION_PAD_DEG):
    """Search rows near a region: its box grown by *pad_deg*, searched on
    one range only, the declination band or the RA range, whichever covers
    less sky (an RA range crossing 0 is two searches; a polar region always
    takes the band). The other coordinate is left to the footprint test.

    The mission search fails on an RA range and a declination range given
    together (COSMOS, 2026-12-09: "invalid input" after 87 s, either alone
    worked in about 20 s), and at the NEP the pair was three times slower
    than the band. The ranges apply to row centres, so the pad keeps
    detectors whose centre is just outside. Slow (minutes): for discovery
    only."""
    from campfire_pipeline.imaging import skycells
    return search_box(skycells.region_box(prefix), client=client,
                      pad_deg=pad_deg)


def search_box(box, client=None, pad_deg=0.0):
    """Search rows in ``(ra_min, ra_max, dec_min, dec_max)`` grown by
    *pad_deg*, as :func:`search_region` searches a region's box."""
    import math

    from astropy.table import unique, vstack

    client = client or _missions()
    ra_min, ra_max, dec_min, dec_max = box
    dec = (max(-90.0, dec_min - pad_deg), min(90.0, dec_max + pad_deg))
    ranges = [('dec', dec)]
    if ra_max - ra_min < 360.0 and max(abs(dec[0]), abs(dec[1])) < 89.5:
        cos = min(math.cos(math.radians(d)) for d in dec)
        ra_pad = pad_deg / cos
        span = (ra_max - ra_min) % 360.0 + 2 * ra_pad   # a box may cross RA 0
        band_sky = (math.sin(math.radians(dec[1]))
                    - math.sin(math.radians(dec[0]))) / 2
        if span / 360.0 < band_sky:
            lo = (ra_min - ra_pad) % 360.0
            hi = lo + span
            ranges = ([('ra', (lo, hi))] if hi <= 360.0
                      else [('ra', (lo, 360.0)), ('ra', (0.0, hi - 360.0))])
    tables = []
    while ranges:
        col, (lo, hi) = ranges.pop(0)
        rows = client.query_criteria(limit=QUERY_LIMIT, select_cols=_COLUMNS,
                                     **{col: f'{lo:.6f}..{hi:.6f}'})
        if len(rows) >= QUERY_LIMIT:
            # rows were left out: search each half instead
            if hi - lo < 1e-3:
                raise RuntimeError(
                    f'The region search {col}={lo}..{hi} still returns '
                    f'{len(rows)} rows, the cap.')
            mid = (lo + hi) / 2
            ranges[:0] = [(col, (lo, mid)), (col, (mid, hi))]
            continue
        if len(rows):
            tables.append(rows)
    if not tables:
        return []
    out = unique(vstack(tables), keys='fileSetName')   # a row on a split edge
    return out


# A detector's corner is at most 0.09 deg from its centre (4088 pixels of
# 0.11 arcsec, half the diagonal), and the search ranges apply to centres.
DETECTOR_PAD_DEG = 0.1


def search_area(area, client=None):
    """The Level 2 science imaging detectors that touch *area* (an
    ``imaging.discover.Area``), as ``imaging.discover.Found`` rows. The
    search is on the area's box grown by a detector, so one whose centre is
    outside and whose footprint reaches in is found."""
    from campfire_pipeline.imaging.discover import Found
    lo, hi, dec_lo, dec_hi = area.box
    box = ((0.0, 360.0, dec_lo, dec_hi) if hi - lo >= 360.0
           else (lo % 360.0, hi % 360.0, dec_lo, dec_hi))
    rows = search_box(box, client=client, pad_deg=DETECTOR_PAD_DEG)
    filesets = select_filesets(
        rows, areas=[(area.ra0, area.dec0, area.shape)])
    return [Found(name=n, program=str(int(n[1:6])), filter=fs['filter'],
                  date=str(fs['date_obs'] or '')[:10], glob=f'{n[:6]}*')
            for n, fs in sorted(filesets.items())]


def download_roman_field(field, download_dir, *, filters=None, discover_new=False,
                         download_discovered=False, dry_run=False, token=None,
                         workers=4, client=None):
    """Bring a field's Level 2 files up to date with MAST.

    **Refresh:** the programs the field's `files` globs name, plus, for globs
    that name none (``*``), the programs of the field's files already on
    disk; one mission search per program, the field's membership applied to
    the rows, then what is missing or stale is downloaded (:func:`_fetch`).

    **Discovery** (*discover_new*): a search on the region's box reports
    every program with science imaging there. Its programs are downloaded
    too only with *download_discovered*, and only those the globs admit.
    Returns the number of files that failed."""
    from campfire_pipeline.common.io import log

    client = client or _missions()
    filters = [f.lower() for f in (filters or field.filters)]
    raw_root = str(_raw_root(download_dir))
    if field.raw_root != raw_root:      # index the tree being downloaded to
        field.raw_root, field._l2_rows = raw_root, None
    index = field.l2_index(processes=workers)
    programs = set(field.pids)
    if any(not field.pid_re.match(g) for g in field.files):
        for filt in filters:
            programs |= {str(int(os.path.basename(p)[1:6]))
                         for p in field.get_l2_files(filt)}
    if discover_new:
        if field.region is None:
            raise ValueError(f"Field '{field.name}' has no region to search.")
        log(f'Searching MAST over region {field.region} (this takes a minute '
            'or more)...')
        found = discover(field, client=client, filters=filters)
        if not found:
            print(f'No Level 2 science imaging on MAST in region {field.region}.')
        for pid in sorted(found, key=int):
            counts = ', '.join(f'{f} {n}' for f, n in sorted(found[pid].items()))
            admitted = _admits(field, pid)
            tag = '' if pid in programs else (
                '  (new)' if admitted else '  (not in `files`)')
            print(f'  program {pid}: {counts}{tag}')
        if download_discovered:
            programs |= {pid for pid in found if _admits(field, pid)}
    if not programs:
        print(f"Field '{field.name}': no programs to refresh. Name them in "
              '`files`, or run with --discover.')
        return 0
    failed = []
    for pid in sorted(programs, key=int):
        rows = search(pid, client=client)
        if rows is None:
            print(f'program {pid}: no search rows on MAST now')
            continue
        rejected = {}
        filesets = _field_filesets(field, rows, filters, rejected=rejected)
        if not filesets:
            print(f'program {pid}: nothing in the field ({len(rows)} search '
                  f'row(s): {_reasons(rejected)})')
            continue
        _fetch(filesets, index, download_dir, token=token, workers=workers,
               dry_run=dry_run, label=f'program {pid}: ', failed=failed)
    return _retry_failed(failed, download_dir, token=token, workers=workers)
