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
``<observation:3><visit:3>_<exposure:4>_wfi<NN>``. A glob must start with
``rNNNNN`` so the program, and with it the raw directory
(``raw/romanwfi/<program>/<filter>/``), follows from it.

:class:`RomanField` is the NIRCam :class:`~campfire_pipeline.nircam.field.Field`
reading that sub-table; file selection, flag files, epochs and tile geometry
are inherited. It aligns to a catalog in the field's NIRCam ``astrom_cats``
directory, so the instruments of a field share one.
"""

import os
import re
from dataclasses import dataclass
from typing import ClassVar

from campfire_layout import dir_for

from campfire_pipeline.nircam.field import Field
from campfire_pipeline.roman.constants import INSTRUMENT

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

    def get_l2_files(self, filter_name, skip=None, tiles=None):
        """The Level 2 files (``*_cal.asdf``) of one filter under
        ``raw/romanwfi/<program>/<filter>/`` that the field's globs select.

        ``tiles`` is not applied: a Level 2 file is ASDF, and its footprint
        is read cheaply only once it has been ingested.
        """
        return self.get_uncal_files(filter_name, skip=skip)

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
