"""The canonical Roman WFI exposure file, and the two ways the pipeline reads it.

One file per detector per exposure, written by ``ingest`` from a Level 2
``*_cal.asdf`` and mutated in place by the process phase, as for the other
instruments. It is a plain FITS file with the layout of a JWST ``cal`` file,
so that code which reads headers and extensions by name works on it as is
(step stamps, ``S_REGION`` footprints, the FITS WCS, ``SRCMASK``, ``CFMASK``,
the combine flag files, ``ALGNCAT``):

====================  =====================================================
``PRIMARY``           identity (``TELESCOP = ROMAN``, ``INSTRUME``,
                      ``DETECTOR``, ``FILTER``), times, ``XPOSURE``, the
                      ``CFP_*`` stamps, and ``CFINSTR = romanwfi``, which is
                      what sends shared code here (``imaging/exposure.py``)
``SCI``               MJy/sr, float32. Header: ``BUNIT``, ``PHOTMJSR`` (the
                      Level 2 DN/s -> MJy/sr factor that was applied),
                      ``PIXAR_SR`` / ``PIXAR_A2``, ``S_REGION``, the pointing
                      (``V2_REF``, ``V3_REF``, ``ROLL_REF``, ...) and a
                      TAN-SIP approximation of the WCS
``ERR``               MJy/sr, float32
``DQ``                uint32, in the JWST bit convention (``constants.py``)
``VAR_POISSON``       (MJy/sr)^2; after ``bkg``, what is above the background
``VAR_RNOISE``        (MJy/sr)^2; after ``bkg``, the background-limited
                      variance (read noise and sky), which weights the
                      drizzle
``VAR_FLAT``          only if the Level 2 file had one (zero otherwise)
``GWCS``              the WCS itself: a gwcs object as ASDF bytes
====================  =====================================================

The gwcs is the Level 2 one (detector -> V2V3 -> velocity aberration -> the
tangent-plane correction of ``romancal``'s tweakreg -> sky), so ``tweakwcs``
corrects it the way it corrects a JWST WCS. It is stored as ASDF in an image
extension, the technique ``imaging/align/apply.py`` uses for ``ALGN_BAK``, and
reading it needs ``gwcs`` and ``asdf`` only, not ``roman_datamodels``.

JWST's datamodel cannot hold this file: ``ImageModel`` validates ``INSTRUME``,
``DETECTOR`` and ``FILTER`` against JWST's lists and drops ``WFI``, ``WFI01``
and ``F087`` on read and on save. So this module provides the two readers the
shared code asks ``imaging/exposure.py`` for:

* :class:`Model`, with the part of the ``ImageModel`` interface the align,
  mask and preview code uses: the arrays, ``meta.wcs`` (read and write),
  ``meta.wcsinfo.instance``, ``save``, ``close``, ``extra_fits``. With
  :func:`update_fits_wcsinfo` it lets ``imaging/align`` solve and write a
  Roman exposure exactly as it does a NIRCam one.
* :class:`RomanDetector` (``open_detector``), the read-only
  :class:`~campfire_pipeline.imaging.exposure.Detector` the drizzle and the
  outlier pass read.
"""

import io
import os
import re
import warnings
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Optional

import numpy as np
from astropy.io import fits

from campfire_pipeline.roman.constants import INSTRUMENT

GWCS_EXTNAME = 'GWCS'
_ARRAYS = {'data': 'SCI', 'err': 'ERR', 'dq': 'DQ',
           'var_poisson': 'VAR_POISSON', 'var_rnoise': 'VAR_RNOISE',
           'var_flat': 'VAR_FLAT'}
_CORE = set(_ARRAYS.values()) | {GWCS_EXTNAME, 'PRIMARY'}
_ARCSEC2_PER_SR = (180.0 / np.pi * 3600.0) ** 2

# Cards of the SCI header that a new WCS replaces.
_WCS_CARD_RE = re.compile(
    r'^(?:WCSAXES|RADESYS|EQUINOX|LONPOLE|LATPOLE|MJDREF|DATEREF'
    r'|C(?:TYPE|UNIT|RPIX|RVAL|DELT|ROTA)\d+|CD\d+_\d+|PC\d+_\d+'
    r'|[AB]P?_ORDER|[AB]P?_DMAX|[AB]P?_\d+_\d+|SIPMXERR|SIPIVERR)$')


