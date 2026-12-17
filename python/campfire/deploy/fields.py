"""fields.toml -> the cloud `fields` table (issue #303).

The field registry: the third leg of the cloud-as-source-of-truth config
loop (programs / observations / fields). The full fields.toml section is mirrored
losslessly into the `config` jsonb column; the commonly-queried bits are lifted
into typed columns.

fields.toml is version 2 (:data:`CONFIG_VERSION`): a field section holds a
``tiling`` table of named grids, each with its tiles, and one table per
instrument. :func:`read_fields_file` is the one reader of the file here.

A grid by rule (``scheme``) declares no tiles: its tiles are named
``<grid>x<ix>y<iy>`` and exist once built. The ones built are listed in the
pipeline's tiling record (``reference/fields/<field>/tiling.toml``,
:func:`read_tiling_record`), which is where the registry's tile columns and
the field composite get them.

`coverage_area_*`, `expmap_pixel_scale_arcsec`, `latest_deployment_id` (NIRCam's)
and `instrument_coverage` (the other imaging instruments', one key each) are
**deploy-owned** — written by `deploy_nircam` from `<field>_layout.json` — so
`sync_fields` never sends them and the upsert leaves them untouched on existing rows
(PostgREST merge-duplicates only updates the columns present in the payload).

Scoped to fields that already have deployed NIRCam data, so the cloud table
reflects what is actually reduced, not every field defined locally.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .config import _load_toml

# JWST rootname program id: jwPPPPP... (the leading 5-digit program number).
_PID_RE = re.compile(r"jw(\d{5})")
_ROMAN_PID_RE = re.compile(r"^r(\d{5})")
# The telescope of each instrument table: a field's program numbers are kept
# per telescope (`fields.<telescope>_program_ids`).
_JWST_TABLES = ("nircam", "miri")
_HST_TABLES = ("acswfc", "wfc3ir")

# A pixel-scale WCS subsection key, e.g. ``30mas``.
_PIXEL_SCALE_RE = re.compile(r"^\d+mas$")

# A tile of a grid by rule: ``<grid>x<ix>y<iy>`` (the pipeline's
# ``imaging/gridrule.py``).
_RULE_TILE_RE = re.compile(r"^([A-Za-z][A-Za-z0-9]*)x\d\dy\d\d$")

#: The version of fields.toml this client reads (``config_version`` at the top
#: of the file). The pipeline's reader is ``campfire_pipeline.imaging.fieldsfile``,
#: which deploy must not import; the shape is reproduced here.
CONFIG_VERSION = 2

#: The per-instrument tables of a field section (``[<field>.<instrument>]``).
INSTRUMENT_TABLES = ("nircam", "miri", "romanwfi", "acswfc", "wfc3ir")


# Keys only a version 1 field table holds.
_VERSION_1_KEYS = frozenset({"filters", "files", "skip", "tangent_point",
                             "region", "fiducial_tiles", "epochs", "rgb"})


def _is_tile_table(value) -> bool:
    """True for a version 1 tile table: sky ``corners`` or a ``<N>mas`` table
    with ``crpix`` and ``naxis``."""
    if not isinstance(value, dict):
        return False
    if "corners" in value:
        return True
    return any(
        _PIXEL_SCALE_RE.match(k) and isinstance(v, dict)
        and "crpix" in v and "naxis" in v
        for k, v in value.items()
    )


class FieldsVersionError(ValueError):
    """fields.toml, or a field's config from the cloud, is not version 2."""


def read_fields_file(path) -> dict:
    """``{field: section}`` of the fields.toml at *path*.

    The file's ``config_version`` is checked and left out: it is not a field.
    A version 1 file (no ``config_version``) is refused, since its sections
    would be read as fields with no tiles and no filters.
    """
    data = _load_toml(Path(path))
    version = data.pop("config_version", None)
    if version != CONFIG_VERSION:
        found = ("has no `config_version` (version 1)" if version is None
                 else f"has config_version = {version!r}")
        hint = ("Convert it by hand: any `cfpipe` imaging command on this file "
                "prints the steps." if version in (None, 1)
                else "Update campfire-jwst.")
        raise FieldsVersionError(
            f"{path} {found}; this client reads version {CONFIG_VERSION}. {hint}")
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def is_version_2(section) -> bool:
    """True if a field section (local, or a cloud ``fields.config``) has the
    version 2 shape. Version 1 kept NIRCam's keys and the tiles in the field
    table itself; version 2 has a ``tiling`` table and nothing but tables
    (a field named after a Roman sky-map region may have no ``tiling``)."""
    if not isinstance(section, dict):
        return False
    if isinstance(section.get("tiling"), dict):
        return True
    return not any(k in _VERSION_1_KEYS or _is_tile_table(v)
                   for k, v in section.items())


