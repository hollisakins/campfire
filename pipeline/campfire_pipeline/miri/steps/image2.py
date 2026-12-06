"""image2: rate -> flat-fielded, flux-calibrated exposure, for MIRI imaging.

Per-exposure step. ``Image2Pipeline`` with its CRDS parameters, the pipeline's
own background subtraction and resampling off (the ``superbg`` and ``bkg``
steps and the tile drizzle do those). ``[miri.image2.steps.<step>]`` overrides
a pipeline step's parameters. Mutates the canonical exposure in place and
stamps ``CFP_IMG2``.
"""

import os

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import atomic_save, log


def image2_step(exposure_file, field, step_config, overwrite=False,
                status=None):
    """Run image2 on one canonical exposure."""
    from jwst.pipeline import calwebb_image2

    rootname = os.path.basename(exposure_file).removesuffix('.fits')
    if cfp.should_skip(exposure_file, 'CFP_IMG2', rootname,
                       'image2', status, overwrite):
        return

    log(f"Running image2 on {rootname}")
    steps = {k: dict(v) for k, v in step_config.get('steps', {}).items()}
    steps.setdefault('bkg_subtract', {})['skip'] = True
    steps.setdefault('resample', {})['skip'] = True

    result = calwebb_image2.Image2Pipeline.call(
        exposure_file, output_dir=os.path.dirname(exposure_file),
        save_results=False, steps=steps)
    if isinstance(result, list):
        if len(result) != 1:
            raise RuntimeError(
                f"Expected single Image2Pipeline result for {rootname}, "
                f"got {len(result)}")
        result = result[0]

    atomic_save(result, exposure_file,
                header_updates=cfp.format(keyset=cfp.MIRI, CFP_IMG2=None))
    result.close()
    log(f"image2 done: {rootname}")
