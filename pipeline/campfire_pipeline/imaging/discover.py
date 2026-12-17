"""What the archive holds on a field: ``cfpipe <instrument> discover``.

``discover`` is advice. It searches the archive in a cone, groups what it
finds by program, says which of them the field's ``files`` globs take, and
prints the ``files`` line that would take the rest. It changes nothing: a
field's membership is the globs in ``fields.toml``, and the reducer edits
them. A reduction never queries the archive.

**Where it searches** is given when it is run, not in the config (a grid has
no edge, and a field no declared extent): ``--radius``, in arcminutes, about
``--center``, which defaults to the tangent point of the field's default
grid. So it works for a field that has no data yet: write the field's
tiling, then search. An exposure is found when its footprint touches the
cone (:class:`Area`).

**How it searches** is the instrument's (``Field.archive_search``). For
NIRCam and MIRI (:func:`caom_search`) it is the CAOM catalog that
``cfpipe download`` uses: the server is given a box on the *target*
position, the only indexed position there is, padded by the distance a
footprint can be from its target (``TARGET_PAD_DEG``); the footprint of every
row that comes back is then tested against the cone here. Roman searches its
own mission catalog (``roman/download.py``).

**The last search** is kept in ``reference/fields/<field>/discover.json``,
per instrument: its cone, its date and the programs it found. ``discover``
with no ``--radius`` repeats it, and a program it did not find is marked
``NEW`` the next time.

A search of a public archive is slow at times and can fail. A failure is
reported and nothing is recorded.
"""

import json
import os
from dataclasses import dataclass
from fnmatch import fnmatchcase

import numpy as np

# The largest distance expected between an observation's target and an
# exposure's footprint: a parallel, or the far side of a mosaic.
TARGET_PAD_DEG = 0.3
RECORD_NAME = 'discover.json'

# CAOM instrument names of the imaging modes, by instrument.
CAOM_INSNAME = {'nircam': 'NIRCAM/IMAGE', 'miri': 'MIRI/IMAGE'}


@dataclass(frozen=True)
class Found:
    """One exposure (one detector) the archive lists."""
    name: str       # as an inventory row is named
    program: str    # '1727'
    filter: str     # lower case
    date: str       # 'YYYY-MM-DD', or ''
    glob: str       # a `files` glob that takes it: its program's, or (HST) its visit's


@dataclass(frozen=True)
class Area:
    """A patch of sky: *shape* is a polygon on the tangent plane at
    ``(ra0, dec0)``, in degrees. *box* is ``(ra_lo, ra_hi, dec_lo, dec_hi)``
    around it; ``ra_lo`` may be below 0 and ``ra_hi`` above 360 for a box
    across RA 0. *what* says what it is, for the report."""
    ra0: float
    dec0: float
    shape: object
    box: tuple
    what: str

    def touches(self, corners):
        """True if the sky polygon *corners* (``[(ra, dec), ...]``) touches
        the area."""
        from shapely.geometry import Polygon
        xy = project(corners, self.ra0, self.dec0)
        return xy is not None and Polygon(xy).intersects(self.shape)


def project(points, ra0, dec0):
    """Gnomonic projection of ``[(ra, dec), ...]`` about ``(ra0, dec0)``, in
    degrees, or ``None`` if a point is on the far hemisphere."""
    ra, dec = np.radians(np.asarray(points, dtype=float)).T
    a0, d0 = np.radians(ra0), np.radians(dec0)
    cosc = np.sin(d0) * np.sin(dec) + np.cos(d0) * np.cos(dec) * np.cos(ra - a0)
    if np.any(cosc <= 0):
        return None
    x = np.cos(dec) * np.sin(ra - a0) / cosc
    y = (np.cos(d0) * np.sin(dec)
         - np.sin(d0) * np.cos(dec) * np.cos(ra - a0)) / cosc
    return np.degrees(np.column_stack([x, y]))


def _area(points, pad_deg, what):
    """The convex outline of sky *points* grown by *pad_deg*."""
    from shapely.geometry import MultiPoint
    points = np.asarray(points, dtype=float)
    ra0 = float(points[0, 0])
    offsets = (points[:, 0] - ra0 + 180.0) % 360.0 - 180.0
    ra0 = (ra0 + float(offsets.min() + offsets.max()) / 2) % 360.0
    dec0 = float(points[:, 1].min() + points[:, 1].max()) / 2
    xy = project(points, ra0, dec0)
    if xy is None:
        raise ValueError('the area to search covers more than a hemisphere')
    shape = MultiPoint(xy).convex_hull.buffer(pad_deg)
    offsets = (points[:, 0] - ra0 + 180.0) % 360.0 - 180.0
    dec_lo = max(-90.0, float(points[:, 1].min()) - pad_deg)
    dec_hi = min(90.0, float(points[:, 1].max()) + pad_deg)
    cos = max(np.cos(np.radians(max(abs(dec_lo), abs(dec_hi)))), 1e-3)
    box = (ra0 + float(offsets.min()) - pad_deg / cos,
           ra0 + float(offsets.max()) + pad_deg / cos, dec_lo, dec_hi)
    return Area(ra0, dec0, shape, box, what)


