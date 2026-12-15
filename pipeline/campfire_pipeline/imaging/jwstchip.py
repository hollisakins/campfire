"""The exposure adapter of a JWST datamodel file (NIRCam, MIRI).

``imaging/exposure.py`` defines what the shared mosaic code needs of one
detector of one exposure (:class:`~campfire_pipeline.imaging.exposure.Chip`).
A calibrated NIRCam or MIRI exposure is one such detector, in a JWST
``ImageModel`` file. :class:`JwstChip` hands it over as the JWST route of the
drizzle reads it (``imaging/drizzle.py:_prepare_drizzle_input``):

* **sci**: ``SCI`` as it is, MJy/sr, background-subtracted by the ``bkg``
  step.
* **Variance**: the three JWST components as they are.
* **Good pixels**: ``good_bits`` through ``stcal``'s mask builder, on the
  data-quality array with the combine's flags (``imaging/flags.py``), a finite
  ``SCI``, and a pixel center inside the bounding box of the exposure's gwcs:
  the JWST route gives a pixel outside it no place on the mosaic.
* **Sky positions**: the exposure's gwcs with its full distortion model, and
  the correction of its flag file when there is one.

It is used by the outlier pass (``open_chips(..., jwst=True)``). The mosaic
drizzle still reads these files as datamodels.
"""

import os
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from astropy.io import fits


@dataclass
class JwstChip:
    """One calibrated exposure of one JWST detector, read-only."""

    path: str
    key: str
    filter: str
    detector: str
    exptime: float
    xposure: float
    shape: tuple
    pixel_area_arcsec2: float
    exposure_id: str
    instrument: str
    mid_mjd: Optional[float] = None
    program: str = ''
    visit: str = ''
    flags_dir: Optional[str] = None
    good_bits: str = '~DO_NOT_USE'
    #: The step planes of the flag file applied on read (default: all); see
    #: ``roman/exposure.RomanChip.flag_planes``.
    flag_planes: Optional[tuple] = None
    _wcs: object = field(default=None, repr=False)
    _range: Optional[tuple] = field(default=None, repr=False)

    def _load_wcs(self):
        if self._wcs is None:
            from copy import deepcopy

            from stdatamodels.jwst.datamodels import ImageModel

            from campfire_pipeline.imaging import flags

            with ImageModel(self.path) as model:
                wcs = deepcopy(model.meta.wcs)
                wcs_map = flags.read_map(self.flags_dir, self.path)
                if wcs_map is not None:
                    from campfire_pipeline.imaging.align import tiemap
                    wcs = tiemap.corrected_wcs(
                        wcs, tiemap.wcsinfo_of(model), wcs_map, self.shape)
            box = wcs.bounding_box
            self._range = (None if box is None else
                           tuple((float(lo), float(hi)) for lo, hi in box))
            self._wcs = wcs
        return self._wcs

    def pixel_to_world(self, x, y):
        return self._load_wcs()(x, y, with_bounding_box=False)

    def load(self):
        from jwst.datamodels.dqflags import pixel as pixel_flags
        from stcal.resample.utils import build_mask
        from stdatamodels.jwst.datamodels import ImageModel

        from campfire_pipeline.imaging import flags
        from campfire_pipeline.imaging.exposure import ChipArrays

        self._load_wcs()
        with ImageModel(self.path) as model:
            sci = np.array(model.data, dtype=np.float32)
            dq = flags.fused_dq(
                self.path, model.dq, self.flags_dir,
                planes=(flags.PLANES if self.flag_planes is None
                        else self.flag_planes))
            var_rnoise = np.array(model.var_rnoise, dtype=np.float32)
            var_poisson = np.array(model.var_poisson, dtype=np.float32)
            var_flat = np.array(model.var_flat, dtype=np.float32)
        good = build_mask(np.asarray(dq), self.good_bits,
                          flag_name_map=pixel_flags).astype(bool)
        good &= np.isfinite(sci)
        if self._range is not None:
            (x0, x1), (y0, y1) = self._range
            y, x = np.indices(sci.shape)
            good &= (x >= x0) & (x <= x1) & (y >= y0) & (y <= y1)
        return ChipArrays(sci=sci, var_rnoise=var_rnoise,
                          var_poisson=var_poisson, var_flat=var_flat,
                          good=good)

    def provenance(self):
        return {'file': os.path.basename(self.path), 'detector': self.detector,
                'filter': self.filter, 'exposure': self.exposure_id,
                'visit': self.visit, 'program': self.program,
                'xposure': float(self.xposure),
                'mjd_mid': (float(self.mid_mjd) if self.mid_mjd is not None
                            else np.nan)}


def open_chip(path, flags_dir=None, good_bits='~DO_NOT_USE'):
    """The :class:`JwstChip` of a canonical file (headers only; the arrays and
    the WCS are read when asked for)."""
    with fits.open(path, memmap=False) as hdul:
        p = hdul[0].header
        s = hdul['SCI'].header
        root = os.path.basename(path).removesuffix('.fits')
        exptime = float(p['EFFEXPTM'])
        xposure = s.get('XPOSURE')
        mid = p.get('EXPMID')
        return JwstChip(
            path=str(path), key=root,
            filter=str(p.get('FILTER', '')).lower(),
            detector=str(p.get('DETECTOR', '')).lower(),
            exptime=exptime,
            xposure=float(exptime if xposure is None else xposure),
            shape=(int(s['NAXIS2']), int(s['NAXIS1'])),
            pixel_area_arcsec2=float(s['PIXAR_A2']),
            exposure_id=root,
            instrument=str(p.get('INSTRUME', '')).lower(),
            mid_mjd=None if mid is None else float(mid),
            program=str(p.get('PROGRAM', '')),
            visit=str(p.get('VISIT_ID', '')),
            flags_dir=flags_dir, good_bits=good_bits)