# --- names ------------------------------------------------------------------

_L2_RE = re.compile(
    r'^(?P<exposure>r(?P<program>\d{5})\d{2}\d{3}\d{3}\d{3}\d{3}_\d{4})'
    r'_(?P<detector>wfi\d{2})_(?P<filter>[a-z0-9]+)_cal\.asdf$')


def parse_l2_name(name):
    """``{'exposure', 'program', 'detector', 'filter'}`` of a Level 2 file
    name (``r<program><plan><pass><segment><observation><visit>_<exposure>``
    ``_wfi<NN>_<filter>_cal.asdf``), or ``None``."""
    m = _L2_RE.match(os.path.basename(name).lower())
    return m.groupdict() if m else None


def canonical_name(l2_name):
    """Canonical file name of a Level 2 file: ``<exposure>_<detector>.fits``.

    The exposure token (everything before the detector) is the same for the
    eighteen detectors of an exposure, and its first ``_``-separated part is
    the visit: the two things ``imaging/association.py`` reads from a name.
    """
    parts = parse_l2_name(l2_name)
    if parts is None:
        raise ValueError(f'not a Roman WFI Level 2 file name: {l2_name}')
    return f"{parts['exposure']}_{parts['detector']}.fits"


# --- gwcs <-> bytes ---------------------------------------------------------

def gwcs_to_hdu(wcs, name=GWCS_EXTNAME):
    import asdf
    buf = io.BytesIO()
    asdf.AsdfFile({'wcs': wcs}).write_to(buf)
    return fits.ImageHDU(
        data=np.frombuffer(buf.getvalue(), dtype=np.uint8).copy(), name=name)


def gwcs_from_hdu(hdu):
    import asdf
    with asdf.open(io.BytesIO(np.asarray(hdu.data).tobytes()),
                   lazy_load=False) as af:
        return af['wcs']


def read_wcs(path):
    """The gwcs of a canonical file."""
    with fits.open(path, memmap=False) as hdul:
        return gwcs_from_hdu(hdul[GWCS_EXTNAME])


# --- FITS WCS keywords from the gwcs ----------------------------------------

def s_region_of(wcs, shape):
    """``POLYGON ICRS ...`` of the detector's four corners under *wcs*."""
    ny, nx = shape
    x = np.array([-0.5, nx - 0.5, nx - 0.5, -0.5])
    y = np.array([-0.5, -0.5, ny - 0.5, ny - 0.5])
    ra, dec = wcs(x, y, with_bounding_box=False)
    return 'POLYGON ICRS ' + ' '.join(
        f'{a:.9f} {d:.9f}' for a, d in zip(ra, dec))


def fits_wcs_cards(wcs, shape, max_pix_error=0.02):
    """Header of a TAN-SIP approximation of *wcs* over the detector.

    What DS9 and ``astropy.wcs`` read, and what footprint selection
    (``imaging/geometry.py``), sky-region masks and the manifest's WCS digest
    use. The drizzle, the outlier pass and align use the gwcs itself.
    """
    ny, nx = shape
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        return wcs.to_fits_sip(
            bounding_box=((-0.5, nx - 0.5), (-0.5, ny - 0.5)),
            max_pix_error=max_pix_error, max_inv_pix_error=max_pix_error,
            npoints=24)


def set_fits_wcs(sci_header, wcs, shape):
    """Replace the WCS cards and ``S_REGION`` of *sci_header* from *wcs*."""
    for key in [k for k in sci_header if _WCS_CARD_RE.match(k)]:
        del sci_header[key]
    cards = fits_wcs_cards(wcs, shape)
    for card in cards.cards:
        if card.keyword in ('NAXIS', 'NAXIS1', 'NAXIS2', ''):
            continue
        sci_header[card.keyword] = (card.value, card.comment)
    # no comment: the value is a long string (CONTINUE cards)
    sci_header['S_REGION'] = s_region_of(wcs, shape)


def update_fits_wcsinfo(model):
    """Bring a :class:`Model`'s FITS WCS keywords and ``S_REGION`` in line
    with its gwcs: the Roman counterpart of
    ``jwst.assign_wcs.util.update_fits_wcsinfo``, called by align after it
    sets ``model.meta.wcs``."""
    set_fits_wcs(model.sci_header, model.meta.wcs, model.shape)
    model.meta.wcsinfo.s_region = model.sci_header['S_REGION']