def cone(ra, dec, radius_arcmin):
    """The cone of *radius_arcmin* about ``(ra, dec)``."""
    return _area([(ra, dec)], radius_arcmin / 60.0,
                 f'within {radius_arcmin:g} arcmin of '
                 f'({ra:.4f}, {dec:.4f})')


# --- the JWST search --------------------------------------------------------

def _stcs_polygons(text):
    """The polygons of a CAOM ``posboundsstcs`` string."""
    out = []
    for part in str(text or '').upper().split('POLYGON')[1:]:
        values = []
        for token in part.split():
            try:
                values.append(float(token))
            except ValueError:
                continue    # the frame
        if len(values) >= 6 and len(values) % 2 == 0:
            out.append(np.asarray(values).reshape(-1, 2))
    return out


def _box_clause(area, pad_deg):
    lo, hi, dec_lo, dec_hi = area.box
    dec_lo, dec_hi = max(-90.0, dec_lo - pad_deg), min(90.0, dec_hi + pad_deg)
    cos = max(np.cos(np.radians(max(abs(dec_lo), abs(dec_hi)))), 1e-3)
    lo, hi = lo - pad_deg / cos, hi + pad_deg / cos
    dec = f'o.trgposdec BETWEEN {dec_lo:.6f} AND {dec_hi:.6f}'
    if hi - lo >= 360.0:
        return dec
    if lo < 0.0 or hi >= 360.0:
        return (f'{dec} AND (o.trgposra >= {lo % 360.0:.6f} '
                f'OR o.trgposra <= {hi % 360.0:.6f})')
    return f'{dec} AND o.trgposra BETWEEN {lo:.6f} AND {hi:.6f}'


def caom_adql(insname, area, pad_deg=TARGET_PAD_DEG):
    """The ADQL for the science exposures (raw planes) of one CAOM
    instrument mode whose target is in *area*'s box."""
    return (
        'SELECT o.observationid, o.prpid, p.enrbandpassname, p.timmin, '
        'p.dataproducttype, p.posboundsstcs '
        'FROM dbo.caomobservation o '
        'JOIN dbo.caomplane p ON p.observationtid = o.observationtid '
        f"WHERE o.collection = 'JWST' AND o.insname LIKE '{insname}' "
        "AND o.obstype = 'S' AND o.intent = 'science' "
        'AND p.calibrationlevel = 1 AND ' + _box_clause(area, pad_deg))


def caom_search(field, area, tap=None):
    """The JWST imaging exposures of *field*'s instrument that touch *area*.
    *tap* runs the ADQL and returns rows as dicts (default: the CAOM TAP
    helper of ``common/query.py``)."""
    if tap is None:
        from campfire_pipeline.common.query import _tap_query as tap
    from campfire_pipeline.common.query import _mjd_to_iso
    try:
        insname = CAOM_INSNAME[field.instrument]
    except KeyError:
        raise NotImplementedError(
            f'no archive search for {field.instrument}') from None
    found = {}
    for row in tap(caom_adql(insname, area)):
        name = str(row.get('observationid') or '').strip()
        if (not name or name in found
                or str(row.get('dataproducttype') or '').lower() != 'image'):
            continue
        if not any(area.touches(p)
                   for p in _stcs_polygons(row.get('posboundsstcs'))):
            continue
        elements = [e for e in str(row.get('enrbandpassname') or '')
                    .lower().split(';') if e and not e.startswith('clear')]
        program = str(row.get('prpid') or '').strip().lstrip('0')
        found[name] = Found(
            name=name, program=program, filter='+'.join(elements),
            date=_mjd_to_iso(row.get('timmin'))[:10],
            glob=f'{field.file_prefix}{int(program):05d}*' if program.isdigit()
            else name[:7] + '*')
    return [found[n] for n in sorted(found)]


# --- the report -------------------------------------------------------------

def _matches(name, globs):
    return any(fnmatchcase(name, g if g.endswith('*') else g + '*')
               for g in globs)


def summarize(field, found):
    """One dict per program found, in program order: ``program``, ``globs``
    (those of its exposures found), ``filters`` (sorted), ``n`` (exposures), ``first`` (date) and ``config``:
    ``'files'`` when the field's globs take all of them, ``'skip'`` when
    `skip` leaves all of them out, ``'n of m'`` for some, ``'-'`` for none
    (no `files` glob matches)."""
    by = {}
    for f in found:
        by.setdefault(f.program, []).append(f)
    out = []
    for program in sorted(by, key=lambda p: (len(p), p)):
        rows = by[program]
        matched = [r for r in rows if _matches(r.name, field.files)]
        taken = [r for r in matched if not _matches(r.name, field.skip)]
        if len(taken) == len(rows):
            config = 'files'
        elif taken:
            config = f'{len(taken)} of {len(rows)}'
        elif matched:
            config = 'skip'
        else:
            config = '-'
        out.append({
            'program': program, 'globs': sorted({r.glob for r in rows}),
            'filters': sorted({r.filter for r in rows if r.filter}),
            'n': len(rows),
            'first': min((r.date for r in rows if r.date), default=''),
            'config': config})
    return out


