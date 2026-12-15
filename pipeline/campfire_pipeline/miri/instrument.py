"""MIRI imaging, as the shared code sees it (``imaging/instrument.py``)."""

from campfire_pipeline.imaging.instrument import (
    OUTLIER, RESAMPLE, Instrument, Step,
)

INSTRUMENT = Instrument(
    name='miri',
    runners='campfire_pipeline.miri.orchestrate:_RUNNERS',
    # the align settings are NIRCam's; [miri.align] names what differs
    config_from={'align': 'nircam'},
    process=[
        Step('detector1', 'CFP_DET1', hashed=True, crds=True),
        Step('image2', 'CFP_IMG2', hashed=True, crds=True),
        Step('edge', 'CFP_EDGE', hashed=True),
        Step('apply_mask', 'CFP_MASK'),
        # superbg builds its masks with [miri.bkg.mask] and, with
        # ``pool = "auto"``, scores candidate pools through the whole bkg step
        # (miri/steps/superbg.py::_auto_pools)
        Step('superbg', 'CFP_SBKG', hashed=True, hash_with=['bkg']),
        Step('bkg', 'CFP_BKG', hashed=True),
        Step('preview', 'CFP_PREV'),
    ],
    combine=[OUTLIER, RESAMPLE],
)