def field_grids(section: dict) -> dict[str, dict]:
    """The grids a field section declares: ``{grid: {'kind', 'tangent_point',
    'rotation', 'region', 'tiles': {tile: table}}}``, in file order.

    ``kind`` is ``'list'``, ``'skymap'``, ``'single'`` (one tile, given as
    ``[<field>.tiling.<grid>.<N>mas]`` and named as the grid) or ``'rule'``
    (``scheme``), whose ``tiles`` is empty: see :func:`tile_is_declared`.
    """
    tiling = (section or {}).get("tiling")
    if not isinstance(tiling, dict):
        return {}
    out = {}
    for name, grid in tiling.items():
        if not isinstance(grid, dict):
            continue
        listed = grid.get("tiles")
        tiles = ({k: v for k, v in listed.items() if isinstance(v, dict)}
                 if isinstance(listed, dict) else {})
        scales = {k: v for k, v in grid.items()
                  if _PIXEL_SCALE_RE.match(k) and isinstance(v, dict)
                  and "crpix" in v and "naxis" in v}
        if "scheme" in grid:
            kind, tiles = "rule", {}
        elif "skymap" in grid:
            kind = "skymap"
        elif scales and not tiles:
            kind, tiles = "single", {name: scales}
        else:
            kind = "list"
        out[name] = {
            "kind": kind,
            "tangent_point": grid.get("tangent_point"),
            "rotation": grid.get("rotation", 0),
            "region": grid.get("region") if "skymap" in grid else None,
            "tiles": tiles,
        }
    return out


def grid_of_tile(section: dict, tile: str) -> str | None:
    """The grid of a field section that *tile* belongs to: the one that
    declares it, or the grid by rule whose name it carries
    (``cosx50y50`` is a tile of the rule grid ``cos``). None for neither."""
    grids = field_grids(section)
    for name, grid in grids.items():
        if tile in grid["tiles"]:
            return name
    m = _RULE_TILE_RE.match(str(tile))
    if m and grids.get(m.group(1), {}).get("kind") == "rule":
        return m.group(1)
    return None


def tile_is_declared(section: dict, tile: str) -> bool:
    """True if the config asks for *tile*: a tile a grid declares, or any
    tile of a grid by rule."""
    return grid_of_tile(section, tile) is not None


def read_tiling_record(field: str) -> dict[str, list[str]] | None:
    """``{grid: [tiles built]}`` from the field's tiling record under
    ``$CAMPFIRE_ROOT``, or None when there is no record to read."""
    root = os.environ.get("CAMPFIRE_ROOT")
    if not root:
        return None
    from campfire_layout import field_reference_dir
    path = field_reference_dir(field, root=Path(root)) / "tiling.toml"
    if not path.is_file():
        return None
    grids = _load_toml(path).get("grids") or {}
    return {name: list((grid or {}).get("tiles") or {})
            for name, grid in grids.items() if isinstance(grid, dict)}


def default_grid(section: dict) -> str | None:
    """The name of a field section's default grid: the one ``default`` names,
    or its only grid. None when the section declares no grid."""
    grids = field_grids(section)
    named = ((section or {}).get("tiling") or {}).get("default")
    if named in grids:
        return named
    return next(iter(grids), None)


def default_grid_tiles(section: dict, field: str | None = None) -> list[str]:
    """The tiles of a field section's default grid: the set a field composite
    is made of. In file order for declared tiles; for a grid by rule, the
    tiles built on it, from *field*'s tiling record (``[]`` without one)."""
    name = default_grid(section)
    if not name:
        return []
    grid = field_grids(section)[name]
    if grid["kind"] != "rule":
        return list(grid["tiles"])
    record = read_tiling_record(field) if field else None
    return list((record or {}).get(name, []))


