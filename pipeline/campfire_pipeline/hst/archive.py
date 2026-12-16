"""The archive side of an HST field: what MAST lists on it and fetching what
it selects (``cfpipe acswfc|wfc3ir discover`` and ``download --field``).

Both read the CAOM catalog NIRCam's do (``common/query.py``). An HST
exposure is an observation there named by its rootname, with a raw plane
(calibration level 1) and a ``<rootname>_raw.fits`` artifact; an association
(``jczgn1010``) is a derived observation and is left out.

``discover`` is the shared report (``imaging/discover.py``) over
:func:`search`: the exposures of the instrument whose footprint touches the
cone, by proposal, each with the ``files`` glob that takes its visit
(``jczgn1*``). An HST program can be a survey of many targets, so a glob of
the whole program (``jczg*``) would select exposures far from the field.

``download --field`` fetches the raw files the field's ``files`` select and
are not on disk, into ``raw/<instrument>/<code>/<filter>/``, and brings the
program's ``manifest.ecsv`` up to date (what the inventory reads). For
WFC3/IR it then asks for the archive's persistence predictions of those
exposures (``common/wfc3_persist.py``); one the archive does not hand over is
reported, and the ``persist`` step uses its in-field rule for that exposure.

A field's membership is its globs: nothing here decides what belongs to it.
"""

import os
from datetime import datetime, timezone
from pathlib import Path

from campfire_pipeline.common.io import log
from campfire_pipeline.imaging import discover
from campfire_pipeline.imaging.download import selects

# CAOM instrument names, by instrument.
CAOM_INSNAME = {'acswfc': 'ACS/WFC', 'wfc3ir': 'WFC3/IR'}

_SELECT = ('SELECT o.observationid, o.prpid, p.enrbandpassname, p.timmin, '
           'p.timexposure, p.dataproducttype, p.posboundsstcs '
           'FROM dbo.caomobservation o '
           'JOIN dbo.caomplane p ON p.observationtid = o.observationtid ')


def _where(field):
    return (f"WHERE o.collection = 'HST' "
            f"AND o.insname LIKE '{CAOM_INSNAME[field.instrument]}' "
            f"AND o.obstype = 'S' AND p.calibrationlevel = 1 ")


def _tap(tap):
    if tap is None:
        from campfire_pipeline.common.query import _tap_query as tap
    return tap


def filter_of(row):
    """The filter directory of a catalog row: its elements less the clear
    ones, joined by ``+`` (``hst.constants.filter_name`` on a header)."""
    elements = [e for e in str(row.get('enrbandpassname') or '')
                .lower().replace('/', ';').split(';')
                if e and not e.startswith('clear')]
    return '+'.join(elements) or 'clear'


def _images(rows):
    """One row per rootname, images only."""
    seen = {}
    for row in rows:
        name = str(row.get('observationid') or '').strip().lower()
        if (name and name not in seen
                and str(row.get('dataproducttype') or '').lower() == 'image'):
            seen[name] = row
    return seen


def search(field, area, tap=None):
    """The exposures of *field*'s instrument that touch *area*
    (``discover.Found``). *tap* runs the ADQL and returns rows as dicts."""
    from campfire_pipeline.common.query import _mjd_to_iso
    adql = (_SELECT + _where(field) + "AND o.intent = 'science' AND "
            + discover._box_clause(area, discover.TARGET_PAD_DEG))
    found = []
    for name, row in sorted(_images(_tap(tap)(adql)).items()):
        if not any(area.touches(p) for p in
                   discover._stcs_polygons(row.get('posboundsstcs'))):
            continue
        found.append(discover.Found(
            name=name, program=str(row.get('prpid') or '').strip(),
            filter=filter_of(row),
            date=_mjd_to_iso(row.get('timmin'))[:10],
            glob=name[:6] + '*'))
    return found


def program_exposures(field, code, tap=None):
    """``{rootname: row}`` of the raw exposures the archive lists for one
    program code of *field*'s instrument."""
    if not code.isalnum():
        raise ValueError(f'not an HST program code: {code!r}')
    adql = (_SELECT + _where(field)
            + f"AND o.observationid LIKE '{field.file_prefix}{code}%'")
    return _images(_tap(tap)(adql))


