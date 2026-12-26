# REST API

HTTP access without the Python client. The endpoints are under `https://campfire-jwst.org/api/v1/`; the same service also answers at `https://campfire.hollisakins.com/api/v1/` for networks that block the primary domain.

## Client versions

The API refuses requests from Python clients older than the enforced minimum with status 426. `GET /api/v1/version` needs no authentication and reports the latest and minimum client versions (`latest`, `minimum`, `enforced_minimum`) and the version of the catalog model the database serves (`catalog_model`).

## Authentication

Requests carry an API key, or an access token from the login flow, as a bearer token:

```bash
curl -H "Authorization: Bearer sk_your_api_key" \
  https://campfire-jwst.org/api/v1/dr
```

API keys are generated at [/profile/api-keys](/profile/api-keys). A group account cannot use the API.

These answer without a key:

- `GET /api/v1/version`;
- the login endpoints under `/api/v1/auth/`.

A request that sends a key must send a valid one: an invalid key is refused with `401`, never treated as anonymous.

---

<!-- live -->

## Catalog

### GET /objects

Objects (one row per sky position, across programs), filtered.

**Parameters:**

| Parameter | Type | Description |
|---|---|---|
| `programs` | string | Program slugs, comma-separated |
| `fields` | string | Fields, comma-separated |
| `gratings` | string | Gratings, comma-separated |
| `gratings_mode` | string | `any` (default), `all` or `none` of `gratings` |
| `observations` | string | Observation names, comma-separated |
| `redshift_min`, `redshift_max` | float | Redshift range |
| `redshift_quality` | string | Quality codes, comma-separated (0–4) |
| `max_snr_min`, `max_snr_max` | float | Range of the object's highest spectrum S/N |
| `max_exposure_time_min`, `max_exposure_time_max` | float | Range of the object's longest exposure time, s |
| `photo_z_min`, `photo_z_max` | float | Photometric redshift range |
| `lists` | string | Tag slugs, comma-separated |
| `list_ids_mode` | string | `any` (default), `all` or `none` of `lists` |
| `inspected_only` | boolean | Only inspected objects |
| `needs_review` | boolean | Only objects marked as needing review |
| `do_not_use` | boolean | `true`: objects with a spectrum marked [do not use](/docs/inspection/flags); `false`: objects with a spectrum that is not |
| `has_photometry` | boolean | Only objects matched to a photometric catalog |
| `search` | string | Text search on the object name and its target names |
| `ra`, `dec`, `radius` | float | Cone search: center in degrees, radius in arcseconds. `ra` and `dec` alone set the position the `distance` column and sort measure from |
| `line` | string | An emission line (a stand-alone line such as `Halpha` or `OIII5007`, or a doublet total such as `CIII1908`, `OII3727`, `SII6725`). Adds its S/N as the `line_snr` column; an unknown name is a `400` |
| `line_snr_min`, `line_snr_max` | float | Range of that line's S/N |
| `line_include_stale` | boolean | Also count line fits made before the object's redshift changed |
| `band` | string | A photometric band (e.g. `f444w`). Adds its magnitude and S/N as `band_mag` and `band_snr` |
| `band_mag_min`, `band_mag_max` | float | Range of that band's AB magnitude |
| `band_snr_min`, `band_snr_max` | float | Range of that band's S/N |
| `line_columns` | string | Lines, comma-separated: adds a `line_columns` map with a value for each of these lines to every row |
| `band_columns` | string | Bands, comma-separated: adds a `band_columns` map with a value for each of these bands to every row |
| `q` | JSON | A predicate tree, combined with the parameters above by AND (see [Predicate trees](#predicate-trees-q)) |
| `limit` | int | Page size, 1–10000 (default 1000) |
| `cursor` | string | The previous page's `pagination.next_cursor` (see [Pagination](#pagination)) |
| `count` | boolean | Count the matching rows (`true`) or not (`false`). Default: counted on the first page only |
| `offset` | int | Deprecated positional offset |
| `sort` | string | `object_name` (default), `ra`, `dec`, `redshift`, `redshift_quality`, `field`, `n_targets`, `n_spectra`, `max_snr`, `max_exposure_time`, `photo_z`, `distance`, `line_snr`, `band_mag`, `band_snr`, or `line_snr:<line>`, `band_mag:<band>`, `band_snr:<band>` for one of the `line_columns` / `band_columns` |
| `sort_dir` | string | `asc` (default) or `desc` |

**Response:**

```json
{
  "data": [
    {
      "object_id": 48213,
      "object_name": "J141934.14+525238.7",
      "field": "egs",
      "ra": 214.89225,
      "dec": 52.87742,
      "redshift": 6.69,
      "redshift_quality": 4,
      "gratings": ["G140H", "G140M", "G235H", "G395H", "G395M", "PRISM"],
      "n_spectra": 12,
      "member_targets": [
        {"target_name": "capers_egs_p3_11585", "program_slug": "capers", "observation": "capers_egs_p3"}
      ]
    }
  ],
  "pagination": {"total": 1500, "limit": 1000, "offset": 0, "has_more": true, "next_cursor": "eyJ2IjoxLC..."}
}
```

A row has more columns than shown, among them `programs`, `n_targets`, `redshift_auto`, `redshift_inspected`, `max_snr`, `max_exposure_time`, `photo_z`, `has_photometry`, `last_inspected_at` and `lists` (the tags you can see).

### GET /spectra/list

Spectra, one row per spectrum, filtered. It takes the parameters of `/objects` except `photo_z_min` and `photo_z_max`. `do_not_use` applies to each spectrum: `false` leaves out the spectra marked [do not use](/docs/inspection/flags).

Each row has `spectrum_id`, `spectrum_name`, `target_name`, `parent_object_name`, `grating`, `filter`, `fits_path`, `signal_to_noise`, `exposure_time`, `redshift_auto`, `do_not_use`, `wave_min`, `wave_max`, `extraction`, among others. Sort columns: `target_name`, `spectrum_name` (default), `field`, `observation`, `program_slug`, `ra`, `dec`, `redshift`, `redshift_quality`, `redshift_auto`, `signal_to_noise`, `exposure_time`, `grating`, `distance`, `line_snr`, `band_mag`, `band_snr` and the `line_snr:<line>` forms. Paging is the same as for `/objects`.

### Predicate trees (`q`)

`q` is a JSON predicate tree, the form the portal's Advanced Filters build (and copy). It is combined by AND with the other filter parameters. Its nodes:

| Node | Meaning |
|---|---|
| `{"and": [...]}`, `{"or": [...]}` | A group of nodes |
| `{"col": ..., "op": ..., "v": ...}` | A condition on a column of the table queried |
| `{"exists": <table>, "where": [...], "not": true}` | A condition on a related table (`spectra`, `targets`, `lines`, `line_fits`, `photometry`, `catalog_matches`, ...); `not` is optional |
| `{"cone": {"ra": ..., "dec": ..., "radius": ...}}` | A cone on the sky, all in degrees |

The operators are `eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `between` (a pair of values), `in`, `nin` (lists), `ilike`, `overlaps`, `contains`, `has`, `nhas` (for list columns), `anybits`, `allbits`, `nobits` (for bitmasks), `is_null` and `not_null`. A tree is at most 20 kB, with at most 50 nodes in a group and 6 levels. A column or operator the server does not accept is a `400` that names it.

Objects above z = 4.9 with C III] detected at S/N ≥ 5:

```bash
curl -G -H "Authorization: Bearer $TOKEN" https://campfire-jwst.org/api/v1/objects \
  --data-urlencode 'q={"and":[{"col":"redshift","op":"gt","v":4.9},{"exists":"lines","where":[{"col":"line","op":"eq","v":"CIII1908"},{"col":"snr","op":"gte","v":5}]}]}'
```

### Pagination

`/objects` and `/spectra/list` page with an opaque cursor. Every response carries `pagination.next_cursor`; pass it back as `cursor=` with the same filters and sort to get the next page. `next_cursor` is `null` on the last page:

```bash
URL="https://campfire-jwst.org/api/v1/objects?fields=cosmos&limit=1000"
CURSOR=""
while :; do
  PAGE=$(curl -s -H "Authorization: Bearer $TOKEN" "$URL${CURSOR:+&cursor=$CURSOR}")
  echo "$PAGE" | jq -c '.data[]'
  CURSOR=$(echo "$PAGE" | jq -r '.pagination.next_cursor // empty')
  [ -z "$CURSOR" ] && break
done
```

Every page costs the same, however deep into the result it is. A cursor belongs to one set of filters and one sort: sent with others, it is a `400`. Cursors are not meant to be stored; take each one from the previous response.

`pagination.total` is the number of matching rows. It is computed on the first page and is `-1` on later pages; `count=true` forces it and `count=false` skips it.

`offset=` is deprecated: it is answered with a `Deprecation` header, costs more the deeper it goes, and cannot be combined with `cursor`.

<!-- /live -->

## SQL

### POST /sql

Runs one `SELECT` on the catalog. The tables and limits are under [SQL Access](/docs/api/sql).

**Body:** `{"sql": "SELECT object_name, redshift FROM objects WHERE redshift > 9"}`

**Response:** `{"columns": [{"name": "object_name", "type": "text"}, {"name": "redshift", "type": "double precision"}], "rows": [["J100027.97+021149.6", 9.81]], "truncated": false}`

An error carries `error` and, for a mistake in the query, Postgres's `code`, `hint` and `position` (the character of the query it points at). `408`: the query took longer than 30 s. `413`: the answer is too large. `429`: too many queries at once; try again after the one that is running.

---

<!-- live -->

## Spectra

### GET /spectrum

A spectrum as JSON, for plotting.

| Parameter | Type | Description |
|---|---|---|
| `spectrum_name` | string | Spectrum name |
| `path` | string | Or the spectrum's `fits_path` |

**Response:**

```json
{
  "wave": [0.55, 0.56, ...],
  "fnu": [0.05, 0.06, ...],
  "fnu_err": [0.01, 0.01, ...],
  "snr_2d": [[...], [...]],
  "n_spatial": 10,
  "n_wave": 419,
  "profile": [...],
  "profile_fit": [...],
  "profile_pix": [...]
}
```

### GET /redshift-fit

The template fit of a spectrum's automatic redshift.

| Parameter | Type | Description |
|---|---|---|
| `target_name` | string | Target name |
| `grating` | string | Grating |
| `filter` | string | NIRSpec filter, needed only when the target was observed with the grating in two filters |
| `path` | string | Or the spectrum's `fits_path` |

**Response:**

```json
{
  "redshift": 6.68,
  "chi2_min": 412.3,
  "confidence": 95.5,
  "z_grid": [0.0, 0.01, ...],
  "chi2_grid": [1830.2, 1828.7, ...],
  "model_wave": [...],
  "model_fnu": [...]
}
```

### GET /spectra

A signed address for a spectrum's FITS file.

| Parameter | Type | Description |
|---|---|---|
| `path` | string | The spectrum's `fits_path` (required) |
| `redirect` | string | `true` to answer with a redirect to the file instead of JSON |

**Response:** `{"url": "https://..."}`

---

<!-- /live -->

## Files

### GET /storage/download

Downloads any data file by its storage key: it checks that you may read the file, then redirects (`302`) to a short-lived address on the object store, so `curl -L` fetches the bytes. The address is made at request time, so a long download never outlives it, and `curl -C -` resumes a partial file.

| Parameter | Type | Description |
|---|---|---|
| `key` | string | Storage key, e.g. `data/products/nircam/cosmos/f444w/mosaic_..._sci.fits.gz` (required) |
| `dr` | string | A release's tag: the file as held by that release |
| `redirect` | string | `false` for `{"url": "https://...", "expires_in": 21600}` instead of the redirect |

```bash
curl -L -C - -o mosaic_sci.fits.gz \
  -H "Authorization: Bearer sk_your_api_key" \
  "https://campfire-jwst.org/api/v1/storage/download?dr=cosmos-27.01&key=data%2Fproducts%2Fnircam%2Fcosmos%2Ff444w%2Fmosaic_..._sci.fits.gz"
```

The key of a release's file is `data/products/` followed by its `path` in the release's `files` table. A file the release does not hold answers `404`.

<!-- live -->

Without `dr`, the file is the one in the live archive, and a key you may not read answers `404` as well. This is the endpoint the bulk-download scripts of the imaging field pages call; such a script carries a download token valid for 30 days, which can download what your account can download and nothing else.

<!-- /live -->

For large downloads, `campfire pull` skips what you already have.

### POST /storage/presign

Signed addresses for several files at once.

**Body:** `{"keys": ["data/products/...", ...]}` (at most 200). `?dr=<tag>` names the release that holds the files.

**Response:** `{"urls": {"<key>": "https://...", ...}}`. Keys you may not read, or that do not exist, are left out.

---

<!-- live -->

## Imaging

### GET /cutout

A color PNG cutout centered on an object, North up, without shutters.

| Parameter | Type | Description |
|---|---|---|
| `object_name` | string | Object name (required) |
| `fov` | float | Field of view, arcsec (default 5, from 1 to 30) |
| `size` | int | Image size in pixels (default: the mosaic's resolution; from 16 to 2048) |

### GET /cutout/fits

A FITS cutout of a field's mosaics at a position: one image extension per band, each with its WCS. The pixels are cropped from the map's tiles without resampling; they are compressed values that reproduce the mosaic to about 0.03%, as the headers record.

| Parameter | Type | Description |
|---|---|---|
| `field` | string | Field (required) |
| `ra`, `dec` | float | Center, degrees (required) |
| `fov` | float | Field of view, arcsec (default 10, from 0.5 to 600) |
| `bands` | string | Filters, comma-separated (default: every band) |
| `scale` | float | Output pixel scale, arcsec per pixel (default: the native one) |

### GET /cutout/figure

A PNG with one labeled panel per band, North up, rendered as on the map.

| Parameter | Type | Description |
|---|---|---|
| `field`, `ra`, `dec`, `fov`, `bands` | | As for `/cutout/fits` |
| `scaling` | string | `snr` (default): black and white at `snr_lo` and `snr_hi` times the panel's noise about its sky level (default −5 and 8). `percentile`: 0.5–99.5% |
| `snr_lo`, `snr_hi` | float | The limits for `scaling=snr` |
| `stretch` | string | `linear` (default), `log`, `sqrt` or `asinh` |
| `colormap` | string | e.g. `gray` (default), `viridis` |
| `rgb` | string | Add a color panel: `auto`, `rainbow`, `rainbow:<band>,<band>,...`, or three bands `r,g,b` |
| `rgb_stretch` | string | `auto`, `trilogy`, or a stretch as above |
| `noiselum`, `satpercent` | float | Settings of the `trilogy` composite |
| `shutters` | string | `1` to draw the NIRSpec MSA shutters in view (fields of view up to 120″) |
| `size` | int | Panel size in pixels (default 300, from 64 to 1024) |
| `cols` | int | Panels per row (default: one row) |

### GET /shutters

The MSA shutters near an object, as JSON outlines.

| Parameter | Type | Description |
|---|---|---|
| `object_name` | string | Object name (required) |
| `fov` | float | Search radius, arcsec (default 5, from 1 to 30) |

---

## Metadata

### GET /metadata

The values the filters take.

```json
{
  "programs": [
    {"program_slug": "capers", "program_name": "CAPERS", "pi_name": "M. Dickinson", "is_public": true}
  ],
  "fields": ["cosmos", "egs", "uds"],
  "gratings": ["PRISM", "G395M"],
  "observations": ["capers_cosmos_p1", "ceers1"]
}
```

### GET /observations

The observations you can read, with their numbers of targets and spectra.

```json
{
  "observations": [
    {
      "observation": "ceers1",
      "program_name": "CEERS",
      "field": "egs",
      "target_count": 310,
      "spectrum_count": 312,
      "total_size_bytes": 124151808
    }
  ]
}
```

---

<!-- /live -->

## Data releases

<!-- live -->

The catalog and metadata endpoints above serve the live catalog only. They refuse a `dr` parameter with a `400`, so a live answer is never taken for a release's. Only `/storage/download` and `/storage/presign` take `dr=<tag>`, to serve a release's files. A release's catalog is read from its own files.

<!-- /live -->

### GET /dr

The releases you can read (published and retired), newest first.

```json
{
  "releases": [
    {
      "tag": "nirspec-26.12", "scope": "nirspec", "field": null, "version_label": "26.12",
      "state": "published", "frozen_at": "...", "published_at": "...", "retired_at": null,
      "doi": "...", "concept_doi": "...", "counts": {...}, "programs": {...}
    }
  ]
}
```

### GET /dr/{tag}/files

A release's record, its catalog files and its archive, with short-lived addresses: the archive is what `campfire pull ... --dr` reads.

The response carries the release's `tag`, `scope`, `field`, `version_label`, `state`, dates, `doi`, `concept_doi`, `authors`, `counts` and `programs`, `complete` (every file is ready), `bundle` (the archive's `url`, `sha256` and `size_bytes`), and `files`: for each file its `stream` (`objects`, `spectra`, `line_fits`, `manifest`), `scope`, `sha256`, `size`, `rows` and `url`. The files are gzipped JSON Lines. For reading a release by hand, the ECSV and FITS tables below are simpler.

### GET /api/dr/bundle

```
https://campfire-jwst.org/api/dr/bundle?tag=nirspec-26.12
```

Redirects to the release's archive (a `.tar.gz` of its tables, documentation, citation and file list). It needs an account, signed in or with a key. See [Data Releases](/docs/releases).

### GET /api/dr/table

```
https://campfire-jwst.org/api/dr/table?tag=nirspec-26.12&stream=objects
```

Redirects to one table of the release as a gzipped ECSV file. `stream` is the table's name (`objects`, `spectra`, `line_fits`, `lines`, `programs`, `observations`, `pointings`, `shutters`, `files`; for an imaging release `mosaics`, `mosaic_inputs`, `fields`, `files`). It needs an account, as the archive does.

<!-- live -->

### POST /identify

What the archive knows about files from their hashes, under your program access: the live spectra, the release files and the removed archive copies that match.

**Body:** `{"files": [{"sha256": "sha256:<hex>", "science_hash": "sha256:<hex>"}]}` (at most 200; `science_hash` is optional)

**Response:** `{"results": [{"sha256": ..., "science_hash": ..., "live": [...], "releases": [...], "collected": [...]}]}`

`campfire identify` computes the hashes and phrases the answer.

---

## Tags

Only tags you created can be edited through the API; shared and community tags are edited in the portal. Creating a tag and changing the objects on it need an account that may comment; a group account cannot create tags.

### POST /lists

Creates a tag.

```json
{
  "name": "LRD candidates",
  "slug": "yourname/lrd-candidates",
  "description": "Selected on V shape",
  "visibility": "private"
}
```

Only `name` is required. `slug` defaults to `yourname/name`, and `visibility` (`private`, `public_read` or `public_edit`) to `private`.

**Response** (201):

```json
{
  "list": {
    "id": 42,
    "slug": "yourname/lrd-candidates",
    "name": "LRD candidates",
    "description": "Selected on V shape",
    "visibility": "private",
    "is_system": false,
    "created_by": "1f0c…",
    "created_at": "2026-12-24T15:02:50Z",
    "updated_at": "2026-12-24T15:02:50Z"
  }
}
```

### PATCH /lists

Changes a tag's `name`, `description` or `visibility`. `list` is its slug; a field that is absent stays as it is, and an empty `description` clears it. The response is that of `POST /lists`.

```json
{"list": "yourname/lrd-candidates", "visibility": "public_read"}
```

### DELETE /lists

Deletes a tag. The objects stay; the list of them cannot be brought back.

| Parameter | Type | Description |
|---|---|---|
| `list` | string | Tag slug, URL-encoded |
| `force` | boolean | `true` deletes a tag that still holds objects |

The response holds the deleted `list` and `members`, the number of objects it held.

Errors of these three carry a `code`: `not_owner`, `cannot_comment` and `group_account` (403), `list_not_found` (404), `slug_taken` and `not_empty` (409; `not_empty` comes with `members`), `bad_request` (400).

### POST /lists/members

Adds objects to, or removes them from, one of your own tags.

**Body:**

```json
{
  "list": "yourname/lrd-candidates",
  "action": "add",
  "object_names": ["J141934.14+525238.7", "J100023.14+021530.8"]
}
```

| Field | Type | Description |
|---|---|---|
| `list` | string | Tag slug |
| `action` | string | `add` or `remove` |
| `object_names` | string[] | Object names, at most 1000 per request |

**Response:**

```json
{
  "list": {"slug": "yourname/lrd-candidates", "name": "LRD candidates"},
  "action": "add",
  "changed": ["J141934.14+525238.7"],
  "unchanged": [],
  "conflict": [],
  "not_found": ["J100023.14+021530.8"]
}
```

Every name sent appears in exactly one list: `changed` (tagged or untagged by this request), `unchanged` (already tagged, or did not carry the tag), `conflict` (not tagged: another object at exactly the same position already carries the tag), or `not_found` (unknown, or outside your access). Repeating a request is harmless.

Errors carry a `code`: `not_owner` (403, the tag is not yours), `cannot_comment` (403, the account cannot edit tags), `list_not_found` (404), `bad_request` (400).

---

<!-- /live -->

## Version

### GET /version

The latest version of the Python client and the oldest version the server still supports. No key.

```json
{"latest": "2.0.0", "minimum": "2.0.0", "enforced_minimum": "2.0.0", "catalog_model": {"major": 2, "minor": 0}}
```

---

## Login endpoints

### GET /auth/whoami

The current account: `{"user_id": "...", "email": "...", "full_name": "...", "latest_dr": {"tag": "...", "doi": "...", "published_at": "..."}, ...}`.

### POST /auth/device

Starts the device login flow used by `campfire login`.

```json
{
  "device_code": "...",
  "user_code": "WDJB-MJPQ",
  "verification_uri": "https://campfire-jwst.org/cli-auth",
  "verification_uri_complete": "https://campfire-jwst.org/cli-auth?code=WDJB-MJPQ",
  "expires_in": 900,
  "interval": 5
}
```

### POST /auth/device/token

Asks for the tokens once the code is approved.

**Request:** `{"grant_type": "urn:ietf:params:oauth:grant-type:device_code", "device_code": "..."}`

**Response (approved):** `{"access_token": "...", "token_type": "Bearer", "expires_in": 3600, "refresh_token": "..."}`

**Response (pending):** `{"error": "authorization_pending"}`

### POST /auth/refresh

Refreshes an access token.

**Request:** `{"grant_type": "refresh_token", "refresh_token": "..."}`

**Response:** `{"access_token": "...", "token_type": "Bearer", "expires_in": 3600, "refresh_token": "..."}`

---

## Status codes

| Code | Meaning |
|---|---|
| 200 | Success |
| 302 | Redirect to a file |
| 400 | Invalid parameters, or a `dr` parameter on an endpoint that does not take one |
| 401 | Missing or invalid credentials |
| 403 | No access to the resource |
| 404 | Not found, or not readable by you |
| 408, 413, 429 | A SQL query that took too long, returned too much, or has to wait |
| 426 | Python client too old |
| 500 | Server error |
