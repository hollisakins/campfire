"""
Generate pointings ECSV with one row per NIRSpec MSA pointing.

A "pointing" is one MSA design at one nominal sky position. MSAMETID alone
does not identify one: each visit's MSA metafile numbers its configurations
from 1, so a multi-visit observation repeats MSAMETID=1 for masks at different
positions, and one mask observed again (a repeat within a visit, or the same
design in another visit) gets a new MSAMETID or a new visit. Exposures are
therefore grouped by (VISIT_ID, MSAMETID) and the groups that are the same
mask (mostly the same sources at the same pointing) are folded into one row,
which lists its visits. Sub-arcsec dithers are collapsed; distinct MSA designs
(e.g. ceers1, uncover1) yield separate rows.

Each row carries pointing geometry, exposure aggregates, and a 4-quadrant
sky footprint computed via JWST_FOV_plotter.
"""

import re
from collections import defaultdict
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.table import Table

from campfire_pipeline.common.io import log


def generate_pointings_table(obs_name, obs_dir, field):
    """Generate a pointings table for an observation.

    Reads canonical-file headers in obs_dir, deduplicates exposures across
    per-source copies via (visit, exp_spec, exp_num, detector), groups
    unique exposures by (VISIT_ID, MSAMETID), folds the groups that are one
    mask observed again, and aggregates per-pointing metadata plus a 4-quadrant
    footprint per pointing.

    Parameters
    ----------
    obs_name : str
    obs_dir : Path or str
    field : str

    Returns
    -------
    astropy.table.Table
        Columns: msametid, msametfl, visit_ids, ra_center, dec_center, pa_aper,
        gratings, filters, jwst_program, jwst_obs_ids, n_exposures,
        n_dithers, exptime_total, date_obs_start, date_obs_end,
        footprint (4 x 4 x 2 array of [RA, Dec] corners).
    """
    obs_dir = Path(obs_dir)
    cal_files = sorted(p for p in obs_dir.glob('*.fits')
                       if CANONICAL_RE.search(p.name))
    if not cal_files:
        log(f"No canonical files found in {obs_dir}; skipping pointings")
        return Table()

    reps, sources = plan_header_reads(p.name for p in cal_files)
    headers = {}
    for key, name in reps.items():
        try:
            headers[key] = (fits.getheader(obs_dir / name, ext=0),
                            fits.getheader(obs_dir / name, ext=1))
        except Exception as e:
            log(f"Warning: failed to read headers from {name}: {e}")
    return pointings_table_from_headers(obs_name, field, headers, sources)


# Issue #212: the per-(exposure,detector,source) products are bare canonical
# files ``jw{visit}_{expspec}_{expnum}_{detector}_{srcid}.fits``, matching
# Observation.discover_files(ext='canonical').
CANONICAL_RE = re.compile(r'_nrs[12]_\d+\.fits$')


def plan_header_reads(names):
    """Pick the files whose headers describe an observation's exposures.

    ``names`` are canonical file names (per exposure, detector and source).
    Returns ``(reps, sources)``: one file name per unique exposure on one
    detector chip, keyed ``{visit}_{expspec}_{expnum}_{detector}``, and the
    source ids seen in each ``{visit}_{expspec}_{expnum}`` exposure (which
    tell repeats of one mask apart from different masks).
    """
    reps = {}
    sources = defaultdict(set)
    for name in sorted(names):
        parts = Path(name).stem.split('_')
        if len(parts) < 5:
            continue
        sources['_'.join(parts[:3])].add(parts[4])
        reps.setdefault('_'.join(parts[:4]), Path(name).name)
    return reps, sources