def raw_products(rootnames, tap=None, batch=100):
    """The archive's RAW file of each exposure:
    ``{rootname: {'filename', 'uri', 'size'}}``. An exposure the archive
    lists no ``<rootname>_raw.fits`` for is absent."""
    ids = sorted(set(rootnames))
    bad = [i for i in ids if not i.isalnum()]
    if bad:
        raise ValueError(f'not HST rootnames: {bad[:3]}')
    found = {}
    for k in range(0, len(ids), batch):
        listed = ', '.join(f"'{i}'" for i in ids[k:k + batch])
        rows = _tap(tap)(
            'SELECT o.observationid, a.productfilename, a.datauri, '
            'a.contentlength FROM dbo.caomobservation o '
            'JOIN dbo.caomplane p ON p.observationtid = o.observationtid '
            'JOIN dbo.caomartifact a ON a.planetid = p.planetid '
            f"WHERE o.collection = 'HST' AND o.observationid IN ({listed}) "
            "AND a.productfilename LIKE '%raw.fits'")
        for row in rows:
            name = str(row.get('observationid') or '').strip().lower()
            filename = str(row.get('productfilename') or '').strip()
            if filename != f'{name}_raw.fits' or name in found:
                continue
            found[name] = {'filename': filename, 'uri': row['datauri'],
                           'size': int(float(row.get('contentlength') or 0))}
    return found


def _manifest_row(name, row, product):
    """A manifest row with the columns of the JWST download's."""
    from campfire_pipeline.common.query import _mjd_to_iso
    polygons = ' '.join(
        'POLYGON ICRS ' + ' '.join(f'{r:.9f} {d:.9f}' for r, d in poly)
        for poly in discover._stcs_polygons(row.get('posboundsstcs')))
    return {
        'filename': product['filename'], 'fileSetName': name,
        'filter': filter_of(row), 'exp_type': '',
        'observtn': name[4:6], 'exposure': name[6:],
        'targ_ra': float('nan'), 'targ_dec': float('nan'),
        's_region': polygons,
        'date_obs': _mjd_to_iso(row.get('timmin')),
        'duration': float(row.get('timexposure') or 'nan'),
        'size_bytes': int(product['size']),
        'downloaded_at': datetime.now(timezone.utc).isoformat(
            timespec='seconds'),
    }


def download_field(field, filters=None, dry_run=False, token=None, workers=4,
                   tap=None, fetch=None, predictions=None):
    """Download the raw files *field* selects that are not on disk. Returns
    the number of files that failed. *fetch* replaces
    ``common.query.download_files`` and *predictions*
    ``wfc3_persist.fetch_predictions``."""
    from campfire_pipeline.common import query
    if fetch is None:
        fetch = query.download_files
    codes = field.pids
    if not codes:
        raise ValueError(
            f"Field '{field.name}': no `files` glob names a program "
            f"({field.pid_hint}), so there is nothing to look up. "
            f"`cfpipe {field.instrument} discover --field {field.name}` "
            f"lists the programs on the field.")
    filters = [f.lower() for f in (filters or field.filters)]
    raw_root = Path(field.raw_root)
    failed = 0
    by_proposal = {}
    for code in codes:
        listed = program_exposures(field, code, tap=tap)
        wanted = {name: row for name, row in listed.items()
                  if filter_of(row) in filters
                  and selects(field, f'{name}_raw.fits')}
        products = raw_products(wanted, tap=tap)
        missing = sorted(set(wanted) - set(products))
        files, rows = [], []
        for name in sorted(products):
            product = products[name]
            path = raw_root / code / filter_of(wanted[name]) / product['filename']
            files.append(dict(product, _path=path))
            rows.append(_manifest_row(name, wanted[name], product))
            by_proposal.setdefault(
                str(wanted[name].get('prpid') or '').strip(), []).append(name)
        todo, present = query._split_existing(files)
        log(f"{field.instrument} program {code}: {len(listed)} exposure(s) in "
            f"the archive, {len(wanted)} selected by the field; "
            f"{len(todo)} to download "
            f"({query.format_size(sum(f['size'] for f in todo))}), "
            f"{len(present)} on disk"
            + (f"; no RAW file in the archive for {', '.join(missing[:5])}"
               if missing else ''))
        if dry_run:
            for f in todo:
                log(f"  would download {f['_path'].relative_to(raw_root)}")
            continue
        failed += fetch(todo, token=token, workers=workers,
                        desc=f'{field.instrument} {code} raw')
        query._write_manifest(field.instrument, raw_root.parent, code, rows)
    if field.instrument == 'wfc3ir' and by_proposal:
        failed_predictions(field, by_proposal, dry_run, predictions)
    return failed


def failed_predictions(field, by_proposal, dry_run, predictions=None):
    """Fetch the persistence predictions of the exposures selected and say
    what the archive did not hand over (not a failure of the download)."""
    if predictions is None:
        from campfire_pipeline.common.wfc3_persist import (
            fetch_predictions as predictions,
        )
    result = predictions(by_proposal, field.raw_root, dry_run=dry_run, log=log)
    if dry_run:
        return result
    log(f"persistence predictions: {result['present']} on disk, "
        f"{result['fetched']} fetched, {len(result['missing'])} not available")
    reasons = sorted(set(result['missing'].values()))
    for reason in reasons[:3]:
        log(f"  {reason}")
    if result['missing']:
        log("  persist flags those exposures from the field's own earlier "
            "exposures")
    return result
