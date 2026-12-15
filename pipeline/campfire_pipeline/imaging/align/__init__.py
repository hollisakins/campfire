"""Instrument-neutral parts of the astrometric ``align`` method.

``detect`` (source detection on one chip), ``footprint`` (clip a reference
catalog to an exposure's footprint), ``histmatch`` (the offset-histogram
catalog matcher), ``solve`` (the per-exposure fit), ``dva`` (differential
velocity aberration), ``tie`` (the field-wide tie between visits) and
``tiemap`` (a tie's map applied to positions and to a WCS), ``apply`` (the
layer that reads and rewrites JWST exposures), ``borrow`` (a filter aligned
with another filter's solution) and ``run`` (the align phase of a JWST field).

Nothing is imported here on purpose: the align modules pull in ``tweakwcs`` and
``sep``, and a caller should pay for only the one it uses.
"""
