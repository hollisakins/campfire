"""Roman WFI view of a field in ``fields.toml``.

As for MIRI, the field's table owns the tangent point and the tiles, and the
instrument's exposures and step overrides live in a sub-table::

    [hlwas]
    tangent_point = [9.6, -45.2]

    [hlwas.romanwfi]
    filters = ["f158", "f129"]
    files = ["r00342*"]          # r<5-digit program>, then any part of the name
    skip = []

    [hlwas.romanwfi.align]       # optional: see roman/orchestrate.py
    enabled = true
    absolute = "hlwas_gaia.ecsv"

    [hlwas.t1.60mas]             # a tile, shared with the other instruments
    crpix = [...]
    naxis = [...]

A field can instead sit on a projection region of the Roman sky map::

    [nep]
    region = "261p72"            # or name the field 261p72; no tangent_point

Its tiles are then the region's sky cells, named relatively on the command
line (``--tiles x68y60``, or a block ``x66-70y58-62``; ``Field.resolve_tiles``).

File names are the archive's: ``r<program:5><plan:2><pass:3><segment:3>``
``<observation:3><visit:3>_<exposure:4>_wfi<NN>``.

**Which files are the field's** (:meth:`RomanField.get_l2_files`): those on
disk, anywhere under ``raw/romanwfi/`` (``roman/disk_index.py`` finds them by
name), that match a `files` glob and no `skip` glob, are science imaging
(``WFI_IMAGE``, so wavefront-sensing exposures drop out), and touch the
field's region when it has one. How a file was downloaded doesn't matter. A
glob need not name a program; ``files = ["*"]`` takes everything that
overlaps, and is accepted only on a field with a region. MAST is never
queried here: ``cfpipe download --field`` brings the files up to date.

:class:`RomanField` is the NIRCam :class:`~campfire_pipeline.nircam.field.Field`
reading that sub-table; file selection, flag files, epochs and tile geometry
are inherited. It aligns to a catalog in the field's NIRCam ``astrom_cats``
directory, so the instruments of a field share one.
"""

import os
import re
from dataclasses import dataclass, field as dc_field
from fnmatch import fnmatchcase
from typing import ClassVar, Optional

from campfire_layout import dir_for

from campfire_pipeline.nircam.field import Field
from campfire_pipeline.roman.constants import INSTRUMENT

# A canonical exposure file (roman/exposure.py canonical_name).
_CANONICAL_RE = re.compile(r'^r\d{19}_\d{4}_wfi\d{2}\.fits$')

KNOWN_STEPS = frozenset({
    'ingest', 'bkg', 'preview', 'align', 'apply_mask', 'outlier', 'resample',
})


