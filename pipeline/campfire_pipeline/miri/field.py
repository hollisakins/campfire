"""MIRI view of a field in ``fields.toml``.

A field is one table: it owns the tangent point and the tiles, which every
instrument drizzles onto. MIRI's exposures and step overrides live in its
sub-table::

    [goodss]
    tangent_point = [53.16, -27.78]

    [goodss.miri]
    filters = ["f770w", "f2100w"]
    files = ["jw01207*"]
    skip = []

    [goodss.miri.superbg]       # per-field step override
    min_pool = 8

    [goodss.t1.60mas]           # a tile, shared with NIRCam
    crpix = [...]
    naxis = [...]

:class:`MiriField` is the NIRCam :class:`~campfire_pipeline.nircam.field.Field`
reading that sub-table and resolving MIRI's directories; file selection, flag
files, epochs and tile geometry are inherited. It aligns to the field's
reference catalog in the NIRCam ``astrom_cats`` directory, so both instruments
share one catalog.
"""

import os
from dataclasses import dataclass
from typing import ClassVar, Optional

from campfire_layout import Scope, dir_for

from campfire_pipeline.nircam.field import Field

KNOWN_STEPS = frozenset({
    'detector1', 'image2', 'edge', 'superbg', 'bkg', 'preview', 'align',
    'apply_mask', 'outlier', 'resample',
})


@dataclass
class MiriField(Field):
    instrument: ClassVar[str] = 'miri'
    known_steps: ClassVar[frozenset] = KNOWN_STEPS

    superbg_dir: Optional[str] = None

    @classmethod
    def _instrument_table(cls, name, fc):
        table = fc.get('miri')
        if not isinstance(table, dict):
            raise ValueError(
                f"Field '{name}' has no [{name}.miri] table in fields.toml "
                f"(it needs `filters` and `files`).")
        for key in ('filters', 'files'):
            if key not in table:
                raise ValueError(
                    f"Field '{name}': [{name}.miri] is missing `{key}`.")
        return table

    def _setup_reference_dirs(self, scope, campfire_root):
        self.superbg_dir = str(dir_for('miri_superbg', scope,
                                       root=campfire_root))
        self.mask_dir = str(dir_for('miri_mask', scope, root=campfire_root))
        # One reference catalog per field, shared with NIRCam.
        self.refcat_dir = str(dir_for('nircam_astrom_cat', scope,
                                      root=campfire_root))
        # No MIRI equivalents: the stacked bad-pixel mask (warm pixels come
        # from superbg), wisp templates and custom flats.
        self.bad_pixel_dir = None
        self.wisp_dir = None
        self.flats_dir = None
        self.shared_reference_dir = None
        for d in (self.superbg_dir, self.mask_dir, self.refcat_dir):
            os.makedirs(d, exist_ok=True)

    def is_sw_filter(self, filter_name):
        return False

    def is_lw_filter(self, filter_name):
        return False