# --- writing a canonical file ----------------------------------------------

def canonical_hdul(*, sci, err, dq, var_poisson, var_rnoise, wcs,
                   primary_cards, sci_cards, var_flat=None):
    """A canonical file in memory (``ingest``). ``*_cards`` are lists of
    ``(keyword, value, comment)``."""
    primary = fits.PrimaryHDU()
    for key, value, comment in primary_cards:
        primary.header[key] = (value, comment)
    primary.header['CFINSTR'] = (INSTRUMENT, 'CAMPFIRE instrument token')

    sci_hdu = fits.ImageHDU(np.asarray(sci, dtype=np.float32), name='SCI')
    for key, value, comment in sci_cards:
        sci_hdu.header[key] = (value, comment)
    set_fits_wcs(sci_hdu.header, wcs, sci_hdu.data.shape)

    hdus = [primary, sci_hdu,
            fits.ImageHDU(np.asarray(err, dtype=np.float32), name='ERR'),
            fits.ImageHDU(np.asarray(dq, dtype=np.uint32), name='DQ'),
            fits.ImageHDU(np.asarray(var_poisson, dtype=np.float32),
                          name='VAR_POISSON'),
            fits.ImageHDU(np.asarray(var_rnoise, dtype=np.float32),
                          name='VAR_RNOISE')]
    if var_flat is not None:
        hdus.append(fits.ImageHDU(np.asarray(var_flat, dtype=np.float32),
                                  name='VAR_FLAT'))
    for hdu in hdus[2:]:
        hdu.header['BUNIT'] = ('' if hdu.name == 'DQ' else
                               'MJy/sr' if hdu.name == 'ERR' else '(MJy/sr)^2')
    hdus.append(gwcs_to_hdu(wcs))
    return fits.HDUList(hdus)


def write_canonical(path, **kwargs):
    """Write a canonical file (:func:`canonical_hdul`). Atomic: a
    ``.tmp.fits`` first."""
    base, ext = os.path.splitext(path)
    tmp = f'{base}.tmp{ext}'
    try:
        canonical_hdul(**kwargs).writeto(tmp, overwrite=True)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


# --- the datamodel stand-in --------------------------------------------------

class _ExtraFits:
    """What ``steps/apply_masks._drop_from_model`` edits on a JWST model:
    one attribute per non-schema extension (delete it to drop the extension)
    and ``PRIMARY.header``, a list of ``[keyword, value, comment]`` (leave a
    card out to drop it)."""

    def __init__(self, names, primary):
        for name in names:
            setattr(self, name, True)
        self.PRIMARY = SimpleNamespace(
            header=[[c.keyword, c.value, c.comment] for c in primary.cards
                    if c.keyword])


class _Meta:
    def __init__(self, model):
        self._model = model

    @property
    def wcs(self):
        return self._model._get_wcs()

    @wcs.setter
    def wcs(self, value):
        self._model._wcs = value
        self._model._wcs_changed = True


