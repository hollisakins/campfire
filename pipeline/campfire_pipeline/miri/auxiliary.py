"""Find auxiliary exposures for a field's super-background.

A visit needs ``min_pool`` exposures within ``max_days`` to build its template
(``miri/superbg.py``). When the field's own exposures do not provide them,
other full-frame MIRI imaging in the same filter taken within ``max_days``
can: this module lists it from the MAST CAOM catalog, grouped by observation,
so the chosen ones can be written into ``[<field>.miri].auxiliary`` and
downloaded. It is the only part of the MIRI arm that queries the archive, and
it is run by hand ahead of a reduction, never by one.

The catalog does not record the readout pattern or the number of groups; the
field's own are read from its raw files and printed, to compare against the
candidates once they are downloaded.
"""

import fnmatch
import os
from collections import defaultdict

import numpy as np


def own_exposures(field, filt):
    """The field's own raw exposures of ``filt``: a list of dicts with
    ``name``, ``visit``, ``mjd``, ``subarray``, ``readpatt``, ``ngroups``."""
    from astropy.io import fits

    out = []
    for path in field.get_uncal_files(filt):
        hdr = fits.getheader(path, 0)
        name = os.path.basename(path).removesuffix('_uncal.fits')
        out.append(dict(
            name=name, visit=name.split('_')[0],
            mjd=float(hdr.get('EXPSTART') or hdr.get('EXPMID')),
            subarray=str(hdr.get('SUBARRAY', 'FULL')).upper(),
            readpatt=str(hdr.get('READPATT', '')),
            ngroups=hdr.get('NGROUPS')))
    return out


def short_visits(exposures, max_days, min_pool):
    """Visits with fewer than ``min_pool`` exposures within ``max_days`` of
    their mean time: ``[(visit, mean mjd, exposures within the limit)]``."""
    mjd = np.array([e['mjd'] for e in exposures])
    visit = np.array([e['visit'] for e in exposures])
    out = []
    for v in sorted(set(visit.tolist())):
        t = mjd[visit == v].mean()
        n = int((np.abs(mjd - t) <= max_days).sum())
        if n < min_pool:
            out.append((v, float(t), n))
    return out


def _centre(stcs):
    """Centre (deg) of a CAOM ``POLYGON [ICRS] ra dec ...`` footprint, or
    NaNs."""
    v = []
    for token in (stcs or '').split():
        try:
            v.append(float(token))
        except ValueError:
            continue
    if len(v) < 6 or len(v) % 2:
        return np.nan, np.nan
    ra, dec = np.array(v[0::2]), np.array(v[1::2])
    # wrap about the first vertex, so a footprint across RA 0 averages
    ra = ra[0] + (ra - ra[0] + 180.0) % 360.0 - 180.0
    return float(ra.mean()), float(dec.mean())


def pointing_spread(ra, dec):
    """Largest separation (arcsec) between pointing centres: how far an
    observation's dithers and tiles move the sky over the detector. An
    observation whose spread is smaller than its targets has those targets on
    the same pixels in every exposure, and cannot give a clean template."""
    ra, dec = np.asarray(ra, float), np.asarray(dec, float)
    ok = np.isfinite(ra) & np.isfinite(dec)
    if ok.sum() < 2:
        return 0.0
    ra, dec = ra[ok], dec[ok]
    x = (ra - ra[0] + 180.0) % 360.0 - 180.0
    x = x * np.cos(np.radians(dec.mean())) * 3600.0
    y = (dec - dec[0]) * 3600.0
    d = np.hypot(x[:, None] - x[None, :], y[:, None] - y[None, :])
    return float(d.max())


