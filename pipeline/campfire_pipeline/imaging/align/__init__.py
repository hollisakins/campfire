"""Instrument-neutral parts of the astrometric ``align`` method.

``detect`` (source detection on one chip), ``footprint`` (clip a reference
catalog to an exposure's footprint), ``histmatch`` (the offset-histogram
catalog matcher), ``solve`` (the per-exposure fit), ``dva`` (differential
velocity aberration), ``tie`` (the field-wide tie between visits) and
``tiemap`` (a tie's map applied to positions and to a WCS). The layer that
reads and rewrites exposures (``apply``, ``borrow``) is still in
``campfire_pipeline.nircam.align``.

Nothing is imported here on purpose: the align modules pull in ``tweakwcs`` and
``sep``, and a caller should pay for only the one it uses.
"""