class Model:
    """A canonical Roman exposure, with the interface of a JWST ``ImageModel``
    as far as the shared code uses one.

    Arrays are read on first use and written back by :meth:`save` whether or
    not they changed; an extension this class does not know (``SRCMASK``,
    ``CFMASK``, ``ALGN_BAK``, ``ALGNCAT``, ...) is carried through. ``save``
    writes to the path it is given, so ``common.io.atomic_save`` stages and
    renames as it does for a datamodel.
    """

    #: ``save`` takes the stamps and extra extensions, so ``atomic_save``
    #: writes the file once (``common.io.atomic_save``).
    SAVE_TAKES_UPDATES = True
    #: Extensions the class writes itself; any other is carried through. An
    #: instrument that keeps its WCS elsewhere (``hst/exposure.py``) names
    #: its own and overrides :meth:`_get_wcs` and :meth:`_wcs_hdus`.
    CORE = _CORE

    def __init__(self, path, hdul=None):
        """The canonical exposure at *path*: read from it, or, with *hdul*,
        one made in memory (``ingest``) that will be written there."""
        self.path = str(path)
        self._hdul = hdul if hdul is not None else fits.open(self.path,
                                                              memmap=False)
        self.primary = self._hdul[0].header.copy()
        self.sci_header = self._hdul['SCI'].header.copy()
        self.shape = (int(self.sci_header['NAXIS2']),
                      int(self.sci_header['NAXIS1']))
        self._cache = {}
        self._wcs = None
        self._wcs_changed = False
        # in file order, once each: an extension name may repeat
        extra = list(dict.fromkeys(
            h.name for h in self._hdul[1:] if h.name not in self.CORE))
        self._extra_names = extra
        self.extra_fits = _ExtraFits(extra, self.primary)
        self._primary_keys = {c[0] for c in self.extra_fits.PRIMARY.header}

        p, s = self.primary, self.sci_header
        meta = _Meta(self)
        info = {key: s.get(card) for key, card in (
            ('v2_ref', 'V2_REF'), ('v3_ref', 'V3_REF'),
            ('roll_ref', 'ROLL_REF'), ('ra_ref', 'RA_REF'),
            ('dec_ref', 'DEC_REF'), ('v3yangle', 'V3I_YANG'),
            ('vparity', 'VPARITY'))}
        meta.wcsinfo = SimpleNamespace(instance=info,
                                       s_region=s.get('S_REGION'), **info)
        meta.instrument = SimpleNamespace(
            name=p.get('INSTRUME'), detector=p.get('DETECTOR'),
            filter=p.get('FILTER'))
        meta.exposure = SimpleNamespace(
            exposure_time=p.get('EFFEXPTM', p.get('XPOSURE')),
            effective_exposure_time=p.get('XPOSURE'))
        pixar_sr = s.get('PIXAR_SR')
        meta.photometry = SimpleNamespace(
            conversion_megajanskys=s.get('PHOTMJSR'),
            pixelarea_steradians=pixar_sr,
            pixelarea_arcsecsq=s.get('PIXAR_A2'))
        self.meta = meta

    # arrays ------------------------------------------------------------
    def _get(self, attr):
        if attr not in self._cache:
            ext = _ARRAYS[attr]
            if ext in self._hdul:
                # FITS is big-endian; hand out native arrays (the compiled
                # kernels the steps call do not take swapped ones).
                data = self._hdul[ext].data
                self._cache[attr] = np.asarray(
                    data, dtype=data.dtype.newbyteorder('='))
            elif attr == 'var_flat':
                self._cache[attr] = np.zeros(self.shape, dtype=np.float32)
            else:
                raise KeyError(f'{os.path.basename(self.path)} has no {ext}')
        return self._cache[attr]

    def _get_wcs(self):
        if self._wcs is None:
            self._wcs = gwcs_from_hdu(self._hdul[GWCS_EXTNAME])
        return self._wcs

    def _wcs_hdus(self):
        """The extensions that hold the WCS, as :meth:`save` writes them."""
        return [gwcs_to_hdu(self._wcs) if self._wcs_changed
                else self._hdul[GWCS_EXTNAME].copy()]

    def save(self, path, header_updates=None, extra_hdus=None):
        """Write the exposure to *path* in one write: *header_updates* go to
        the primary header, and each of *extra_hdus* replaces the extension of
        its name or is appended."""
        primary = fits.PrimaryHDU(header=self.primary.copy())
        for key, val in (header_updates or {}).items():
            primary.header[key] = val
        kept = {c[0] for c in self.extra_fits.PRIMARY.header}
        for key in self._primary_keys - kept:
            primary.header.remove(key, ignore_missing=True)

        hdus = [primary]
        for attr, ext in _ARRAYS.items():
            if ext not in self._hdul and attr not in self._cache:
                continue
            if (attr == 'var_flat' and ext not in self._hdul
                    and not np.any(self._cache[attr])):
                continue
            header = (self.sci_header if ext == 'SCI'
                      else self._hdul[ext].header if ext in self._hdul
                      else fits.Header({'BUNIT': '(MJy/sr)^2'}))
            dtype = np.uint32 if attr == 'dq' else np.float32
            hdu = fits.ImageHDU(np.asarray(self._get(attr), dtype=dtype),
                                header=header.copy(), name=ext)
            hdus.append(hdu)
        hdus.extend(self._wcs_hdus())
        replaced = {h.name for h in extra_hdus or ()}
        for hdu in self._hdul[1:]:
            if (hdu.name in self._extra_names
                    and hasattr(self.extra_fits, hdu.name)
                    and hdu.name not in replaced):
                hdus.append(hdu.copy())
        hdus.extend(extra_hdus or ())
        fits.HDUList(hdus).writeto(path, overwrite=True)

    def close(self):
        self._hdul.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _array_property(attr):
    def get(self):
        return self._get(attr)

    def put(self, value):
        self._cache[attr] = value
    return property(get, put)


