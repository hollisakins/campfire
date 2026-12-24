"""What a ``_spec.fits`` covers and how it was made: its wavelength range and
detector gap, the extraction, and the exposures combined in it.

``read_coverage`` is the one implementation: the summary
(``metadata/reader.py``) and ``scripts/backfill_spectrum_coverage.py`` both
call it.
"""

import re

import numpy as np

# A run of missing pixels at least this long is the gap between the two
# detectors (about 150 pixels); masked pixels leave shorter ones.
GAP_MIN_PIXELS = 50


def _column(table, name):
    return table[name] if name in table.columns.names else None


def wavelength_range(wave, valid) -> dict:
    """``wave_min`` and ``wave_max`` of the valid pixels, and ``gap_min`` and
    ``gap_max``, the last and first valid wavelengths on the two sides of the
    detector gap (None without one). Microns."""
    out = dict.fromkeys(('wave_min', 'wave_max', 'gap_min', 'gap_max'))
    w = np.sort(np.asarray(wave, dtype=float)[np.asarray(valid, dtype=bool)])
    w = w[np.isfinite(w)]
    if len(w) == 0:
        return out
    out['wave_min'], out['wave_max'] = round(float(w[0]), 5), round(float(w[-1]), 5)
    step = np.diff(w)
    if len(step) < 3:
        return out
    k = int(np.argmax(step))
    # The pixel scale beside the gap: the prism's changes along the spectrum.
    beside = np.concatenate([step[max(0, k - 10):k], step[k + 1:k + 11]])
    if step[k] >= GAP_MIN_PIXELS * np.median(beside):
        out['gap_min'], out['gap_max'] = round(float(w[k]), 5), round(float(w[k + 1]), 5)
    return out


def _int_list(value) -> list[int]:
    return [int(n) for n in re.findall(r'\d+', str(value))]


def exposure_list(table) -> list[dict]:
    """One entry per row of the ``EXPOSURES`` table:

    - ``name``: the exposure and detector (``jw07076020001_04101_00001_nrs1``)
    - ``exptime``: seconds
    - ``bkg``: the exposure numbers subtracted as background; ``[]`` for an
      exposure left out of the spectrum, None if the file does not say
    - ``bkg_override``: whether the background was chosen by hand
    - ``stuck``: the shutters of the slitlet masked as stuck closed, from 1
    """
    out = []
    exptime = _column(table, 'exptime')
    bkg, override = _column(table, 'bkg_nods'), _column(table, 'bkg_override')
    stuck = _column(table, 'stuck_shutter_list')
    for i, filename in enumerate(table['filename']):
        name = re.sub(r'\.fits(\.gz)?$', '', str(filename).split('/')[-1])
        # The source id after the detector is the spectrum's own.
        name = re.sub(r'(_nrs[12])_.*$', r'\1', name, flags=re.IGNORECASE)
        nods = None if bkg is None else str(bkg[i]).strip()
        t = None if exptime is None else float(exptime[i])
        out.append({
            'name': name,
            'exptime': round(t, 1) if t is not None and np.isfinite(t) else None,
            'bkg': None if nods in (None, '', 'N/A') else _int_list(nods),
            'bkg_override': override is not None and str(override[i]).strip().lower() == 'true',
            'stuck': [] if stuck is None else _int_list(stuck[i]),
        })
    return out


def read_coverage(hdul) -> dict:
    """The coverage of an open ``_spec.fits``: ``wave_min``, ``wave_max``,
    ``gap_min``, ``gap_max``, ``extraction`` (``CMPFROPT``: ``optimal`` or the
    boxcar used instead; ``aperture`` for an IFU spectrum) and ``exposures``
    (``exposure_list``; None without the table)."""
    spec = hdul['SPEC1D'].data
    fnu, err = spec['fnu'], spec['fnu_err']
    primary = hdul[0].header
    ifu = primary.get('EXP_TYPE') == 'NRS_IFU'
    return {
        **wavelength_range(spec['wave'], np.isfinite(fnu) & np.isfinite(err) & (err > 0)),
        'extraction': 'aperture' if ifu else (str(primary.get('CMPFROPT', '')).strip() or None),
        'exposures': exposure_list(hdul['EXPOSURES'].data) if 'EXPOSURES' in hdul else None,
    }
