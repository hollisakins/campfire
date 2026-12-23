"""
MetaFile dataclass: MSA metadata (shutter tables, source tables, MSAMETFL headers).
"""

import os
import numpy as np
from collections import defaultdict
from copy import copy, deepcopy
from dataclasses import dataclass
from itertools import combinations
from astropy.io import fits
from astropy.table import Table

from campfire_pipeline.nirspec.source_selection import SourceSelection


# Two catalog entries within this separation sharing a slitlet are the
# same physical source.  The gap between the largest known duplicate
# (0.095") and the smallest real multi-object pair (0.158") is wide.
DUPLICATE_SEPARATION_ARCSEC = 0.1

# Shutter pitch, across and along the slit: the unit of
# ``estimated_source_in_shutter_x/y`` (not the 0.20" x 0.46" open area).
SHUTTER_PITCH_ARCSEC = (0.268, 0.529)

# Two sources in one shutter that are closer than this along the slit give the
# same spectrum. It is half the usual 4-pixel extraction window, so their
# windows share more than half their pixels. Of the archive's pairs in one
# shutter, 78 have two inspected redshifts: they agree in all 14 closer than
# this, and differ in 9 of the 64 beyond, the nearest 0.25" apart (#835).
SAME_SPECTRUM_ARCSEC = 0.2


def _source_rows(shutter_table, source_id=None):
    """Mask of SHUTTER_INFO rows that hold a catalog source (or *source_id*).

    ``source_id == 0`` is also what the metafile writes for empty background
    shutters (jwst: "Background slits all have source_id=0 in the msa_file"),
    so a catalog source 0 (e.g. PID 2750) only owns its ``background == 'N'``
    rows.  Negative IDs are virtual sources and never match.
    """
    sid = shutter_table['source_id']
    rows = (sid > 0) | ((sid == 0) & (shutter_table['background'] == 'N'))
    if source_id is not None:
        rows &= sid == source_id
    return rows


def _source_in_shutter(shutter_table):
    """Mask of SHUTTER_INFO rows whose intra-shutter source x is a position.

    ``estimated_source_in_shutter_x`` runs continuously over [0, 1], so 0.0
    (the shutter's edge) is a real position; NaN (or a masked value) is what
    the metafile writes for rows that do not hold the source. A plain array is
    returned: a masked value never compares True.
    """
    x = np.ma.filled(np.ma.asarray(
        shutter_table['estimated_source_in_shutter_x'], dtype=float), np.nan)
    with np.errstate(invalid='ignore'):
        return np.asarray(np.isfinite(x) & (x >= 0), dtype=bool)


def _fixed_slit_rows(shutter_table):
    """Mask of SHUTTER_INFO rows of a fixed slit (older metafiles have none)."""
    if 'fixed_slit' not in shutter_table.colnames:
        return np.zeros(len(shutter_table), dtype=bool)
    return ~np.isin([str(v).strip().upper() for v in shutter_table['fixed_slit']],
                    ['', 'NONE'])


def remove_stuck_shutters(shutter_table, stuck_shutters):
    """Drop the shutter columns listed as stuck closed from a per-source table.

    ``stuck_shutters`` are 1-indexed positions in the sorted unique
    ``shutter_column`` values of ``shutter_table`` (the stuck-closed TOML's
    convention). Removed from the highest down, so an earlier removal never
    shifts a later index.
    """
    for stuck_shutter in np.sort(stuck_shutters)[::-1]:
        column = np.sort(np.unique(shutter_table['shutter_column']))[stuck_shutter - 1]
        shutter_table = shutter_table[shutter_table['shutter_column'] != column]
    return shutter_table


def has_primary_source(shutter_table):
    """True when any row of a per-source table still holds the source.

    After :func:`remove_stuck_shutters`, a slitlet can keep other shutters (a
    neighbour's, background) while every shutter of the source itself, at
    every dither, is gone: nothing of the source is left to extract.
    """
    if len(shutter_table) == 0:
        return False
    return bool(np.any(np.char.strip(
        np.asarray(shutter_table['primary_source']).astype(str)) == 'Y'))


