"""The canonical HST exposure as the drizzle and the outlier pass read it.

A canonical file is one detector of one exposure, written by ``calibrate``
in the shared layout (``hst/steps/calibrate.py`` describes it), so there is
nothing to convert here: :class:`HstDetector` hands out the file's arrays.
What is HST's own is the WCS, an ``astropy.wcs.WCS`` built from the SCI
header with its lookup tables (TAN-SIP, ``WCSDVARR``, ``D2IMARR``).

``CFINSTR`` in the primary header (``acswfc``, ``wfc3ir``) sends shared code
here (``imaging/exposure.py``). :class:`Model` is the exposure opened for a
step to change.
"""

import os
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from astropy.io import fits

from campfire_pipeline.roman import exposure as _plain
from campfire_pipeline.roman.exposure import _mid_mjd, good_pixels

_ARCSEC_TO_RAD = np.pi / (180.0 * 3600.0)


def read_wcs(hdul):
    """The detector's WCS with its full distortion model."""
    from astropy.wcs import WCS

    wcs = WCS(hdul['SCI'].header, hdul)
    if wcs.sip is None:
        raise ValueError(
            f"{os.path.basename(hdul.filename() or '')} has no distortion "
            f"model in its SCI header")
    return wcs


@dataclass
class HstDetector:
    """One detector of one exposure, read-only
    (:class:`~campfire_pipeline.imaging.exposure.Detector`)."""

    path: str
    key: str
    instrument: str
    filter: str
    detector: str
    exptime: float
    xposure: float
    shape: tuple
    pixel_area_arcsec2: float
    exposure_id: str
    photmjsr: float               # MJy/sr per e-/s, this exposure's own
    mid_mjd: Optional[float] = None
    program: str = ''
    visit: str = ''
    flags_dir: Optional[str] = None
    good_bits: str = '~DO_NOT_USE'
    #: The step planes of the flag file applied on read (default: all); the
    #: outlier pass reads a detector without its own earlier flags.
    flag_planes: Optional[tuple] = None
    header: dict = field(default_factory=dict, repr=False)
    _wcs: object = field(default=None, repr=False)

    def _load_wcs(self):
        if self._wcs is None:
            with fits.open(self.path, memmap=False) as hdul:
                self._wcs = read_wcs(hdul)
        return self._wcs

    def pixel_to_world(self, x, y):
        return self._load_wcs().all_pix2world(x, y, 0)

    def load(self):
        from campfire_pipeline.imaging.exposure import DetectorArrays

        with fits.open(self.path, memmap=False) as hdul:
            sci = np.asarray(hdul['SCI'].data, dtype=np.float32)
            dq = np.asarray(hdul['DQ'].data, dtype=np.uint32)
            var_rnoise = np.asarray(hdul['VAR_RNOISE'].data, dtype=np.float32)
            var_poisson = np.asarray(hdul['VAR_POISSON'].data,
                                     dtype=np.float32)
        if self.flags_dir is not None:
            from campfire_pipeline.imaging import flags
            dq = flags.fused_dq(
                self.path, dq, self.flags_dir,
                planes=(flags.PLANES if self.flag_planes is None
                        else self.flag_planes))
        good = good_pixels(dq, self.good_bits) & np.isfinite(sci)
        return DetectorArrays(
            sci=sci, var_rnoise=var_rnoise, var_poisson=var_poisson,
            var_flat=np.zeros(sci.shape, dtype=np.float32), good=good)

    def provenance(self):
        return {'file': os.path.basename(self.path), 'detector': self.detector,
                'filter': self.filter, 'exposure': self.exposure_id,
                'visit': self.visit, 'program': self.program,
                'xposure': float(self.xposure),
                'mjd_mid': (float(self.mid_mjd) if self.mid_mjd is not None
                            else np.nan),
                'photmjsr': float(self.photmjsr),
                'cal_ver': str(self.header.get('CAL_VER', '')),
                'crds_ctx': str(self.header.get('CRDS_CTX', '')),
                'cfp_algn': str(self.header.get('CFP_ALGN', ''))}

    @staticmethod
    def mosaic_header(chips):
        """Cards a mosaic takes from its inputs: identity as the archive
        names it, the span of the exposures, the photometric conversion and
        the calibration. A quantity is counted once per exposure, not once
        per detector."""
        first = {}
        for c in chips:
            first.setdefault(c.exposure_id, c)
        exposures = list(first.values())

        def joined(values):
            return ','.join(sorted({str(v) for v in values if str(v)}))

        def one(key):
            values = sorted({str(c.header.get(key, '')) for c in exposures})
            return values[0] if len(values) == 1 else 'MULTIPLE'

        identity = [('TELESCOP', 'HST', 'telescope'),
                    ('INSTRUME', one('INSTRUME'), 'instrument'),
                    ('DETECTOR', one('DETECTOR'), 'detector'),
                    ('FILTER', one('CFFILT').upper(), 'filter')]
        primary = identity + [
            ('PROPOSID', joined(c.program for c in exposures),
             'HST proposal ID(s) of the inputs'),
            ('CAL_VER', joined(c.header.get('CAL_VER', '') for c in exposures),
             'calibration software version of the inputs'),
            ('CRDS_CTX', joined(c.header.get('CRDS_CTX', '') for c in exposures),
             'CRDS context of the inputs')]
        sci = list(identity)
        t = np.array([c.exptime for c in exposures], dtype=float)
        start = np.array([c.header.get('EXPSTART') or np.nan
                          for c in exposures], dtype=float)
        end = np.array([c.header.get('EXPEND') or np.nan for c in exposures],
                       dtype=float)
        if np.all(np.isfinite(start)) and np.all(np.isfinite(end)):
            beg, fin = float(start.min()), float(end.max())
            mid = float(np.sum(0.5 * (start + end) * t) / np.sum(t))
            primary += [('EXPSTART', beg, '[d] MJD start of the first exposure'),
                        ('EXPMID', mid, '[d] MJD exposure-time-weighted mid-point'),
                        ('EXPEND', fin, '[d] MJD end of the last exposure')]
            sci += [('MJD-BEG', beg, '[d] MJD start of the first exposure'),
                    ('MJD-AVG', mid, '[d] MJD exposure-time-weighted mid-point'),
                    ('MJD-END', fin, '[d] MJD end of the last exposure')]
        # the sensitivity changes with time, so the inputs' factors differ
        # slightly: the exposure-time-weighted mean, and the spread
        factor = np.array([c.photmjsr for c in exposures], dtype=float)
        mean = float(np.sum(factor * t) / np.sum(t))
        sci += [('PHOTMJSR', mean,
                 'MJy/sr producing 1 e-/s per native pixel (mean)'),
                ('PHOTSPRD', float(np.ptp(factor) / mean),
                 'fractional spread of PHOTMJSR over the inputs')]
        return primary, sci


