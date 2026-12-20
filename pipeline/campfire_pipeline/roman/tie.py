"""A field's tie of its Roman exposures: its align phase with
``[romanwfi.align] method = "tie"`` (the default is ``roman/align.py``, a fit
per detector, which says why).

Every field shares the canonical exposures (``products/romanwfi/exposures/``),
so a field's alignment cannot be written to them: two fields over the same
exposures would rewrite each other's. A field ties its own exposures instead,
and keeps the result with itself:

* the exposures start from their Level 2 WCS (romancal's tweakreg tied it to
  Gaia, to a few mas), and nothing is fitted to the catalog per exposure;
* the tie (``imaging/align/tie.py``) solves, for one filter at a time, a linear
  map per visit plus a shift per detector (``[romanwfi.align.tie]``) from the
  sources the exposures share and the catalog's stars at each visit's epoch,
  from the detections stored on each exposure (``steps/detect.py``);
* each exposure's map is written to the field's map table
  (:func:`maps_path`), which the combine applies in memory through the
  field's flag files (``RomanField.prepare_flags``). An exposure the table
  does not list is not aligned, and the combine leaves it out.

The tie runs again when anything it depends on changed: the exposures (by
name, size and modification time), the catalog or the tie settings. A visit
whose new map moves its sources by no more than ``tolerance`` (mas,
``[romanwfi.align.tie]``) from its previous one keeps the previous map
exactly, so its flag files stay current and the combine does not flag its
outliers again: adding a visit to a large field changes the solution of every
other one a little, and must not redo the whole field's combine.
"""

import hashlib
import json
import os

import numpy as np

from astropy.table import Table

from campfire_pipeline.common.io import log

#: The map columns of the table, in the order ``imaging.flags.map_cards`` reads.
MAP_KEYS = ('ra0', 'dec0', 'rac', 'decc', 'dx', 'dy', 'xx', 'xy', 'yx', 'yy')


def align_dir(field):
    """Where the field keeps its align's tables (``reference/romanwfi/<field>/
    align``)."""
    return field.align_dir


def _stem(field, filtname):
    return os.path.join(align_dir(field), f"{field.name}_{filtname}")


#: What an earlier version wrote to the field's NIRCam catalog directory, under
#: ``tie/``, by the name it now has in :func:`align_dir`. Roman filter names
#: (f062 ... f213) are not NIRCam's, so these never name a NIRCam tie's files.
_MOVED = {'_tie_maps.ecsv': '_maps.ecsv',
          '_tie_units.ecsv': '_tie_units.ecsv',
          '_tie_detectors.ecsv': '_tie_detectors.ecsv'}


def _move_old_tables(field, filtname):
    """Move *filtname*'s tables from the old place when the new one has none:
    an aligned field stays aligned, and its maps, so the cells that use them,
    unchanged."""
    new = _stem(field, filtname)
    if os.path.exists(new + '_maps.ecsv') or not field.refcat_dir:
        return
    old = os.path.join(field.refcat_dir, 'tie', f"{field.name}_{filtname}")
    if not os.path.exists(old + '_tie_maps.ecsv'):
        return
    os.makedirs(align_dir(field), exist_ok=True)
    # the map table last: it is the record that the rest is there. Jobs
    # reading the table at once may each try; a file another one moved first
    # is no longer there, and that is fine.
    for was, now in sorted(_MOVED.items(), key=lambda kv: kv[0] == '_tie_maps.ecsv'):
        try:
            os.replace(old + was, new + now)
        except FileNotFoundError:
            continue
        if now == '_maps.ecsv':
            log(f"align[{filtname}]: the field's map table moved to "
                f"{new + now}")


def maps_path(field, filtname):
    """The field's map table for *filtname*: one row per exposure it aligned.
    A table an earlier version kept with the field's catalog is moved here
    first."""
    _move_old_tables(field, filtname)
    return _stem(field, filtname) + '_maps.ecsv'


def read_maps(field, filtname):
    """``{exposure basename: map}`` from the field's map table, or ``{}``."""
    path = maps_path(field, filtname)
    if not os.path.exists(path):
        return {}
    table = Table.read(path, format='ascii.ecsv')
    return {str(row['name']): {k: float(row[k]) for k in MAP_KEYS}
            for row in table}


def _identity(path):
    st = os.stat(path)
    return f"{os.path.basename(path)}:{st.st_size}:{st.st_mtime_ns}"


