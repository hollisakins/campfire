# Getting Started

This page goes from installing the client to a first plotted spectrum and NIRCam cutout. The example throughout is the object **RUBIES-EGS-49140** (`J141934.14+525238.7`), a bright little red dot at z = 6.69 with public spectra from RUBIES, CAPERS, EGS-BUBBLES, OCEANS, C3PO and THRILS.

The same steps, with their output, are in the notebook [`quickstart.ipynb`](https://github.com/hollisakins/campfire/blob/main/python/examples/quickstart.ipynb).

---

## Without an account

A data release's page can be read without an account. Its tables and files need one, but a release already downloaded is read with no account and no network. See [Data Releases](/docs/releases). The steps below use the live archive and need a free account; see [Getting Started](/docs/getting-started) for creating one and for access to proprietary programs.

---

## 1. Install

```bash
pip install campfire-jwst
```

This installs the `campfire` command and the `campfire` Python package. Everything on this page (spectrum plotting, NIRCam cutouts, calibration and stacking) works with this install. Optional extras:

- `[plotting]`: interactive Plotly figures
- `[specutils]`: conversion to `specutils` objects
- `[all]`: both of the above

```bash
pip install "campfire-jwst[plotting]"
```

To upgrade, run `pip install -U campfire-jwst`.

---

## 2. Authenticate

```bash
campfire login
```

This opens your browser. Approve the code shown, and the credentials are saved to `~/.campfire/credentials`. They are refreshed automatically, so you need to log in again only after `campfire logout`.

On a machine without a browser (a cluster, a remote shell), generate an API key at [/profile/api-keys](/profile/api-keys) (keys start with `sk_`) and paste it in:

```bash
campfire login --api-key
```

The same credentials are used by the CLI, the Python client and the REST API.

---

## 3. Sync the catalog

The client keeps a copy of the catalog in a local SQLite database. Sync it once, then query it locally. A sync copies metadata only, no data files.

```bash
campfire sync
```

Or from Python:

```python
from campfire import Campfire

cf = Campfire()
result = cf.sync()
print(result['observations'], result['stale_count'])
```

`result['observations']` is the number of observations in the local catalog, and `result['stale_count']` the number of downloaded files that have been replaced on the server since. Running `cf.sync()` again fetches only what changed: inspections, redshifts, tags and new spectra. Replaced files are downloaded again with `cf.download(stale_only=True)`.

The spectra are downloaded when first opened (step 7). To download many at once from the shell, use `campfire pull`:

```bash
campfire pull spec --obs ceers1      # or --program, --field, --all; with --grating, --products, --dry-run
campfire pull im --field cosmos      # mosaics; with --filters, --tile, --products exposures,expmaps
```

The options are listed in the [CLI Reference](/docs/api/cli#downloading-files).

---

## 4. The mental model

![Object → SpectrumCollection → Spectrum → SpectrumData. Photometry and tags hang off Object.](/docs/api/data-model.png)

Three things to know:

1. **`query_objects` and `query_spectra`.** An *object* is one sky position, with its redshift, redshift quality and tags. A *spectrum* is one extraction at that position, with its `spectrum_name`, `grating` and data quality flags. An object usually has several spectra, from several gratings and programs.

2. **`Object` has everything attached.** `cf.get_object(object_name)` returns an `Object` whose `.spectra` is a `SpectrumCollection` that can be filtered like a numpy array, and whose `.photometry` is a `Photometry` (or `None`).

3. **`SpectrumData` holds the arrays.** `spec.open()` (or `cf.open_spectrum(spectrum_name)`) reads the FITS file from disk when it is downloaded, and otherwise downloads it and keeps it.

---

## 5. Your first query

`query_objects` returns one row per sky position as an `astropy.table.Table`. Filters can be combined.

```python
high_z = cf.query_objects(
    redshift_range=(5.0, 12.0),
    redshift_quality=['probable', 'secure'],   # or [3, 4]
    inspected_only=True,
)
print(f"Found {len(high_z)} high-z galaxies")
high_z['object_name', 'field', 'redshift', 'redshift_quality', 'max_snr'][:5]
```

```
Found 2366 high-z galaxies

    object_name     field  redshift redshift_quality     max_snr
------------------- ----- --------- ---------------- ----------------
J001348.33-301914.6 a2744 10.206251                4  7.7858099937439
J001348.47-301935.7 a2744  7.425598                4 33.1221122741699
J001349.13-301900.8 a2744  9.526492                4 10.6564788818359
J001352.92-301912.4 a2744  7.973281                4 17.3938312530518
J001401.10-301828.5 a2744  7.907672                4 22.6837329864502
```

Every filter (tags, cone search, data quality flags, programs, fields, gratings, observations, photometry, text search, predicate trees) is listed in the [Python Client reference](/docs/api/python-client#querying). Two more examples:

```python
# Filter by tag
lrds = cf.query_objects(tags=['lrd'], redshift_quality=['secure'])

# Cone search around a coordinate (RA, Dec, radius_arcsec)
nearby = cf.query_objects(cone_search=(214.892, 52.876, 60.0))
```

---

## 6. Pull a single object together

```python
obj = cf.get_object('J141934.14+525238.7')
print(obj)
```

```
Object(J141934.14+525238.7, z=6.6900, egs)
  12 spectra (G140H, G140M, G235H, G395H, G395M, PRISM)
  tags: blagn, hae, lrd, o3e
  Photometry(25 bands, UNICORN EGS v0.98)
```

`obj.spectra` is a numpy-style filterable container:

```python
print(obj.spectra)
```

```
SpectrumCollection (12 spectra)
spectrum_name                      grating      SNR  exp_time  local
--------------------------------------------------------------------
c3po_p2_g140m_f100lp_46403         G140M       11.3     47268      Y
c3po_p2_g395m_f290lp_46403         G395M      184.6     36764      Y
capers_egs_p3_prism_clear_11585    PRISM      130.0     17069      Y
mason_egs_p3_g140h_f100lp_62859    G140H        4.1     14005      Y
...
```

```python
prism = obj.spectra[obj.spectra.grating == 'PRISM']     # boolean indexing
hi_snr = obj.spectra[obj.spectra.signal_to_noise > 50]  # numeric comparisons
```

`obj.photometry.bands`, `obj.photometry.flux`, etc. give parallel arrays; `obj.photometry['f444w']` returns a single band as a `(flux, flux_err, wavelength)` tuple.

---

## 7. Open and plot a spectrum

`SpectrumData.plot()` draws a quick-look plot: the spectrum as steps, with its 1σ uncertainty shaded.

```python
import matplotlib.pyplot as plt

spec = cf.open_spectrum('capers_egs_p3_prism_clear_11585')
print(spec)
# SpectrumData(capers_egs_p3_prism_clear_11585, PRISM, 419 pixels, 0.55-5.37 μm)

fig, ax = plt.subplots(figsize=(10, 4))
spec.plot(ax=ax)
```

![Quick-look PRISM spectrum of RUBIES-EGS-49140 at z=6.69, showing strong emission near 5 μm.](/docs/api/spectrum-quicklook.png)

The arrays are attributes: `spec.wavelength` (µm), `spec.fnu` and `spec.fnu_err` (µJy), `spec.flam` and `spec.flam_err` (erg s⁻¹ cm⁻² Å⁻¹, computed from f_ν when the file has none), and `spec.header` (the FITS primary header, as a dict).

---

## 8. NIRCam cutout

`plot_cutout()` draws a color cutout with the NIRSpec MSA shutters as vector outlines. The cutout and the shutter outlines are kept on disk after the first request.

```python
fig, ax = plt.subplots(figsize=(5, 5))
cf.plot_cutout('J141934.14+525238.7', fov=3.2, ax=ax)
```

![NIRCam RGB cutout of J141934.14+525238.7 with all NIRSpec MOS shutters overlaid.](/docs/api/cutout-rgb.png)

The shutters can be limited to the object's own, or drawn as L-shaped corner marks. See [recipe 5](/docs/api/recipes#5-publication-quality-cutout) for the styles.

---

## 9. Local catalog and API

The client uses the local catalog and downloaded files when it has them, and the API otherwise:

| Operation | With a local catalog | Without |
|---|---|---|
| `cf.query_objects()`, `query_spectra()` | Every matching row, from SQLite | One page of the API, 1000 rows by default |
| `cf.iter_objects()`, `iter_spectra()` | SQLite | The API, page by page |
| `cf.get_object(name)`, `cf.get_spectrum(name)` | SQLite | A search of the API (an object without its spectra and photometry) |
| `cf.open_spectrum(name)` | The downloaded file | Downloads the file and keeps it |

`cf.is_local` says whether a local catalog is used, and `cf.last_synced` when it was last synced. `remote=True` sends a query to the API even when a local catalog is open, for example to check that the local copy is current.

---

## Where to go next

- [Recipes](/docs/api/recipes): selecting a sample by tag, cross-matching, calibration and stacking, large samples, cutouts for a paper, photometry over a spectrum, getting a data release, and citing what you used.
- [Python Client](/docs/api/python-client): every method and parameter.
- [CLI Reference](/docs/api/cli): the `campfire` command, with every download option.
- [Data Releases](/docs/releases): getting and citing a release.
