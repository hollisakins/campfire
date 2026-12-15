"""NIRCam imaging, as the shared code sees it (``imaging/instrument.py``)."""

from campfire_pipeline.imaging.instrument import Instrument, Step

INSTRUMENT = Instrument(
    name='nircam',
    process=[
        Step('detector1', 'CFP_DET1', hashed=True, crds=True),
        # jackknife must sit between detector1 (creates the _jump.fits
        # sidecar) and persistence (deletes it): the GROUPDQ patterns it needs
        # exist only in that window.
        Step('jackknife', 'CFP_JACK', hashed=True, enabled_default=True,
             crds=True),
        Step('persistence', 'CFP_PERS', hashed=True),
        # wisp runs in the rate frame and resolves its own flat
        Step('wisp', 'CFP_WISP', hashed=True, crds=True),
        Step('image2', 'CFP_IMG2', hashed=True, crds=True),
        # edge runs before bkg so its DQ feeds the background mask
        Step('edge', 'CFP_EDGE', hashed=True),
        Step('bkg', 'CFP_BKG', hashed=True),
        Step('diag_striping', 'CFP_DIAG', hashed=True, enabled_default=False),
        # wcs_shift only moves the astrometry, which the WCS hash covers
        Step('wcs_shift', 'CFP_SHFT'),
        Step('preview', 'CFP_PREV'),
    ],
    combine=[
        Step('apply_mask', 'CFP_MASK'),
        Step('spike_mask', 'CFP_SPKE', hashed=True, enabled_default=False),
        Step('bad_pixel', 'CFP_BPIX', hashed=True, enabled_default=False),
        Step('outlier', 'CFP_OUT', hashed=True),
        # resample stamps the mosaic (CMPFRVER and the manifest's config
        # hash), not the exposures
        Step('resample'),
    ],
)
