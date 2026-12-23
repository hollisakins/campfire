"""Source detection on a canonical Roman exposure, once for every field.

The detections are what a field's align phase fits to the catalog
(``roman/align.py``). They depend on the exposure's pixels and on
``[romanwfi.detect]``, never on a field, so they are made once and stored on
the shared exposure, in the ``ALGNCAT`` table the NIRCam align phase also
writes: one row per source, its pixel position and flux, and its sky position
under the exposure's own (Level 2) WCS. A Roman table has one column more,
``sat``: whether the source's core holds a pixel romancal flags SATURATED
(within 7 x 7 pixels of the centroid) or DO_NOT_USE (within 3 x 3). Sources
without one centroid to 3.1-3.7 mas per axis against Gaia from G = 15 to
20.6, the others to 5-46 mas (NEP F158, 2026-12), so the align phase fits
the first only.

Detection runs inside ``bkg``, on the pixels it has just written, so it costs
no pass over the files of its own (``bkg.bkg_step``). The ``detect`` step runs
it on its own only where the detections are missing or were made with other
settings: the primary header records the settings' fingerprint (``SRCFP``),
and a changed ``[romanwfi.detect]`` detects again without ingesting again.

The exposure is a working file on scratch, so the table is also kept in a
small file of its own that a purge does not reach (``roman/sources.py``).
"""

import hashlib
import json
import os

import numpy as np
from astropy.io import fits

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import atomic_save, log

#: The settings of ``imaging.align.detect.detect_sources`` a config may set.
DETECT_KEYS = ('fwhm', 'snr_thresh', 'minarea', 'deblend_nthresh',
               'deblend_cont', 'edge', 'snr_min', 'centroid_sigma')
#: Primary card: the fingerprint of the settings the detections were made with.
FINGERPRINT_CARD = 'SRCFP'
EXTNAME = 'ALGNCAT'
#: Bump when the table changes for the same settings (2: the ``sat`` column;
#: 3: a source is no longer centered on its neighbor).
_CATALOG_VERSION = 3
_SATURATED, _DO_NOT_USE = 2, 1


def settings(step_config, filter_name):
    """The detection settings for one filter: ``[romanwfi.detect]``, with the
    kernel FWHM of the filter (``fwhm_by_filter``) where it names one."""
    out = {k: step_config[k] for k in DETECT_KEYS if k in step_config}
    by_filter = {str(k).lower(): float(v)
                 for k, v in (step_config.get('fwhm_by_filter') or {}).items()}
    if str(filter_name).lower() in by_filter:
        out['fwhm'] = by_filter[str(filter_name).lower()]
    return out


def fingerprint(detect_settings):
    token = json.dumps({'catalog': _CATALOG_VERSION,
                        **{k: detect_settings[k]
                           for k in sorted(detect_settings)}},
                       sort_keys=True, default=str)
    return hashlib.sha1(token.encode()).hexdigest()[:16]


def detect(model, step_config):
    """Detect sources on an open canonical exposure (``roman.exposure.Model``)
    as it is in memory. Returns ``(hdu, header_updates)``: the ``ALGNCAT``
    table and the primary cards to write with it (``CFP_SRC``, ``SRCFP``)."""
    from campfire_pipeline.imaging.align.detect import (
        ab_zeropoint_from_sci_header, detect_dq_bits, detect_sources,
    )
    from campfire_pipeline.imaging.align.apply import _ALGNCAT_COLUMNS

    filt = str(model.primary.get('FILTER', '') or '').lower()
    cfg = settings(step_config, filt)
    fp = fingerprint(cfg)
    data = np.asarray(model.data, dtype=float)
    err = np.asarray(model.err, dtype=float)
    mask = ~np.isfinite(data) | ~np.isfinite(err)
    dq = np.asarray(model.dq).astype(np.uint32)
    mask |= (dq & detect_dq_bits(model.primary)) != 0
    cat = detect_sources(data, err, mask=mask,
                         zeropoint=ab_zeropoint_from_sci_header(model.sci_header),
                         **cfg)
    x = np.asarray(cat['x'], dtype=float)
    y = np.asarray(cat['y'], dtype=float)
    if len(cat):
        ra, dec = model.meta.wcs(x, y, with_bounding_box=False)
    else:
        ra = dec = np.zeros(0)
    source = dict(cat.columns)
    source.update(ra=ra, dec=dec, id=np.arange(len(cat)))
    cols = {}
    for name, dtype in _ALGNCAT_COLUMNS:
        col = source.get(name)
        fill = False if dtype == 'bool' else (0 if dtype[0] == 'i' else np.nan)
        cols[name] = (np.full(len(cat), fill, dtype=dtype) if col is None
                      else np.asarray(col, dtype=dtype))
    cols['sat'] = _flagged_core(dq, x, y)
    from astropy.table import Table
    hdu = fits.BinTableHDU(Table(cols), name=EXTNAME)
    hdu.header['MAGCAL'] = (bool(cat.meta.get('mag_calibrated', False)),
                            'detect: mag is calibrated AB')
    stamp = f"n={len(cat)}, fp={fp}"
    updates = dict(cfp.format(keyset=cfp.ROMANWFI, CFP_SRC=stamp))
    updates[FINGERPRINT_CARD] = (fp, 'detect: settings of the ALGNCAT sources')
    return hdu, updates


def _flagged_core(dq, x, y):
    """Whether each source at pixel ``(x, y)`` has a SATURATED pixel within
    7 x 7 pixels of its centroid or a DO_NOT_USE one within 3 x 3."""
    from scipy.ndimage import maximum_filter
    if not len(x):
        return np.zeros(0, bool)
    bad = (maximum_filter((dq & _SATURATED) != 0, size=7)
           | maximum_filter((dq & _DO_NOT_USE) != 0, size=3))
    ny, nx = bad.shape
    return bad[np.clip(np.rint(y).astype(int), 0, ny - 1),
               np.clip(np.rint(x).astype(int), 0, nx - 1)]


def current(header, step_config):
    """Whether the exposure whose primary header is *header* carries
    detections made with these settings."""
    filt = str(header.get('FILTER', '') or '').lower()
    return (cfp.step_value(header, 'CFP_SRC', keyset=cfp.ROMANWFI) is not None
            and header.get(FINGERPRINT_CARD) == fingerprint(
                settings(step_config, filt)))


def detect_step(exposure_file, field, step_config, overwrite=False,
                status=None):
    """Detect sources on one canonical exposure and store them on it."""
    from campfire_pipeline.roman.exposure import Model

    rootname = os.path.basename(exposure_file).removesuffix('.fits')
    with Model(exposure_file) as model:
        hdu, updates = detect(model, step_config)
        atomic_save(model, exposure_file, header_updates=updates,
                    extra_hdus=[hdu])
    from campfire_pipeline.roman import sources
    sources.sync(field, exposure_file)
    log(f"detect done ({len(hdu.data)} sources): {rootname}")
