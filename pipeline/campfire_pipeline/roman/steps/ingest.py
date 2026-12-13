"""ingest: a Level 2 exposure (``*_cal.asdf``) becomes the canonical FITS file.

The reduction starts from the Science Operations Center's Level 2 product:
ramps fitted, dark, linearity and flat applied, a WCS assigned and (when
``romancal``'s tweakreg ran) tied to Gaia. This step changes its container and
its units and nothing else, so that everything after it works on one file
layout (``roman/exposure.py``):

* **Units.** Level 2 pixels are DN/s; the file carries the conversion to
  MJy/sr (``meta.photometry.conversion_megajanskys``). It is applied here, to
  the image, the error and the variances, and recorded as ``PHOTMJSR``.
  Surface brightness is what the drizzle expects, and what makes the
  alignment's source magnitudes AB.
* **Variances.** ``romancal`` 0.22 and later write ``err`` and ``var_poisson``
  only (``var_rnoise`` and ``var_flat`` became optional in the schema). The
  read-noise variance, which weights the drizzle, is then ``err**2 -
  var_poisson``. Both are stored as 16-bit floats, so the difference is noisy
  where it is small; values under half the detector's median are set to that
  median rather than left to give a pixel an arbitrarily large weight.
* **Data quality.** Remapped bit by bit to the JWST convention
  (``roman/constants.py``); pixels with a non-finite value are set to zero and
  flagged ``DO_NOT_USE``.
* **WCS.** The Level 2 gwcs, unchanged, plus its TAN-SIP approximation and
  ``S_REGION`` in the ``SCI`` header.
* **Identity.** The Level 2 file's name, ``meta.file_date`` and size
  (``L2FILE``, ``L2DATE``, ``L2SIZE``), the identity ``roman/disk_index.py``
  reads. When MAST reprocesses a file and the download replaces it, the
  process phase finds the canonical's identity no longer matching and
  ingests it again (``roman/orchestrate.py``).

The Level 2 file under ``raw/`` is only read. Its reference-pixel arrays
(``border_ref_pix_*``, ``amp33``) are not carried over: the ``bkg`` step
measures the readout pattern from the sky pixels themselves.

Nothing here needs ``romancal`` or ``roman_datamodels``: the file is read as
a plain ASDF tree (:func:`_open_l2`).
"""

import os
from datetime import datetime, timezone

import numpy as np

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import log
from campfire_pipeline.roman import constants
from campfire_pipeline.roman.disk_index import _iso
from campfire_pipeline.roman.exposure import canonical_hdul, canonical_name

_ARCSEC2_PER_SR = (180.0 / np.pi * 3600.0) ** 2


def _open_l2(path):
    """Open a Level 2 file as a plain tree. The file is tagged with the
    ``roman_datamodels`` schemas; without that package ``asdf`` hands back the
    same content as dictionaries and arrays (and says so, once per tag),
    which is all this step reads. The WCS and the times need ``gwcs`` and
    ``asdf-astropy``, which the JWST pipeline already brings."""
    import warnings

    import asdf
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', asdf.exceptions.AsdfWarning)
        return asdf.open(path, memmap=False, lazy_load=True)


def _get(node, *keys, default=None):
    """``node[k1][k2]...`` or *default* when a key is missing or the value is
    one of the datamodel's placeholders."""
    for key in keys:
        try:
            node = node[key]
        except (KeyError, TypeError, IndexError):
            return default
    if node is None or (isinstance(node, str) and node in ('?', '')):
        return default
    return node


def _mjd(value):
    try:
        return float(value.mjd)
    except AttributeError:
        return None


def _isot(value):
    try:
        return str(value.isot)
    except AttributeError:
        return None


def split_variance(err, var_poisson):
    """Read-noise variance from the total error and the Poisson variance (the
    module docstring's second point). Returns ``(var_rnoise, floor)``."""
    with np.errstate(invalid='ignore', over='ignore'):
        diff = err.astype(np.float32) ** 2 - var_poisson.astype(np.float32)
    usable = np.isfinite(diff) & (diff > 0)
    if not usable.any():
        raise ValueError('err**2 - var_poisson is nowhere positive')
    level = float(np.median(diff[usable]))
    low = ~np.isfinite(diff) | (diff < 0.5 * level)
    return np.where(low, np.float32(level), diff).astype(np.float32), level