for _attr in _ARRAYS:
    setattr(Model, _attr, _array_property(_attr))


# --- the chip: what the drizzle and the outlier pass read ---------------------

def good_pixels(dq, good_bits='~DO_NOT_USE'):
    """True where a pixel may be used: ``good_bits`` in the notation of
    ``[<instrument>.resample].good_bits`` (JWST flag names, ``~`` to name the
    flags that make a pixel bad), on a JWST-convention ``dq``."""
    from astropy.nddata.bitmask import bitfield_to_boolean_mask

    from campfire_pipeline.roman.constants import JWST_DQ
    return bitfield_to_boolean_mask(
        np.asarray(dq, dtype=np.uint32), ignore_flags=good_bits,
        good_mask_value=True, dtype=bool,
        flag_name_map=_flag_map(JWST_DQ))


def _flag_map(names):
    from astropy.nddata.bitmask import extend_bit_flag_map
    return extend_bit_flag_map('CampfireRomanDQ', **names)


@dataclass
class RomanDetector:
    """One detector of one exposure, read-only
    (:class:`~campfire_pipeline.imaging.exposure.Detector`)."""

    path: str
    key: str
    filter: str
    detector: str
    exptime: float
    xposure: float
    shape: tuple
    pixel_area_arcsec2: float
    exposure_id: str
    instrument: str = INSTRUMENT
    mid_mjd: Optional[float] = None
    program: str = ''
    visit: str = ''
    flags_dir: Optional[str] = None
    good_bits: str = '~DO_NOT_USE'
    #: The step planes of the flag file that are applied on read (default:
    #: all). The outlier pass reads a chip without its own earlier outlier
    #: flags, so that what it finds does not depend on what it found before.
    flag_planes: Optional[tuple] = None
    header: dict = field(default_factory=dict, repr=False)
    _wcs: object = field(default=None, repr=False)

    def _load_wcs(self):
        if self._wcs is None:
            with fits.open(self.path, memmap=False) as hdul:
                wcs = gwcs_from_hdu(hdul[GWCS_EXTNAME])
                sci = hdul['SCI'].header
                wcsinfo = {'v2_ref': sci['V2_REF'], 'v3_ref': sci['V3_REF'],
                           'roll_ref': sci['ROLL_REF']}
            if self.flags_dir is not None:
                # A correction the combine carries beside the exposure (the
                # reference-catalog build): applied on read, as for JWST.
                from campfire_pipeline.imaging import flags
                wcs_map = flags.read_map(self.flags_dir, self.path)
                if wcs_map is not None:
                    from campfire_pipeline.imaging.align import tiemap
                    wcs = tiemap.corrected_wcs(wcs, wcsinfo, wcs_map,
                                               self.shape)
            self._wcs = wcs
        return self._wcs

    def pixel_to_world(self, x, y):
        return self._load_wcs()(x, y, with_bounding_box=False)

    def load(self):
        from campfire_pipeline.imaging.exposure import DetectorArrays

        with fits.open(self.path, memmap=False) as hdul:
            sci = np.asarray(hdul['SCI'].data, dtype=np.float32)
            dq = np.asarray(hdul['DQ'].data, dtype=np.uint32)
            var_rnoise = np.asarray(hdul['VAR_RNOISE'].data, dtype=np.float32)
            var_poisson = np.asarray(hdul['VAR_POISSON'].data,
                                     dtype=np.float32)
            var_flat = (np.asarray(hdul['VAR_FLAT'].data, dtype=np.float32)
                        if 'VAR_FLAT' in hdul
                        else np.zeros(sci.shape, dtype=np.float32))
        if self.flags_dir is not None:
            from campfire_pipeline.imaging import flags
            dq = flags.fused_dq(
                self.path, dq, self.flags_dir,
                planes=(flags.PLANES if self.flag_planes is None
                        else self.flag_planes))
        good = good_pixels(dq, self.good_bits) & np.isfinite(sci)
        return DetectorArrays(sci=sci, var_rnoise=var_rnoise,
                          var_poisson=var_poisson, var_flat=var_flat,
                          good=good)

    def provenance(self):
        return {'file': os.path.basename(self.path), 'detector': self.detector,
                'filter': self.filter, 'exposure': self.exposure_id,
                'visit': self.visit, 'program': self.program,
                'xposure': float(self.xposure),
                'mjd_mid': (float(self.mid_mjd) if self.mid_mjd is not None
                            else np.nan),
                'cfp_algn': str(self.header.get('CFP_ALGN', ''))}

    @staticmethod
    def mosaic_header(chips):
        """Cards a mosaic takes from its inputs: identity as the archive
        names it, the span of the exposures, the photometric conversion."""
        first = chips[0].header
        mids = [c.mid_mjd for c in chips if c.mid_mjd is not None]
        starts = [c.header.get('EXPSTART') for c in chips
                  if c.header.get('EXPSTART') is not None]
        ends = [c.header.get('EXPEND') for c in chips
                if c.header.get('EXPEND') is not None]
        primary = [
            ('TELESCOP', 'ROMAN', 'telescope'),
            ('INSTRUME', 'WFI', 'instrument'),
            ('FILTER', str(first.get('FILTER', chips[0].filter)).upper(),
             'optical element'),
        ]
        if starts and ends:
            primary += [('EXPSTART', float(min(starts)),
                         '[d] MJD start of the first exposure'),
                        ('EXPEND', float(max(ends)),
                         '[d] MJD end of the last exposure')]
        if mids:
            primary.append(('EXPMID', float(np.mean(mids)),
                            '[d] mean MJD mid-time of the exposures'))
        calver = sorted({str(c.header.get('CAL_VER', '')) for c in chips} - {''})
        if calver:
            primary.append(('CAL_VER', ','.join(calver),
                            'romancal version(s) of the Level 2 inputs'))
        # the FITS WCS time cards a JWST mosaic's SCI carries, so the split
        # science file alone dates the mosaic (proper motions, epochs)
        sci = []
        if starts and ends:
            sci += [('MJD-BEG', float(min(starts)),
                     '[d] MJD start of the first exposure'),
                    ('MJD-END', float(max(ends)),
                     '[d] MJD end of the last exposure')]
        if mids:
            sci.append(('MJD-AVG', float(np.mean(mids)),
                        '[d] mean MJD mid-time of the exposures'))
        return primary, sci


