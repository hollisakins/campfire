"""Roman WFI imaging, as the shared code sees it (``imaging/instrument.py``)."""

from campfire_pipeline.imaging.instrument import (
    APPLY_MASK, OUTLIER, RESAMPLE, Instrument, Step,
)

INSTRUMENT = Instrument(
    name='romanwfi',
    runners='campfire_pipeline.roman.orchestrate:_RUNNERS',
    # the align settings are NIRCam's; [romanwfi.align] names what differs
    config_from={'align': 'nircam'},
    process=[
        # ingest has no parameters today (a fixed conversion of the Level 2
        # file); it is hashed so its card is paired like the others and a
        # parameter added later is covered
        Step('ingest', 'CFP_ING', hashed=True),
        Step('bkg', 'CFP_BKG', hashed=True),
        Step('detect', 'CFP_SRC'),
        Step('preview', 'CFP_PREV'),
    ],
    # a Roman field applies its masks in the flag files, so apply_mask
    # writes nothing here; it is listed for its card
    combine=[APPLY_MASK, OUTLIER, RESAMPLE],
)
