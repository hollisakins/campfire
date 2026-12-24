"""Data models for the CAMPFIRE Python client."""

import re
import warnings
from collections import namedtuple
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Callable, List, Optional, TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from astropy.table import Table


# ---------------------------------------------------------------------------
# SpectrumData — a loaded 1D spectrum with flux arrays
# ---------------------------------------------------------------------------

@dataclass
class SpectrumData:
    """Container for a 1D extracted spectrum.

    Provides clean attribute access to wavelength, flux, and error arrays
    extracted from a CAMPFIRE FITS file.

    Attributes
    ----------
    wavelength : np.ndarray
        Observed wavelength in microns: in vacuum, not corrected for redshift.
    fnu : np.ndarray
        Flux density f_ν in microjansky (μJy).
    fnu_err : np.ndarray
        Flux density error f_ν in microjansky (μJy).
    flam : np.ndarray
        Flux density f_λ in erg/s/cm²/Å. Auto-computed from fnu if not
        provided.
    flam_err : np.ndarray
        Flux density error f_λ in erg/s/cm²/Å. Auto-computed from fnu_err
        if not provided.
    header : dict
        FITS primary header as a dict.
    grating : str
        Grating name (e.g., 'PRISM', 'G395M').
    spectrum_name : str
        The spectrum's name (matches ``spectra.spectrum_name`` in the
        catalog, e.g. 'ember_cosmos_p1_prism_clear_920424'). For a stacked
        output this may be a synthetic name like
        ``'stack:<object_name>:PRISM'``.
    fits_path : str or None
        Local file path if loaded from disk, None if from API.
    fnu_units : str
        Unit string for fnu (default ``'uJy'``).
    flam_units : str
        Unit string for flam (default ``'erg/s/cm2/A'``).
    wave_units : str
        Unit string for wavelength (default ``'um'``).

    Notes
    -----
    CAMPFIRE 1D products do not carry a separate per-pixel data-quality
    (DQ) array. Instead, **masked / no-coverage pixels are encoded as a
    non-finite flux or a non-positive** ``fnu_err`` (zero or negative).
    Always select usable pixels with the :attr:`valid` property rather
    than a bare ``np.isfinite(fnu)`` check — the latter misses the
    ``fnu_err <= 0`` half of the convention and a naive ``1 / fnu_err**2``
    weighting will hit infinite weight / divide-by-zero at those pixels::

        v = spec.valid
        chi2 = np.sum(((model - spec.fnu)[v] / spec.fnu_err[v]) ** 2)

    See :meth:`to_specutils` for an export that carries this mask (and the
    uncertainty) into the astropy/specutils ecosystem.
    """

    wavelength: np.ndarray
    fnu: np.ndarray
    fnu_err: np.ndarray
    header: dict
    grating: str
    spectrum_name: str
    flam: Optional[np.ndarray] = dc_field(default=None, repr=False)
    flam_err: Optional[np.ndarray] = dc_field(default=None, repr=False)
    fits_path: Optional[str] = None
    fnu_units: str = dc_field(default="uJy", repr=False)
    flam_units: str = dc_field(default="erg/s/cm2/A", repr=False)
    wave_units: str = dc_field(default="um", repr=False)

    def __post_init__(self):
        # Auto-compute flam from fnu if not provided in FITS.
        # Conversion f_λ = f_ν * c / λ² with c expressed so that:
        #   fnu in μJy, λ in μm → flam in erg/s/cm²/Å
        if self.flam is None:
            self.flam = self.fnu * 2.998e-19 / self.wavelength**2
        if self.flam_err is None:
            self.flam_err = self.fnu_err * 2.998e-19 / self.wavelength**2

    @property
    def valid(self) -> np.ndarray:
        """Boolean mask of scientifically usable pixels.

        A pixel is valid when both ``fnu`` and ``fnu_err`` are finite and
        ``fnu_err`` is strictly positive. This is the single canonical place
        the CAMPFIRE masking convention (see the class :class:`Notes
        <SpectrumData>`) is applied; use it before any flux-weighted
        operation to avoid the ``1 / fnu_err**2`` infinite-weight trap.

        Because ``flam``/``flam_err`` derive from ``fnu``/``fnu_err`` by a
        strictly positive factor (``c / λ²``), the same mask applies to the
        ``flam`` representation.

        Returns
        -------
        np.ndarray
            Boolean array the same length as :attr:`wavelength`; ``True``
            marks usable pixels.
        """
        return (
            np.isfinite(self.fnu)
            & np.isfinite(self.fnu_err)
            & (self.fnu_err > 0)
        )

    def __repr__(self) -> str:
        n = len(self.wavelength)
        wmin = self.wavelength.min() if n > 0 else 0
        wmax = self.wavelength.max() if n > 0 else 0
        return (
            f"SpectrumData({self.spectrum_name}, {self.grating}, "
            f"{n} pixels, {wmin:.2f}-{wmax:.2f} μm)"
        )

    def plot(
        self,
        flux_unit: str = "fnu",
        show_errors: bool = True,
        ax=None,
        **kwargs,
    ):
        """Quick-look matplotlib plot of the spectrum.

        Parameters
        ----------
        flux_unit : str
            ``'fnu'`` for f_ν in μJy (default), ``'flam'`` or
            ``'flambda'`` for f_λ in erg/s/cm²/Å (what the portal shows by
            default).
        show_errors : bool
            Show shaded 1-sigma error band (default True).
        ax : matplotlib.axes.Axes, optional
            Axes to draw on. If *None*, a new figure is created.
        **kwargs
            Passed to ``ax.step()``.

        Returns
        -------
        matplotlib.axes.Axes
        """
        import matplotlib.pyplot as plt

        if ax is None:
            _, ax = plt.subplots()

        wave = self.wavelength
        if flux_unit in ("flam", "flambda"):
            flux = self.flam
            flux_err = self.flam_err
        else:
            flux = self.fnu
            flux_err = self.fnu_err

        valid = self.valid
        w = wave[valid]
        f = flux[valid]

        line, = ax.step(w, f, where="mid", **kwargs)

        if show_errors:
            e = flux_err[valid]
            color = line.get_color()
            ax.fill_between(w, f - e, f + e, alpha=0.15, color=color, step="mid")

        ax.set_xlabel("Wavelength (μm)")
        if flux_unit in ("flam", "flambda"):
            ax.set_ylabel("f_λ (erg/s/cm²/Å)")
        else:
            ax.set_ylabel("f_ν (μJy)")
        ax.set_title(f"{self.spectrum_name}  {self.grating}")

        return ax

    def to_specutils(self, flux_unit: str = "fnu"):
        """Export as an astropy ``specutils`` spectrum.

        Builds a ``specutils.Spectrum1D`` (or ``Spectrum`` on newer
        specutils) with the spectral axis, flux, a
        ``StdDevUncertainty``, and a boolean ``mask`` derived from
        :attr:`valid`. specutils arithmetic, resampling, and continuum
        fitting all respect the mask and uncertainty by construction, so a
        downstream fit inherits correct weighting and masking instead of
        re-deriving the CAMPFIRE sentinel convention by hand.

        Parameters
        ----------
        flux_unit : str
            ``'fnu'`` (default) exports f_ν in μJy; ``'flam'`` /
            ``'flambda'`` exports f_λ in erg/s/cm²/Å.

        Returns
        -------
        specutils.Spectrum1D
            With ``spectral_axis``, ``flux``, ``uncertainty``, and ``mask``
            populated. Following the astropy/specutils convention,
            ``mask`` is ``True`` at *masked* (invalid) pixels — i.e.
            ``~self.valid``.

        Raises
        ------
        ImportError
            If ``specutils`` is not installed
            (``pip install specutils``).
        """
        try:
            import astropy.units as u
            from astropy.nddata import StdDevUncertainty
            import specutils
        except ImportError as exc:
            raise ImportError(
                "SpectrumData.to_specutils() requires the 'specutils' "
                "package. Install it with `pip install specutils`."
            ) from exc

        # specutils renamed Spectrum1D -> Spectrum in v1.16 (Spectrum1D is now
        # a deprecated alias). Prefer the new name; fall back for older
        # specutils where only Spectrum1D exists.
        spec_cls = getattr(specutils, "Spectrum", None) or getattr(
            specutils, "Spectrum1D", None
        )
        if spec_cls is None:
            raise ImportError(
                "specutils is installed but exposes neither 'Spectrum1D' "
                "nor 'Spectrum'."
            )

        if flux_unit in ("flam", "flambda"):
            flux = self.flam
            flux_err = self.flam_err
            funit = u.erg / u.s / u.cm**2 / u.AA
        else:
            flux = self.fnu
            flux_err = self.fnu_err
            funit = u.uJy

        return spec_cls(
            spectral_axis=np.asarray(self.wavelength) * u.um,
            flux=np.asarray(flux) * funit,
            uncertainty=StdDevUncertainty(np.asarray(flux_err) * funit),
            mask=~self.valid,  # specutils convention: True == masked
        )

    @staticmethod
    def _parse_spectrum_name_from_filename(filename: str) -> str:
        """Extract the spectrum name from a CAMPFIRE FITS filename.

        Mirrors the server-side generated `spectra.spectrum_name` column:
        strips the leading directory and the trailing `_spec.fits` suffix.

        Examples
        --------
        >>> SpectrumData._parse_spectrum_name_from_filename(
        ...     'ember_cosmos_p1_prism_clear_920424_spec.fits')
        'ember_cosmos_p1_prism_clear_920424'
        """
        stem = Path(filename).name  # drop directory
        stem = re.sub(r'_spec\.fits$', '', stem, flags=re.IGNORECASE)
        return stem

    @classmethod
    def from_fits(cls, fits_path: str, spectrum_name: str = "", grating: str = "") -> "SpectrumData":
        """Create a SpectrumData from a local FITS file.

        Reads the SPEC1D extension (HDU 1) from a CAMPFIRE pipeline
        output file. The 1D spectrum columns are: ``wave``, ``fnu``,
        ``fnu_err``, ``flam``, ``flam_err``.

        Parameters
        ----------
        fits_path : str
            Path to the FITS file.
        spectrum_name : str, optional
            Spectrum name. If not provided, parsed from the FITS filename.
        grating : str, optional
            Grating name. If not provided, read from the GRATING header.

        Returns
        -------
        SpectrumData
        """
        from astropy.io import fits

        with fits.open(fits_path) as hdul:
            header = dict(hdul[0].header)

            if len(hdul) < 2:
                raise ValueError(f"FITS file has no data extensions: {fits_path}")

            data = hdul[1].data

            if hasattr(data, "columns"):
                col_names = [c.name.lower() for c in data.columns]

                if "wave" in col_names:
                    wavelength = np.array(data["wave"], dtype=float)
                elif "wavelength" in col_names:
                    wavelength = np.array(data["wavelength"], dtype=float)
                else:
                    wavelength = np.array(data.field(0), dtype=float)

                if "fnu" in col_names:
                    fnu = np.array(data["fnu"], dtype=float)
                elif "flux" in col_names:
                    fnu = np.array(data["flux"], dtype=float)
                else:
                    fnu = np.array(data.field(1), dtype=float)

                if "fnu_err" in col_names:
                    fnu_err = np.array(data["fnu_err"], dtype=float)
                elif "flux_err" in col_names:
                    fnu_err = np.array(data["flux_err"], dtype=float)
                elif "err" in col_names:
                    fnu_err = np.array(data["err"], dtype=float)
                else:
                    warnings.warn(
                        f"No error column found in {fits_path}; filling "
                        "fnu_err with NaN. These pixels will be treated as "
                        "invalid (masked) by SpectrumData.valid.",
                        stacklevel=2,
                    )
                    fnu_err = np.full_like(fnu, np.nan)

                flam = None
                if "flam" in col_names:
                    flam = np.array(data["flam"], dtype=float)

                flam_err = None
                if "flam_err" in col_names:
                    flam_err = np.array(data["flam_err"], dtype=float)

            else:
                if data.ndim == 2 and data.shape[0] >= 2:
                    wavelength = np.array(data[0], dtype=float)
                    fnu = np.array(data[1], dtype=float)
                    if data.shape[0] > 2:
                        fnu_err = np.array(data[2], dtype=float)
                    else:
                        warnings.warn(
                            f"No error row found in {fits_path}; filling "
                            "fnu_err with NaN. These pixels will be treated "
                            "as invalid (masked) by SpectrumData.valid.",
                            stacklevel=2,
                        )
                        fnu_err = np.full_like(fnu, np.nan)
                else:
                    warnings.warn(
                        f"No error data found in {fits_path}; filling fnu_err "
                        "with NaN. These pixels will be treated as invalid "
                        "(masked) by SpectrumData.valid.",
                        stacklevel=2,
                    )
                    wavelength = np.arange(len(data), dtype=float)
                    fnu = np.array(data, dtype=float)
                    fnu_err = np.full_like(fnu, np.nan)
                flam = None
                flam_err = None

            if not spectrum_name:
                filename = header.get("FILENAME", Path(fits_path).name)
                spectrum_name = cls._parse_spectrum_name_from_filename(filename)
            if not grating:
                grating = header.get("GRATING", "unknown")

        return cls(
            wavelength=wavelength,
            fnu=fnu,
            fnu_err=fnu_err,
            flam=flam,
            flam_err=flam_err,
            header=header,
            grating=grating,
            spectrum_name=spectrum_name,
            fits_path=fits_path,
        )