def _mid_mjd(header):
    """The exposure's mid-time (MJD): ``EXPMID``, or halfway between
    ``EXPSTART`` and ``EXPEND`` for an exposure ingested from a Level 2 file
    without a ``mid_time``."""
    mid = header.get('EXPMID')
    if mid is not None:
        return float(mid)
    start, end = header.get('EXPSTART'), header.get('EXPEND')
    if start is None or end is None:
        return None
    return (float(start) + float(end)) / 2


def open_detector(path, flags_dir=None, good_bits='~DO_NOT_USE'):
    """The :class:`RomanDetector` of a canonical file (headers only; the arrays
    and the WCS are read when asked for)."""
    with fits.open(path, memmap=False) as hdul:
        p = hdul[0].header
        s = hdul['SCI'].header
        keep = {k: p.get(k) for k in ('FILTER', 'EXPSTART', 'EXPEND', 'EXPMID',
                                      'CAL_VER', 'CFP_ALGN')}
        root = os.path.basename(path).removesuffix('.fits')
        xposure = float(p['XPOSURE'])
        pixar_a2 = s.get('PIXAR_A2')
        if pixar_a2 is None:
            pixar_a2 = float(s['PIXAR_SR']) * _ARCSEC2_PER_SR
        return RomanDetector(
            path=str(path), key=root,
            filter=str(p.get('FILTER', '')).lower(),
            detector=str(p.get('DETECTOR', '')).lower(),
            exptime=xposure, xposure=xposure,
            shape=(int(s['NAXIS2']), int(s['NAXIS1'])),
            pixel_area_arcsec2=float(pixar_a2),
            exposure_id=root.rsplit('_', 1)[0],
            mid_mjd=_mid_mjd(p),
            program=str(p.get('PROGRAM', '')),
            visit=root.split('_')[0],
            flags_dir=flags_dir, good_bits=good_bits, header=keep)
