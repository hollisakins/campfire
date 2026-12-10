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
            'visit_start_time', 'exposure_type']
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
    (``imaging/skycells.py``). Anything else is a cone of *radius_deg* about
    ``"RA Dec"`` (degrees) or a resolvable name."""
    from shapely.geometry import Point, Polygon

    from campfire_pipeline.imaging import skycells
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


def select_filesets(rows, filters=None, areas=None, skipped=None):
    """``{fileSetName: info}`` of the Level 2 science imaging detectors
    (``exposure_type`` WFI_IMAGE) among *rows*, in *filters* (all imaging
    filters when empty) and touching one of *areas* (``resolve_target``'s
    output; anywhere when empty). A dict passed as *skipped* counts the
    Level 2 imaging-filter rows of other exposure types, by type."""
    wanted = {f.lower() for f in filters} if filters else None
    out = {}
    for row in rows:
        name = str(row['fileSetName'])
        parts = parse_l2_name(name + '_cal.asdf')
        if parts is None or not _IMAGING_FILTER_RE.match(parts['filter']):
            continue
        exp_type = _str(row, 'exposure_type')
        if exp_type != IMAGING_EXPOSURE_TYPE:
            if skipped is not None:
                key = exp_type or 'unknown'
                skipped[key] = skipped.get(key, 0) + 1
            continue
        if wanted is not None and parts['filter'] not in wanted:
            continue
        if areas and not touches(_str(row, 's_region'), areas):
            continue
        out[name] = {
            'fileSetName': name,
            'filter': parts['filter'],
            'detector': parts['detector'],
            's_region': _str(row, 's_region'),
            'date_obs': _str(row, 'visit_start_time'),
            'exposure_time': _float(row, 'exposure_time'),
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


def download_roman_data(program_id, download_dir, filters=None, targets=None,
                        radius_arcmin=None, dry_run=False, token=None,
                        workers=4, client=None, skycell_version=2):
    """Download a program's Level 2 imaging into
    ``{download_dir}/romanwfi/<pid>/<filter>/``. Returns the number of
    files that failed. A sky-cell target is read in sky map
    ``skycell_version`` (:func:`resolve_target`)."""
    from campfire_pipeline.common.query import (
        _split_existing, _write_manifest, download_files, format_size,
    )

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
    files = cal_products(filesets, token=token, workers=workers)
    if not files:
        print('No Level 2 files found. Exiting.')
        return 0

    download_root = Path(download_dir)
    root = download_root.parent  # download_dir == $CAMPFIRE_ROOT/raw
    for f in files:
        f['program_id'] = pid
        f['_path'] = raw_path('romanwfi', Scope(pid=pid, filt=f['filter']),
                              f['filename'], root=root)
    to_download, to_skip = _split_existing(files)
    by_filter = {}
    for f in files:
        by_filter[f['filter']] = by_filter.get(f['filter'], 0) + 1
    print(f"Selected {len(files)} Level 2 files "
          f"({format_size(sum(f['size'] for f in files))}): "
          + ', '.join(f'{k} {v}' for k, v in sorted(by_filter.items())))
    if to_skip:
        print(f'  {len(to_skip)} already downloaded, will be skipped')

    if dry_run:
        for f in to_download:
            rel = f['_path'].relative_to(download_root)
            print(f"  {str(rel):70s}  {format_size(f['size']):>10s}")
        return 0

    errors = 0
    if to_download:
        print(f"\nDownloading {len(to_download)} files "
              f"({format_size(sum(f['size'] for f in to_download))}) with "
              f"{workers} parallel stream{'s' if workers != 1 else ''}")
        errors = download_files(to_download, token=token, workers=workers,
                                desc='cal')
        print(f'\nComplete: {len(to_download) - errors} downloaded, '
              f'{len(to_skip)} skipped, {errors} errors')
    else:
        print('\nNothing to download — all files already exist.')
    _write_manifest('ROMANWFI', download_root, pid,
                    [_manifest_row(f) for f in files if f['_path'].exists()])
    return errors
