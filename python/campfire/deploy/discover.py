"""
Non-ECSV file discovery — globs for spectrum-exposure, rate, shutter and
pointing files.

These files aren't tracked in the summary ECSV, so we discover them
by globbing the observation products directory.
"""

import re
from pathlib import Path

from campfire.deploy.config import observation_sources

# A canonical spectrum-exposure's name, as campfire_layout parses it.
_EXPOSURE_NAME = re.compile(r'_nrs[12]_\d+\.fits$')


def discover_spectrum_exposures(obs_dir: Path) -> list[Path]:
    """Find the canonical NIRSpec spectrum-exposure intermediates (epic #210, B5).

    These are the bare per-(exposure,detector,source) canonical files (issue #212),
    named ``{root}_{nod}_nrs[12]_{source}.fits`` — e.g.
    ``jw07076020001_04101_00001_nrs1_117757.fits``. They live in the same products
    directory as the final ``*_spec.fits`` products; the ``_nrs[12]_`` segment is
    what distinguishes a per-exposure intermediate from a final (whose name is
    grating/filter-based and ends ``_spec.fits``). Excludes finals defensively.

    The source segment must be an integer, as the layout parses these names
    (``_nrs[12]_<digits>.fits``). That keeps out the stage-1 rate files
    (``{root}_{nrsN}_rate.fits``, a separate product, see discover_rate_files)
    and the IFU's calibrated frames (``{root}_{nrsN}_cal.fits``, working files
    that are not published), which would otherwise be mis-registered as
    spectrum-exposures.
    """
    return sorted(p for p in obs_dir.glob('*_nrs[12]_*.fits')
                  if _EXPOSURE_NAME.search(p.name))


def discover_rate_files(obs_dir: Path) -> list[Path]:
    """Find the NIRSpec stage-1 detector rate files (P1, design §3.1).

    Named ``{root}_{nrsN}_rate.fits`` — e.g.
    ``jw07076020001_04101_00001_nrs1_rate.fits`` — one per (exposure, detector),
    living in the same products directory as the spectrum-exposures and finals.
    These are SOURCE-INDEPENDENT detector products (rate-level masks are
    per-detector, not per-source), so unlike discover_spectrum_exposures the caller
    must NOT filter them by source id. Deployed uncompressed (the web SCI decoder
    rejects fpack ZIMAGE); we upload the pipeline's plain rate FITS as-is.
    """
    return sorted(obs_dir.glob('*_nrs[12]_rate.fits'))


def discover_shutters_ecsv(obs_dir: Path, obs_name: str) -> Path | None:
    """Find the shutters ECSV file, or None if absent."""
    ecsv_path = obs_dir / f'{obs_name}_shutters.ecsv'
    return ecsv_path if ecsv_path.exists() else None


