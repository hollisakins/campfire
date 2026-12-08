# Data Releases

A CAMPFIRE data release is a frozen version of part of the archive, published with a DOI (Zenodo) under the CC BY 4.0 license. A release has one of two scopes:

- **NIRSpec release**: the spectroscopic catalog (objects, spectra, emission-line fits and photometry matches) and the spectrum files, for example CAMPFIRE NIRSpec release 26.12;
- **Imaging release**: the mosaics of one field from every instrument, with the exposures each mosaic was built from, for example CAMPFIRE COSMOS imaging release 27.01.

Version labels are year and month (YY.MM). A release holds the data of the programs that were public when it was frozen. Its data do not change after publication. Its page and documentation can be updated, and corrections are added to the page as dated errata.

Each release has a tag, which commands and addresses take. The tag is the last part of the address of the release's page: CAMPFIRE NIRSpec release 26.12 is at `/releases/nirspec-26.12`, so its tag is `nirspec-26.12`.

## Data releases and the live archive

The **live archive** is the working database. New reductions are added to it, and redshift quality, flags and comments change as objects are inspected. It is what the portal shows under Imaging and Spectroscopy.

A **data release** is a copy of the public data frozen on a given date. Its spectra, mosaics and tables do not change after publication, and it has a DOI. Use a release for published work, so that the data you cite can be retrieved again exactly.

## Finding a release

