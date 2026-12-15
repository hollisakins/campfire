# Setting up a field

## Raw data

```bash
cfpipe download --program 1837 --instrument nircam --obs-id 1 --obs-id 2 --filters f444w
```

Files land in `$CAMPFIRE_ROOT/raw/nircam/<PID>/<filter>/*_uncal.fits`. Proprietary
data needs a MAST token (`--token` or `$MAST_API_TOKEN`). `--dry-run` lists what
would be fetched.

`cfpipe nircam discover --field <field> --radius 30` lists the programs MAST
holds within 30 arcmin of the field's tangent point (`--center RA DEC` for
another center) and the `files` line that would add the ones not in the config.
It needs only the field's tiling, so it is the first thing to run on a new
field; later, `discover --field <field>` alone repeats the search and marks new
programs. It changes nothing.

`cfpipe nircam download --field <field>` then fetches what the field's `files`
select (less `skip`, in its filters) and is not on disk.

With a CAMPFIRE account, `campfire config pull --fields` writes the database's
field definitions into your `fields.toml`. Use the production fields as worked
examples.

## The `fields.toml` entry

```toml
config_version = 2                # first line of the file, once

[myfield.tiling.main]             # a grid of tiles: see "Tiles" below
    tangent_point = [34.3689275, -5.200961666667]
    rotation = 0
    [myfield.tiling.main.tiles.main.30mas]
        crpix = [20899.5, 15999.5]
        naxis = [41800, 32000]

[myfield.nircam]
    filters = ['f115w', 'f150w', 'f277w', 'f444w']
    files = [
        'jw01837{001,002,008}',   # PID + observation numbers; brace lists expand
        'jw06434',                # every entry starts with jw + 5-digit PID
    ]
    skip = ['jw01837002006_02201_00002']   # dropped from every step

    [myfield.nircam.align]        # a per-field step override
        refcat  = "myfield_f444w_plus_lsdr10_refcat.ecsv"
```

A file without `config_version = 2` is an older shape and is refused; the error
says how to convert it.

- **`files`** are prefixes of uncal rootnames (`jwPPPPPOOOVVV_...`); the pipeline
  appends `*_uncal.fits`, so `'jw06434'` selects the whole program. The PID is how
  the raw directory is found, so a pattern without one is rejected. Select by
  observation number to keep out parallels or other pointings of the same program.
- **`filters`** is the default list; `--filters` narrows a run.
- **Per-field step overrides**: a table named after a step, inside the
  instrument's table, is merged over `config.toml` for this field only (package
  default → `config.toml` → `[<field>.nircam.<step>]`).
- **`[[<field>.nircam.wcs_shift]]`** (array of tables: `delta_ra`, `delta_dec` in degrees,
  optional `delta_roll`, `scale`) shifts exposures whose pointing is too far off
  for align to recover. It runs before align.
- **`[<field>.nircam.epochs.<name>]`** (`files = [...]` and/or
  `date_range = ["YYYY-MM-DD", "YYYY-MM-DD"]`) defines a subset for a separate
  mosaic: `combine --epoch <name>`, which appends the epoch to the mosaic name.
  Only combine uses epochs. Combine the full field before the epochs: an epoch
  tile whose exposures are all of the full mosaic's (a filter only that epoch
  observed) is written as symlinks to the full mosaic, not drizzled again, so
  you can run `--epoch` over every filter.
- **`[<field>.nircam.diag_striping]`** corrects diagonal scattered-light stripes from an
  off-axis star. Opt-in, and the angle window must be tuned per field. Keep the
  window narrow so frames without the feature are still skipped, and judge it by
  the residual images, not the rms.
- **`[<field>.nircam.rgb]`** is read only by `cfpipe nircam rgb`.

## Tiles

A tile is the output WCS of a mosaic. Tiles belong to a **grid**
(`[<field>.tiling.<grid>]`), which is one tangent plane: a TAN projection at the
grid's `tangent_point` with its `rotation` (position angle of the output +y
axis, east of north). A tile (`[<field>.tiling.<grid>.tiles.<tile>.<scale>mas]`)
gives, at one pixel scale, `crpix` (FITS 1-indexed) and `naxis` (`[nx, ny]`).
Other pixel scales are derived. Exposures are assigned to tiles by footprint
overlap. Tile names are unique in a field. The tiling is shared by the field's
instruments.

**Sizing a single tile**: run the helper, which reads every selected uncal's
`S_REGION` footprint and prints the block to paste:

```bash
python .claude/skills/nircam-reduction/size_tile.py --field myfield --tile main --margin 6
python .claude/skills/nircam-reduction/size_tile.py --field myfield --tile main --rotation 20
```

Size over all the field's filters (the default): different filters often come
from different visits and cover different areas. On MACS0647 the helper with a 6″
margin reproduces the production tile to within a few pixels.

**Gridding a large field**: give every tile the same tangent point and rotation
and step `crpix` by whole pixels, so tiles are pixel-aligned with each other and
overlap by about an arcminute. COSMOS uses 20 tiles of 19200 × 24910 px at
rotation 20°, with x steps of 17300 px and y steps of 23081 px. `crpix` then lies
outside the array, because the tangent point is the field centre.

A tile on another tangent point or rotation is another grid, as COSMOS `primer`
is: a grid of one tile. A field with more than one grid names the main one
(`[<field>.tiling]`, `default = "<grid>"`). The default grid's tiles are the
web map composite, what a reference catalog is extracted on, and what
`combine` builds when no tile is named. Build another grid with `--grid <grid>`
or its tiles with `--tiles`.

A grid can also be made by rule (`scheme = 1` with `pixel_scale`, `naxis` and
`overlap`; see `pipeline/fields.example.toml`): its tiles are named
`<grid>x50y50` and so on. `combine` builds the ones the field's exposures on
disk touch; `--tiles` names others (`cosx50y50`, or a block `cosx49-51y49-51`).
`cfpipe nircam status --field <field> --by tile` lists the tiles the data touch
and where each stands.
`$CAMPFIRE_ROOT/reference/fields/<field>/tiling.toml` records every tile built; a run stops if a rule or sky-map tile no longer
resolves to what is recorded there.

**Memory**: resampling holds the whole tile in memory, and the drizzle context
cube costs `tile area × 4 B × ceil(N_inputs / 32)`. Keep tiles to about 0.5 Gpix
(COSMOS tiles are 0.48 Gpix) unless the machine is very large. If a tile doesn't
fit, `[nircam.resample].write_context = false` (campfire resample backend only)
drops the context cube, which nothing downstream reads.

## Settings production uses

These differ from the package defaults in the production `config.toml`:

```toml
[nircam.outlier]
    implementation = "campfire"    # CAMPFIRE's own per-visit drizzle / median / blot
    grow_large_regions = true      # grows detector-fixed artifact masks (scattered-light arcs)

[nircam.resample]
    implementation = "campfire"    # CAMPFIRE-native drizzle
```

Per-field overrides live in each field's `fields.toml` entry, for example a looser
`[<field>.nircam.align].max_residual_arcsec = 0.2` on cluster fields and
`grow_large_regions = false` on MACS0647. The CRDS context is
`[environment].CRDS_CONTEXT` in `config_default.toml`; changing it is a
Calibration change (see `pipeline/AGENTS.md`).
