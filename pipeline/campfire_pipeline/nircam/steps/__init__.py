"""
Per-step modules for the NIRCam pipeline.

Each module owns one logical step NIRCam alone runs (detector1, jackknife,
persistence, wisp, image2, edge, bkg, diag_striping, wcs_shift, bad_pixel,
spike_mask). Steps operate on the canonical per-exposure FITS file at
``field.get_exposure_path(rootname, filter)`` and stamp a ``CFP_<step>``
keyword via ``common.io.atomic_save`` once they finish.

The steps every imaging instrument runs (apply_masks, outlier, resample,
preview) are in ``campfire_pipeline.imaging.steps``; their names here are
aliases of those modules.
"""
