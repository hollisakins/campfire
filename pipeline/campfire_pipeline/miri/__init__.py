"""MIRI imaging reduction.

Built on ``campfire_pipeline.imaging`` and on the NIRCam steps that apply to
any JWST imaging exposure (``detector1``, ``image2``, ``edge``, ``outlier``,
``resample``). What is MIRI's own: the super-background (``superbg``), the
detector regions and readout terms handed to the shared background chain
(``readout``), and the step parameters.
"""