def search(filt, mjd_lo, mjd_hi):
    """Full-frame MIRI imaging exposures of ``filt`` in the archive between
    two dates, public or not. One dict per exposure."""
    from campfire_pipeline.common.query import _parse_inskeywords, _tap_query

    adql = (
        "SELECT o.observationid, o.inskeywords, o.trgname, p.timmin, "
        "p.posboundsstcs "
        "FROM dbo.caomobservation o JOIN dbo.caomplane p "
        "ON p.observationtid = o.observationtid "
        "WHERE o.collection = 'JWST' AND o.insname LIKE 'MIRI%' "
        "AND o.inskeywords LIKE '%EXP_TYPE=MIR_IMAGE%' "
        f"AND o.inskeywords LIKE '%FILTER={filt.upper()}%' "
        f"AND p.timmin >= {mjd_lo:.5f} AND p.timmin <= {mjd_hi:.5f} "
        "AND o.observationid LIKE '%mirimage'")
    seen = {}
    for row in _tap_query(adql):
        kw = _parse_inskeywords(row['inskeywords'])
        if kw.get('APERTURE') != 'MIRIM_FULL':
            continue
        if kw.get('FILTER', '').upper() != filt.upper():
            continue
        ra, dec = _centre(row.get('posboundsstcs'))
        seen.setdefault(row['observationid'], dict(
            name=row['observationid'], mjd=float(row['timmin']),
            ra=ra, dec=dec,
            target=(row.get('trgname') or '').strip(),
            template=kw.get('TEMPLATE', ''),
            exptime=float(kw.get('EXPTIME') or 0)))
    return list(seen.values())


def candidates(field, filt, max_days, min_pool):
    """Observations that could fill the short visits of ``filt``.

    Returns ``(own, short, rows)``: the field's own exposures, its short
    visits, and one row per candidate observation (``glob``, ``n``,
    ``exptime``, ``target``, ``template``, ``spread``: see
    :func:`pointing_spread`, ``offset``: days from the nearest short visit,
    signed range), nearest first. Exposures matching the field's
    ``files`` or already in ``auxiliary`` are left out.
    """
    own = own_exposures(field, filt)
    short = short_visits(own, max_days, min_pool) if own else []
    if not short:
        return own, short, []
    times = np.array([t for _, t, _ in short])
    found = search(filt, times.min() - max_days, times.max() + max_days)
    taken = list(field.files) + list(field.auxiliary)
    groups = defaultdict(list)
    for e in found:
        if any(fnmatch.fnmatch(e['name'], p + '*') for p in taken):
            continue
        nearest = times[np.argmin(np.abs(times - e['mjd']))]
        if abs(e['mjd'] - nearest) > max_days:
            continue
        e['offset'] = e['mjd'] - nearest
        groups[e['name'][:10]].append(e)
    rows = []
    for key, exps in groups.items():
        off = [e['offset'] for e in exps]
        rows.append(dict(
            glob=key + '*', n=len(exps),
            exptime=float(np.median([e['exptime'] for e in exps])),
            target=exps[0]['target'], template=exps[0]['template'],
            spread=pointing_spread([e['ra'] for e in exps],
                                   [e['dec'] for e in exps]),
            offset=(min(off), max(off))))
    rows.sort(key=lambda r: min(abs(r['offset'][0]), abs(r['offset'][1])))
    return own, short, rows


def report(field, filters, max_days, min_pool, echo=print):
    """Print, per filter, the short visits and the candidate observations."""
    from astropy.time import Time

    for filt in filters:
        own, short, rows = candidates(field, filt, max_days, min_pool)
        if not own:
            echo(f"{filt}: no raw exposures of the field")
            continue
        setup = sorted({(e['subarray'], e['readpatt'], e['ngroups'])
                        for e in own})
        echo(f"{filt}: {len(own)} exposures in "
             f"{len({e['visit'] for e in own})} visit(s); "
             + ', '.join(f"{s} {r} {g} groups" for s, r, g in setup))
        if not short:
            echo(f"  every visit has {min_pool} exposures within "
                 f"{max_days:g} d: nothing needed")
            continue
        for v, t, n in short:
            echo(f"  {v} ({Time(t, format='mjd').strftime('%Y-%m-%d')}): "
                 f"{n} exposures within {max_days:g} d, "
                 f"{min_pool - n} short of min_pool")
        if not rows:
            echo(f"  no other full-frame {filt.upper()} imaging within "
                 f"{max_days:g} d")
            continue
        echo(f"  {'glob':<14} {'exp':>4} {'t_exp':>7}  {'days':>13}  "
             f"{'spread':>7}  {'template':<28} target")
        for r in rows:
            echo(f"  {r['glob']:<14} {r['n']:>4} {r['exptime']:>6.0f}s  "
                 f"{r['offset'][0]:>+6.1f}..{r['offset'][1]:<+5.1f}  "
                 f"{r['spread']:>6.0f}\"  "
                 f"{r['template'][:28]:<28} {r['target']}")