def _fingerprint(paths, refcat_hash, tie_cfg):
    token = json.dumps({'exposures': sorted(_identity(p) for p in paths),
                        'refcat': refcat_hash,
                        'config': {k: tie_cfg[k] for k in sorted(tie_cfg)}},
                       sort_keys=True, default=str)
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def tie_filter(field, align_cfg, filtname, refcat_path, n_processes=1,
               force=False):
    """Tie *filtname*'s exposures of the field and write its map table.
    Returns the table, or ``None`` when nothing was done."""
    from campfire_pipeline.imaging import orchestrate as _shared
    from campfire_pipeline.imaging.align import tie as _tie
    from campfire_pipeline.imaging.align import tiemap
    from campfire_pipeline.imaging.refcat.io import read_refcat

    tie_cfg = {**_tie.DEFAULTS, **(align_cfg.get('tie') or {})}
    paths = field.get_exposure_files(filtname)
    if not paths:
        log(f"tie[{filtname}]: no exposures")
        return None
    pairs = _shared.read_tie_exposures(paths, tie_cfg['snr_min'], n_processes)
    # an exposure with no source above snr_min has nothing to tie with
    # (tie_field drops it too, so it would have no map)
    pairs = [(p, e) for p, e in pairs if e is not None and len(e['ra'])]
    if len(pairs) < len(paths):
        log(f"tie[{filtname}]: {len(paths) - len(pairs)} of {len(paths)} "
            f"exposure(s) carry no usable detections; they are left out of the tie "
            f"and the combine (run `cfpipe romanwfi process --field "
            f"{field.name}`)")
    if not pairs:
        # a previous tie's maps would still admit these exposures, aligned
        # on solutions this tie could not repeat
        out = maps_path(field, filtname)
        if os.path.exists(out):
            os.remove(out)
            log(f"tie[{filtname}]: the previous tie's maps are removed")
        return None
    refcat_hash = _shared.refcat_hash(refcat_path)
    fingerprint = _fingerprint([p for p, _ in pairs], refcat_hash, tie_cfg)
    out = maps_path(field, filtname)
    if not force and os.path.exists(out):
        try:
            previous = Table.read(out, format='ascii.ecsv').meta.get('fingerprint')
        except Exception:  # noqa: BLE001 — an unreadable table means tie again
            previous = None
        if previous == fingerprint:
            log(f"tie[{filtname}]: {len(pairs)} exposures, catalog and "
                f"settings unchanged since the last tie; skipping")
            return None

    result = _tie.tie_field([e for _, e in pairs], read_refcat(refcat_path),
                            field_name=f"{field.name}/{filtname}",
                            config=tie_cfg)
    maps = tiemap.unit_maps(result.units, getattr(result, 'detectors', None))
    by_module = str(tie_cfg['unit']).lower() == 'module'
    tolerance = float(tie_cfg.get('tolerance', 0.1))
    previous = read_maps(field, filtname)
    new_map, change = {}, {}
    for p, e in pairs:
        name, unit = os.path.basename(p), _tie.unit_key_of(e, by_module)
        new_map[name] = tiemap.map_of(maps, e, by_module)
        old = previous.get(name)
        moved = (float('inf') if old is None or not len(e['ra']) else
                 float(np.max(tiemap.difference_mas(e['ra'], e['dec'],
                                                    new_map[name], old))))
        change[unit] = max(change.get(unit, 0.0), moved)
    moved = {u for u, c in change.items() if c > tolerance}
    rows = {'name': []}
    rows.update({k: [] for k in MAP_KEYS})
    for p, e in pairs:
        name = os.path.basename(p)
        m = (new_map[name] if _tie.unit_key_of(e, by_module) in moved
             else previous[name])
        rows['name'].append(name)
        for k in MAP_KEYS:
            rows[k].append(float(m[k]))
    log(f"tie[{filtname}]: {len(moved)} of {len(change)} visit(s) changed by "
        f"more than {tolerance:g} mas; the others keep their maps")
    table = Table(rows)
    table.meta.update(
        fingerprint=fingerprint, filter=filtname,
        refcat=os.path.basename(refcat_path), refcat_rc=refcat_hash,
        n_exposures=len(pairs), tolerance_mas=tolerance,
        n_moved=len(moved),
        tie={k: (list(v) if isinstance(v, tuple) else v)
             for k, v in result.stats.items()})
    os.makedirs(align_dir(field), exist_ok=True)
    stem = _stem(field, filtname)
    result.units.write(f"{stem}_tie_units.ecsv", format='ascii.ecsv',
                       overwrite=True)
    if getattr(result, 'detectors', None) is not None:
        result.detectors.write(f"{stem}_tie_detectors.ecsv",
                               format='ascii.ecsv', overwrite=True)
    # written last: the table is the record that the tie finished
    table.write(out, format='ascii.ecsv', overwrite=True)
    log(f"tie[{filtname}]: maps for {len(table)} exposure(s) written to "
        f"{out}")
    return table