def load_shutters_ecsv(ecsv_path: Path) -> list[dict]:
    """Load shutters ECSV, deduplicate, and return dicts for Supabase insertion.

    The ECSV contains one row per open shutter per exposure (including
    duplicates from different gratings at the same nod). This function
    deduplicates by (target_name, shutter_idx, position, v3pa) so that
    same-nod/different-grating entries collapse, while different nods
    (different shutter positions on sky) are preserved.

    After dedup, assigns sequential dither_ids per (target_name, shutter_idx)
    and drops ECSV-only columns (grating, v3pa) before returning.
    """
    from astropy.table import Table

    table = Table.read(ecsv_path, format='ascii.ecsv')
    # The pipeline (campfire_pipeline.metadata.shutters) calls the target's
    # name ``object_id`` and the shutter centre ``center_ra`` / ``center_dec``;
    # the catalog's shutters table calls them ``target_name``, ``ra``, ``dec``.
    # This is the one place the deploy maps them.
    for old, new in (('object_id', 'target_name'), ('center_ra', 'ra'), ('center_dec', 'dec')):
        if old in table.colnames and new not in table.colnames:
            table.rename_column(old, new)

    # The file may predate an exclusion in observations.toml.
    for obs_name in set(table['observation']):
        sources = observation_sources(str(obs_name))
        if sources:
            table = table[[o != obs_name or int(s) in sources
                           for o, s in zip(table['observation'], table['source_id'])]]

    # Deduplicate: same physical shutter at same sky position from different
    # gratings or repeated exposures. Uses tolerance-based merging (0.05")
    # rather than fixed binning to avoid boundary artifacts. The tolerance
    # is well above measurement noise (~10 mas) and well below the shutter
    # pitch (0.53").
    TOLERANCE_DEG = 0.05 / 3600  # 0.05 arcsec in degrees

    # Group rows by (target_name, shutter_idx, v3pa) then merge nearby positions
    from collections import defaultdict
    groups_raw: dict[tuple, list[dict]] = defaultdict(list)
    for row in table:
        gkey = (
            str(row['target_name']),
            int(row['shutter_idx']),
            round(float(row['v3pa']), 2),
        )
        groups_raw[gkey].append(dict(row))

    deduped = []
    for entries in groups_raw.values():
        # Greedily merge: for each entry, check if it's within tolerance
        # of an already-accepted entry. If so, skip it.
        accepted = []
        for entry in entries:
            ra = float(entry['ra'])
            dec = float(entry['dec'])
            is_dup = False
            for acc in accepted:
                if (abs(ra - float(acc['ra'])) < TOLERANCE_DEG and
                        abs(dec - float(acc['dec'])) < TOLERANCE_DEG):
                    is_dup = True
                    break
            if not is_dup:
                accepted.append(entry)
        deduped.extend(accepted)

    # Assign sequential dither_ids per (target_name, shutter_idx) group
    dither_groups: dict[tuple, int] = {}
    for row in deduped:
        gkey = (row['target_name'], row['shutter_idx'])
        if gkey not in dither_groups:
            dither_groups[gkey] = 0
        row['dither_id'] = dither_groups[gkey]
        dither_groups[gkey] += 1

    # Convert to database-ready dicts (drop ECSV-only columns)
    records = []
    for row in deduped:
        records.append({
            'field': str(row['field']),
            'observation': str(row['observation']),
            'target_name': str(row['target_name']),
            'source_id': int(row['source_id']),
            'ra': float(row['ra']),
            'dec': float(row['dec']),
            'position_angle': float(row['position_angle']),
            'shutter_idx': int(row['shutter_idx']),
            'dither_id': int(row['dither_id']),
            'shutter_state': str(row['shutter_state']),
            # Aperture geometry (per-row, so fixed-slit apertures and MSA shutters
            # share one render path). Older ECSVs predate these columns — they are
            # all MSA, so default to the MSA shutter dimensions.
            'aperture_name': str(row['aperture_name']) if 'aperture_name' in row else 'MSA',
            'aperture_width_arcsec': (float(row['aperture_width_arcsec'])
                                      if 'aperture_width_arcsec' in row else 0.22),
            'aperture_height_arcsec': (float(row['aperture_height_arcsec'])
                                       if 'aperture_height_arcsec' in row else 0.46),
            # How the row is drawn: rect (a shutter, a slit, an IFU field) or
            # ellipse (an IFU extraction aperture). Older ECSVs are all rect.
            'shape': str(row['shape']) if 'shape' in row else 'rect',
        })
    return records


def discover_pointings_ecsv(obs_dir: Path, obs_name: str) -> Path | None:
    """Find the pointings ECSV file, or None if absent."""
    ecsv_path = obs_dir / f'{obs_name}_pointings.ecsv'
    return ecsv_path if ecsv_path.exists() else None


def load_pointings_ecsv(ecsv_path: Path) -> list[dict]:
    """Load pointings ECSV and return JSONB-ready dicts.

    Each dict represents one MSA pointing with geometry, exposure
    aggregates, and a 4-quadrant footprint. Semicolon-joined string
    columns (gratings, filters, jwst_obs_ids) are split back into lists.
    The footprint column (4 x 4 x 2 numpy array) becomes a nested list
    of [ra, dec] corners.
    """
    from astropy.table import Table

    table = Table.read(ecsv_path, format='ascii.ecsv')

    records = []
    for row in table:
        gratings_s = str(row['gratings']) if row['gratings'] else ''
        filters_s = str(row['filters']) if row['filters'] else ''
        obs_ids_s = str(row['jwst_obs_ids']) if row['jwst_obs_ids'] else ''
        footprint = row['footprint']
        record = {
            'msametid': int(row['msametid']),
            'msametfl': str(row['msametfl']),
            'ra_center': float(row['ra_center']),
            'dec_center': float(row['dec_center']),
            'pa_aper': float(row['pa_aper']),
            'gratings': [g for g in gratings_s.split(';') if g],
            'filters': [f for f in filters_s.split(';') if f],
            'jwst_program': int(row['jwst_program']),
            'jwst_obs_ids': [o for o in obs_ids_s.split(';') if o],
            'n_exposures': int(row['n_exposures']),
            'n_dithers': int(row['n_dithers']),
            'exptime_total': float(row['exptime_total']),
            'date_obs_start': str(row['date_obs_start']),
            'date_obs_end': str(row['date_obs_end']),
            'footprint': [
                [[float(footprint[i, j, 0]), float(footprint[i, j, 1])]
                 for j in range(footprint.shape[1])]
                for i in range(footprint.shape[0])
            ],
        }
        # Older ECSVs (grouped by MSAMETID alone) have no visit_ids column.
        if 'visit_ids' in table.colnames:
            record['visit_ids'] = [v for v in str(row['visit_ids']).split(';') if v]
        records.append(record)
    return records
