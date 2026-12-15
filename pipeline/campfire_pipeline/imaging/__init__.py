"""Instrument-neutral imaging machinery, shared by every imaging instrument.

Tile and footprint geometry, mosaic manifests and naming, combine flag files,
the tile drizzle, exposure maps, mosaic background subtraction, reference
catalogs and the neutral parts of the astrometric alignment live here. Nothing
in this package may import an instrument package (``campfire_pipeline.nircam``,
``.miri``, ``.roman``), at module top or inside a function: instruments depend
on ``imaging``, never the reverse. The one exception is the table in
``exposure.py`` that names each instrument's exposure adapter, which is how an
instrument is found without being imported. ``tests/test_imaging_is_neutral.py``
holds this.

Modules that used to live under ``campfire_pipeline.nircam`` keep their old
import path as an alias of the module here (the same module object), so
existing imports and monkeypatches are unaffected.
"""
