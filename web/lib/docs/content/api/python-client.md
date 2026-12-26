# Python Client

Reference for the `Campfire` class and its data classes.

<!-- live -->

[Getting Started](/docs/api/getting-started) goes through a first session step by step, and [Recipes](/docs/api/recipes) has complete examples.

<!-- /live -->

The client needs a free account (`campfire login`, or an API key), except to read a data release already downloaded with `campfire pull ... --dr` (see [Reading a data release](#reading-a-data-release)).

The two main queries:

- **`query_objects`**: one row per object (sky position), with its redshift and redshift quality, and aggregates over its spectra (`max_snr`, `n_spectra`). Use it to select a sample.
- **`query_spectra`**: one row per spectrum, with `spectrum_name`, `grating`, `fits_path`, `do_not_use` and the pipeline versions. Use it to reach individual files.

`cf.get_object(object_name)` returns one object with its spectra attached, as an [`Object`](#object).

---

## Initialization

```python
Campfire(base_url=None, data_dir=None, auto_refresh=True, dr=None, public_only=False)
```

| Parameter | Type | Default | Description |
|---|---|---|---|
| `base_url` | str | None | API address. Defaults to `$CAMPFIRE_API_URL`, else `https://campfire-jwst.org/api/v1`. |
| `data_dir` | str or Path | None | Local data directory. Defaults to `$CAMPFIRE_ROOT`, else `~/campfire`. |
| `auto_refresh` | bool | True | Refresh the login token automatically when it expires. |
| `dr` | str | None | A data release's tag. The client then reads that release from `<data_dir>/dr/<tag>/` and nothing else; see [Reading a data release](#reading-a-data-release). |
| `public_only` | bool | False | With `dr`: read the public release only, without the proprietary data pulled beside it. |

`Campfire()` without `dr` reads the newest NIRSpec [data release](/docs/releases) and prints its tag. `cf.sync()` (or `campfire sync`) fetches its catalog, and the next release once there is one. Name the release with `dr=` in work you publish, since the newest one changes.

<!-- live -->

Your account reads the live archive, so `Campfire()` reads that instead. When `<data_dir>/meta/campfire.db` exists (written by `campfire sync` or `cf.sync()`), queries are answered from that local catalog. Otherwise they go to the API, with a warning. The client reads and writes spectra under `<data_dir>/products/`, the directory the CAMPFIRE pipeline also writes to, so spectra reduced or downloaded there are not downloaded again.

```python
cf = Campfire()
print(cf.is_local)       # True when the local catalog is used
print(cf.last_synced)    # time of the last sync (ISO 8601), or None
```

<!-- /live -->

| Attribute | Description |
|---|---|
| `is_local` | `True` when a catalog on this machine is open |
| `last_synced` | Time of the last sync, or `None` |
| `dr` | The release's tag, or `None` without one |
| `release` | The release's record (tag, state, DOI, counts, dates), or `None` without one |

<!-- live -->

Pass `remote=True` to a query to send it to the API even when a local catalog is open, for example to check that the local copy is current.

<!-- /live -->

---

## Reading a data release

A data release is first downloaded with the CLI (an account is needed for this step), then read in Python without credentials:

```bash
campfire pull spec --dr nirspec-26.12          # the release's catalog
campfire pull spec --dr nirspec-26.12 --all    # and its spectra
```

```python
from campfire import Campfire

cf = Campfire(dr='nirspec-26.12')
print(cf.release['doi'])

secure = cf.query_objects(redshift_quality=[4], gratings=['PRISM'])
lines = cf.query_lines(min_quality=3)
prism = cf.query_spectra(redshift_quality=[4], gratings=['PRISM'])
spec = cf.open_spectrum(prism[0]['spectrum_name'])  # from the release's own files

print(cf.cite())
```

The release is read from `<data_dir>/dr/<tag>/` only. Tables it returns carry `meta['channel'] == 'dr'` and `meta['release'] == tag`.

If the release was pulled signed in, with access to programs that were proprietary when it was frozen, that proprietary data is kept beside the release and read with it. Every row then has a `release_part` column, `public` or `proprietary`. `Campfire(dr=tag, public_only=True)` reads the public release alone.

### `cite()`

```python
cf.cite(programs=None)
```

Returns the release's citation: its authors, the month and year it was published, its name and its DOI, as given on the release's page and in its `CITATION.txt`. Proprietary data read with the release is named on a separate line, by its programs and the pipeline versions they were reduced with. See [Citing a release](/docs/releases#citing-a-release).

### Differences of a release

- `open_spectrum()` reads files already downloaded with `campfire pull spec --dr`, and raises `DRModeError` for others.
- `query_lines()` leaves out stale line fits by default (see [`query_lines()`](#querylines)).
- A release has no photometry and no tags.

<!-- live -->

A client that reads a release raises `DRModeError` for anything only the live archive answers:

- `download()`, and `sync()` of a client opened with `dr=` (a release's files are downloaded with `campfire pull ... --dr`);
- a query with `remote=True`, `q=`, `has_photometry=` or `tags=`;
- `sql()` of a client opened with `dr=`: it runs on the server, so use `Campfire().sql()` and name the release's schema;
- `query_exposures()`, `get_spectrum_data()` and `get_redshift_fit_data()`;
- cutouts and shutter outlines (`get_cutout`, `get_fits_cutout`, `get_cutout_figure`, `get_shutters`, `get_shutters_region`, `plot_cutout`), which are rendered from the live mosaics;
- creating, editing and deleting tags.

---

## Sync and download

### `sync()`

```python
cf.sync(show_progress=False, full=False, use_snapshot=True)
```

Copies the catalog of every program your account can read into the local catalog, as `campfire sync` does. Metadata only: no data files. The first sync starts from the server's nightly copy of the catalog; `use_snapshot=False` reads every row from the API instead, and `full=True` forces a complete sync instead of fetching only what changed.

It returns a dict with, among others, `observations` (the number of observations in the local catalog) and `stale_count` (the number of downloaded files that have since been replaced on the server).

### `download()`

```python
cf.download(observations=None, programs=None, fields=None, gratings=None,
            stale_only=False, max_workers=4, show_progress=True, force=False)
```

Downloads spectrum files, as `campfire pull spec` does. Needs a local catalog (`sync()` first).

```python
cf.download(observations=['ceers1'])                  # by observation
cf.download(programs=['capers'], gratings=['PRISM'])  # by program and grating
cf.download(fields=['cosmos'])                        # by field
cf.download(stale_only=True)                          # files replaced on the server
```

| Parameter | Type | Default | Description |
|---|---|---|---|
| `observations` | list[str] | None | Observation names |
| `programs` | list[str] | None | Program slugs |
| `fields` | list[str] | None | Fields |
| `gratings` | list[str] | None | Gratings |
| `stale_only` | bool | False | Only files replaced on the server since they were downloaded |
| `max_workers` | int | 4 | Parallel downloads |
| `force` | bool | False | Also replace files changed on your machine; yours move to `.superseded/` |

At least one of `observations`, `programs`, `fields` or `stale_only=True` is required. Each file is checked against its sha256. It returns a dict with the counts `downloaded`, `failed` and `kept` (files changed on your machine, which are not replaced) and the `bytes` downloaded.

When spectra are reduced again on the server, `sync()` detects the change by comparing the server's file hashes with those of the copies you downloaded:

```python
result = cf.sync()
if result['stale_count'] > 0:
    cf.download(stale_only=True)
```

---

<!-- /live -->

## Querying

`query_objects` and `query_spectra` take the same filters and differ in what one row is. `iter_objects` and `iter_spectra` return every matching row without paging by hand.

### `query_objects()`

Returns an `astropy.table.Table`, one row per object.

```python
cf.query_objects(
    fields=None,             # list[str], e.g. ['cosmos', 'uds']
    programs=None,           # list[str]: program slugs
    gratings=None,           # list[str], e.g. ['PRISM', 'G395M']
    observations=None,       # list[str]: observation names
    redshift_range=None,     # (min, max)
    redshift_quality=None,   # list[int | str], e.g. [3, 4] or ['probable', 'secure']
    max_snr_range=None,      # (min, max) of the object's highest spectrum S/N
    do_not_use=None,         # bool: with a spectrum marked do-not-use (True) or not marked (False)
    inspected_only=None,     # bool
    search=None,             # str: text search on the object name
    cone_search=None,        # (ra, dec, radius_arcsec), degrees and arcseconds
    limit=None,              # int: the most rows to return
    sort='object_name',      # str: sort column
    sort_dir='asc',          # 'asc' or 'desc'
)
```

Examples:

```python
# Inspected redshifts between 4 and 8 in COSMOS
results = cf.query_objects(
    fields=['cosmos'],
    redshift_range=(4.0, 8.0),
    redshift_quality=[3, 4],
    inspected_only=True,
)

# Cone search: RA, Dec in degrees, radius in arcseconds
results = cf.query_objects(cone_search=(150.0832, 2.3511, 30.0))
```

<!-- live -->

On the live archive, these arguments apply as well:

```python
cf.query_objects(
    tags=None,               # list[str]: tag slugs, e.g. ['lrd', 'blagn']
    has_photometry=None,     # bool
    staleness=None,          # bool: objects marked as needing review (local catalog only)
    remote=False,            # bool: query the API even with a local catalog
    cursor=None,             # str: next page through the API
    offset=0,                # int: deprecated positional offset (API only)
    q=None,                  # dict: a predicate tree (see below)
)
```

Through the API, a query returns one page of at most `limit` rows (1000 by default). The table's `meta['pagination']` holds `total` (on the first page) and `next_cursor` (`None` on the last page). Pass `cursor=` with the same filters and sort for the next page, or use `iter_objects()`:

```python
page = cf.query_objects(fields=['cosmos'], limit=500, remote=True)
while page.meta['pagination'].get('next_cursor'):
    page = cf.query_objects(fields=['cosmos'], limit=500, remote=True,
                            cursor=page.meta['pagination']['next_cursor'])
```

#### Predicate trees (`q=`)

`q` selects rows with a predicate tree, the same JSON the portal's Advanced Filters build and the REST API takes as `q=`. It replaces the other filter arguments and is always evaluated by the server, so it needs no local catalog. For example, objects above z = 4.9 with C III] detected at S/N ≥ 5:

```python
cf.query_objects(q={"and": [
    {"col": "redshift", "op": "gt", "v": 4.9},
    {"exists": "lines", "where": [
        {"col": "line", "op": "eq", "v": "CIII1908"},
        {"col": "snr", "op": "gte", "v": 5},
    ]},
]})
```

See [Predicate trees](/docs/api/rest#predicate-trees-q) for the node types and operators.

<!-- /live -->

### `query_spectra()`

One row per spectrum. The redshift and inspection filters (`redshift_range`, `redshift_quality`, `inspected_only`) apply through the spectrum's object; `do_not_use` applies to each spectrum: `do_not_use=False` leaves out those an inspector marked as [not to use](/docs/inspection/flags) for measurements.

```python
cf.query_spectra(
    # the filters of query_objects, plus:
    filters=None,            # NIRSpec filters, e.g. ['F070LP'] (G140M is used with F070LP or F100LP)
    cfpipe_version=None,     # str or list[str]: pipeline versions
    crds_context=None,       # str or list[str], e.g. 'jwst_1464.pmap'
    reduced_after=None,      # str: ISO 8601 date; spectra reduced on or after it
    sort='spectrum_name',
)
```

Columns: `spectrum_id`, `spectrum_name`, `target_name`, `object_id`, `object_name`, `grating`, `filter`, `fits_path`, `signal_to_noise`, `exposure_time`, `cfpipe_version`, `crds_context`, `cal_version`, `date_obs`, `reduced_at`, `redshift_auto`, `do_not_use`, `wave_min`, `wave_max`, `gap_min`, `gap_max`, `extraction`, `has_stuck_shutter`, `has_bkg_override`, `program_slug`, `observation`, `field`, `local_path`.

`wave_min` and `wave_max` are the first and last wavelength with valid data, and `gap_min` and `gap_max` the detector gap, in µm. `extraction`, `has_stuck_shutter` and `has_bkg_override` say [how the spectrum was made](/docs/inspection/flags#what-the-reduction-records); the last two are `None` when the exposures are not recorded.

The pipeline version, CRDS context, `jwst` version, observation date and reduction time are those of each spectrum's FITS file, so a sample can be restricted to one calibration without opening any file. `obj.spectra.provenance()` summarizes the versions and contexts of a set of spectra and says whether they differ.

<!-- live -->

`tags` applies through the spectrum's object, and `staleness` is not taken. `cfpipe_version`, `crds_context` and `reduced_after` are applied in SQL to a local catalog; through the API they filter the returned page only, so sync first to filter the whole catalog.

<!-- /live -->

```python
good = cf.query_spectra(
    gratings=['PRISM'],
    inspected_only=True,
    do_not_use=False,
)
spec = cf.open_spectrum(good[0]['spectrum_name'])
```

### `query_lines()`

```python
cf.query_lines(observations=None, gratings=None, programs=None, target_names=None,
               object_names=None, min_quality=None, exclude_stale=None, wide=True)
```

The emission-line catalog: one row per fitted spectrum, measured at the object's inspected redshift by the pipeline's line fitter. Read from the catalog on your machine only.

| Parameter | Description |
|---|---|
| `observations`, `gratings`, `programs`, `target_names`, `object_names` | Filters |
| `min_quality` | Keep fits whose inspected redshift quality is at least this (2 tentative, 3 probable, 4 secure). The pipeline fits objects of quality 3 and 4 by default. |
| `exclude_stale` | Leave out fits made before the object's redshift or the spectrum changed. Default `True` on a release, `False` otherwise. |
| `wide` | `True` (default): one column per line and quantity (`f_Halpha`, `e_Halpha`, `ew_Halpha`, `ewe_Halpha`, `flag_Halpha`, ...), as in `meta/lines.csv`. `False`: the lines of each fit in a `lines` column of dicts. |

Fluxes are in erg s⁻¹ cm⁻², equivalent widths in rest-frame Å. The line flags are described by `campfire.flags.LineFlags`.

### `sql()`

Runs one `SELECT` on the server's catalog and returns the rows as a table, with NULL masked. The tables and limits are under [SQL Access](/docs/api/sql).

```python
t = cf.sql("""
    SELECT o.object_name, o.redshift, l.flux, l.snr
    FROM objects o JOIN lines l ON l.object_id = o.object_id
    WHERE l.line = 'Halpha' AND l.snr > 50
""")
```

`t.meta['truncated']` is true when more than 50,000 rows matched.

<!-- live -->

### `query_exposures()`

The calibrated imaging exposures that cover a position, with their WCS. `radius` (arcseconds) also returns those that come that close to it. Without a position, all of a field, filter or instrument is returned.

```python
t = cf.query_exposures(34.5, -5.2, filters='f444w')
t = cf.query_exposures(34.5, -5.2, radius=2, fields='uds', instruments=['nircam', 'miri'])
```

`exposure_wcs()` makes an `astropy.wcs.WCS` of a row, distortion included, without downloading the file:

```python
wcs = cf.exposure_wcs(t[0])
x, y = wcs.all_world2pix(34.5, -5.2, 0)
```

Exposures left out of the mosaics are returned with `include_excluded=True`. The columns are those of the SQL table `exposures`.

<!-- /live -->

### `iter_objects()` and `iter_spectra()`

Return every matching row, one at a time. They take the filters of `query_objects` and `query_spectra`.

```python
for row in cf.iter_objects(redshift_range=(2.0, 4.0)):
    print(row['object_name'], row['redshift'])

secure = list(cf.iter_objects(redshift_quality=[4]))
```

<!-- live -->

With a local catalog they read it directly. Through the API they follow the cursor page by page; pages are 5000 rows unless you pass `limit=` (at most 10000).

<!-- /live -->

### `get_object()` and `get_spectrum()`

One record by name, or `None` when there is none.

```python
obj = cf.get_object('J141934.14+525238.7')                 # Object, with .spectra
row = cf.get_spectrum('capers_egs_p3_prism_clear_11585')   # dict: the catalog row
```

<!-- live -->

Through the API (no local catalog), `get_object()` returns the object without its spectra and photometry.

<!-- /live -->

---

## Working with an Object

`cf.get_object()` returns an `Object` with its spectra attached: `Object → SpectrumCollection → Spectrum → SpectrumData`.

### `Object`

```python
obj = cf.get_object('J141934.14+525238.7')
print(obj)
# Object(J141934.14+525238.7, z=6.6900, egs)
#   12 spectra (G140H, G140M, G235H, G395H, G395M, PRISM)
```

| Attribute | Type | Description |
|---|---|---|
| `object_id`, `object_name`, `field`, `ra`, `dec` | | Numeric ID, name and position (degrees) |
| `redshift`, `redshift_auto`, `redshift_inspected` | float | Adopted, automatic and inspected redshifts |
| `redshift_quality` | int | 0 (not inspected), 1 (impossible to determine), 2 (tentative), 3 (probable), 4 (secure) |
| `programs` | list[str] | Program slugs |
| `n_spectra`, `max_snr`, `max_exposure_time` | | Aggregates over the spectra |
| `spectra` | `SpectrumCollection` | The object's spectra |

<!-- live -->

An object of the live archive also has:

| Attribute | Type | Description |
|---|---|---|
| `tags` | list[str] | Tag slugs |
| `has_photometry`, `photo_z`, `photo_z_err_lo`, `photo_z_err_hi` | | Photometric match and photometric redshift |
| `photometry` | `Photometry` or `None` | Broadband photometry |

<!-- /live -->

### `SpectrumCollection`

A list of `Spectrum` objects that can be filtered like a numpy array.

```python
first = obj.spectra[0]                                   # one Spectrum

prism = obj.spectra[obj.spectra.grating == 'PRISM']      # boolean mask
high_snr = obj.spectra[obj.spectra.signal_to_noise > 10]

obj.spectra.spectrum_name    # numpy array of str
obj.spectra.signal_to_noise  # numpy array of float
obj.spectra.gratings         # sorted list of the distinct gratings

tbl = obj.spectra.to_table()
for s in obj.spectra:
    print(s.spectrum_name, s.grating, s.downloaded)
```

### `Spectrum`

One catalog row. `.open()` (or `.data`) loads its FITS file as a [`SpectrumData`](#spectrumdata).

```python
s = obj.spectra[0]
s.spectrum_name, s.grating, s.signal_to_noise, s.do_not_use, s.wave_min, s.wave_max, s.downloaded

spec = s.open()       # SpectrumData
s.plot()              # quick-look plot, the same as s.open().plot()
```

<!-- live -->

### `Photometry`

Broadband photometry as parallel arrays, with one band by name.

```python
phot = obj.photometry

phot.bands                 # ['f115w', 'f150w', 'f277w', 'f444w', ...]
phot.flux                  # numpy array, µJy
phot.flux_err              # numpy array, µJy
phot.wavelength            # numpy array, µm
phot.catalog               # name of the photometric catalog
phot.photo_z               # photometric redshift, or None

band = phot['f444w']       # (flux, flux_err, wavelength)
band.flux, band.flux_err, band.wavelength

phot.to_table()
```

<!-- /live -->

---

## Opening spectra

### `open_spectrum()`

```python
spec = cf.open_spectrum(spectrum_name)
```

Opens a spectrum as a `SpectrumData`. A downloaded file is read from disk.

<!-- live -->

Otherwise the file is downloaded and kept in the data directory, so the next call reads it from disk.

<!-- /live -->

### `SpectrumData`

| Attribute | Type | Description |
|---|---|---|
| `wavelength` | numpy array | Observed wavelength (vacuum), µm |
| `fnu`, `fnu_err` | numpy array | Flux density f_ν and its uncertainty, µJy |
| `flam`, `flam_err` | numpy array | Flux density f_λ and its uncertainty, erg s⁻¹ cm⁻² Å⁻¹ (computed from f_ν when the file has none) |
| `valid` | numpy array | True where the flux is finite and the uncertainty positive |
| `fnu_units`, `flam_units`, `wave_units` | str | Unit strings |
| `header` | dict | FITS primary header |
| `grating` | str | Grating |
| `spectrum_name` | str | Spectrum name |
| `fits_path` | str or None | Local file, when read from disk |

```python
spec = cf.open_spectrum('capers_egs_p3_prism_clear_11585')
print(spec)
# SpectrumData(capers_egs_p3_prism_clear_11585, PRISM, 419 pixels, 0.55-5.37 μm)

spec.plot()                     # f_ν
spec.plot(flux_unit='flam')     # f_λ, as the portal shows by default

import matplotlib.pyplot as plt
plt.step(spec.wavelength, spec.fnu, where='mid')

spec.header.get('EFFEXPTM')
```

Any spectrum file of the CAMPFIRE pipeline can also be opened directly:

```python
from campfire import SpectrumData
spec = SpectrumData.from_fits('ceers1_prism_clear_1027_spec.fits')
```

---

<!-- live -->

## Imaging: cutouts and shutters

Cutouts are rendered by the server from the live mosaics and kept in `<data_dir>/cutouts/` after the first request.

### `plot_cutout()`

```python
import matplotlib.pyplot as plt

fig, ax = plt.subplots(figsize=(5, 5))
cf.plot_cutout('J141934.14+525238.7', fov=3.2, ax=ax)
fig.savefig('cutout.pdf')   # the shutter outlines stay vectors in a PDF
```

| Parameter | Type | Default | Description |
|---|---|---|---|
| `object_name` | str | | Object name |
| `fov` | float | 5.0 | Field of view, arcsec |
| `size` | int | None | Image size in pixels (default: the mosaic's resolution) |
| `shutters` | bool or str | True | `True` or `'all'`: every MSA shutter nearby. `'target'`: the object's shutters only. `False`: none. |
| `ax` | Axes | None | Matplotlib axes (default `plt.gca()`) |
| `shutter_style` | dict | None | Style per shutter category |
| `scalebar` | bool | True | Draw a scale bar |

The shutter categories are `'target'`, `'other'` and `'stuck_closed'`. A style given for a category is merged with the default. `marker` sets the shape: `'box'` (default) or `'corners'` (L-shaped corner marks).

```python
cf.plot_cutout('J141934.14+525238.7', fov=3.2, ax=ax, shutter_style={
    "target": {"marker": "corners", "edgecolor": "cyan"},
    "other":  {"marker": "corners", "edgecolor": "white", "linewidth": 0.5},
})
```

See [recipe 5](/docs/api/recipes#5-publication-quality-cutout) for three styles side by side.

### `get_cutout()` and `get_shutters()`

The color cutout (a PNG file) and the nearby shutter outlines (a dict), without plotting:

```python
from campfire.imaging import plot_cutout

path = cf.get_cutout('J141934.14+525238.7', fov=3.2)       # path to the PNG
data = cf.get_shutters('J141934.14+525238.7', fov=3.2)     # shutter outlines
targets = cf.get_object('J141934.14+525238.7').spectra.target_name
plot_cutout(path, shutters=data, target_names=targets, fov=3.2, ax=ax)
```

### `get_shutters_region()`

```python
cf.get_shutters_region(object_name, fov=5.0, output=None, cache=True)
```

Writes the shutter outlines near an object as a DS9 region file and returns its path: the object's slitlets in green, labeled with their target name, other shutters in gray, and stuck-closed shutters in dashed red.

### `get_fits_cutout()`

```python
cf.get_fits_cutout(field, ra, dec, fov=10.0, bands=None, scale=None, cache=True)
```

A FITS cutout of a field's mosaics at a position, returned as an `astropy.io.fits.HDUList` with one image extension per band (`hdul['F444W']`), each with its WCS. The pixels are cropped from the map's tiles without resampling; they are compressed values that reproduce the mosaic to about 0.03%, as the FITS header records. `fov` is in arcseconds (at most 600), `bands` a list of filters (default: every band), and `scale` an output pixel scale in arcsec per pixel, which selects a coarser level for wide cutouts.

```python
hdul = cf.get_fits_cutout('cosmos', ra=150.1, dec=2.2, fov=6)
data, header = hdul['F444W'].data, hdul['F444W'].header
```

For photometry, use the mosaics themselves (`campfire pull im`).

### `get_cutout_figure()`

```python
cf.get_cutout_figure(field, ra, dec, fov=10.0, bands=None, size=300, cols=None,
                     stretch='linear', colormap='gray', scaling='snr', snr_range=None,
                     rgb=None, rgb_stretch=None, shutters=False, cache=True)
```

A PNG with one labeled panel per band, rendered as on the map, and returns its path.

| Parameter | Description |
|---|---|
| `bands` | Filters, one panel each (default: every band) |
| `size`, `cols` | Panel size in pixels (at most 1024), panels per row (default: one row) |
| `stretch` | `linear` (default), `log`, `sqrt` or `asinh` |
| `colormap` | e.g. `gray` (default), `viridis`, `magma`, `inferno` |
| `scaling` | `snr` (default): black and white at `snr_range` (default (−5, 8)) times the panel's noise about its sky level, so every band reads alike. `percentile`: 0.5–99.5% |
| `rgb` | Add a color panel: `True` (the field's default), `'rainbow'` (every band, blue to red), or three filters `[r, g, b]`. With `rgb` and no `bands`, the figure is the color panel alone |
| `rgb_stretch` | `trilogy`, or `linear`, `log`, `sqrt`, `asinh` |
| `shutters` | Draw the NIRSpec MSA shutters in view |

---

<!-- /live -->

## Calibration and stacking

`campfire.calibration` combines spectra on a common wavelength grid and computes their synthetic photometry.

### `stack_spectra()`

Resamples spectra onto a common wavelength grid and combines them.

```python
from campfire import stack_spectra

stacked = stack_spectra(
    [s.open() for s in prism],
    method='weighted_mean',   # 'weighted_mean', 'median' or 'mean'
    # wavelength_grid=None,   # default: the grid of the input with the most pixels
    object_name=obj.object_name,
)
stacked.plot()
```

### `synthetic_photometry()`

AB synthetic photometry of a spectrum in one band.

```python
from campfire import synthetic_photometry

flux, err = synthetic_photometry(spec.wavelength, spec.fnu, spec.fnu_err, 'f444w')
```

<!-- live -->

It also scales spectra to an object's broadband photometry.

### `calibrate_to_photometry()`

Fits a smooth correction so that synthetic photometry of the spectrum matches the observed bands.

```python
from campfire import calibrate_to_photometry

result = calibrate_to_photometry(
    spec,                     # Spectrum or SpectrumData
    obj.photometry,           # Photometry
    method='chebyshev',       # 'chebyshev' (default) or 'flat'
    # bands=['f150w', 'f277w', 'f444w'],   # default: chosen automatically
    # degree=3,                            # Chebyshev degree
    # min_snr=0.5,                         # per-band S/N threshold
)

result.spectrum      # SpectrumData, calibrated
result.original      # SpectrumData, the input
result.multiplier    # correction, one value per wavelength
result.bands_used    # bands used in the fit
result.plot()        # diagnostic plot
```

### `calibrate_and_stack()`

Calibrates each spectrum, resamples and stacks, in one call. Takes a `SpectrumCollection`, a list of `Spectrum` or a list of `SpectrumData`.

```python
from campfire import calibrate_and_stack

result = calibrate_and_stack(
    obj.spectra[obj.spectra.grating == 'PRISM'],
    photometry=obj.photometry,
    method='chebyshev',
    stacking_method='weighted_mean',
    object_name=obj.object_name,
)

result.spectrum         # SpectrumData, the stack
result.calibrations     # list of CalibrationResult, one per input
result.input_spectra    # list of SpectrumData, the calibrated inputs
result.plot()           # three-panel diagnostic
```

<!-- /live -->

---

<!-- live -->

## Plotting helpers

Interactive Plotly figures. They need the `plotting` extra (`pip install "campfire-jwst[plotting]"`).

```python
from campfire import Campfire, plot_spectrum, plot_redshift_fit, plot_spectrum_simple

cf = Campfire()
spectrum_name = 'capers_egs_p3_prism_clear_11585'
data = cf.get_spectrum_data(spectrum_name)

fig = plot_spectrum(data, redshift=6.69, show_emission_lines=True)   # 2D spectrum, profile and 1D spectrum
fig.show()

fit = cf.get_redshift_fit_data(spectrum_name)
fig = plot_redshift_fit(fit, spectrum_data=data)
fig.show()

fig = plot_spectrum_simple(data, redshift=6.69)                       # 1D spectrum only
fig.show()
```

`get_spectrum_data(spectrum_name)` returns `{wave, fnu, fnu_err, snr_2d, n_spatial, n_wave, profile, profile_fit, profile_pix}`. `get_redshift_fit_data(spectrum_name)` returns `{redshift, chi2_min, confidence, z_grid, chi2_grid, model_wave, model_fnu}`.

```python
from campfire import convert_flux_units, get_emission_lines, EMISSION_LINES

flambda = convert_flux_units(fnu, wavelength, to_unit='flambda')
lines = get_emission_lines(redshift=6.69, wave_min=1.0, wave_max=5.0)
```

---

<!-- /live -->

## Metadata

What the catalog holds:

```python
cf.get_metadata()      # {'programs': [...], 'fields': [...], 'gratings': [...], 'observations': [...]}
cf.get_programs()      # Table: one row per program
cf.get_fields()        # ['cosmos', 'uds', ...]
cf.get_gratings()      # ['PRISM', 'G395M', ...]
cf.get_observations()  # ['ceers1', ...]
```

<!-- live -->

### Tags

Tags are labels on objects, named by a slug. Community tags (for example `lrd`, `blagn`, `lae`, `hae`, `qg`) are visible to everyone; other tags are private or shared by the account that created them in the [portal](/nirspec/tags). Tags also appear as `Object.tags`.

```python
cf.get_tags()          # Table: slug, name, member_count
results = cf.query_objects(tags=['lrd', 'blagn'])
```

Create a tag, then add objects to it or remove them:

```python
tag = cf.create_tag('High z', description='z > 6 candidates')
tag['slug']            # 'yourname/high-z'; choose another with slug=

sample = cf.query_objects(redshift_range=(6, 9), redshift_quality=[3, 4])
result = cf.tag_objects('yourname/high-z', sample)      # a table, a list of names, or one name
# {'tag': 'yourname/high-z', 'action': 'add',
#  'changed': [...], 'unchanged': [...], 'conflict': [...], 'not_found': [...]}

cf.untag_objects('yourname/high-z', ['J100023.14+021530.8'])

cf.edit_tag('yourname/high-z', name='High redshift', visibility='public_read')
cf.delete_tag('yourname/high-z', force=True)
```

`changed` lists the objects this call tagged (or untagged), `unchanged` those already in that state, and `not_found` the names that are unknown or outside your access. `conflict` is normally empty: it lists objects not tagged because another object at exactly the same position already carries the tag.

A new tag is `private`. With `visibility='public_read'` everyone sees it, and with `'public_edit'` everyone may also add and remove objects. `edit_tag` changes the name, description and visibility; color, icon, slug and sharing are edited in the portal. `delete_tag` refuses a tag that still holds objects unless `force=True`: the objects stay, but the list of them cannot be brought back.

Only tags you created can be changed from Python; shared and community tags are edited in the portal. Creating a tag and changing the objects on it need an account that may comment; a group account cannot create tags.

<!-- /live -->

---

## Error handling

```python
from campfire import (
    CampfireError,       # base class
    AuthenticationError, # missing, invalid or expired credentials
    NotFoundError,       # object or spectrum not found
    DownloadError,       # a download failed
    ValidationError,     # invalid arguments
    APIError,            # unexpected answer from the API
    DRModeError,         # asked for something the data release does not hold
    DRLoadError,         # a release could not be loaded
)

try:
    obj = cf.get_object('J141934.14+525238.7')
    if obj is None:
        print("No such object")
    else:
        spec = obj.spectra[0].open()
except AuthenticationError:
    print("Run: campfire login")
except NotFoundError as e:
    print(f"Not found: {e}")
```