def convert(l2_path, out_path, reduction_version='unknown'):
    """Write the canonical file of one Level 2 file. Returns a short summary
    string (the ``CFP_ING`` stamp)."""
    from campfire_pipeline.common.io import atomic_save
    hdul, summary = build(l2_path, reduction_version)
    atomic_save(hdul, out_path)
    return summary


def build(l2_path, reduction_version='unknown'):
    """The canonical file of one Level 2 file, in memory: ``(HDUList,
    summary)``, the summary being the ``CFP_ING`` stamp."""
    with _open_l2(l2_path) as af:
        tree = af['roman']
        meta = tree['meta']

        conv = _get(meta, 'photometry', 'conversion_megajanskys')
        pixar_sr = _get(meta, 'photometry', 'pixel_area')
        if conv is None or pixar_sr is None:
            raise ValueError(
                f'{os.path.basename(l2_path)}: no photometric conversion '
                f'(meta.photometry); the photom step has not run on it')
        conv, pixar_sr = float(conv), float(pixar_sr)

        data = np.asarray(tree['data'], dtype=np.float32)
        err = np.asarray(tree['err'], dtype=np.float32)
        var_poisson = np.asarray(tree['var_poisson'], dtype=np.float32)
        if 'var_rnoise' in tree:
            var_rnoise = np.asarray(tree['var_rnoise'], dtype=np.float32)
            how = 'l2'
        else:
            var_rnoise, _ = split_variance(err, var_poisson)
            how = 'derived'
        var_flat = (np.asarray(tree['var_flat'], dtype=np.float32)
                    if 'var_flat' in tree else None)
        dq = constants.to_jwst_dq(np.asarray(tree['dq']))
        wcs = meta['wcs']
        if wcs is None:
            raise ValueError(f'{os.path.basename(l2_path)}: no WCS')

        bad = ~np.isfinite(data) | ~np.isfinite(err)
        dq[bad] |= np.uint32(constants.JWST_DQ['DO_NOT_USE'])
        sci = np.where(bad, np.float32(0), data * np.float32(conv))
        err = np.where(bad, np.float32(0), err * np.float32(conv))
        c2 = np.float32(conv * conv)
        var_poisson = np.where(np.isfinite(var_poisson), var_poisson * c2, 0)
        var_rnoise = var_rnoise * c2
        if var_flat is not None:
            var_flat = np.where(np.isfinite(var_flat), var_flat * c2, 0)

        exp = meta['exposure']
        obs = meta['observation']
        start, mid, end = (_get(exp, k) for k in
                           ('start_time', 'mid_time', 'end_time'))
        if mid is None and start is not None and end is not None:
            # the data model of some Level 2 files has no mid_time
            try:
                mid = start + (end - start) / 2
            except TypeError:
                mid = None
        exptime = float(_get(exp, 'exposure_time', default=np.nan))
        xposure = float(_get(exp, 'effective_exposure_time', default=exptime))
        detector = str(_get(meta, 'instrument', 'detector', default='')).upper()
        element = str(_get(meta, 'instrument', 'optical_element',
                           default='')).upper()
        wi = meta['wcsinfo']
        now = datetime.now(timezone.utc).isoformat()

        primary = [
            ('TELESCOP', 'ROMAN', 'telescope'),
            ('INSTRUME', 'WFI', 'instrument'),
            ('DETECTOR', detector, 'detector (sensor chip assembly)'),
            ('FILTER', element, 'optical element'),
            ('EXP_TYPE', str(_get(exp, 'type', default='WFI_IMAGE')),
             'exposure type'),
            ('PROGRAM', str(_get(obs, 'program', default='')), 'program'),
            ('VISIT_ID', str(_get(obs, 'visit_id', default='')), 'visit'),
            ('EXPOSURE', int(_get(obs, 'exposure', default=0)),
             'exposure number within the visit'),
            ('FILENAME', canonical_name(l2_path), 'name of this file'),
            ('L2FILE', os.path.basename(l2_path), 'Level 2 file'),
            ('L2DATE', _iso(_get(meta, 'file_date', default='')),
             'file_date of the Level 2 file (UTC)'),
            ('L2SIZE', int(os.stat(l2_path).st_size),
             '[bytes] size of the Level 2 file'),
            ('CAL_VER', str(_get(meta, 'calibration_software_version',
                                 default='')), 'romancal version of the L2'),
            ('CRDS_CTX', str(_get(meta, 'ref_file', 'crds', 'context',
                                  default='')), 'CRDS context of the L2'),
            ('DATE-OBS', (_isot(start) or '')[:10], 'UTC date of the start'),
            ('TIME-OBS', (_isot(start) or '')[11:], 'UTC time of the start'),
            ('EXPSTART', _mjd(start), '[d] MJD start of the exposure'),
            ('EXPMID', _mjd(mid), '[d] MJD middle of the exposure'),
            ('EXPEND', _mjd(end), '[d] MJD end of the exposure'),
            ('EFFEXPTM', exptime, '[s] exposure time'),
            ('XPOSURE', xposure, '[s] effective exposure time'),
            ('NRESULT', int(_get(exp, 'nresultants', default=0)),
             'resultants in the ramp'),
            ('MA_TABLE', str(_get(exp, 'ma_table_number', default='')),
             'multi-accumulation table'),
            ('TWEAKREG', str(_get(meta, 'cal_step', 'tweakreg',
                                  default='')), 'L2 tweakreg status'),
            ('VARRSRC', how, 'VAR_RNOISE: from the L2, or err^2 - var_poisson'),
            ('CMPFRTIM', now, 'UTC date/time of CAMPFIRE reduction (ISO 8601)'),
            ('CMPFRVER', reduction_version,
             'CAMPFIRE git commit (or pinned version)'),
        ]
        primary = [(k, v, c) for k, v, c in primary if v is not None]
        sci_cards = [
            ('BUNIT', 'MJy/sr', 'physical units of the array values'),
            ('PHOTMJSR', conv, '[MJy/sr per DN/s] conversion applied'),
            ('PIXAR_SR', pixar_sr, '[sr] nominal pixel area'),
            ('PIXAR_A2', pixar_sr * _ARCSEC2_PER_SR,
             '[arcsec^2] nominal pixel area'),
            ('V2_REF', float(wi['v2_ref']), '[arcsec] V2 of the reference point'),
            ('V3_REF', float(wi['v3_ref']), '[arcsec] V3 of the reference point'),
            ('ROLL_REF', float(wi['roll_ref']),
             '[deg] V3 position angle at the reference point'),
            ('RA_REF', float(wi['ra_ref']), '[deg] RA of the reference point'),
            ('DEC_REF', float(wi['dec_ref']), '[deg] Dec of the reference point'),
            ('V3I_YANG', float(_get(wi, 'v3yangle', default=-60.0)),
             '[deg] angle from V3 to the ideal y axis'),
            ('VPARITY', int(_get(wi, 'vparity', default=-1)),
             'relative sense of rotation between ideal xy and V2V3'),
            ('VA_SCALE', float(_get(meta, 'velocity_aberration',
                                    'scale_factor', default=1.0)),
             'velocity aberration scale factor'),
        ]
        hdul = canonical_hdul(sci=sci, err=err, dq=dq,
                              var_poisson=var_poisson, var_rnoise=var_rnoise,
                              var_flat=var_flat, wcs=wcs,
                              primary_cards=primary, sci_cards=sci_cards)
    return hdul, f'photmjsr={conv:.5g} var_rnoise={how}'


def ingest_step(l2_file, field, step_config, overwrite=False, status=None,
                reduction_version='unknown'):
    """Ingest one Level 2 file into the field's canonical tree."""
    out_path = field.exposure_path(l2_file)     # the shared exposure tree
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    rootname = os.path.basename(out_path).removesuffix('.fits')
    if not overwrite and os.path.exists(out_path) and (
            status.has(out_path, 'CFP_ING') if status is not None
            else cfp.has_step(out_path, 'CFP_ING', keyset=cfp.ROMANWFI)):
        log(f'Skipping ingest on {rootname}: CFP_ING already set')
        return out_path

    log(f'Ingesting {os.path.basename(l2_file)}')
    from campfire_pipeline.common.io import atomic_save
    hdul, summary = build(l2_file, reduction_version=reduction_version)
    for key, value in cfp.format(keyset=cfp.ROMANWFI, CFP_ING=summary).items():
        hdul[0].header[key] = value
    atomic_save(hdul, out_path)
    log(f'ingest done ({summary}): {rootname}')
    return out_path
