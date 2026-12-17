"""ACS/WFC and WFC3/IR imaging, as the shared code sees them
(``imaging/instrument.py``). Two instruments, one package."""

from campfire_pipeline.imaging.instrument import (
    APPLY_MASK, OUTLIER, RESAMPLE, Instrument, Step,
)

_RUNNERS = 'campfire_pipeline.hst.orchestrate:_RUNNERS'

# WFC3/IR only: charge a filled pixel keeps releasing into later exposures
_PERSIST = Step('persist', 'CFP_PERS', hashed=True)

INSTRUMENTS = {
    name: Instrument(
        name=name,
        runners=_RUNNERS,
        process=[
            # RAW -> calibrated, with the distortion, one file per detector
            Step('calibrate', 'CFP_CAL', hashed=True),
            # per visit: AstroDrizzle's rejection, on copies in electrons
            Step('crreject', 'CFP_CR', hashed=True),
            *([_PERSIST] if name == 'wfc3ir' else []),
            Step('bkg', 'CFP_BKG', hashed=True),
            # writes region files beside the masks, not pixels
            Step('trails', 'CFP_TRL'),
            Step('preview', 'CFP_PREV'),
        ],
        # every instrument's combine; the mosaics share NIRCam's tiles and
        # scale, so its settings apply and an HST section names what differs
        combine=[APPLY_MASK, OUTLIER, RESAMPLE],
        config_from={'apply_mask': 'nircam', 'outlier': 'nircam',
                     'resample': 'nircam'},
    )
    for name in ('acswfc', 'wfc3ir')
}
