# Recipes

Complete examples. Recipes 1 to 6 use the Python client and assume you have run `campfire login` and `cf.sync()` (see [Getting Started](/docs/api/getting-started)). Recipe 7 gets a data release, and recipe 8 covers citation.

Where an object is needed, the examples use **RUBIES-EGS-49140** (`J141934.14+525238.7`), a little red dot at z = 6.69 with public spectra.

- [1. Build a sample by tag and download its spectra](#1-build-a-sample-by-tag-and-download-its-spectra)
- [2. Cross-match with an external catalog](#2-cross-match-with-an-external-catalog)
- [3. Calibrate and stack a sample](#3-calibrate-and-stack-a-sample)
- [4. Iterate over a large sample](#4-iterate-over-a-large-sample)
- [5. Publication-quality cutout](#5-publication-quality-cutout)
- [6. Photometry over a spectrum](#6-photometry-over-a-spectrum)
- [7. Get a data release](#7-get-a-data-release)
- [8. Cite what you used](#8-cite-what-you-used)

---

## 1. Build a sample by tag and download its spectra

Tags label objects. Combine them with the other filters to define a sample, then download its spectra with `cf.download()`. Only files not yet downloaded are fetched, several at a time, and each is checked against its sha256.

```python
from campfire import Campfire

cf = Campfire()

# Little red dots with a secure redshift
lrds = cf.query_objects(
    tags=['lrd'],
    redshift_quality=['secure'],
)
print(f"{len(lrds)} secure-z LRDs")

# The observations these objects were observed in, PRISM spectra only
observations = sorted(set(cf.query_spectra(tags=['lrd'], redshift_quality=['secure'])['observation']))
cf.download(observations=observations, gratings=['PRISM'])
```

`cf.open_spectrum(spectrum_name)` now reads these spectra from disk.

To download the files that were replaced on the server after a later `cf.sync()`:

```python
result = cf.sync()
if result['stale_count']:
    cf.download(stale_only=True)
```

---

## 2. Cross-match with an external catalog

Find the CAMPFIRE counterparts of the sources of your own catalog with astropy's `match_to_catalog_sky`.

```python
from campfire import Campfire
from astropy.coordinates import SkyCoord
from astropy.table import Table
import astropy.units as u

cf = Campfire()
campfire_egs = cf.query_objects(fields=['egs'])

# Your catalog
external = Table({
    'id':  ['src1', 'src2', 'src3'],
    'ra':  [214.892, 214.880, 214.910],
    'dec': [52.876, 52.880, 52.872],
})

ext_coords = SkyCoord(ra=external['ra'] * u.deg, dec=external['dec'] * u.deg)
cf_coords = SkyCoord(
    ra=campfire_egs['ra'] * u.deg,
    dec=campfire_egs['dec'] * u.deg,
)

idx, sep, _ = ext_coords.match_to_catalog_sky(cf_coords)
matched = sep < 1 * u.arcsec

matches = Table({
    'external_id'      : external['id'][matched],
    'campfire_name'    : campfire_egs['object_name'][idx[matched]],
    'separation_arcsec': sep[matched].to(u.arcsec).value.round(3),
    'redshift'         : campfire_egs['redshift'][idx[matched]],
})
print(matches)
```

To keep the matches together, put them on a [tag](/docs/api/python-client#metadata-and-tags):

```python
tag = cf.create_tag('My catalog')
cf.tag_objects(tag['slug'], matches['campfire_name'])
```

The portal does the same without Python: open one of your [tags](/nirspec/tags) and choose **Add from a catalog**.

For a few sources, `cf.query_objects(cone_search=(ra, dec, radius_arcsec))` per source is simpler. For a large catalog, first restrict the CAMPFIRE side to the fields it covers, as above.

---

## 3. Calibrate and stack a sample

`calibrate_and_stack` fits a correction to each spectrum (a Chebyshev polynomial or a constant) so that its synthetic photometry matches the object's broadband photometry, then resamples the spectra onto one grid and combines them. Use it to combine repeated observations or spectra of low S/N.

```python
from campfire import Campfire, calibrate_and_stack

cf = Campfire()
obj = cf.get_object('J141934.14+525238.7')
prism = obj.spectra[obj.spectra.grating == 'PRISM']

result = calibrate_and_stack(
    prism,
    photometry=obj.photometry,
    method='chebyshev',               # 'chebyshev' (default) or 'flat'
    stacking_method='weighted_mean',  # 'weighted_mean', 'median' or 'mean'
    object_name=obj.object_name,
)

result.spectrum         # SpectrumData: the stack
result.calibrations     # list of CalibrationResult: the fit of each input
result.input_spectra    # list of SpectrumData: the calibrated inputs
result.plot()           # three-panel diagnostic
```

![Three-panel diagnostic: stacked spectrum on top, calibrated inputs in the middle, per-spectrum multiplier curves on the bottom.](/docs/api/calibrate-and-stack.png)

The steps are also available separately: `calibrate_to_photometry()` calibrates one spectrum, `stack_spectra()` combines spectra already loaded, and `synthetic_photometry()` computes the AB flux of a spectrum in one band.

---

## 4. Iterate over a large sample

`iter_objects()` and `iter_spectra()` return rows one at a time, without building the whole table and without paging by hand. Use them for large results, or to stop early.

```python
from campfire import Campfire

cf = Campfire()

# Count the Hα emitters with a probable or secure redshift
n_inspected = 0
for row in cf.iter_objects(tags=['hae']):
    if row['redshift_quality'] >= 3:
        n_inspected += 1
print(f"{n_inspected} secure/probable Hα emitters")

# The first 50 inspected PRISM spectra that are not marked do-not-use
hits = []
for row in cf.iter_spectra(
    gratings=['PRISM'],
    inspected_only=True,
    do_not_use=False,
):
    hits.append(row)
    if len(hits) >= 50:
        break
```

`cf.open_spectrum(row['spectrum_name'])` then opens each spectrum. To read many spectra, download them first with `cf.download()`, so that they are read from disk.

---

## 5. Publication-quality cutout

`plot_cutout()` takes a `shutter_style` dict that sets the style of each shutter category: `'target'`, `'other'` and `'stuck_closed'`. `marker` sets the shape: `'box'` (default) or `'corners'` (L-shaped corner marks). A style is merged with the default, so it needs only what changes.

```python
import matplotlib.pyplot as plt
from campfire import Campfire

cf = Campfire()
fig, axes = plt.subplots(1, 3, figsize=(13, 4.5))

# 1. Default: every shutter as a light box
cf.plot_cutout('J141934.14+525238.7', fov=3.2, ax=axes[0])

# 2. The object's shutters only
cf.plot_cutout('J141934.14+525238.7', fov=3.2, shutters='target', ax=axes[1])

# 3. Corner marks in other colors
cf.plot_cutout('J141934.14+525238.7', fov=3.2, ax=axes[2], shutter_style={
    'target': {'marker': 'corners', 'edgecolor': 'cyan', 'linewidth': 1.5},
    'other':  {'marker': 'corners', 'edgecolor': 'white', 'linewidth': 0.5},
})

fig.savefig('cutouts.pdf')   # the shutter outlines stay vectors in a PDF
```

![Three NIRCam cutouts side-by-side: default styling, target-only shutters, and JADES-style L-shaped corner markers.](/docs/api/cutout-shutter-styles.png)

To plot them yourself, get the cutout and the shutter outlines and pass them to the plotting function:

```python
from campfire.imaging import plot_cutout

fig, ax = plt.subplots(figsize=(5, 5))
path = cf.get_cutout('J141934.14+525238.7', fov=3.2)      # path to the PNG
data = cf.get_shutters('J141934.14+525238.7', fov=3.2)    # shutter outlines
plot_cutout(path, shutters=data,
            target_names=cf.get_object('J141934.14+525238.7').spectra.target_name,
            fov=3.2, ax=ax)
```

---

## 6. Photometry over a spectrum

Plotting the broadband photometry over the spectrum shows calibration mismatches and slit losses, and whether the matched photometric source is the right one.

```python
import matplotlib.pyplot as plt
from campfire import Campfire

cf = Campfire()
obj = cf.get_object('J141934.14+525238.7')
spec = cf.open_spectrum('capers_egs_p3_prism_clear_11585')
phot = obj.photometry

fig, ax = plt.subplots(figsize=(10, 5))

good = spec.valid  # finite flux and positive uncertainty
ax.step(spec.wavelength[good], spec.fnu[good], where='mid',
        lw=0.6, color='k', alpha=0.7, label='PRISM spectrum')

ax.errorbar(phot.wavelength, phot.flux, yerr=phot.flux_err,
            fmt='o', ms=8, color='C3', ecolor='C3',
            label=f'Photometry ({phot.catalog})', zorder=5)

ax.set(xlabel='Wavelength (μm)',
       ylabel=r'$f_\nu$ (μJy)',
       xscale='log',
       xlim=(0.4, 6.0),
       title=f'{obj.object_name}, z = {obj.redshift:.3f}')
ax.legend()
```

![Quick-look PRISM spectrum with broadband photometry points overlaid.](/docs/api/sed-overlay.png)

If the photometry lies above or below the spectrum throughout, [recipe 3](#3-calibrate-and-stack-a-sample) derives a correction and applies it.

---

## 7. Get a data release

A release's archive holds its tables, and the Python client downloads its data files. Both need a CAMPFIRE account (any account). The tag is the last part of the address of the release's page (`/releases/nirspec-26.12`). Download the archive from the release's page, then:

```bash
tar xzf campfire-nirspec-26.12.tar.gz
cd campfire-nirspec-26.12
sha256sum -c SHA256SUMS                 # check the archive (macOS: shasum -a 256 -c SHA256SUMS)
pip install campfire-jwst
campfire login
campfire pull spec --dr nirspec-26.12 --obs ceers1   # the files of one observation, each checked against its sha256
```

The tables are in `tables/`, as ECSV and FITS. Select spectra in the tables, then read the downloaded files:

```python
from pathlib import Path
from astropy.table import Table, join
from campfire import SpectrumData

objects = Table.read('tables/objects.ecsv')
spectra = Table.read('tables/spectra.ecsv')
files = Table.read('tables/files.ecsv')

secure = objects[(objects['redshift_quality'] == 4) & (objects['redshift'] > 6)]
prism = spectra[(spectra['grating'] == 'PRISM') & (spectra['observation'] == 'ceers1')]   # the observation pulled above
prism = join(prism, secure['object_id', 'redshift'], keys='object_id', metadata_conflicts='silent')

spec_files = files[files['product_type'] == 'nirspec_spec']
prism = join(prism, spec_files['spectrum_name', 'path'], keys='spectrum_name', metadata_conflicts='silent')

products = Path('~/campfire/dr/nirspec-26.12/products').expanduser()   # where campfire pull puts them
for row in prism:
    spec = SpectrumData.from_fits(products / row['path'])
    print(row['spectrum_name'], row['redshift'], spec.wavelength.min(), spec.wavelength.max())
```

`SpectrumData` comes with the Python client (`pip install campfire-jwst`); any FITS reader opens the files as well. See [Data Releases](/docs/releases) for every table and for the client's `--dr` option.

---

## 8. Cite what you used

Data from a release are cited by the release's DOI. The citation is on the release's page, in `CITATION.txt` and `CITATION.bib` of its archive, and from the client:

```bash
campfire cite nirspec-26.12
campfire cite nirspec-26.12 --json      # with the DOI and programs, as JSON
```

```python
from campfire import Campfire

cf = Campfire(dr='nirspec-26.12')      # after: campfire pull spec --dr nirspec-26.12
print(cf.cite())
```

Work from the live archive has no DOI. Record what you used in a provenance file, which holds the objects as they are now and the sha256 of each spectrum file on your disk:

```bash
campfire provenance --obs ceers1 -o paper.campfire.json
campfire provenance check paper.campfire.json                       # later: are the files still the same
campfire provenance check paper.campfire.json --dr nirspec-26.12    # does that release hold the same data
```

When the data you used are in a release, cite the release. If you make use of proprietary data in CAMPFIRE, consult the PIs of the program.

---

## See also

- The notebook [`quickstart.ipynb`](https://github.com/hollisakins/campfire/blob/main/python/examples/quickstart.ipynb) runs recipes 1 to 6.
- [Python Client](/docs/api/python-client): every method and parameter.
- [CLI Reference](/docs/api/cli): the `campfire` command.
- [Data Releases](/docs/releases): getting and citing a release.
