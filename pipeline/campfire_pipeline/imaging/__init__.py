"""Instrument-neutral imaging machinery, shared by every imaging instrument.

Tile and footprint geometry, mosaic manifests and naming, combine flag files,
the tile drizzle, exposure maps, mosaic background subtraction, reference
catalogs and the neutral parts of the astrometric alignment live here. Nothing
in this package may import an instrument package (``campfire_pipeline.nircam``)
at module top: instruments depend on ``imaging``, never the reverse.

Modules that used to live under ``campfire_pipeline.nircam`` keep their old
import path as an alias of the module here (the same module object), so
existing imports and monkeypatches are unaffected.
"""