| Where | Account |
|---|---|
| [Releases](/releases) in the portal: every published release, with its page, documentation, citation and downloads | No |
| The `releases` table of the [public SQL login](/docs/api/sql) | No |
| `campfire dr list` | Yes |
| `GET /api/v1/dr` ([REST API](/docs/api/rest#data-releases)) | Yes |

## Getting a release without an account

### The release archive

Each release has an archive (the "Release bundle" on its page) that holds everything of the release except the data files themselves:

| File | What it holds |
|---|---|
| `README.md` | The release's page |
| `docs/` | The reduction documentation of the release, and its data model (`data-model.md`, `data-model.json`): every table and column with its type, unit and description |
| `tables/*.ecsv`, `tables/*.fits` | The release's tables, each as ECSV and as a FITS binary table with the same columns, units and descriptions |
| `tables/files.ecsv` | Every data file of the release: its path, address, size and sha256 |
| `CITATION.txt`, `CITATION.bib` | How to cite the release |
| `LICENSE.txt` | The license (CC BY 4.0) |
| `release.json` | The release's name, version, dates, DOI, authors, counts and programs |
| `download.sh` | A script that downloads the data files |
| `SHA256SUMS` | The sha256 of every other file of the archive |

Download it from the release's page, or from the command line:

```bash
curl -L "https://campfire-jwst.org/api/dr/bundle?tag=nirspec-26.12" | tar xz
```

This unpacks into `campfire-nirspec-26.12/`. To check the archive, run in that directory:

```bash
sha256sum -c SHA256SUMS          # on macOS: shasum -a 256 -c SHA256SUMS
```

`SHA256SUMS` covers `tables/files.ecsv`, which holds the sha256 of every data file, so the archive's checksums cover the whole release.

### The data files

`download.sh` downloads the data files listed in `tables/files.ecsv`. It needs `curl` and `sha256sum` or `shasum`, and nothing else.

```bash
cd campfire-nirspec-26.12
sh download.sh                         # every file
sh download.sh 'nirspec/ceers1/*'      # the files whose path matches a shell pattern
sh download.sh -n '*_spec.fits'        # list the files that would be downloaded, without downloading
```

Each file is saved beside the script at its path in the release (`nirspec/<observation>/...` for spectra, `<instrument>/<field>/<filter>/...` for mosaics). Mosaics are downloaded gzipped (`.fits.gz`). The script checks each file against its sha256 and reports a mismatch as a failure. A file already present with the right sha256 is skipped, and an interrupted download resumes. At the end the script prints how many files were downloaded, already present, and failed, and it exits with an error when any failed.

### Single tables

Each table can also be downloaded alone as a gzipped ECSV file, from "Metadata tables" on the release's page or from

```
https://campfire-jwst.org/api/dr/table?tag=nirspec-26.12&stream=objects
```

with `stream` set to the table's name.

### The tables

A NIRSpec release has these tables:

| Table | One row per |
|---|---|
| `objects` | Object: a sky position observed by one or more spectra, with its redshift and redshift quality |
| `spectra` | Spectrum: one target observed with one grating in one observation, with its pipeline, `jwst` and CRDS versions |
| `line_fits` | Emission-line fit of a spectrum, with the redshift it was made at |
| `lines` | Emission line of a fit: flux, equivalent width, kinematics and flags |
| `photometry` | Match of an object to a source of an external photometric catalog, with that catalog's photometry |
| `photometry_bands` | Band of each photometric catalog, with its wavelength |
| `photometry_pz` | Photometry match with a photometric-redshift fit: P(z) and the best-fit template |
| `programs` | Program, with its PI and JWST program numbers |
| `observations` | Observation: the NIRSpec MSA pointings of one program in one field, reduced together |
| `pointings` | MSA pointing: one mask configuration observed in one visit, with the outline of the MSA on the sky |
| `shutters` | Aperture placed on a target: an MSA shutter of its slitlet at one nod position, or a fixed slit |
| `files` | Data file of the release |

An imaging release has `mosaics` (one row per instrument, tile, filter, pixel scale and epoch, with the path of each image), `mosaic_inputs` (one row per exposure that went into a mosaic) and `files`.

In every table `object_id` and `spectrum_id` are numbers and `object_name` and `spectrum_name` are names. The units and descriptions of every column are in the archive's `docs/data-model.md` and in each ECSV header.

`files` lists, for each data file, `path`, `url`, `size_bytes` and `sha256`, then `product_type`, `instrument`, `spectrum_name`, `program_slug`, `field`, `component`, `science_hash` and `stamped`.

## Getting a release with the client

With an account, the CLI downloads a release into its own directory, `$CAMPFIRE_ROOT/dr/<tag>/`, separate from the live catalog:

```bash
campfire login
campfire pull spec --dr nirspec-26.12                       # the release's catalog; lists its observations
campfire pull spec --dr nirspec-26.12 --program capers      # and the spectra of one program
campfire pull spec --dr nirspec-26.12 --all --grating PRISM
campfire pull im --dr cosmos-27.01 --field cosmos --filters f277w f444w
```

`--dr` takes the same selection options as a live pull (`--obs`, `--program`, `--field`, `--all`, `--grating` for spectroscopy; `--field`, `--all`, `--filters`, `--tile` for imaging; `--instrument`, `--workers`, `--yes`, `--dry-run` for both). A release holds final products only: spectra, or mosaics. Every file is checked against the release's sha256, and a pull that stops resumes where it left off. The pull holds the release's public data, the same for every account. See the [CLI Reference](/docs/api/cli#data-releases).

Once downloaded, a NIRSpec release is read in Python without credentials:

```python
from campfire import Campfire

cf = Campfire(dr='nirspec-26.12')
secure = cf.query_objects(redshift_quality=[4])
print(cf.release['doi'])
print(cf.cite())
```

The client then reads the release and nothing else: a method that needs the live archive raises `DRModeError`. See [Reading a data release](/docs/api/python-client#reading-a-data-release).

## Citing a release

A release is cited by its DOI. The citation gives the release's authors, the month and year it was published, its name and its DOI, and is found in:

- the "Cite" section of the release's page, as text and BibTeX;
- `CITATION.txt` and `CITATION.bib` in the release archive;
- `campfire cite TAG` on the command line;
- `Campfire(dr=tag).cite()` in Python.

The release's page also gives the concept DOI ("All versions"), which resolves to the latest version. Cite the version DOI of the release you used.

`campfire cite TAG` reads a release you downloaded with `campfire pull ... --dr TAG` without contacting the server; otherwise it asks the server, which needs an account. Its options:

| Option | Description |
|---|---|
| `--program SLUG` | Cite the release as read through these programs only |
| `--obs NAME` | Through the programs of these observations (needs the downloaded release) |
| `--json` | The tag, DOI, programs and citation as JSON |

Work from the live archive has no DOI. For it, write a provenance file (below), and cite the release that holds the data once there is one.

## Provenance and identifying files

`campfire provenance` writes a provenance file for work done from the live archive: the objects of a selection as they are now (redshift, quality) and, for each spectrum, the sha256 of the file on your disk beside the archive's, with its pipeline version and CRDS context. It is built from the local catalog (run `campfire sync` first) and is not sent anywhere.

```bash
campfire provenance --obs ceers1 -o paper.campfire.json
campfire provenance check paper.campfire.json               # are the files unchanged, and what does the archive say now
campfire provenance check paper.campfire.json --dr nirspec-26.12   # also: does that release hold the same data
campfire pull --provenance paper.campfire.json              # download the recorded files again
```

`campfire pull --provenance` downloads each recorded file from the live archive while it still holds those bytes, otherwise from a release that holds them (into that release's directory). A file that neither holds is reported.

`campfire identify` says what the archive knows about files you already have, from their bytes:

```bash
campfire identify ceers1_prism_clear_1027_spec.fits
```

For each file it says whether it is in a release and still current in the live archive, in a release but replaced in the live archive since (with the date), in the live archive only, or unknown. It looks in the catalogs on your machine first, then asks the server. Without an account, or with `--offline`, it uses only the catalogs on your machine.

## Retired, withdrawn and superseded releases

**Retired.** An old imaging release may be retired, usually once it is a year old or two newer releases of its field are published. Its mosaics and exposure maps are then deleted from the archive, except files that a later release still holds, and its page says "Retired" with the date and "Data is no longer available for download." Its page, tables, documentation, citation and DOI remain, and its archive can still be downloaded. Only imaging releases are retired.

**Withdrawn.** A release that should not be used is withdrawn. Its page states why, what is affected, and the release that replaces it, if there is one. A withdrawn release has no downloads, tables or browser. Its DOI record is marked as withdrawn and is not deleted.

**Superseded.** When a newer version of a release exists, the older release's page links to it.

## Known limitations

- A release holds the programs that were public when it was frozen. The data of a proprietary program frozen at the same time can be browsed in the portal by that program's members only; they are not part of the release's archive, tables, downloads or DOI record.
- The spectrum FITS files of a release can carry the release's name in their primary header (`CMPFRDR`; the `stamped` column of `files`). Their sha256 then differs from the same spectrum downloaded from the live archive; `science_hash` is the same.
- The sha256 of a compressed mosaic is empty in `files` when its download checksum was not recorded; `download.sh` then saves the file without checking it.
- Cutouts and shutter overlays are rendered from the live mosaics and are not part of a release.
- A line fit made before the object's redshift changed is marked `stale_redshift` in the release. The Python client leaves such fits out of `query_lines` on a release unless asked (`exclude_stale=False`).