def _prune_detached_shutters(shutter_table, source_id):
    """Remove background shutters that are not contiguous with the source.

    Splits the shutter columns into contiguous groups (allowing gaps of up
    to 2 for stuck/closed shutters within a slitlet) and keeps only the group
    that contains the source shutter(s).  Detached background shutters —
    separated by gaps of 3+ columns — are removed.  A slitlet APT lays out
    across a quadrant gap (columns 170-171 of one quadrant plus column 1 of
    the next) is two physical slits; the source's piece is kept.

    Parameters
    ----------
    shutter_table : Table
        Filtered shutter table for one source/slitlet.
    source_id : int
        The primary source ID.

    Returns
    -------
    Table
        Shutter table with detached columns removed.
    """
    all_cols = np.sort(np.unique(shutter_table['shutter_column']))
    if len(all_cols) <= 1:
        return shutter_table

    # Find which columns contain the source: the rows that give its position in
    # the shutter. The source ID alone is not enough: some MSA plans (RUBIES)
    # write the dither's source ID on every row of the slitlet, detached shutter
    # included, which would keep the empty shutter and drop the source's own.
    # The ID-only match is the fallback when no row holds a position.
    rows = _source_rows(shutter_table, source_id)
    placed = rows & _source_in_shutter(shutter_table)
    source_cols = set(np.unique(
        shutter_table['shutter_column'][placed if placed.any() else rows]
    ))

    # Split columns into contiguous groups (gap of 3+ starts a new group,
    # allowing gaps of up to 2 for stuck/closed shutters within a slitlet)
    groups = []
    current_group = [all_cols[0]]
    for i in range(1, len(all_cols)):
        if all_cols[i] - all_cols[i - 1] <= 3:
            current_group.append(all_cols[i])
        else:
            groups.append(current_group)
            current_group = [all_cols[i]]
    groups.append(current_group)

    if len(groups) == 1:
        return shutter_table

    # Keep only the group containing the source column(s)
    for group in groups:
        if source_cols & set(group):
            keep_cols = set(group)
            break
    else:
        return shutter_table

    from campfire_pipeline.common.io import log
    removed = set(int(c) for c in all_cols) - set(int(c) for c in keep_cols)
    if removed:
        log(f'Pruned {len(removed)} detached shutter column(s) {sorted(removed)} '
            f'from source {source_id} (keeping columns {sorted(int(c) for c in keep_cols)})')

    mask = np.isin(shutter_table['shutter_column'], sorted(keep_cols))
    return shutter_table[mask]