def instrument_table(section: dict, instrument: str = "nircam") -> dict:
    """An instrument's table of a field section (``{}`` if it has none)."""
    table = (section or {}).get(instrument)
    return table if isinstance(table, dict) else {}


def declared_tiles_and_epochs(section: dict,
                              instrument: str = "nircam") -> tuple[set[str], set[str]]:
    """The tile + epoch names a fields.toml ``[<field>]`` section declares.

    The single authority for "what did the *current* config ask the pipeline to
    produce" — used both to lift the `fields` registry columns and to scope
    mosaic discovery at deploy time (drop stray on-disk products from a former
    config). Tiles are those the grids of the field's ``tiling`` declare by
    name; a grid by rule declares none, so a tile is tested with
    :func:`tile_is_declared`. Epochs are the
    ``[<field>.<instrument>.epochs.<name>]`` tables.
    """
    tiles = {t for grid in field_grids(section).values() for t in grid["tiles"]}
    epochs = set((instrument_table(section, instrument).get("epochs") or {}).keys())
    return tiles, epochs


def _fields_toml_path() -> Path:
    root = os.environ.get("CAMPFIRE_ROOT")
    if not root:
        raise RuntimeError("$CAMPFIRE_ROOT is not set")
    return Path(root) / "config" / "fields.toml"


def load_fields_toml() -> dict:
    """``{field: section}`` of fields.toml (``{}`` if the file is absent)."""
    path = _fields_toml_path()
    return read_fields_file(path) if path.exists() else {}


def _as_list(value) -> list:
    if value is None:
        return []
    return [value] if isinstance(value, str) else list(value)


def _is_radec(v) -> bool:
    return (isinstance(v, (list, tuple)) and len(v) == 2
            and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v)
            and 0.0 <= v[0] < 360.0 and -90.0 <= v[1] <= 90.0)


def field_regions(field: str, section: dict) -> list[dict]:
    """The named regions of a fields.toml ``[<field>]`` section, as the
    ``fields.regions`` column holds them: ``{"name", "center", "radius_arcmin"}``
    for a circle, ``{"name", "polygon"}`` for a polygon, in file order.

    The pipeline checks the same shape when the field loads
    (``imaging/fieldsfile.py``); a malformed region is refused here too, since
    this is what the portal draws."""
    out, seen = [], set()
    for i, r in enumerate((section or {}).get("regions") or []):
        name = r.get("name") if isinstance(r, dict) else None
        if not isinstance(name, str) or not name.strip() or name in seen:
            raise ValueError(f"field '{field}': region #{i + 1} needs a `name` of its own.")
        seen.add(name)
        circle = "center" in r or "radius_arcmin" in r
        if circle == ("polygon" in r):
            raise ValueError(f"field '{field}': region '{name}' is a circle (`center`, "
                             "`radius_arcmin`) or a `polygon`, one of the two.")
        if circle:
            radius = r.get("radius_arcmin")
            if (not _is_radec(r.get("center")) or isinstance(radius, bool)
                    or not isinstance(radius, (int, float)) or radius <= 0):
                raise ValueError(f"field '{field}': region '{name}': `center` is [ra, dec] "
                                 "in degrees and `radius_arcmin` a positive number.")
            out.append({"name": name, "center": [float(v) for v in r["center"]],
                        "radius_arcmin": float(radius)})
        else:
            poly = r["polygon"]
            if not isinstance(poly, list) or len(poly) < 3 or not all(_is_radec(p) for p in poly):
                raise ValueError(f"field '{field}': region '{name}': `polygon` is three or "
                                 "more [ra, dec] corners in degrees.")
            out.append({"name": name, "polygon": [[float(p[0]), float(p[1])] for p in poly]})
    return out