# ---------------------------------------------------------------------------
# Band namedtuple for photometry band access
# ---------------------------------------------------------------------------

Band = namedtuple("Band", ["flux", "flux_err", "wavelength"])


# ---------------------------------------------------------------------------
# Provenance — per-spectrum reproducibility record
# ---------------------------------------------------------------------------

#: Per-spectrum provenance, carried verbatim from the FITS primary header
#: through the catalog. Lets a flux value be traced to the exact pipeline
#: version + CRDS context + reduction time it was produced with.
Provenance = namedtuple(
    "Provenance",
    ["cfpipe_version", "crds_context", "cal_version", "date_obs", "reduced_at"],
)


def _provenance_counts(values) -> "dict[str, int]":
    """Count distinct non-null values, ordered by frequency (desc), then name."""
    counts: dict = {}
    for v in values:
        if v is None:
            continue
        s = str(v)
        if not s or s.lower() in ("none", "nan"):
            continue
        counts[s] = counts.get(s, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


class ProvenanceSummary:
    """Distinct-provenance summary over a :class:`SpectrumCollection`.

    Reports the distinct values of each provenance dimension (with counts) and
    flags heterogeneity — the sentence a referee or a methods section needs
    ("this 412-spectrum sample spans 2 CRDS contexts: jwst_1210.pmap ×318,
    jwst_1322.pmap ×94"). Printable at the REPL; also exposes the per-dimension
    count maps (``cfpipe_versions`` / ``crds_contexts`` / ``cal_versions``,
    each ``{value: count}``) and the ``reduced_at_range`` tuple for programmatic
    checks.
    """

    def __init__(self, n, cfpipe_versions, crds_contexts, cal_versions, reduced_at_range):
        self.n = n
        self.cfpipe_versions = cfpipe_versions
        self.crds_contexts = crds_contexts
        self.cal_versions = cal_versions
        self.reduced_at_range = reduced_at_range

    @property
    def homogeneous(self) -> bool:
        """True iff every provenance dimension has at most one distinct value."""
        return all(
            len(d) <= 1
            for d in (self.cfpipe_versions, self.crds_contexts, self.cal_versions)
        )

    @staticmethod
    def _fmt(counts: dict) -> str:
        if not counts:
            return "—"
        return ", ".join(f"{val} (×{cnt})" for val, cnt in counts.items())

    def __repr__(self) -> str:
        flag = "homogeneous" if self.homogeneous else "⚠ HETEROGENEOUS"
        lo, hi = self.reduced_at_range
        reduced = f"{lo} .. {hi}" if lo and hi and lo != hi else (lo or hi or "—")
        return "\n".join([
            f"ProvenanceSummary ({self.n} spectra) [{flag}]",
            f"  cfpipe_version  {self._fmt(self.cfpipe_versions)}",
            f"  crds_context    {self._fmt(self.crds_contexts)}",
            f"  cal_version     {self._fmt(self.cal_versions)}",
            f"  reduced_at      {reduced}",
        ])


# ---------------------------------------------------------------------------
# Photometry — flat parallel-array structure for a single object
# ---------------------------------------------------------------------------

@dataclass
class Photometry:
    """Photometric measurements for a sky-object.

    Stores band-level data as parallel arrays for easy plotting and
    analysis. Individual bands are accessible by name::

        phot = obj.photometry
        phot['f444w']              # Band(flux=0.42, flux_err=0.03, wavelength=4.44)
        phot.flux                  # full array
        plt.errorbar(phot.wavelength, phot.flux, phot.flux_err)

    Attributes
    ----------
    bands : list of str
        Band names in wavelength order.
    flux : np.ndarray
        Flux density for each band (microjansky).
    flux_err : np.ndarray
        Flux error for each band (microjansky).
    wavelength : np.ndarray
        Effective wavelength for each band (microns).
    catalog : str
        Source catalog name.
    catalog_id : str or None
        ID of this object in the source catalog.
    match_distance_arcsec : float or None
        Cross-match distance in arcsec.
    photo_z : float or None
        Photometric redshift from this catalog.
    photo_z_err_lo : float or None
        Photo-z lower error bound.
    photo_z_err_hi : float or None
        Photo-z upper error bound.
    """

    bands: List[str]
    flux: np.ndarray
    flux_err: np.ndarray
    wavelength: np.ndarray
    catalog: str = ""
    catalog_id: Optional[str] = None
    match_distance_arcsec: Optional[float] = None
    photo_z: Optional[float] = None
    photo_z_err_lo: Optional[float] = None
    photo_z_err_hi: Optional[float] = None

    def __getitem__(self, band_name: str) -> Band:
        """Get a single band by name.

        Raises
        ------
        KeyError
            If band name not found.
        """
        try:
            idx = self.bands.index(band_name)
        except ValueError:
            raise KeyError(
                f"Band '{band_name}' not found. Available: {', '.join(self.bands)}"
            )
        return Band(
            flux=self.flux[idx],
            flux_err=self.flux_err[idx],
            wavelength=self.wavelength[idx],
        )

    def to_table(self) -> "Table":
        """Convert to an astropy Table with columns: band, flux, flux_err, wavelength."""
        from astropy.table import Table as AstropyTable

        return AstropyTable(
            {
                "band": self.bands,
                "flux": self.flux,
                "flux_err": self.flux_err,
                "wavelength": self.wavelength,
            }
        )

    def __len__(self) -> int:
        return len(self.bands)

    def __repr__(self) -> str:
        n = len(self.bands)
        cat = f", {self.catalog}" if self.catalog else ""
        pz = f", photo_z={self.photo_z:.2f}" if self.photo_z is not None else ""
        return f"Photometry({n} bands{cat}{pz})"

    @classmethod
    def from_record(cls, record: dict) -> "Photometry":
        """Build from a store photometry record.

        Parameters
        ----------
        record : dict
            A cross-match from ``LocalStore.get_photometry_for_object()`` (or
            ``query_photometry()``) with a ``bands`` list of its photometry
            rows (``band``, ``flux``, ``flux_err``, ``wav``, ...; fluxes in uJy).
        """
        # Sort bands by wavelength
        band_rows = sorted(
            [b for b in record.get("bands") or [] if isinstance(b, dict)],
            key=lambda b: b.get("wav", 0) or 0,
        )

        def value(b, key):
            v = b.get(key)
            return np.nan if v is None else v

        band_names = [b.get("band") for b in band_rows]
        flux = np.array([value(b, "flux") for b in band_rows], dtype=float)
        flux_err = np.array([value(b, "flux_err") for b in band_rows], dtype=float)
        wavelength = np.array([value(b, "wav") for b in band_rows], dtype=float)

        return cls(
            bands=band_names,
            flux=flux,
            flux_err=flux_err,
            wavelength=wavelength,
            catalog=record.get("catalog_name", "") or "",
            catalog_id=record.get("catalog_id"),
            match_distance_arcsec=record.get("match_distance_arcsec"),
            photo_z=record.get("photo_z"),
            photo_z_err_lo=record.get("photo_z_err_lo"),
            photo_z_err_hi=record.get("photo_z_err_hi"),
        )


# ---------------------------------------------------------------------------
# Spectrum — catalog-row handle; .open() materialises a SpectrumData
# ---------------------------------------------------------------------------

@dataclass
class Spectrum:
    """Catalog metadata for a single spectrum.

    This is the catalog row — spectrum_name, grating, SNR, etc. Call
    ``.open()`` to load the actual wavelength/flux arrays as a
    :class:`SpectrumData`.

    Attributes
    ----------
    spectrum_id : int or None
        The spectrum's numeric identifier in this catalog.
    spectrum_name : str
        The spectrum's name (stable per-spectrum identifier).
    object_id : int or None
        Numeric identifier of the parent object.
    object_name : str
        The parent object's name.
    grating : str
        Grating name (e.g. 'PRISM', 'G395M').
    program : str or None
        Program slug (e.g. ``'ember'``, ``'rubies'``).
    observation : str or None
        Observation name (e.g. ``'ember_cosmos_p1'``).
    field : str or None
        Field name (e.g. ``'cosmos'``, ``'uds'``).
    target_name : str or None
        Name of the per-program target this spectrum was extracted for.
    signal_to_noise : float or None
        Peak signal-to-noise ratio.
    exposure_time : float or None
        Total exposure time in seconds.
    cfpipe_version : str or None
        campfire-pipeline version that produced this spectrum (the FITS
        ``CMPFRVER`` card, carried verbatim). The single pipeline-version
        string.
    crds_context : str or None
        CRDS context (pmap) that pinned the JWST calibration, e.g.
        ``'jwst_1210.pmap'``. The canonical handle for confirming a sample
        shares one calibration.
    cal_version : str or None
        Calibration-software version (FITS ``CAL_VER``): the ``jwst`` package's
        for JWST data.
    date_obs : str or None
        Observation date (FITS ``DATE-OBS``) — when JWST took the data.
    reduced_at : str or None
        When the pixels were reduced (FITS ``CMPFRTIM``), distinct from when
        the catalog row was written.
    redshift_auto : float or None
        Automatic (zfit) redshift for this grating. May differ between
        gratings of the same object.
    do_not_use : bool
        An inspector marked the spectrum as one not to use for measurements
        (e.g. contaminated by another source). Independent of the object's
        redshift quality.
    wave_min, wave_max : float or None
        First and last wavelength with valid data, in microns.
    gap_min, gap_max : float or None
        Edges of the detector gap, in microns; ``None`` when there is none.
    extraction : str or None
        How the 1D spectrum was extracted (``'optimal'``, ``'boxcar'``, ...).
    has_stuck_shutter : bool or None
        A shutter of the slitlet was stuck closed in at least one exposure.
        ``None`` when the exposures are not recorded.
    has_bkg_override : bool or None
        The nods used as background were set by hand for at least one exposure.
        ``None`` when the exposures are not recorded.
    fits_path : str or None
        Remote FITS path.
    local_path : str or None
        Local relative path to the downloaded FITS file (None if not downloaded).
    """

    spectrum_id: Optional[int]
    spectrum_name: str
    object_id: Optional[int]
    object_name: str
    grating: str
    program: Optional[str] = None
    observation: Optional[str] = None
    field: Optional[str] = None
    target_name: Optional[str] = None
    signal_to_noise: Optional[float] = None
    exposure_time: Optional[float] = None
    cfpipe_version: Optional[str] = None
    crds_context: Optional[str] = None
    cal_version: Optional[str] = None
    date_obs: Optional[str] = None
    reduced_at: Optional[str] = None
    redshift_auto: Optional[float] = None
    do_not_use: bool = False
    wave_min: Optional[float] = None
    wave_max: Optional[float] = None
    gap_min: Optional[float] = None
    gap_max: Optional[float] = None
    extraction: Optional[str] = None
    has_stuck_shutter: Optional[bool] = None
    has_bkg_override: Optional[bool] = None
    fits_path: Optional[str] = None
    local_path: Optional[str] = None
    _opener: Optional[Callable] = dc_field(default=None, repr=False, compare=False)

    def open(self) -> SpectrumData:
        """Open this spectrum, returning a :class:`SpectrumData` with flux arrays.

        Reads from local FITS if downloaded, otherwise downloads from the API.
        Requires the parent :class:`Campfire` client (set automatically when
        returned by ``cf.get_object()``).
        """
        if self._opener is None:
            raise RuntimeError(
                "No client attached. Use cf.get_object() to get Spectrum "
                "instances with .open() support, or call "
                "cf.open_spectrum(spectrum_name) directly."
            )
        return self._opener(self.spectrum_name)

    @property
    def data(self) -> SpectrumData:
        """Load and return the spectrum data (wavelength, flux, etc.)."""
        return self.open()

    def plot(self, **kwargs):
        """Load the spectrum and create a quick-look matplotlib plot.

        All keyword arguments are forwarded to :meth:`SpectrumData.plot`.
        """
        return self.open().plot(**kwargs)

    @property
    def downloaded(self) -> bool:
        """Whether the FITS file is available locally."""
        return self.local_path is not None

    @property
    def provenance(self) -> Provenance:
        """Reproducibility record (:class:`Provenance`) for this spectrum.

        Bundles the verbatim header provenance — pipeline version, CRDS
        context, jwst version, observation date, and reduction time — so it
        can be reported or compared as one value.
        """
        return Provenance(
            cfpipe_version=self.cfpipe_version,
            crds_context=self.crds_context,
            cal_version=self.cal_version,
            date_obs=self.date_obs,
            reduced_at=self.reduced_at,
        )

    def __repr__(self) -> str:
        snr = f", SNR={self.signal_to_noise:.1f}" if self.signal_to_noise else ""
        cf = f", {self.cfpipe_version}" if self.cfpipe_version else ""
        dl = " ✓" if self.downloaded else ""
        return f"Spectrum({self.spectrum_name}, {self.grating}{snr}{cf}{dl})"


# ---------------------------------------------------------------------------
# SpectrumCollection — numpy-style filterable collection of Spectrum objects
# ---------------------------------------------------------------------------

class SpectrumCollection:
    """Filterable collection of :class:`Spectrum` objects.

    Supports numpy-style boolean indexing on any attribute::

        prism = obj.spectra[obj.spectra.grating == 'PRISM']
        ember = obj.spectra[obj.spectra.program == 'ember']
        high_snr = obj.spectra[obj.spectra.signal_to_noise > 10]

    Integer indexing returns a single :class:`Spectrum`. Iteration yields
    individual :class:`Spectrum` instances.
    """

    def __init__(self, spectra: List[Spectrum]):
        self._spectra = list(spectra)

    # --- Attribute access returns numpy arrays for filtering ---

    @property
    def spectrum_id(self) -> np.ndarray:
        return np.array([s.spectrum_id for s in self._spectra])

    @property
    def spectrum_name(self) -> np.ndarray:
        return np.array([s.spectrum_name for s in self._spectra])

    @property
    def object_id(self) -> np.ndarray:
        return np.array([s.object_id for s in self._spectra])

    @property
    def object_name(self) -> np.ndarray:
        return np.array([s.object_name for s in self._spectra])

    @property
    def target_name(self) -> np.ndarray:
        return np.array([s.target_name for s in self._spectra])

    @property
    def grating(self) -> np.ndarray:
        return np.array([s.grating for s in self._spectra])

    @property
    def program(self) -> np.ndarray:
        return np.array([s.program for s in self._spectra])

    @property
    def observation(self) -> np.ndarray:
        return np.array([s.observation for s in self._spectra])

    @property
    def field(self) -> np.ndarray:
        return np.array([s.field for s in self._spectra])

    @property
    def signal_to_noise(self) -> np.ndarray:
        return np.array([s.signal_to_noise for s in self._spectra], dtype=float)

    @property
    def exposure_time(self) -> np.ndarray:
        return np.array([s.exposure_time for s in self._spectra], dtype=float)

    @property
    def redshift_auto(self) -> np.ndarray:
        return np.array([s.redshift_auto for s in self._spectra], dtype=float)

    @property
    def do_not_use(self) -> np.ndarray:
        return np.array([s.do_not_use for s in self._spectra], dtype=bool)

    @property
    def wave_min(self) -> np.ndarray:
        return np.array([s.wave_min for s in self._spectra], dtype=float)

    @property
    def wave_max(self) -> np.ndarray:
        return np.array([s.wave_max for s in self._spectra], dtype=float)

    @property
    def gap_min(self) -> np.ndarray:
        return np.array([s.gap_min for s in self._spectra], dtype=float)

    @property
    def gap_max(self) -> np.ndarray:
        return np.array([s.gap_max for s in self._spectra], dtype=float)

    @property
    def extraction(self) -> np.ndarray:
        return np.array([s.extraction for s in self._spectra])

    def _known(self, name: str) -> np.ma.MaskedArray:
        """A bool column, masked where the value is not recorded: such a
        spectrum is in neither ``col[col.x]`` nor ``col[~col.x]``."""
        values = [getattr(s, name) for s in self._spectra]
        return np.ma.MaskedArray([bool(v) for v in values], mask=[v is None for v in values], dtype=bool)

    @property
    def has_stuck_shutter(self) -> np.ma.MaskedArray:
        return self._known("has_stuck_shutter")

    @property
    def has_bkg_override(self) -> np.ma.MaskedArray:
        return self._known("has_bkg_override")

    @property
    def cfpipe_version(self) -> np.ndarray:
        return np.array([s.cfpipe_version for s in self._spectra])

    @property
    def crds_context(self) -> np.ndarray:
        return np.array([s.crds_context for s in self._spectra])

    @property
    def cal_version(self) -> np.ndarray:
        return np.array([s.cal_version for s in self._spectra])

    @property
    def reduced_at(self) -> np.ndarray:
        return np.array([s.reduced_at for s in self._spectra])

    @property
    def downloaded(self) -> np.ndarray:
        return np.array([s.downloaded for s in self._spectra])

    @property
    def gratings(self) -> List[str]:
        """Unique gratings available in this collection."""
        return sorted(set(s.grating for s in self._spectra))

    @property
    def programs(self) -> List[str]:
        """Unique programs available in this collection."""
        return sorted(set(s.program for s in self._spectra if s.program))

    @property
    def observations(self) -> List[str]:
        """Unique observations available in this collection."""
        return sorted(set(s.observation for s in self._spectra if s.observation))

    @property
    def fields(self) -> List[str]:
        """Unique fields available in this collection."""
        return sorted(set(s.field for s in self._spectra if s.field))

    def provenance(self) -> ProvenanceSummary:
        """Summarise provenance across the collection as a :class:`ProvenanceSummary`.

        Reports the distinct ``(cfpipe_version, crds_context, cal_version)``
        values with counts and the ``reduced_at`` range, and flags whether the
        sample is calibration-homogeneous — answering "does this whole sample
        share one pipeline version and CRDS context?" without opening any FITS::

            obj.spectra.provenance()           # printable summary
            obj.spectra.provenance().homogeneous
        """
        reduced = _provenance_counts(s.reduced_at for s in self._spectra)
        stamps = sorted(reduced.keys())
        reduced_range = (stamps[0], stamps[-1]) if stamps else (None, None)
        return ProvenanceSummary(
            n=len(self._spectra),
            cfpipe_versions=_provenance_counts(s.cfpipe_version for s in self._spectra),
            crds_contexts=_provenance_counts(s.crds_context for s in self._spectra),
            cal_versions=_provenance_counts(s.cal_version for s in self._spectra),
            reduced_at_range=reduced_range,
        )

    # --- Indexing ---

    def __getitem__(self, key):
        if isinstance(key, (int, np.integer)):
            return self._spectra[key]
        if isinstance(key, np.ndarray) and key.dtype == bool:
            return SpectrumCollection(
                [s for s, m in zip(self._spectra, key) if m]
            )
        if isinstance(key, slice):
            return SpectrumCollection(self._spectra[key])
        raise TypeError(f"Unsupported index type: {type(key)}")

    # --- Container protocol ---

    def __len__(self) -> int:
        return len(self._spectra)

    def __iter__(self):
        return iter(self._spectra)

    def __bool__(self) -> bool:
        return len(self._spectra) > 0

    def to_table(self) -> "Table":
        """Convert to an astropy Table."""
        from astropy.table import Table as AstropyTable

        if not self._spectra:
            return AstropyTable()
        rows = [
            {
                "spectrum_id": s.spectrum_id,
                "spectrum_name": s.spectrum_name,
                "target_name": s.target_name,
                "object_id": s.object_id,
                "object_name": s.object_name,
                "program": s.program,
                "observation": s.observation,
                "field": s.field,
                "grating": s.grating,
                "signal_to_noise": s.signal_to_noise,
                "exposure_time": s.exposure_time,
                "cfpipe_version": s.cfpipe_version,
                "crds_context": s.crds_context,
                "cal_version": s.cal_version,
                "date_obs": s.date_obs,
                "reduced_at": s.reduced_at,
                "redshift_auto": s.redshift_auto,
                "do_not_use": s.do_not_use,
                "wave_min": s.wave_min,
                "wave_max": s.wave_max,
                "gap_min": s.gap_min,
                "gap_max": s.gap_max,
                "extraction": s.extraction,
                "has_stuck_shutter": s.has_stuck_shutter,
                "has_bkg_override": s.has_bkg_override,
                "local_path": s.local_path,
            }
            for s in self._spectra
        ]
        return AstropyTable(rows=rows)

    def __repr__(self) -> str:
        n = len(self._spectra)
        if n == 0:
            return "SpectrumCollection(empty)"

        sid_width = max(max(len(s.spectrum_name) for s in self._spectra), len("spectrum_name"))
        grat_width = max(max(len(s.grating) for s in self._spectra), len("grating"))

        header = (
            f"{'spectrum_name':<{sid_width}}  {'grating':<{grat_width}}"
            f"  {'SNR':>7}  {'exp_time':>8}  {'local':>5}"
        )
        sep = "-" * len(header)

        lines = [f"SpectrumCollection ({n} spectra)", header, sep]
        for s in self._spectra:
            snr = f"{s.signal_to_noise:7.1f}" if s.signal_to_noise is not None else "      -"
            exp = f"{s.exposure_time:8.0f}" if s.exposure_time is not None else "       -"
            dl = "    Y" if s.downloaded else "    -"
            lines.append(
                f"{s.spectrum_name:<{sid_width}}  {s.grating:<{grat_width}}"
                f"  {snr}  {exp}  {dl}"
            )

        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Object — sky-object with full context (cross-program)
# ---------------------------------------------------------------------------

@dataclass
class Object:
    """A sky-object — the primary CAMPFIRE query target.

    Groups all spectra at a single sky position across programs. Use
    :attr:`spectra` (a :class:`SpectrumCollection`) to access or filter
    the associated spectra, and :attr:`photometry` for broadband
    photometry.

    Attributes
    ----------
    object_id : int or None
        The object's numeric identifier in this catalog.
    object_name : str
        The object's name (IAU-style, e.g. ``'J001402.86-302218.7'``).
    ra : float
        Right ascension (degrees).
    dec : float
        Declination (degrees).
    field : str
        Field name.
    redshift : float or None
        Best redshift estimate (inspected > auto).
    redshift_auto : float or None
        Automated redshift-fit estimate.
    redshift_inspected : float or None
        User-inspected redshift, if set.
    redshift_quality : int
        Inspection quality code; see :class:`campfire.flags.RedshiftQuality`
        (0=not inspected, 1=impossible, 2=tentative, 3=probable, 4=secure).
        Note that 1 (impossible) forces :attr:`redshift` to ``None``.
    n_spectra : int
        Number of spectra associated with this object.
    programs : list of str
        Program slugs with data for this object.
    tags : list of str
        Tag / list slugs this object belongs to (e.g. ``['lrd', 'blagn']``).
    max_snr : float or None
        Highest per-spectrum SNR.
    max_exposure_time : float or None
        Longest per-spectrum exposure time.
    has_photometry : bool
        Whether broadband photometry is available.
    photo_z : float or None
    photo_z_err_lo : float or None
    photo_z_err_hi : float or None
    spectra : SpectrumCollection
        All spectra for this object.
    photometry : Photometry or None
        Photometric measurements, or None if not available.
    """

    object_id: Optional[int]
    object_name: str
    ra: float
    dec: float
    field: str = ""
    redshift: Optional[float] = None
    redshift_auto: Optional[float] = None
    redshift_inspected: Optional[float] = None
    redshift_quality: int = 0
    n_spectra: int = 0
    programs: List[str] = dc_field(default_factory=list)
    tags: List[str] = dc_field(default_factory=list)
    max_snr: Optional[float] = None
    max_exposure_time: Optional[float] = None
    has_photometry: bool = False
    photo_z: Optional[float] = None
    photo_z_err_lo: Optional[float] = None
    photo_z_err_hi: Optional[float] = None
    spectra: SpectrumCollection = dc_field(
        default_factory=lambda: SpectrumCollection([]), repr=False
    )
    photometry: Optional[Photometry] = dc_field(default=None, repr=False)

    def __repr__(self) -> str:
        z = f"z={self.redshift:.4f}, " if self.redshift is not None else ""
        gratings = ", ".join(self.spectra.gratings) if self.spectra else ""
        parts = [
            f"Object({self.object_name}, {z}{self.field})",
            f"  {self.n_spectra} spectra ({gratings})",
        ]
        if self.tags:
            parts.append(f"  tags: {', '.join(self.tags)}")
        if self.photometry:
            parts.append(f"  {self.photometry!r}")
        return "\n".join(parts)

    @classmethod
    def from_dict(
        cls,
        d: dict,
        opener: Optional[Callable] = None,
        photometry_record: Optional[dict] = None,
    ) -> "Object":
        """Build from a store object dict (with embedded spectra list).

        Parameters
        ----------
        d : dict
            Row from ``LocalStore.get_object()`` / ``query_objects()`` with a
            ``spectra`` list of per-spectrum dicts.
        opener : callable, optional
            Callable ``(spectrum_name) -> SpectrumData`` used for
            ``Spectrum.open()``. Typically ``client.open_spectrum``.
        photometry_record : dict, optional
            Cross-match with its ``bands`` from
            ``LocalStore.get_photometry_for_object()``; pass ``None`` to leave
            :attr:`photometry` unset.
        """
        spectra_dicts = d.get("spectra") or []
        obj_id = d.get("object_id")
        obj_name = d.get("object_name") or ""

        spectra = [
            Spectrum(
                spectrum_id=s.get("spectrum_id"),
                spectrum_name=s.get("spectrum_name") or "",
                object_id=s.get("object_id") if s.get("object_id") is not None else obj_id,
                object_name=s.get("object_name") or obj_name,
                grating=s.get("grating", ""),
                program=s.get("program") or s.get("program_slug"),
                observation=s.get("observation"),
                field=s.get("field"),
                target_name=s.get("target_name"),
                signal_to_noise=s.get("signal_to_noise"),
                exposure_time=s.get("exposure_time"),
                cfpipe_version=s.get("cfpipe_version"),
                crds_context=s.get("crds_context"),
                cal_version=s.get("cal_version"),
                date_obs=s.get("date_obs"),
                reduced_at=s.get("reduced_at"),
                redshift_auto=s.get("redshift_auto"),
                do_not_use=bool(s.get("do_not_use")),
                wave_min=s.get("wave_min"),
                wave_max=s.get("wave_max"),
                gap_min=s.get("gap_min"),
                gap_max=s.get("gap_max"),
                extraction=s.get("extraction"),
                has_stuck_shutter=s.get("has_stuck_shutter"),
                has_bkg_override=s.get("has_bkg_override"),
                fits_path=s.get("fits_path"),
                local_path=s.get("local_path"),
                _opener=opener,
            )
            for s in spectra_dicts
        ]

        photometry = Photometry.from_record(photometry_record) if photometry_record else None

        return cls(
            object_id=obj_id,
            object_name=obj_name,
            ra=d.get("ra", 0.0) or 0.0,
            dec=d.get("dec", 0.0) or 0.0,
            field=d.get("field", "") or "",
            redshift=d.get("redshift"),
            redshift_auto=d.get("redshift_auto"),
            redshift_inspected=d.get("redshift_inspected"),
            redshift_quality=d.get("redshift_quality", 0) or 0,
            n_spectra=d.get("n_spectra") or len(spectra),
            programs=list(d.get("programs") or []),
            tags=list(d.get("tags") or []),
            max_snr=d.get("max_snr"),
            max_exposure_time=d.get("max_exposure_time"),
            has_photometry=bool(d.get("has_photometry")),
            photo_z=d.get("photo_z"),
            photo_z_err_lo=d.get("photo_z_err_lo"),
            photo_z_err_hi=d.get("photo_z_err_hi"),
            spectra=SpectrumCollection(spectra),
            photometry=photometry,
        )
