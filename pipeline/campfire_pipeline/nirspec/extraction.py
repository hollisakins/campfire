"""
Spectral extraction: profile functions and 1D spectral combination.
"""

import warnings
import numpy as np

from campfire_pipeline.common.io import log


def boxcar_profile(start, end, n_pixels):
    """
    Generate a boxcar extraction profile with fractional pixel weights.

    Parameters:
    -----------
    start : float
        Starting position (can be fractional)
    end : float
        Ending position (can be fractional)
    n_pixels : int
        Total number of pixels in the profile

    Returns:
    --------
    profile : ndarray
        1D array of weights for each pixel
    """
    profile = np.zeros(n_pixels)

    # Clip start and end to valid range [0, n_pixels]
    start = np.clip(start, 0, n_pixels)
    end = np.clip(end, 0, n_pixels)

    # Handle edge case where start >= end after clipping
    if start >= end:
        return profile

    # Get integer bounds
    start_int = int(np.floor(start))
    end_int = int(np.floor(end))

    # Clip integer bounds to valid indices
    start_int = np.clip(start_int, 0, n_pixels - 1)
    end_int = np.clip(end_int, 0, n_pixels - 1)

    # Calculate fractional contributions
    start_frac = 1.0 - (start - np.floor(start))  # fraction of first pixel
    end_frac = end - np.floor(end)  # fraction of last pixel

    # Fill in the profile
    if start_int == end_int:
        # Entire extraction is within a single pixel
        profile[start_int] = end - start
    else:
        # Multiple pixels involved
        profile[start_int] = start_frac
        if start_int + 1 <= end_int - 1:
            profile[start_int+1:end_int] = 1.0  # fully included pixels
        if end_frac > 0:  # Only add end contribution if there's a fractional part
            profile[end_int] = end_frac

    return profile


def _in_aperture(n, start, end):
    """Mask of the ``n`` cross-dispersion pixels inside ``[start, end]``."""
    x = np.arange(n + 1)
    return (x[:-1] > start) & (x[1:] <= end)


def contiguous_source_mask(collapsed, start, end):
    """Mask of the target's own contiguous light in a cross-dispersion cut.

    Seeded at the brightest pixel inside the nominal aperture ``[start, end]``
    (the target's expected position), then moved uphill to the peak it belongs
    to, the region grows outward one pixel at a time while the next pixel is
    finite, positive and no brighter than the last: it stops at the first
    non-positive pixel or local minimum, which is where the target's wings end
    and a neighbour's light (or a negative nod residual) begins. The nominal
    aperture is always included, so the region is never narrower than the
    aperture an MSA source gets.
    """
    n = len(collapsed)
    in_ap = _in_aperture(n, start, end)
    mask = in_ap.copy()
    vals = np.where(np.isfinite(collapsed), collapsed, -np.inf)
    idx = np.flatnonzero(in_ap)
    if idx.size == 0:
        return mask
    seed = int(idx[np.argmax(vals[idx])])
    if not vals[seed] > 0:
        return mask
    # The aperture can sit a pixel or two off the source: climb to the peak the
    # seed belongs to (climbing never crosses a dip, so never reaches a neighbour).
    while True:
        up = [j for j in (seed - 1, seed + 1) if 0 <= j < n and vals[j] > vals[seed]]
        if not up:
            break
        seed = max(up, key=lambda j: vals[j])
    mask[seed] = True
    for step in (-1, 1):
        i = seed
        while 0 <= i + step < n and 0 < vals[i + step] <= vals[i]:
            i += step
            mask[i] = True
    return mask


def optext_profile(collapsed, start, end, fixed_slit=False):
    """Build a normalized cross-dispersion profile for optimal extraction.

    MSA (the default): the profile is restricted to the nominal extraction
    aperture ``[start, end]``. Bars separate adjacent shutters, and flux
    outside the aperture belongs to neighbouring sources rather than the
    target.

    Fixed slit (``fixed_slit=True``): there are no bars, and the nominal
    aperture is narrow enough to clip an extended source's wings (#260), but
    the slit can also hold a brighter neighbour that an unbounded profile
    would follow instead of the target. The profile is bounded to the
    target's contiguous light around its expected position
    (:func:`contiguous_source_mask`).
    """
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', category=RuntimeWarning)

        if fixed_slit:
            keep = contiguous_source_mask(collapsed, start, end)
        else:
            keep = _in_aperture(len(collapsed), start, end)
        profile = np.zeros_like(collapsed)
        profile[keep] = collapsed[keep]
        profile[profile < 0] = 0
        profile /= np.nansum(profile)

    return profile