def field_config_row(field: str, section: dict) -> dict:
    """Map a fields.toml ``[<field>]`` section to the `fields` config columns.

    Lossless: the whole section rides in ``config`` (jsonb); the rest are lifted
    for querying. ``tiles`` are those of every grid, ``fiducial_tiles`` the
    default grid's (the composite set), and the center is the default grid's
    tangent point. ``filters``, ``file_globs`` and ``epochs`` are those of
    every instrument of the field.

    The tiles of a grid by rule are the ones built, from the field's tiling
    record. On a machine without that record they are unknown, so the row
    then omits ``tiles`` and ``fiducial_tiles`` and the write leaves the
    cloud's values alone (the ``programs`` contract below).
    Program numbers are kept per telescope. JWST's are the 5-digit ids in the
    ``files`` globs of the NIRCam and MIRI tables (``jwPPPPP*``), Roman's those
    of the Roman table (``rPPPPP*``; a glob that names no program gives none),
    and HST's are read from the field's exposures (:func:`hst_program_ids`).
    Program *slugs* are resolved separately at write time by
    :func:`resolve_field_programs` (programs.toml carries no program-id map, so
    the mapping comes from the cloud `observations` rows); this row deliberately
    omits the ``programs`` key so an unresolved write never clobbers a
    previously resolved value (PostgREST only updates columns present in the
    payload — same contract as the deploy-owned columns).
    """
    if not is_version_2(section):
        raise FieldsVersionError(
            f"field '{field}': the section is not version {CONFIG_VERSION} "
            "(no `tiling` table).")
    tables = [instrument_table(section, name) for name in INSTRUMENT_TABLES]

    def every(key):
        """The values of ``key`` over every instrument's table, in instrument
        order and once each."""
        return list(dict.fromkeys(
            v for t in tables
            for v in (t.get(key).keys() if isinstance(t.get(key), dict)
                      else _as_list(t.get(key)))))
    grid = default_grid(section)
    tp = _as_list(field_grids(section)[grid]["tangent_point"]) if grid else []
    globs = every("files")
    pids = sorted({int(m.group(1)) for name in _JWST_TABLES
                   for g in _as_list(instrument_table(section, name).get("files"))
                   for m in [_PID_RE.search(g)] if m})
    roman_pids = sorted({int(m.group(1))
                         for g in _as_list(instrument_table(section, "romanwfi").get("files"))
                         for m in [_ROMAN_PID_RE.match(g)] if m})
    tiles, _ = declared_tiles_and_epochs(section)
    epochs = every("epochs")
    row = {
        "field": field,
        "display_name": section.get("display_name"),  # None -> RPC derives upper()
        "filters": every("filters"),
        "tiles": sorted(tiles),
        "fiducial_tiles": default_grid_tiles(section, field),
        "epochs": sorted(epochs),
        "jwst_program_ids": pids,
        "roman_program_ids": roman_pids,
        "file_globs": globs,
        "center_ra": tp[0] if len(tp) > 0 else None,
        "center_dec": tp[1] if len(tp) > 1 else None,
        "regions": field_regions(field, section),
        "config": section,
    }
    hst_pids = hst_program_ids(field, section)
    if hst_pids is not None:
        row["hst_program_ids"] = hst_pids
    rule_grids = [name for name, g in field_grids(section).items()
                  if g["kind"] == "rule"]
    if rule_grids:
        record = read_tiling_record(field)
        if record is None:
            del row["tiles"], row["fiducial_tiles"]
        else:
            row["tiles"] = sorted(tiles | {t for name in rule_grids
                                           for t in record.get(name, [])})
    return row


def hst_program_ids(field: str, section: dict):
    """The HST proposal numbers of a field's imaging, from the ``PROPOSID`` of
    its canonical exposures on this machine: an HST file name carries a
    program code (``jczgn1biq``), not the number.

    ``[]`` for a field with no HST instrument. ``None`` when it has one but
    none of its exposures are here: the numbers are then unknown, the row
    omits the column and the write leaves the cloud's value alone (as for the
    tiles of a grid by rule).
    """
    tables = [t for t in _HST_TABLES if instrument_table(section, t)]
    if not tables:
        return []
    from astropy.io import fits
    from .nircam import _resolve_imaging_dirs, imaging_profile
    pids, seen = set(), False
    for token in tables:
        profile = imaging_profile(token)
        products = Path(_resolve_imaging_dirs(token, field)["products"])
        for path in sorted(products.glob(f"*/{profile.exposure_glob}")):
            try:
                pid = fits.getval(path, "PROPOSID", 0)
            except (OSError, KeyError):
                continue
            seen = True
            pids.add(int(pid))
    return sorted(pids) if seen else None


def _n_tiles(row: dict):
    """A row's tile count for a message: ``?`` when the row leaves the tile
    columns to the cloud (:func:`field_config_row`)."""
    return len(row["tiles"]) if "tiles" in row else "?"


