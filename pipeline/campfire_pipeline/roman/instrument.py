"""Roman WFI imaging, as the shared code sees it (``imaging/instrument.py``)."""

from campfire_pipeline.imaging.instrument import Instrument, Step

INSTRUMENT = Instrument(
    name='romanwfi',
    process=[
        # ingest has no parameters today (a fixed conversion of the Level 2
        # file); it is hashed so its card is paired like the others and a
        # parameter added later is covered
        Step('ingest', 'CFP_ING', hashed=True),
        Step('bkg', 'CFP_BKG', hashed=True),
        Step('detect', 'CFP_SRC'),
        Step('preview', 'CFP_PREV'),
    ],
    combine=[
        Step('apply_mask', 'CFP_MASK'),
        Step('outlier', 'CFP_OUT', hashed=True),
        Step('resample'),
    ],
)
