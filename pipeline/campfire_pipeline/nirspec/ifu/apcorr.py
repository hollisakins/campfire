"""Aperture correction of a point source in an IFU cube.

``aperture_correction(wave, radius)`` is the factor that takes the flux of a
point source centered in a circular aperture to its flux within 1.0 arcsec.
It is written beside every spectrum (``apcorr`` in ``SPEC1D``) and applied to
the fluxes and errors only of a target with ``point_source = true``: it is
right for a point source and too large for an extended one, and only the user
knows which a target is. ``CFAPCORR`` in the primary header says whether the
fluxes include it.

Measured on standard stars reduced by this pipeline, so it includes what the
cube building does to the PSF: PID 6645, P330E in the eight grating/filter
pairs and SNAP2 in the prism, each centered (4 exposures) and at two
off-center positions (8). In each cube, less the sky in a 1.3-1.6 arcsec
annulus, the flux within *r* over that within 1.0 arcsec was taken in
0.05 micron bins, and one quartic in wavelength was fitted per radius to all
the settings together. Gratings and prism agree, so nothing depends on the
disperser. The bins scatter about the curve by 2.7% at r = 0.10 arcsec, 1.0%
at 0.15, 0.6% at 0.20 and 0.4% at 0.25; a setting as a whole is off by up to
3% at 0.15. Between the measured radii the curves are interpolated: within
0.3% of a direct measurement above r = 0.15 arcsec, 1.4% below.

Limits:

- Light beyond 1.0 arcsec is not included; about 1% more falls between 1.0
  and 1.2 arcsec (G235H).
- The stars are bright, and much of the core is flagged as saturated in
  G140M/H, G395M and the prism. The prism between 0.95 and 1.45 micron, where
  its flux visibly dips, was left out. Below 0.95 micron only the prism
  contributes.
- NaN for an ellipse, a radius outside 0.10-0.50 arcsec, or a wavelength
  outside 0.6-5.3 micron.

The portal corrects a circle drawn on a cube with the same curves:
``scripts/sync_apcorr.py`` mirrors them to ``web/lib/cube/apcorr.json``, and
``web/lib/cube/apcorr.ts`` interpolates as ``aperture_correction`` does. The
script loads this module without numpy, so numpy is imported where it is used.
"""

REFERENCE_RADIUS = 1.0      # arcsec
WAVE_RANGE = (0.6, 5.3)     # micron

# radius (arcsec): quartic in wavelength (micron), highest power first, of
# the fraction of the light within REFERENCE_RADIUS that is inside the radius.
FRACTION = {
    0.100: (-8.26573e-04, 1.30190e-02, -7.39242e-02, 1.38640e-01, 3.88659e-01),
    0.125: (-1.22770e-03, 1.89181e-02, -1.04980e-01, 2.04106e-01, 4.72987e-01),
    0.150: (-2.47277e-03, 3.59605e-02, -1.85951e-01, 3.53838e-01, 5.12487e-01),
    0.175: (-1.89683e-03, 2.86652e-02, -1.54771e-01, 3.07475e-01, 5.98534e-01),
    0.200: (-1.29395e-03, 2.07194e-02, -1.19338e-01, 2.51468e-01, 6.61944e-01),
    0.250: (-5.91505e-04, 9.96888e-03, -6.47345e-02, 1.55039e-01, 7.59239e-01),
    0.300: (-8.74406e-04, 1.15058e-02, -6.00121e-02, 1.29807e-01, 8.07558e-01),
    0.350: (-1.01167e-03, 1.29674e-02, -6.16868e-02, 1.22031e-01, 8.37598e-01),
    0.400: (-3.25978e-04, 5.18722e-03, -2.94924e-02, 6.56944e-02, 8.86031e-01),
    0.500: (5.12100e-04, -5.55597e-03, 1.87093e-02, -2.20813e-02, 9.61164e-01),
}


SUPPORTED = (f'a circular aperture of radius {min(FRACTION):.2f} to '
             f'{max(FRACTION):.2f} arcsec')


def supported(a, b=None):
    """Whether an aperture of semi-axes *a*, *b* (arcsec) has a correction."""
    return bool((b is None or abs(a - b) < 1e-6)
                and min(FRACTION) - 1e-6 <= a <= max(FRACTION) + 1e-6)


def aperture_correction(wave, a, b=None):
    """Factor per wavelength (micron) for semi-axes *a*, *b* (arcsec)."""
    import numpy as np
    from scipy.interpolate import PchipInterpolator

    wave = np.asarray(wave, float)
    radii = np.array(list(FRACTION))
    if not supported(a, b):
        return np.full(wave.shape, np.nan)
    fractions = np.array([np.polyval(c, wave) for c in FRACTION.values()])
    fraction = PchipInterpolator(radii, fractions, axis=0)(np.clip(a, radii[0], radii[-1]))
    inside = (wave >= WAVE_RANGE[0] - 1e-3) & (wave <= WAVE_RANGE[1] + 1e-3)
    return np.where(inside, 1.0 / fraction, np.nan)
