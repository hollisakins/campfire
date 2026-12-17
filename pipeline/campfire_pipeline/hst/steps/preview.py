"""preview: the quick-look PNGs of an HST detector file, for review.

The pair every imaging instrument writes beside the canonical file
(``imaging/steps/preview.py``: a thumbnail and the full-resolution canvas a
mask editor draws on, both the signal-to-noise per pixel on one stretch),
rendered by the same code.

What is HST's own: a pixel that is ``DO_NOT_USE`` is drawn at zero, the noise
floor. A single ACS/WFC exposure carries tens of thousands of cosmic-ray
hits, flagged by ``crreject`` and still in ``SCI``; drawn, they would be all
a reviewer sees. Masks are not blanked, so a satellite trail stays visible
under its mask.

Last process step. Reads pixels only; stamps ``CFP_PREV``.
"""

import os

import numpy as np

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import atomic_save, log
from campfire_pipeline.imaging.steps.preview import preview_paths, render

PREVIEW_KIND = 'snr-clean'


def preview_step(exposure_file, field=None, step_config=None, overwrite=False,
                 status=None):
    """Render the two preview PNGs of one canonical detector file."""
    from campfire_pipeline.hst.exposure import Model

    rootname = os.path.basename(exposure_file).removesuffix('.fits')
    thumb, full = preview_paths(exposure_file)
    if (not overwrite and os.path.exists(thumb) and os.path.exists(full)
            and str(cfp.step_value(exposure_file, 'CFP_PREV') or ''
                    ).startswith(PREVIEW_KIND)):
        log(f"Skipping preview on {rootname}: CFP_PREV already set")
        return
    log(f"Rendering preview for {rootname}")
    with Model(exposure_file) as model:
        usable = (model.dq & np.uint32(1)) == 0
        render(np.where(usable, model.data, 0.0), model.err, thumb, full,
               step_config or {})
        atomic_save(model, exposure_file, header_updates=cfp.format(
            keyset=cfp.HST, CFP_PREV=PREVIEW_KIND))
