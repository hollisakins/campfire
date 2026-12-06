# CAMPFIRE client changelog

Changes to the `campfire` Python client and CLI (`python/`) that users notice:
new commands and options, changed behavior, fixes, and when an upgrade is
required.

Versions are git tags of the form `campfire-vX.Y.Z`. A PR that changes the
client adds an entry under `## Unreleased` and leaves the version alone;
`scripts/release-pr.sh --client X.Y.Z` writes the version and renames the
section when the release goes to `main`. When that PR merges, the tag is
created and the release is published to PyPI as `campfire-jwst` (with
`campfire-layout` at the same version). Install a specific release:

```
pip install campfire-jwst==X.Y.Z
```

## Unreleased

- Tag objects from Python and the command line: `cf.tag_objects(tag, objects)`,
  `cf.untag_objects(tag, objects)` and `campfire tag add|remove SLUG ID...`
  (`--from-file` for a list of ids). Only tags you created can be edited this
  way; shared and community tags are still edited in the portal, where tags
  are also created. The local catalog follows the edit at once. Requires the
  portal release that adds `POST /api/v1/lists/members`; against an older
  server the call says so.
- `campfire deploy --obs ... --dry-run` no longer builds the spectrum JSON and
  redshift-fit sidecars only to delete them: it lists how many the deploy will
  build, without sizes, and compares only the files on disk with the cloud. A
  dry run of a few hundred spectra takes seconds instead of minutes. The
  deploy itself is unchanged.

- **Published on PyPI as `campfire-jwst`:** `pip install campfire-jwst`
  (`pip install -U campfire-jwst` to upgrade). The command and the Python
  package are still `campfire`; `campfire-layout` comes along at the same
  version. The `[fitsgl]` extra installs `fitsgl` from PyPI, and `[deploy]` no
  longer lists `campfire-pipeline` (deploy machines install it from a
  checkout, as `install.py` does).

- Imaging commands are no longer NIRCam-only. `campfire deploy --field` runs
  one deploy per imaging instrument with products on disk, and `deploy publish`
  / `deploy revoke --field` cover every instrument's deployments; `--instrument`
  narrows each. `push im --instrument` now narrows the push (it was ignored).
  Reviewer masks and triage status sync per instrument, under
  `reference/<instrument>/<field>/`. Nothing changes for an existing NIRCam
  field. Requires the portal release that
  renames the imaging tables (`exposures`, `mosaics`), and that release raises
  the minimum client to 1.0.0: an older client cannot deploy a field or sync
  review state.
- MIRI imaging is deployed and reviewed like NIRCam. `campfire deploy --field`
  covers a field's MIRI exposures, previews and mosaics (`--instrument miri` for
  those alone), `push im` / `pull im` take `--instrument miri`, and
  `config pull|push|diff --masks` syncs MIRI masks and triage status under
  `reference/miri/<field>/`, where `cfpipe miri` reads them. The alignment check
  before a deploy uses `[<field>.miri.align]` and the field's NIRCam catalogs.
  A local catalog picks up the MIRI mosaics on its next `campfire sync`.
- MIRI exposure maps and the field layout plot (`cfpipe miri expmap`) deploy
  with the field: `expmaps` is a MIRI product of `campfire deploy --field`,
  `push im` and `pull im`, and the deploy records MIRI's sky coverage.

## Before tags (0.5.0 – 0.8.0)

These versions were bumped in feature PRs and have no `campfire-v*` tag.

- **0.8.0** (2026-11-17): `campfire pull` / `push` take a modality first
  (`spec` / `im`) with `--products`, `--instrument` and `--tile`; the old flag
  syntax is answered with the new command.
- **0.7.0** (2026-10-29): data releases on the client: `campfire pull --dr`,
  `Campfire(dr=)`, `identify`, `cite`, `provenance`, and the sync tail's
  release and access notices.
- **0.6.1** (2026-09-24): `/sync/lines` is read in pages of 250 rows; upgrade
  if `sync --full` fails on line fits.
- **0.6.0** (2026-09-24): a first-time sync bootstraps from the nightly catalog
  snapshot instead of walking every stream.
- **0.5.0** (2026-09-05): keyset pagination for every list and sync walk.
  Required: older clients are refused by the sync endpoints.