@dataclass
class RomanField(Field):
    instrument: ClassVar[str] = INSTRUMENT
    known_steps: ClassVar[frozenset] = KNOWN_STEPS
    pid_re: ClassVar = re.compile(r'r(\d{5})')
    pid_hint: ClassVar[str] = "'rNNNNN' (r and the 5-digit program)"
    file_prefix: ClassVar[str] = 'r'
    raw_suffix: ClassVar[str] = '_cal.asdf'

    # The disk index, read once per field object (roman/disk_index.py).
    _l2_rows: Optional[dict] = dc_field(default=None, repr=False)

    @classmethod
    def _check_globs(cls, name, key, patterns, region):
        """Roman files are found by name, not by program directory, so a
        glob need not name a program. A `files` glob that doesn't (``*``)
        takes everything that overlaps, so it needs a region."""
        if key != 'files' or region is not None:
            return
        bad = [p for p in patterns if not cls.pid_re.match(p)]
        if bad:
            raise ValueError(
                f"Field '{name}': `files` entries that don't start with "
                f"{cls.pid_hint} ({bad}) need a `region` to limit them.")

    @classmethod
    def _instrument_table(cls, name, fc):
        table = fc.get(INSTRUMENT)
        if not isinstance(table, dict):
            raise ValueError(
                f"Field '{name}' has no [{name}.{INSTRUMENT}] table in "
                f"fields.toml (it needs `filters` and `files`).")
        for key in ('filters', 'files'):
            if key not in table:
                raise ValueError(
                    f"Field '{name}': [{name}.{INSTRUMENT}] is missing `{key}`.")
        return table

    def l2_index(self, processes=1):
        """``{name: row}`` of every Level 2 file on disk
        (:func:`~campfire_pipeline.roman.disk_index.scan`, reading files the
        index doesn't hold in *processes* workers), read once."""
        if self._l2_rows is None:
            if self.raw_root is None:
                raise RuntimeError("setup_workspace() must be called first")
            from campfire_pipeline.common.io import log
            from campfire_pipeline.roman import disk_index
            self._l2_rows = disk_index.scan(self.raw_root, log=log,
                                            processes=processes)
            bad = sorted(r['path'] for r in self._l2_rows.values()
                         if r['exposure_type'] == disk_index.UNREADABLE)
            if bad:
                shown = '\n  '.join(bad[:10]) + (
                    f'\n  ... and {len(bad) - 10} more' if len(bad) > 10
                    else '')
                log(f'WARNING: {len(bad)} Level 2 file(s) cannot be read and '
                    f'are left out:\n  {shown}\nRe-download them with '
                    f'`cfpipe download --instrument romanwfi --field '
                    f'{self.name}`, which replaces unreadable files.')
        return self._l2_rows

    def get_exposure_files(self, filter_name, *args, **kwargs):
        """:meth:`Field.get_exposure_files`, keeping only canonical exposure
        names (``<exposure>_wfi<NN>.fits``): a bare `files` glob (``*``) also
        matches the mosaics and split products in the filter directory."""
        got = super().get_exposure_files(filter_name, *args, **kwargs)
        return list(dict.fromkeys(
            p for p in got if _CANONICAL_RE.match(os.path.basename(p))))

    def get_l2_files(self, filter_name, skip=None, tiles=None):
        """The field's Level 2 files (``*_cal.asdf``) of one filter: on disk
        anywhere under ``raw/romanwfi/``, matching a `files` glob and no
        `skip` glob, science imaging (``WFI_IMAGE``), and touching the
        field's region when it has one and the named *tiles* when given
        (footprints from the disk index)."""
        from campfire_pipeline.roman import download
        from campfire_pipeline.roman.disk_index import SUFFIX
        from campfire_pipeline.roman.exposure import parse_l2_name

        globs = [p if p.endswith('*') else p + '*' for p in self.files]
        skips = [p if p.endswith('*') else p + '*' for p in
                 (list(self.skip)
                  + list(self.excluded_exposures.get(filter_name, []))
                  + list(skip or []))]
        areas = [download.region_area(self.region)] if self.region else None
        tile_areas = [self._tile_area(t) for t in tiles] if tiles else None
        out = []
        for name, row in self.l2_index().items():
            parts = parse_l2_name(name + SUFFIX)
            if parts is None or parts['filter'] != filter_name.lower():
                continue
            if not any(fnmatchcase(name, g) for g in globs):
                continue
            if any(fnmatchcase(name, g) for g in skips):
                continue
            if row['exposure_type'] != download.IMAGING_EXPOSURE_TYPE:
                continue
            if areas and not download.touches(row['footprint'], areas):
                continue
            if tile_areas and not download.touches(row['footprint'],
                                                   tile_areas):
                continue
            out.append(row['path'])
        return sorted(out)

    def _tile_area(self, tile_name):
        """A tile as ``download.resolve_target`` gives an area."""
        from shapely.geometry import Polygon

        from campfire_pipeline.roman import download
        # projected about the tile's own tangent point (corner RAs can't be
        # averaged across RA 0)
        ra0, dec0 = self._tile(tile_name).get('tangent_point',
                                              self.tangent_point)
        corners = self.get_tile_corners(tile_name)
        return (float(ra0), float(dec0),
                Polygon(download._project(corners, ra0, dec0)))

    def _setup_reference_dirs(self, scope, campfire_root):
        self.mask_dir = str(dir_for('romanwfi_mask', scope, root=campfire_root))
        # One reference catalog per field, shared with NIRCam and MIRI.
        self.refcat_dir = str(dir_for('nircam_astrom_cat', scope,
                                      root=campfire_root))
        # No Roman equivalents: stacked bad-pixel masks, wisp templates,
        # custom flats.
        self.bad_pixel_dir = None
        self.wisp_dir = None
        self.flats_dir = None
        self.shared_reference_dir = None
        for d in (self.mask_dir, self.refcat_dir):
            os.makedirs(d, exist_ok=True)

    def is_sw_filter(self, filter_name):
        return False

    def is_lw_filter(self, filter_name):
        return False