def open_detector(path, flags_dir=None, good_bits='~DO_NOT_USE'):
    """The :class:`HstDetector` of a canonical file (headers only; the arrays
    and the WCS are read when asked for)."""
    from campfire_pipeline.hst.constants import filter_name

    with fits.open(path, memmap=False) as hdul:
        p = hdul[0].header
        s = hdul['SCI'].header
        keep = {k: p.get(k) for k in ('INSTRUME', 'DETECTOR', 'EXPSTART',
                                      'EXPEND', 'CAL_VER', 'CRDS_CTX',
                                      'CFP_ALGN')}
        filt = filter_name(p)
        keep['CFFILT'] = filt
        root = os.path.basename(path).removesuffix('.fits')
        exposure = root.rsplit('_', 1)[0]
        xposure = float(p['XPOSURE'])
        return HstDetector(
            path=str(path), key=root,
            instrument=str(p['CFINSTR']).strip().lower(), filter=filt,
            detector=root.rsplit('_', 1)[-1],
            exptime=xposure, xposure=xposure,
            shape=(int(s['NAXIS2']), int(s['NAXIS1'])),
            pixel_area_arcsec2=float(s['PIXAR_A2']),
            exposure_id=exposure, photmjsr=float(s['PHOTMJSR']),
            mid_mjd=_mid_mjd(p), program=str(p.get('PROPOSID', '') or ''),
            # ipppssoot: the visit is the first six characters
            visit=exposure[:6],
            flags_dir=flags_dir, good_bits=good_bits, header=keep)


def update_fits_wcsinfo(model, **kwargs):
    """Nothing to do: an HST exposure's FITS WCS is its WCS
    (``imaging.exposure.model_io`` hands this out beside :class:`Model`)."""


# --- the open exposure: what a step edits and saves ----------------------------

class Model(_plain.Model):
    """A canonical HST exposure opened for a step to change: the arrays, the
    headers and ``save`` of the shared layout's model
    (``roman/exposure.Model``), with HST's WCS. The lookup tables, ``DQ_HST``
    and ``TIME`` are carried through a save untouched."""

    CORE = _plain._CORE - {_plain.GWCS_EXTNAME}

    def __init__(self, path, hdul=None):
        from campfire_pipeline.hst.constants import filter_name

        super().__init__(path, hdul)
        self.meta.instrument.filter = filter_name(self.primary).upper()

    def _get_wcs(self):
        if self._wcs is None:
            from astropy.wcs import WCS
            self._wcs = WCS(self.sci_header, self._hdul)
        return self._wcs

    def _wcs_hdus(self):
        # the WCS is the SCI header and the carried lookup tables
        if self._wcs_changed:
            raise NotImplementedError(
                'an HST WCS is corrected in the SCI header, not assigned')
        return []