def pointings_table_from_headers(obs_name, field, headers, sources):
    """Build the pointings table from per-exposure headers.

    ``headers`` maps each ``plan_header_reads`` key to its file's
    ``(primary header, SCI header)``; ``sources`` is from the same call.
    Returns an empty table when no header carries an MSAMETID.
    """
    exposures = []
    for key, (h0, h1) in sorted(headers.items()):
        msametid = h0.get('MSAMETID')
        if msametid is None:
            continue

        exposures.append({
            'key': key,
            'msametid': int(msametid),
            'msametfl': _strip_source_suffix(h0.get('MSAMETFL', '')),
            'jwst_program': int(h0.get('PROGRAM', 0)),
            'observtn': h0.get('OBSERVTN', ''),
            'visit_id': h0.get('VISIT_ID', ''),
            'grating': h0.get('GRATING', ''),
            'filter': h0.get('FILTER', ''),
            'exptime': float(h0.get('EFFEXPTM', 0.0)),
            'date_obs': h0.get('DATE-OBS', ''),
            'patt_num': h0.get('PATT_NUM'),
            'numdthpt': h0.get('NUMDTHPT'),
            'ra_ref': float(h1.get('RA_REF', 0.0)),
            'dec_ref': float(h1.get('DEC_REF', 0.0)),
            'pa_aper': float(h1.get('PA_APER', 0.0)),
            'detector': key.split('_')[-1],
        })

    if not exposures:
        log(f"No exposure headers with MSAMETID for {obs_name}; skipping pointings")
        return Table()

    groups = _group_pointings(exposures, sources)

    rows = []
    skipped = []
    for exps in groups:
        msametid = min(e['msametid'] for e in exps)
        ra_center = float(np.mean([e['ra_ref'] for e in exps]))
        dec_center = float(np.mean([e['dec_ref'] for e in exps]))
        pa_aper = float(np.mean([e['pa_aper'] for e in exps]))

        # Each (visit, exp_spec, exp_num) is one MSA exposure; the two
        # detectors (nrs1, nrs2) record the same exposure simultaneously,
        # so collapse them for n_exposures and exptime accounting.
        unique_exps = {}
        for e in exps:
            exp_key = '_'.join(e['key'].split('_')[:3])
            if exp_key not in unique_exps:
                unique_exps[exp_key] = e
        n_exposures = len(unique_exps)
        exptime_total = float(sum(e['exptime'] for e in unique_exps.values()))

        n_dithers = len({e['patt_num'] for e in exps if e['patt_num']})
        gratings = sorted({e['grating'] for e in exps if e['grating']})
        filters = sorted({e['filter'] for e in exps if e['filter']})
        obs_ids = sorted({e['observtn'] for e in exps if e['observtn']})
        dates = sorted({e['date_obs'] for e in exps if e['date_obs']})
        msametfls = sorted({e['msametfl'] for e in exps if e['msametfl']})
        jwst_program = exps[0]['jwst_program']

        try:
            footprint = _compute_msa_footprint(ra_center, dec_center, pa_aper)
        except Exception as e:
            log(f"Warning: failed to compute footprint for MSAMETID={msametid}: {e}; skipping pointing")
            skipped.append((msametid, str(e)))
            continue

        rows.append({
            'msametid': msametid,
            'msametfl': msametfls[0] if msametfls else '',
            'visit_ids': ';'.join(sorted({e['visit_id'] for e in exps if e['visit_id']})),
            'ra_center': ra_center,
            'dec_center': dec_center,
            'pa_aper': pa_aper,
            'gratings': ';'.join(gratings),
            'filters': ';'.join(filters),
            'jwst_program': jwst_program,
            'jwst_obs_ids': ';'.join(obs_ids),
            'n_exposures': n_exposures,
            'n_dithers': n_dithers,
            'exptime_total': exptime_total,
            'date_obs_start': dates[0] if dates else '',
            'date_obs_end': dates[-1] if dates else '',
            'footprint': footprint,
        })

    if skipped:
        log(
            f"WARNING: skipped {len(skipped)} pointing(s) in {obs_name} due to "
            f"footprint computation failures: "
            + ", ".join(f"MSAMETID={mid} ({err})" for mid, err in skipped)
        )

    if not rows:
        log(f"WARNING: no valid pointings produced for {obs_name} (all skipped)")
        return Table()

    table = Table(rows=rows, names=list(rows[0].keys()))
    table.meta['obs_name'] = obs_name
    table.meta['field'] = field

    log(f"Generated pointings table: {len(table)} pointings for {obs_name}")
    return table


# One mask observed more than once (repeats within a visit, or the same
# design in several visits, e.g. one per grating) keeps its pointing and its
# sources. Source sets come from the extracted files, and extraction can drop a
# source from one repeat, so they need only mostly agree; two masks at the same
# position (CAPERS visits 25 and 27 share 52 of ~190 sources) stay apart. The
# position and PA tolerances only absorb acquisition scatter.
_SAME_MASK_SOURCE_FRACTION = 0.9
_SAME_MASK_TOL_ARCSEC = 2.0
_SAME_MASK_TOL_PA_DEG = 0.5


