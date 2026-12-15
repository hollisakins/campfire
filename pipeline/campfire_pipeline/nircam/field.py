"""
NIRCam's field: the shared :class:`campfire_pipeline.imaging.field.Field` with
what only NIRCam has.

- Its table in ``fields.toml`` is the field table itself (``[<field>]``), not a
  sub-table.
- Its reference directories: stacked bad-pixel masks, user masks, the field's
  reference catalog, and the wisp templates and custom flats that every field
  shares.
- Two channels that image at once, so a filter is short- or long-wavelength.

Everything else (file globs, tiles, epochs, exposure and flag files) is the
base class's. The module-level helpers of ``imaging.field`` are importable
from here under their old names.
"""

import os
from dataclasses import dataclass
from typing import ClassVar

from campfire_layout import Scope, dir_for
from campfire_layout import shared_reference_dir as layout_shared_reference_dir

from campfire_pipeline.imaging import field as _base
from campfire_pipeline.imaging.field import (  # noqa: F401  (old import paths)
    KNOWN_STEPS, RESERVED_KEYS, _BRACE_RE, _DATE_OBS_CACHE, _EPOCH_ALLOWED,
    _PID_RE, _PIXEL_SCALE_RE, _WCS_SHIFT_ALLOWED, _WCS_SHIFT_REQUIRED,
    _expand_braces, _extract_pid, _is_pixel_scale_section, _parse_epochs,
    _parse_wcs_shift_rules, _read_date_obs, _tile_has_wcs_subsection,
)
from campfire_pipeline.nircam.constants import LW_FILTERS, SW_FILTERS


@dataclass
class Field(_base.Field):
    instrument: ClassVar[str] = 'nircam'
    known_steps: ClassVar[frozenset] = KNOWN_STEPS

    @classmethod
    def _instrument_table(cls, name, fc):
        """NIRCam's ``filters``, ``files``, ``skip``, ``epochs`` and step
        overrides are in the field table itself."""
        return fc

    def _setup_reference_dirs(self, scope, campfire_root):
        """Resolve and create this instrument's reference directories."""
        # Reducer-decision reference state is per-field.
        self.bad_pixel_dir = str(dir_for('nircam_bad_pixel', scope, root=campfire_root))
        self.refcat_dir = str(dir_for('nircam_astrom_cat', scope, root=campfire_root))
        self.mask_dir = str(dir_for('nircam_mask', scope, root=campfire_root))

        # Shared calibration references are detector/filter-scoped, NOT per-field
        # (issue #212 PR-4): custom flats (flat_nircam_<FILT>_<DET>_CLEAR.fits) and
        # wisp templates (WISP_<DET>_<FILT>_CLEAR_*.fits) key purely on
        # (detector, filter), so two fields with the same (detector, filter)
        # resolve byte-identical references. Hoisting them to a shared dir dedups
        # storage. Lookups go through self.flats_dir / self.wisp_dir, so this move
        # is transparent to resolve_flat / image2_step / wisp_step.
        # NOTE (audit): a missing wisp template makes wisp_step skip the exposure
        # without stamping CFP_WISP; with a shared dir, a field that previously
        # had an empty wisp_dir (intentionally skipping wisp) would start running
        # wisp on shared templates. Preserve that opt-out per-field if templates
        # are ever populated in shared/.
        self.shared_reference_dir = str(layout_shared_reference_dir('nircam', root=campfire_root))
        self.wisp_dir = str(dir_for('nircam_wisp', Scope(), root=campfire_root))
        self.flats_dir = str(dir_for('nircam_flat', Scope(), root=campfire_root))

        for d in [self.bad_pixel_dir, self.refcat_dir,
                  self.wisp_dir, self.mask_dir, self.flats_dir]:
            os.makedirs(d, exist_ok=True)

    def is_sw_filter(self, filter_name):
        """Check if a filter is short-wavelength."""
        return filter_name.lower() in SW_FILTERS

    def is_lw_filter(self, filter_name):
        """Check if a filter is long-wavelength."""
        return filter_name.lower() in LW_FILTERS
