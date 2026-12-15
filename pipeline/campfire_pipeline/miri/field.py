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
    auxiliary = ["jw02732002*"]   # optional, see below

    [goodss.miri.superbg]       # per-field step override
    min_pool = 8

    [goodss.t1.60mas]           # a tile, shared with NIRCam
    crpix = [...]
    naxis = [...]

:class:`MiriField` is the shared :class:`~campfire_pipeline.imaging.field.Field`
reading that sub-table and resolving MIRI's directories; file selection, flag
files, epochs and tile geometry are inherited. It aligns to the field's
reference catalog in the NIRCam ``astrom_cats`` directory, so both instruments
share one catalog.

Auxiliary exposures
-------------------
``auxiliary`` lists exposures that are not part of the field (they point
elsewhere) but were taken close enough in time to share its detector pattern.
A field with too few dithers of its own cannot build a super-background
template from itself; these fill its pools. They are found ahead of time
(``cfpipe miri auxiliary``) and written into ``fields.toml``, so a reduction
never queries the archive and its inputs are on record.

What makes an exposure usable is not settled: a blank field with large
dithers taken the same week helped slightly at F770W (SMILES with
PRIMER-COSMOS), the same exposures left edge artifacts at F1800W, where their
background level was 11% higher, and bright extended targets observed with
small dithers (the ERO targets around SMACS J0723) made every filter worse.
Compare a reduction with and without them before keeping them.

They are reduced through ``superbg`` and no further: :meth:`auxiliary_field`
is a view of the field whose ``files`` are the auxiliary globs and whose
exposures live under the work tree
(``products/miri_work/<field>/<filter>/auxiliary/``), which is never deployed.
``bkg``, ``align`` and ``combine`` read the field itself and never see them.
"""

import copy
import os
from dataclasses import dataclass, field as _dc_field
from typing import ClassVar, List, Optional

from campfire_layout import Scope, dir_for

from campfire_pipeline.imaging.field import (
    Field, _expand_braces, _extract_pid)

KNOWN_STEPS = frozenset({
    'detector1', 'image2', 'edge', 'superbg', 'bkg', 'preview', 'align',
    'apply_mask', 'outlier', 'resample',
})


@dataclass
class MiriField(Field):
    instrument: ClassVar[str] = 'miri'
    known_steps: ClassVar[frozenset] = KNOWN_STEPS

    superbg_dir: Optional[str] = None
    # Globs of the auxiliary exposures (brace-expanded), and whether this
    # object is the view over them (:meth:`auxiliary_field`).
    auxiliary: List[str] = _dc_field(default_factory=list)
    is_auxiliary: bool = False

    @classmethod
    def load(cls, name, fields_file=None):
        import toml
        from campfire_pipeline.config import resolve_fields_file

        obj = super().load(name, fields_file=fields_file)
        with open(resolve_fields_file(fields_file)) as f:
            table = toml.load(f)[name]['miri']
        raw = table.get('auxiliary', [])
        if isinstance(raw, str):
            raw = [raw]
        patterns = sorted({p for r in raw for p in _expand_braces(r)})
        bad = [p for p in patterns if _extract_pid(p) is None]
        if bad:
            raise ValueError(
                f"Field '{name}': every entry in [{name}.miri].auxiliary must "
                f"start with 'jwNNNNN' (5-digit PID). Offending patterns: "
                f"{bad}")
        both = sorted(set(patterns) & set(obj.files))
        if both:
            raise ValueError(
                f"Field '{name}': {both} is listed in both `files` and "
                f"`auxiliary`; an exposure is one or the other.")
        obj.auxiliary = patterns
        return obj

    def auxiliary_field(self):
        """The view over this field's auxiliary exposures, or None when it
        has none. Same filters, raw tree and step settings; no skip list,
        epochs or reviewer exclusions, which belong to the field."""
        if not self.auxiliary or self.is_auxiliary:
            return None
        view = copy.copy(self)
        view.files = list(self.auxiliary)
        view.auxiliary = []
        view.is_auxiliary = True
        view.skip = []
        view.excluded_exposures = {}
        view.epochs = {}
        for filt in self.filters:
            os.makedirs(view.filter_dir(filt), exist_ok=True)
        return view

    def filter_dir(self, filter_name, work=False):
        if self.is_auxiliary:
            return os.path.join(super().filter_dir(filter_name, work=True),
                                'auxiliary')
        return super().filter_dir(filter_name, work=work)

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

    def expmap_coverage(self, path, wcs, shape):
        """The exposure-map pixels one calibrated exposure covers: its
        science pixels, not the ``S_REGION`` outline of the whole array
        (``miri/footprint.py``)."""
        from campfire_pipeline.miri.footprint import exposure_coverage
        return exposure_coverage(path, wcs, shape)

    def is_sw_filter(self, filter_name):
        return False

    def is_lw_filter(self, filter_name):
        return False
