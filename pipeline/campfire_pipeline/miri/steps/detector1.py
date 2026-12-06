"""detector1: uncal ramp -> canonical rate exposure, for MIRI imaging.

Per-exposure step. Runs ``Detector1Pipeline`` with the parameters CRDS
delivers for the exposure, which is what the published MIRI survey reductions
do, plus the overrides in ``[miri.detector1]``:

* ``[miri.detector1.steps.<step>]`` is passed to that pipeline step for every
  exposure;
* ``[miri.detector1.shower_jump]`` is passed to the ``jump`` step for the
  filters in ``shower_filters``. Cosmic-ray showers are a short-wavelength
  problem: where the thermal background is low they stand out of the noise,
  and SMILES applies the shower correction from F560W to F1500W only.

The result is saved to the canonical exposure path with ``CFP_DET1`` and the
CAMPFIRE version, as for NIRCam.
"""

import os

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import atomic_save, log
from campfire_pipeline.config import deep_merge


def step_parameters(filtname, step_config):
    """The ``steps`` dict handed to ``Detector1Pipeline`` for one filter."""
    steps = {k: dict(v) for k, v in step_config.get('steps', {}).items()}
    shower_filters = [f.lower() for f in step_config.get('shower_filters', [])]
    if filtname.lower() in shower_filters:
        steps['jump'] = deep_merge(steps.get('jump', {}),
                                   dict(step_config.get('shower_jump', {})))
    return steps


def detector1_step(uncal_file, field, step_config, overwrite=False,
                   status=None, reduction_version=None):
    """Run detector1 on one uncal file and write the canonical exposure."""
    from jwst.pipeline import calwebb_detector1

    filtname = uncal_file.split('/')[-2]
    rootname = os.path.basename(uncal_file).removesuffix('_uncal.fits')
    output_dir = field.filter_dir(filtname)
    canonical = field.get_exposure_path(rootname, filtname)

    if os.path.exists(canonical) and cfp.should_skip(
            canonical, 'CFP_DET1', rootname, 'detector1', status, overwrite):
        return

    log(f"Running detector1 on {rootname}")
    result = calwebb_detector1.Detector1Pipeline.call(
        uncal_file, output_dir=output_dir, save_results=False,
        steps=step_parameters(filtname, step_config))
    if result is None:
        return

    header_updates = cfp.format(keyset=cfp.MIRI, CFP_DET1=None)
    if reduction_version:
        header_updates['CMPFRVER'] = (
            reduction_version, 'CAMPFIRE git commit (or pinned version)')
        header_updates['CMPFRTIM'] = (
            cfp.iso_now(), 'UTC date/time of CAMPFIRE reduction (ISO 8601)')
    atomic_save(result, canonical, header_updates=header_updates)
    result.close()
    log(f"Saved {os.path.basename(canonical)} (CFP_DET1)")