def record_path(field):
    from campfire_layout import field_reference_dir
    root = getattr(field, 'campfire_root', None)
    return os.path.join(
        str(field_reference_dir(field.name, root=root) if root
            else field_reference_dir(field.name)), RECORD_NAME)


def load_record(field):
    """``{instrument: {'searched': date, 'center': [ra, dec], 'radius':
    arcmin, 'programs': [...]}}``, or ``{}``."""
    try:
        with open(record_path(field)) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def save_record(field, entry):
    """Keep *entry* as the last search of *field*'s instrument."""
    from campfire_pipeline.common.ref_cache import file_lock
    path = record_path(field)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with file_lock(path + '.lock'):
        record = load_record(field)
        record[field.instrument] = entry
        tmp = f'{path}.{os.getpid()}.tmp'
        with open(tmp, 'w') as f:
            json.dump(record, f, indent=1)
        os.replace(tmp, path)


def _same_cone(previous, center, radius):
    return (previous.get('radius') == radius
            and list(previous.get('center') or []) == list(center))


def report(field, area, found, previous=None):
    """The lines ``discover`` prints. *previous* is the last search's entry
    of the record, when its cone was this one."""
    programs = summarize(field, found)
    head = f'{field.name} / {field.instrument}: '
    if not programs:
        return [head + f'no imaging {area.what}']
    seen = set(previous['programs']) if previous else None
    lines = [head + f"{len(programs)} program{'s' if len(programs) != 1 else ''}"
             f' with imaging {area.what}', '']
    table = [['program', 'filters', 'exposures', 'first', 'in config', '']]
    new = []
    for p in programs:
        is_new = seen is not None and p['program'] not in seen
        if is_new:
            new.append(p['program'])
        table.append([p['program'], ' '.join(p['filters']), f"{p['n']:,}",
                      p['first'], p['config'], 'NEW' if is_new else ''])
    widths = [max(len(r[i]) for r in table) for i in range(len(table[0]))]
    lines += ['  ' + '  '.join(v.ljust(w) for v, w in zip(r, widths)).rstrip()
              for r in table]
    if new:
        lines += ['', f"New since the search of {previous['searched']}: "
                  f"{', '.join(new)}."]
    missing = [g for p in programs if p['config'] == '-'
               for g in p['globs']]
    if missing:
        globs = list(field.files) + [g for g in missing
                                     if g not in field.files]
        lines += ['', 'To include the programs no glob takes:',
                  '  files = [' + ', '.join(f'"{g}"' for g in globs) + ']']
    return lines


def discover(field, radius_arcmin=None, center=None, today=None, search=None):
    """Search the archive on *field* and return the report's lines.

    The cone is *radius_arcmin* about *center* ``(ra, dec)``, by default the
    tangent point of the field's default grid. With neither, the last
    search is repeated. *search(area)* replaces ``field.archive_search``.
    ``ValueError`` when there is no cone to search."""
    last = load_record(field).get(field.instrument)
    if radius_arcmin is None and center is None and last:
        center, radius_arcmin = last['center'], last['radius']
    if center is None:
        center = getattr(field, 'tangent_point', None)
        if center is None:
            raise ValueError(
                f"Field '{field.name}' has no tangent point to search "
                f"about. Give one: --center RA DEC.")
    if radius_arcmin is None:
        radius_arcmin = last['radius'] if last else None
    if radius_arcmin is None:
        raise ValueError(
            f"How far to search? Give a radius in arcminutes, for example "
            f"--radius 30. (Later, `discover --field {field.name}` alone "
            f"repeats the last search.)")
    center = [float(center[0]), float(center[1])]
    radius_arcmin = float(radius_arcmin)
    area = cone(center[0], center[1], radius_arcmin)
    found = (search or field.archive_search)(area)
    same = bool(last) and _same_cone(last, center, radius_arcmin)
    lines = report(field, area, found, last if same else None)
    if last and not same:
        lines += ['', f"The last search ({last['searched']}) was of another "
                  f"cone ({last['radius']:g} arcmin about "
                  f"({last['center'][0]:.4f}, {last['center'][1]:.4f})), so "
                  f"nothing is marked NEW."]
    if today is None:
        from datetime import date
        today = date.today().isoformat()
    save_record(field, {'searched': today, 'center': center,
                        'radius': radius_arcmin,
                        'programs': sorted({f.program for f in found})})
    return lines