def resolve_field_programs(client, row: dict) -> dict:
    """Best-effort ``fields.programs`` slug backfill (issue #454).

    Maps the field's ``jwst_program_ids`` (lifted from its file globs) through
    the cloud `observations` rows (``jwst_program_id -> program_slug``) — the
    one place both identifiers coexist. Ids with no matching observation row
    stay unresolved; when nothing resolves the ``programs`` key is left absent
    so the upsert keeps whatever the column already holds. Never raises: this
    runs inside deploys.
    """
    pids = row.get("jwst_program_ids") or []
    if not pids:
        return row
    try:
        resp = (client.table("observations")
                .select("jwst_program_id, program_slug")
                .in_("jwst_program_id", pids).execute())
        slugs = sorted({r["program_slug"] for r in (resp.data or [])
                        if r.get("program_slug")})
        if slugs:
            row["programs"] = slugs
    except Exception as e:
        print(f"  Warning: could not resolve field programs: {e}")
    return row


def read_layout_coverage(products_dir, field: str) -> dict | None:
    """Parse ``<field>_layout.json`` (the deploy-computed survey area), or None."""
    path = Path(products_dir) / f"{field}_layout.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def upsert_field(client, row: dict) -> None:
    """Upsert one `fields` row (on conflict = field). Only the keys present in
    ``row`` are written, so a config-only sync leaves the deploy-owned columns
    (coverage_area_*, latest_deployment_id) untouched on existing rows.

    The single write path for fields rows, so the config-sync stamp (#303 —
    config_hash + config_updated_at) is applied here for every producer
    (sync_fields, upsert_field_on_deploy, `campfire config push`). Lazy import:
    config_sync imports this module at top level."""
    if "programs" not in row:
        row = resolve_field_programs(client, row)
    if row.get("config") is not None and "config_hash" not in row:
        import datetime as _dt
        from .config_sync import config_hash, find_unjsonable
        if find_unjsonable(row["config"]):
            # Bare TOML datetimes can't ride jsonb faithfully; push validates
            # loudly, but deploy-time upserts must never fail the deploy — drop
            # only the config mirror and keep the typed columns.
            row = {k: v for k, v in row.items() if k != "config"}
        else:
            row["config_hash"] = config_hash(row["config"])
            row["config_updated_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()
    client.table("fields").upsert(row, on_conflict="field").execute()
    if "config_hash" in row:
        # The hash just written IS the operator's new sync base — without it,
        # their own deploy reads as "someone else pushed" on the next
        # `config push` (see config_sync.record_synced).
        from .config_sync import record_synced
        record_synced("fields", {row["field"]: row["config_hash"]})


def instrument_coverage_payload(coverage: dict | None,
                                deployment_id: int | None) -> dict | None:
    """One instrument's entry of ``fields.instrument_coverage`` from its
    ``<field>_layout.json``, or None when the file gives neither an area nor
    the grid scale (nothing to record)."""
    if not coverage:
        return None
    payload = {
        "area_arcmin2": coverage.get("coverage_area_arcmin2"),
        "area_deg2": coverage.get("coverage_area_deg2"),
        "pixel_scale_arcsec": coverage.get("pixel_scale_arcsec"),
    }
    payload = {k: v for k, v in payload.items() if v is not None}
    if not payload:
        return None
    if deployment_id is not None:
        payload["deployment_id"] = deployment_id
    return payload


def footprint_payload(coverage: dict | None,
                      deployment_id: int | None) -> dict | None:
    """One instrument's entry of ``fields.footprints`` from its
    ``<field>_layout.json``: the outline of its coverage and the colour range
    its exposure maps share. None when the file has no outline (one written by
    a pipeline from before it traced one)."""
    rings = (coverage or {}).get("footprint")
    if not rings:
        return None
    payload = {"rings": rings}
    if coverage.get("texp_range_s"):
        payload["texp_range_s"] = coverage["texp_range_s"]
    if deployment_id is not None:
        payload["deployment_id"] = deployment_id
    return payload


def record_field_footprint(client, field: str, instrument: str,
                           coverage: dict | None, deployment_id: int | None) -> None:
    """Write one instrument's coverage outline (``set_field_footprint``), after
    the field's row exists. Every imaging instrument's, NIRCam's included."""
    payload = footprint_payload(coverage, deployment_id)
    if payload is not None:
        client.rpc("set_field_footprint", {
            "p_field": field, "p_instrument": instrument,
            "p_footprint": payload,
        }).execute()


def upsert_field_on_deploy(client, products_dir, field: str,
                           deployment_id: int | None,
                           instrument: str = "nircam") -> bool:
    """Ride ``deploy_nircam``: sync the field's fields.toml config AND write the
    deploy-owned coverage of ``instrument`` from its ``<field>_layout.json``.
    Returns True if a row was upserted.

    The coverage is one instrument's (``products_dir`` is that instrument's).
    NIRCam's goes into the typed columns with ``latest_deployment_id``, as it
    always has. Another instrument's is merged under its own key of
    ``fields.instrument_coverage`` by the ``set_field_coverage`` RPC, after the
    config upsert has made sure the row exists; the NIRCam columns are not
    touched, so another instrument's deploy can neither erase nor claim
    NIRCam's coverage. The outline of the coverage is every instrument's own
    key of ``fields.footprints`` (:func:`record_field_footprint`).
    """
    section = load_fields_toml().get(field)
    if section is None:
        print(f"  fields: '{field}' not in fields.toml — skipping registry upsert")
        return False
    row = field_config_row(field, section)
    coverage = read_layout_coverage(products_dir, field)
    if instrument != "nircam":
        upsert_field(client, row)
        payload = instrument_coverage_payload(coverage, deployment_id)
        area_msg = ""
        if payload is not None:
            client.rpc("set_field_coverage", {
                "p_field": field, "p_instrument": instrument,
                "p_coverage": payload,
            }).execute()
            if payload.get("area_arcmin2") is not None:
                area_msg = f", {instrument} area {payload['area_arcmin2']:.1f} arcmin2"
        else:
            print(f"  fields: no {field}_layout.json for {instrument} — coverage "
                  f"not recorded (run `cfpipe {instrument} expmap --field {field}`)")
        record_field_footprint(client, field, instrument, coverage, deployment_id)
        print(f"  fields: upserted '{field}' "
              f"({len(row['filters'])} filters, {_n_tiles(row)} tiles{area_msg})")
        return True
    if deployment_id is not None:
        row["latest_deployment_id"] = deployment_id
    area_msg = ""
    if coverage and coverage.get("coverage_area_arcmin2") is not None:
        row["coverage_area_arcmin2"] = coverage["coverage_area_arcmin2"]
        row["coverage_area_deg2"] = coverage.get("coverage_area_deg2")
        area_msg = f", area {coverage['coverage_area_arcmin2']:.1f} arcmin2"
    # The expmap grid's pixel scale, so the web product table can show a Scale
    # for expmap rows (an expmap FITS carries it only in CDELT1/2, and the
    # registry row has no scale axis). Lifted separately from the area: it is
    # present whenever the layout JSON is, independent of coverage.
    if coverage and coverage.get("pixel_scale_arcsec") is not None:
        row["expmap_pixel_scale_arcsec"] = coverage["pixel_scale_arcsec"]
    upsert_field(client, row)
    record_field_footprint(client, field, instrument, coverage, deployment_id)
    print(f"  fields: upserted '{field}' "
          f"({len(row['filters'])} filters, {_n_tiles(row)} tiles{area_msg})")
    return True


def deployed_field_names(client) -> list[str]:
    """Field names that already have a deployment — the scope for sync-fields."""
    resp = client.table("deployments").select("field").execute()
    return sorted({r["field"] for r in (resp.data or []) if r.get("field")})


def sync_fields(client, field_names=None, *, dry_run=False) -> int:
    """Upsert the fields.toml **config** (only) for the given fields — or, when
    ``field_names`` is None, for every field that already has deployed data.
    Never touches the deploy-owned coverage/deployment columns. Returns the count
    upserted."""
    toml = load_fields_toml()
    if field_names is None:
        field_names = deployed_field_names(client)
    n = 0
    for name in field_names:
        section = toml.get(name)
        if section is None:
            print(f"  ! {name}: not in fields.toml — skipping")
            continue
        row = field_config_row(name, section)
        if dry_run:
            print(f"  would sync {name} "
                  f"({len(row['filters'])} filters, {_n_tiles(row)} tiles, "
                  f"pids {row['jwst_program_ids']})")
            continue
        upsert_field(client, row)
        print(f"  + {name}")
        n += 1
    return n
