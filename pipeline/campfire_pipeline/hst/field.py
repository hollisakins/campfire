"""An HST instrument's view of a field in ``fields.toml``.

A field's ``tiling`` holds the grids and tiles every instrument drizzles onto
(``imaging/fieldsfile.py``). Each HST instrument has a table of its own::

    [rxcj2211.acswfc]
    filters = ["f435w", "f606w", "f814w"]
    files = ["jczgn*"]          # rootname globs: this is the selection
    skip = ["jczgn1biq"]

    [rxcj2211.acswfc.calibrate]  # per-field step override
    crds_context = "hst_1372.pmap"

``files`` is the whole statement of which exposures go into the reduction, as
for NIRCam. An HST rootname is ``ipppssoot``: the instrument letter (``j``
ACS, ``i`` WFC3), a three-character program code, the visit, the exposure. A
glob starts with the letter and the program code (``jczg*`` a program,
``jczgn1*`` a visit), which names its directory of the raw tree
(``raw/acswfc/czg/<filter>/``) the way ``jw01727*`` names NIRCam's.

:class:`AcsWfcField` and :class:`Wfc3IrField` are the shared
:class:`~campfire_pipeline.imaging.field.Field` reading that table; file
selection, flag files, epochs and tile geometry are inherited. They align to
the field's reference catalog in the NIRCam ``astrom_cats`` directory, so
every instrument shares one catalog.
"""

import os
import re
from dataclasses import dataclass
from typing import ClassVar

from campfire_layout import dir_for

from campfire_pipeline.hst.constants import CAMERAS, canonical_names, rootname_of
from campfire_pipeline.imaging.field import Field

KNOWN_STEPS = frozenset({'calibrate', 'crreject', 'persist', 'bkg', 'trails',
                         'preview', 'align', 'apply_mask', 'outlier',
                         'resample'})


@dataclass
class HstField(Field):
    known_steps: ClassVar[frozenset] = KNOWN_STEPS
    raw_suffix: ClassVar[str] = '_raw.fits'

    @property
    def camera(self):
        return CAMERAS[self.instrument]

    def native_pixel_scale(self, filter_name):
        return self.camera.native_scale

    def _setup_reference_dirs(self, scope, campfire_root):
        self.mask_dir = str(dir_for(f'{self.instrument}_mask', scope,
                                    root=campfire_root))
        # One reference catalog per field, shared with NIRCam.
        self.refcat_dir = str(dir_for('nircam_astrom_cat', scope,
                                      root=campfire_root))
        self.bad_pixel_dir = None
        self.wisp_dir = None
        self.flats_dir = None
        self.shared_reference_dir = None
        for d in (self.mask_dir, self.refcat_dir):
            os.makedirs(d, exist_ok=True)

    def archive_search(self, area):
        """The exposures the archive lists that touch *area*
        (``hst/archive.py``)."""
        from campfire_pipeline.hst import archive
        return archive.search(self, area)

    def canonical_paths(self, raw_file, filter_name):
        """The canonical files of one RAW exposure, one per detector."""
        names = canonical_names(self.camera, rootname_of(raw_file))
        return [os.path.join(self.filter_dir(filter_name), n) for n in names]

    def is_sw_filter(self, filter_name):
        return False

    def is_lw_filter(self, filter_name):
        return False


def _field_class(token):
    letter = CAMERAS[token].letter

    @dataclass
    class _Field(HstField):
        instrument: ClassVar[str] = token
        pid_re: ClassVar = re.compile(rf'{letter}(?P<code>[a-z0-9]{{3}})')
        pid_hint: ClassVar[str] = (
            f"'{letter}' and the three-character program code of an HST "
            f"rootname (e.g. '{letter}czg*')")
        file_prefix: ClassVar[str] = letter
    return _Field


AcsWfcField = _field_class('acswfc')
AcsWfcField.__name__ = AcsWfcField.__qualname__ = 'AcsWfcField'
Wfc3IrField = _field_class('wfc3ir')
Wfc3IrField.__name__ = Wfc3IrField.__qualname__ = 'Wfc3IrField'

FIELD_CLASSES = {'acswfc': AcsWfcField, 'wfc3ir': Wfc3IrField}
