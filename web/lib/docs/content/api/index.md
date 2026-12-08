# Programmatic Access

CAMPFIRE data can be read in five ways besides the portal: a data release's archive, the public SQL login, the `campfire` command-line tool, the `campfire` Python client, and the REST API. This page says what each one needs and which to use.

## What you need

| Access | Needs |
|---|---|
| A data release: its page under [Releases](/releases), its archive (tables, documentation, citation and `download.sh`) and its data files | Nothing. No account. |
| The [public SQL login](/docs/api/sql) to the catalog of public programs and to each spectroscopic release's tables | Nothing. No account. |
| The [CLI](/docs/api/cli), the [Python client](/docs/api/python-client) and the [REST API](/docs/api/rest) | A free account, with `campfire login` or an API key. Every account reads the public programs. |
| Data of a proprietary program | An account with access to that program, usually given by an access code. See [Getting Started](/docs/getting-started). |

To create an account and redeem an access code, see [Getting Started](/docs/getting-started). An API key is generated at [/profile/api-keys](/profile/api-keys). A group account cannot use the CLI, the Python client or the REST API.

If you make use of proprietary data in CAMPFIRE, consult the PIs of the program.

## Which to use

| | What it gives you | Use it to |
|---|---|---|
| **[Data releases](/docs/api/releases)** | A frozen, citable version of the catalog or of a field's mosaics, with a DOI. Tables in ECSV and FITS, every data file with its checksum, and `download.sh` | Get and cite data for a paper. No account and no CAMPFIRE software needed |
| **[SQL](/docs/api/sql)** | Read-only Postgres access to the public catalog and to each spectroscopic release | Select samples with SQL from psql, pandas, DuckDB or TOPCAT |
| **[CLI](/docs/api/cli)** (`campfire`) | A local copy of the catalog, bulk downloads of spectra and mosaics, releases with `--dr`, citations and provenance | Download data once, then work with your own scripts |
| **[Python client](/docs/api/python-client)** (`Campfire`) | Queries, spectra as arrays, cutouts, calibration and stacking, plotting; a release with `Campfire(dr=tag)` | Analysis in a notebook or a script |
| **[REST API](/docs/api/rest)** | HTTP endpoints for queries, spectra, cutouts and file downloads | Clients in other languages, small integrations |

The CLI and the Python client are one package with the same credentials and the same local data directory: what `campfire sync` and `campfire pull` write is read by `Campfire()`.

## Install

```bash
pip install campfire-jwst
```

This installs the `campfire` command and the `campfire` Python package, with spectrum plotting, NIRCam cutouts, calibration and stacking. Optional extras:

- `[plotting]`: interactive Plotly figures
- `[specutils]`: conversion to `specutils` objects
- `[all]`: both of the above

```bash
pip install "campfire-jwst[all]"
```

## First steps

Without an account, start from a release: see [Data Releases](/docs/api/releases).

With an account:

```bash
campfire login                        # opens the browser; or: campfire login --api-key
campfire sync                         # the catalog, metadata only
campfire pull spec --obs ceers1       # the spectra of one observation
```

```python
from campfire import Campfire

cf = Campfire()
obj = cf.get_object('J141934.14+525238.7')
print(obj)
# Object(J141934.14+525238.7, z=6.6900, egs)
#   12 spectra (G140H, G140M, G235H, G395H, G395M, PRISM)
#   tags: blagn, hae, lrd, o3e
#   Photometry(25 bands, UNICORN EGS v0.98)

obj.spectra[0].plot()              # quick-look plot with matplotlib
cf.plot_cutout(obj.object_id)      # NIRCam color cutout with the MSA shutters
```

[Getting Started](/docs/api/getting-started) goes through these steps with figures, and [Recipes](/docs/api/recipes) has complete examples.

## The local data directory

The CLI and the Python client keep their data under `$CAMPFIRE_ROOT`, or `~/campfire` when it is not set:

```
$CAMPFIRE_ROOT/
├── meta/
│   ├── campfire.db          # the local catalog, read by Campfire()
│   ├── objects.csv          # written on every sync
│   ├── spectra.csv
│   ├── photometry.csv
│   └── lines.csv
├── products/
│   ├── nirspec/<observation>/          # spectra (*_spec.fits) and their exposures
│   └── <instrument>/<field>/<filter>/  # mosaics, exposures and exposure maps (nircam, miri)
├── cutouts/                 # cutouts and shutter outlines, cached
└── dr/<tag>/                # each data release you pulled, kept apart from the above
```

Credentials are stored in `~/.campfire/credentials`.

## Alias host

If your network blocks `campfire-jwst.org`, the same service answers at `campfire.hollisakins.com`. Point the CLI and the Python client at it with an environment variable:

```bash
export CAMPFIRE_API_URL=https://campfire.hollisakins.com/api/v1
```

## Reference

- [Getting Started](/docs/api/getting-started): install, first query, first plot
- [Recipes](/docs/api/recipes): complete examples
- [Data Releases](/docs/api/releases): getting and citing a release
- [SQL Access](/docs/api/sql): the public read-only SQL login
- [CLI Reference](/docs/api/cli): the `campfire` command
- [Python Client](/docs/api/python-client): the `Campfire` class
- [REST API](/docs/api/rest): the HTTP endpoints

Questions and problems: [GitHub issues](https://github.com/hollisakins/campfire/issues), or the CAMPFIRE Slack for members.