def optext_profile_is_corrupted(collapsed, start, end,
                                min_positive_pixels=3,
                                min_positive_fraction=0.5):
    """Diagnose whether the in-aperture cross-dispersion profile is too
    corrupted (e.g. by background over-subtraction) to support an optimal
    extraction. Returns ``(corrupted, n_positive, positive_fraction)``.

    The profile is considered corrupted if fewer than ``min_positive_pixels``
    finite, positive pixels lie inside the aperture, or if the ratio of
    positive flux to total |flux| in the aperture is below
    ``min_positive_fraction``.
    """
    x = np.arange(len(collapsed) + 1)
    in_ap = (x[:-1] > start) & (x[1:] <= end)
    aper = collapsed[in_ap]
    aper = aper[np.isfinite(aper)]
    if aper.size == 0:
        return True, 0, 0.0
    n_positive = int(np.sum(aper > 0))
    abs_sum = float(np.sum(np.abs(aper)))
    pos_sum = float(np.sum(aper[aper > 0]))
    positive_fraction = pos_sum / abs_sum if abs_sum > 0 else 0.0
    corrupted = (n_positive < min_positive_pixels) or (positive_fraction < min_positive_fraction)
    return corrupted, n_positive, positive_fraction


def extract_with_profile(profile, data, error, mask=None, ivw=False):
    variance = error**2
    variance[np.isnan(data)] = np.nan

    if np.ndim(profile)==1:
        profile = profile[:,np.newaxis]

    if mask is not None:
        data[mask] = np.nan
        variance[mask] = np.nan

    with warnings.catch_warnings():
        warnings.simplefilter('ignore', category=RuntimeWarning)
        if ivw:
            # The weighted fit returns the amplitude of the profile, which is the flux
            # only when the profile sums to 1 (a boxcar fallback sums to its width).
            profile = profile / np.nansum(profile, axis=0)
            fnu = np.nansum(profile*data/variance,axis=0)/np.nansum(profile**2/variance, axis=0)
            fnu_err = np.sqrt(np.nansum(profile, axis=0)/np.nansum(profile**2/variance,axis=0))
        else:
            fnu = np.nansum(profile*data, axis=0)
            fnu_err = np.sqrt(np.nansum(profile*variance, axis=0))

    return fnu, fnu_err


def combine_1d_spectra(wavelengths, fluxes, errors, exposure_times, common_wave,
                       sigma_clip_enabled=True, sigma_clip_low=3.0,
                       sigma_clip_high=3.0, sigma_clip_maxiters=5):
    """
    Combine multiple 1D spectra onto a common wavelength grid via exposure-time weighting + sigma clipping.

    Parameters
    ----------
    wavelengths : list of ndarray  — per-spectrum wavelength arrays
    fluxes : list of ndarray       — per-spectrum flux arrays (fnu in uJy)
    errors : list of ndarray       — per-spectrum error arrays
    exposure_times : list of float — per-spectrum effective exposure times (seconds)
    common_wave : ndarray          — target wavelength grid

    Returns
    -------
    combined_flux : ndarray
    combined_error : ndarray
    n_combined : ndarray (int) — number of spectra contributing per pixel
    """
    from spectres import spectres
    from astropy.stats import sigma_clip

    n_spec = len(fluxes)
    n_wave = len(common_wave)
    exposure_times = np.asarray(exposure_times, dtype=float)

    # Resample each spectrum onto the common wavelength grid
    resampled_flux = np.full((n_spec, n_wave), np.nan)
    resampled_err = np.full((n_spec, n_wave), np.nan)

    for i in range(n_spec):
        try:
            resampled_flux[i], resampled_err[i] = spectres(
                common_wave, wavelengths[i], fluxes[i],
                spec_errs=errors[i], fill=np.nan,
            )
        except Exception as e:
            log(f"Warning: spectres failed for spectrum {i}: {e}")
            continue

    # Exposure-time-weighted combination per wavelength pixel
    combined_flux = np.full(n_wave, np.nan)
    combined_error = np.full(n_wave, np.nan)
    n_combined = np.zeros(n_wave, dtype=int)

    with warnings.catch_warnings():
        warnings.simplefilter('ignore', category=RuntimeWarning)

        for j in range(n_wave):
            f_col = resampled_flux[:, j]
            e_col = resampled_err[:, j]

            # Mask invalid pixels
            valid = np.isfinite(f_col) & np.isfinite(e_col) & (e_col > 0)
            if not np.any(valid):
                continue

            f_valid = f_col[valid]
            e_valid = e_col[valid]
            w_valid = exposure_times[valid]

            # Sigma clipping (only if >= 3 spectra)
            if sigma_clip_enabled and len(f_valid) >= 3:
                clipped = sigma_clip(f_valid, sigma_lower=sigma_clip_low,
                                     sigma_upper=sigma_clip_high,
                                     maxiters=sigma_clip_maxiters,
                                     masked=True)
                mask = ~clipped.mask
                f_valid = f_valid[mask]
                e_valid = e_valid[mask]
                w_valid = w_valid[mask]

            if len(f_valid) == 0:
                continue

            w = w_valid / np.sum(w_valid)
            combined_flux[j] = np.sum(w * f_valid)
            combined_error[j] = np.sqrt(np.sum((w * e_valid)**2))
            n_combined[j] = len(f_valid)

    return combined_flux, combined_error, n_combined