def _group_pointings(exposures, sources):
    """Group exposures into pointings: one list of exposures per pointing.

    Groups by (visit_id, msametid), then folds groups that are the same mask:
    at least ``_SAME_MASK_SOURCE_FRACTION`` of the smaller source set shared,
    and the same pointing within tolerance. Pointings are returned in order of
    their first (visit_id, msametid).
    """
    by_id = defaultdict(list)
    for exp in exposures:
        by_id[(exp['visit_id'], exp['msametid'])].append(exp)

    def summary(exps):
        srcs = set()
        for e in exps:
            srcs |= sources.get('_'.join(e['key'].split('_')[:3]), set())
        return (srcs,
                float(np.mean([e['ra_ref'] for e in exps])),
                float(np.mean([e['dec_ref'] for e in exps])),
                float(np.mean([e['pa_aper'] for e in exps])))

    def same_mask(x, y):
        (sx, rx, dx, px), (sy, ry, dy, py) = x, y
        if not sx or not sy or len(sx & sy) < _SAME_MASK_SOURCE_FRACTION * min(len(sx), len(sy)):
            return False
        sep = np.hypot((rx - ry) * np.cos(np.radians(dx)), dx - dy) * 3600
        dpa = abs((px - py + 180) % 360 - 180)
        return sep <= _SAME_MASK_TOL_ARCSEC and dpa <= _SAME_MASK_TOL_PA_DEG

    merged = []  # [(summary of the first group, exps)]
    for _, exps in sorted(by_id.items()):
        this = summary(exps)
        for first, m_exps in merged:
            if same_mask(first, this):
                m_exps.extend(exps)
                break
        else:
            merged.append((this, list(exps)))
    return [exps for _, exps in merged]


def write_pointings_ecsv(table, obs_dir, obs_name):
    """Write the pointings table to an ECSV file."""
    obs_dir = Path(obs_dir)
    output_path = obs_dir / f"{obs_name}_pointings.ecsv"
    table.write(output_path, format='ascii.ecsv', overwrite=True)
    log(f"Wrote pointings ECSV: {output_path} ({len(table)} rows)")
    return output_path


def _strip_source_suffix(msametfl):
    """Strip per-source suffix from MSAMETFL.

    Stage2 writes per-source copies named like
    jw{visit}_{expspec}_{expnum}_{detector}_msa_{srcid}.fits;
    return the stem without the trailing _{srcid}.
    """
    if not msametfl:
        return ''
    stem = Path(msametfl).stem
    parts = stem.split('_')
    # Pattern: ..._msa_<srcid>
    if len(parts) >= 2 and parts[-2] == 'msa' and parts[-1].isdigit():
        return '_'.join(parts[:-1]) + '.fits'
    return msametfl


def _compute_msa_footprint(ra, dec, pa_aper):
    """Compute 4-quadrant NIRSpec MSA sky footprint.

    Uses JWST_FOV_plotter.radec_FOV with NIRSpec as the reference
    instrument and pa_aper as the rotation angle. Returns an array
    of shape (4, 4, 2) — four quadrants, each with four [RA, Dec]
    corners.
    """
    from JWST_FOV_plotter.plotter import radec_FOV

    df = radec_FOV(
        ra, dec,
        ref_instr='NIRSpec',
        rot=pa_aper,
        instr_to_plot=['NIRSpec'],
        NIRSpec_MSA=True,
        NIRSpec_IFU=False,
        NIRSpec_fixed_slits=False,
        NIRCam_long_wl=False, NIRCam_short_wl=False, NIRCam_coron=False,
        MIRI_imag=False, MIRI_IFU=False, MIRI_4QPM=False,
        MIRI_Lyot=False, MIRI_slit=False,
        NIRISS_WFSS=False, NIRISS_AMI=False,
    )

    df = df[df['Aperture'].str.startswith('NRS_FULL_MSA')].sort_values('Aperture')
    if len(df) != 4:
        raise ValueError(f"Expected 4 MSA quadrants, got {len(df)}")

    footprint = np.zeros((4, 4, 2))
    for i, (_, row) in enumerate(df.iterrows()):
        for j in range(4):
            footprint[i, j, 0] = row[f'RA_{j+1}']
            footprint[i, j, 1] = row[f'DEC_{j+1}']
    return footprint