@dataclass
class MetaFile:

    hdul: fits.HDUList
    filename: str
    msametid: int
    shutter_table: Table = None
    source_table: Table = None
    sources: SourceSelection = SourceSelection()    # the others are ignored

    def __post_init__(self):
        """Initialize Tables from HDUList if not already provided."""
        if self.shutter_table is None:
            self.shutter_table = Table(self.hdul[2].data)
        if self.source_table is None:
            self.source_table = Table(self.hdul[3].data)

    def _selected_rows(self, shutter_table):
        """Mask of the rows that hold a source to reduce (:attr:`sources`)."""
        return _source_rows(shutter_table) & self.sources.mask(shutter_table['source_id'])

    def _same_source_ids(self):
        """``{dropped: kept}`` for catalog entries that are one source under
        two IDs: they share a slitlet and lie within DUPLICATE_SEPARATION_ARCSEC.

        Scans every msa_metadata_id (grating config) and keeps the lowest ID,
        so that a source keeps one ID in all configs and all visits.
        """
        src_pos = {}
        for row in self.source_table:
            sid = int(row['source_id'])
            if sid >= 0:
                src_pos[sid] = (float(row['ra']), float(row['dec']))

        kept_for = {}
        for meta_id in np.unique(self.shutter_table['msa_metadata_id']):
            meta_rows = self.shutter_table[
                self.shutter_table['msa_metadata_id'] == meta_id
            ]
            slitlet_sources = defaultdict(set)
            for row in meta_rows[self._selected_rows(meta_rows)]:
                slitlet_sources[int(row['slitlet_id'])].add(int(row['source_id']))

            for sids in slitlet_sources.values():
                for s1, s2 in combinations(sorted(sids & src_pos.keys()), 2):
                    ra1, dec1 = src_pos[s1]
                    ra2, dec2 = src_pos[s2]
                    cos_dec = np.cos(np.deg2rad((dec1 + dec2) / 2))
                    dra = (ra1 - ra2) * cos_dec * 3600
                    ddec = (dec1 - dec2) * 3600
                    if np.hypot(dra, ddec) < DUPLICATE_SEPARATION_ARCSEC:
                        kept_for[s2] = min(s1, kept_for.get(s2, s1))

        for sid in sorted(kept_for):    # a chain ends at its lowest ID
            kept_for[sid] = kept_for.get(kept_for[sid], kept_for[sid])
        return kept_for

    def _shared_shutter_ids(self, same_source):
        """``{dropped: kept}`` for sources of this config that share an MSA
        shutter with a source that is extracted, at any dither, less than
        SAME_SPECTRUM_ARCSEC from it along the slit.

        Extracting both would calibrate the same light for two places in the
        shutter. The distance across the slit does not matter: it is not
        resolved. Farther apart along the slit, two galaxies have spectra of
        their own, and both are extracted.

        Kept is the APT primary, else the source nearer the shutter's center,
        else the lowest ID. APT can make one source the primary for the prism and the
        other for a grating, in the same shutters; so that both spectra get one
        ID, the primary is the source that is it in more of the configs where
        it shares a shutter, and a tie goes to the center.

        Sources in different shutters of a slitlet are all extracted, and so
        are those in one fixed slit, which is long enough to separate them.
        *same_source* (:meth:`_same_source_ids`) makes the IDs of one source
        count as one.
        """
        table = self.shutter_table
        table = table[self._selected_rows(table) & _source_in_shutter(table)
                      & ~_fixed_slit_rows(table)]

        shutters = defaultdict(list)    # (config, dither, shutter) -> (source, y)
        placed = defaultdict(list)      # (config, source) -> (primary, offset)
        for row in table:
            config, sid = int(row['msa_metadata_id']), int(row['source_id'])
            sid = same_source.get(sid, sid)
            x = (row['estimated_source_in_shutter_x'] - 0.5) * SHUTTER_PITCH_ARCSEC[0]
            y = (row['estimated_source_in_shutter_y'] - 0.5) * SHUTTER_PITCH_ARCSEC[1]
            shutters[(config, *(int(row[c]) for c in (
                'dither_point_index', 'shutter_quadrant',
                'shutter_row', 'shutter_column')))].append((sid, y))
            placed[config, sid].append(
                (str(row['primary_source']).strip() == 'Y', np.hypot(x, y)))

        sharing = defaultdict(set)      # (config, source) -> sources with its light
        for (config, *_), sources in shutters.items():
            for (s1, y1), (s2, y2) in combinations(sources, 2):
                if s1 != s2 and abs(y1 - y2) < SAME_SPECTRUM_ARCSEC:
                    sharing[config, s1].add(s2)
                    sharing[config, s2].add(s1)

        n_primary, offsets = defaultdict(int), defaultdict(list)
        for config, sid in sharing:
            n_primary[sid] += any(primary for primary, _ in placed[config, sid])
            offsets[sid] += [offset for _, offset in placed[config, sid]]
        shares_with = {sid: others for (config, sid), others in sharing.items()
                       if config == int(self.msametid)}

        # Rounded, so that float noise between configs does not decide.
        ranked = sorted(shares_with, key=lambda sid: (
            -n_primary[sid], round(float(np.mean(offsets[sid])), 3), sid))
        kept, kept_for = set(), {}
        for sid in ranked:
            partner = next((k for k in ranked if k in kept & shares_with[sid]), None)
            if partner is None:
                kept.add(sid)
            else:
                kept_for[sid] = partner
        return kept_for

    @property
    def duplicate_sources(self):
        """``{dropped: kept}``: the sources of this config that are not
        extracted because another one is, in the same shutter or as the same
        source (:meth:`_shared_shutter_ids`, :meth:`_same_source_ids`). A
        source that is not in :attr:`sources` is neither."""
        if not hasattr(self, '_cached_duplicates'):
            same = self._same_source_ids()
            shared = self._shared_shutter_ids(same)
            rows = self.shutter_table[
                self.shutter_table['msa_metadata_id'] == self.msametid]
            here = {int(s) for s in rows['source_id'][self._selected_rows(rows)]}
            found = {**same, **shared}
            for sid, kept in same.items():
                found[sid] = shared.get(kept, kept)
            self._cached_duplicates = {
                sid: found[sid] for sid in sorted(found.keys() & here)}
        return self._cached_duplicates

    @classmethod
    def load_for_rate_file(cls, rate_file, sources=SourceSelection()):

        with fits.open(rate_file) as rf:
            MSAMETFL = rf[0].header['MSAMETFL']
            MSAMETID = rf[0].header['MSAMETID']

        with fits.open(MSAMETFL) as mf:
            hdul = deepcopy(mf)

        return cls(hdul, MSAMETFL, MSAMETID, sources=sources)

    @property
    def unique_source_ids(self):
        rows = self.shutter_table[self.shutter_table['msa_metadata_id'] == self.msametid]
        ids = np.unique(rows['source_id'][self._selected_rows(rows)])

        dropped = self.duplicate_sources
        if dropped:
            from campfire_pipeline.common.io import log
            log(f'Skipping {len(dropped)} duplicate source(s) for msametid={self.msametid}: '
                + ', '.join(f'{sid} (kept {kept})' for sid, kept in dropped.items()))
            ids = ids[~np.isin(ids, list(dropped))]

        return ids

    def is_fixed_slit(self, source_id):
        """Return True if *source_id* is observed through a NIRSpec fixed slit.

        The MSA metafile SHUTTER_INFO table carries a ``fixed_slit`` column that
        is ``'NONE'`` (or empty) for ordinary MSA shutters and the slit name
        (e.g. ``'S200A1'``, ``'S1600A1'``) for fixed-slit apertures. Fixed-slit
        sources need a different extended-wavelength flux calibration, so they
        must be flagged here before the extended photom override is chosen.

        Returns False if the column is absent (older metafiles) so the MSA path
        stays the default.
        """
        if 'fixed_slit' not in self.shutter_table.colnames:
            return False
        rows = self.shutter_table[
            _source_rows(self.shutter_table, source_id)
            & (self.shutter_table['msa_metadata_id'] == self.msametid)
        ]
        return any(
            str(v).strip().upper() not in ('', 'NONE') for v in rows['fixed_slit']
        )

    def fixed_slit_name(self, source_id):
        """Return the fixed-slit aperture name (e.g. ``'S200A1'``) for *source_id*,
        or ``''`` if it is not a fixed-slit source.

        Reads the SHUTTER_INFO ``fixed_slit`` column — the same column
        :meth:`is_fixed_slit` tests — so downstream stages can record *which*
        slit a hybrid fixed-slit-in-MSA source was observed through.
        """
        if 'fixed_slit' not in self.shutter_table.colnames:
            return ''
        rows = self.shutter_table[
            _source_rows(self.shutter_table, source_id)
            & (self.shutter_table['msa_metadata_id'] == self.msametid)
        ]
        for v in rows['fixed_slit']:
            s = str(v).strip().upper()
            if s not in ('', 'NONE'):
                return s
        return ''

    def filter_by_source_id(self,
            source_id,
            set_stellarity=False,
            filename=None,
            force_consistent_xy=False):
        """
        force_consistent_xy : overwrite the intrashutter x/y positions to be the same in all nods (default False)  <- useful for things close to the edge!
        """

        mf = copy(self)
        mf.hdul = deepcopy(self.hdul)

        slits = np.unique(mf.shutter_table['slitlet_id'][_source_rows(mf.shutter_table, source_id)])
        condition = np.logical_and.reduce((
            mf.shutter_table['msa_metadata_id'] == mf.msametid,
            np.isin(mf.shutter_table['slitlet_id'], slits)
        ))

        mf.shutter_table = mf.shutter_table[condition]

        if len(mf.shutter_table) == 0:
            raise RuntimeError("No IDs matched in metafile!")

        # Remove detached background shutters that are far from the source.
        # Some MSA plans place a background shutter many columns away from
        # the slitlet; the JWST pipeline interprets the full column range
        # as one slit, producing an absurdly wide extraction.  We keep only
        # the contiguous group of shutter columns containing the source.
        mf.shutter_table = _prune_detached_shutters(
            mf.shutter_table, source_id)

        is_primary = ((mf.shutter_table['source_id'] == source_id)
                      & _source_in_shutter(mf.shutter_table))
        mf.shutter_table['primary_source'][is_primary] = 'Y'
        mf.shutter_table['primary_source'][~is_primary] = 'N'
        mf.shutter_table['source_id'][~is_primary] = 0

        mf.shutter_table['background'][mf.shutter_table['primary_source'] == 'Y'] = 'N'
        mf.shutter_table['background'][mf.shutter_table['primary_source'] == 'N'] = 'Y'
        mf.shutter_table['estimated_source_in_shutter_x'][mf.shutter_table['primary_source'] == 'N'] = np.nan
        mf.shutter_table['estimated_source_in_shutter_y'][mf.shutter_table['primary_source'] == 'N'] = np.nan

        mf.source_table = mf.source_table[mf.source_table['source_id'] == source_id]
        if set_stellarity is not False:
            mf.source_table['stellarity'] = set_stellarity

        if filename is None:
            mf.filename = self.filename.replace('.fits', f'_{source_id}.fits')
        else:
            mf.filename = filename
        return mf

    def _sync_tables_to_hdul(self):
        """Sync the Table objects back to the HDUList before writing."""
        self.hdul[2] = fits.BinTableHDU(
            data=self.shutter_table.as_array(),
            header=self.hdul[2].header,
            name=self.hdul[2].name
        )
        self.hdul[3] = fits.BinTableHDU(
            data=self.source_table.as_array(),
            header=self.hdul[3].header,
            name=self.hdul[3].name
        )

    def write(self, outdir, overwrite=False):
        outfile = os.path.join(outdir, self.filename)
        if overwrite or not os.path.exists(outfile):
            self._sync_tables_to_hdul()
            self.hdul.writeto(outfile, overwrite=overwrite)
