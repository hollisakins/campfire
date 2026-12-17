"""Tests for the NIRCam page-redesign deploy layer:

- the `fields.toml -> fields` sync (issue #303): section parsing, deploy-time
  upsert (config + area + deployment), and the deployed-only scoping of
  `sync_fields` — all with a fake Supabase client;
- discovery of the three new deployable artifacts (expmap PNG, field layout PNG,
  mosaic thumbnails) with canonical keys.

Pure/local — no network, no real Supabase.
"""

import json
import textwrap

import pytest

from campfire.deploy import fields as F
from campfire.deploy import nircam as nc
from campfire.deploy.r2 import UploadTask
from tests.fakes import FakePostgrest


_FIELDS_TOML = """
    config_version = 2

    [cosmos.tiling]
    default = "cw"
    [cosmos.tiling.cw]
    tangent_point = [150.1163, 2.2009]
    rotation = 20
    [cosmos.tiling.cw.tiles.A1]
    "30mas" = { crpix = [1000, 1000], naxis = [2000, 2000] }
    [cosmos.tiling.cw.tiles.A2]
    "30mas" = { crpix = [3000, 1000], naxis = [2000, 2000] }
    [cosmos.tiling.primer]
    tangent_point = [150.12, 2.33]
    [cosmos.tiling.primer.tiles.primer]
    "30mas" = { crpix = [1000, 1000], naxis = [2000, 2000] }

    [cosmos.nircam]
    filters = ["f115w", "f444w"]
    files = ["jw01727*", "jw05893*"]
    [cosmos.nircam.epochs.CW]
    files = ["jw05893*"]
    [cosmos.miri]
    filters = ["f770w"]
    files = ["jw01727*"]
    [cosmos.miri.epochs.y2]
    files = ["jw01727002*"]

    [uds.tiling.main]
    tangent_point = [34.4, -5.2]
    [uds.nircam]
    filters = ["f444w"]
    files = ["jw01837*"]
"""


def _write_root(tmp_path, monkeypatch, toml=_FIELDS_TOML):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "fields.toml").write_text(textwrap.dedent(toml))
    monkeypatch.setenv("CAMPFIRE_ROOT", str(tmp_path))
    return tmp_path


# --- field_config_row -------------------------------------------------------

def test_field_config_row_lifts_and_is_lossless():
    section = F.load_fields_toml  # noqa: F841 (ensure import wired)
    import tomllib
    cfg = tomllib.loads(textwrap.dedent(_FIELDS_TOML))["cosmos"]
    row = F.field_config_row("cosmos", cfg)
    assert row["field"] == "cosmos"
    assert row["filters"] == ["f115w", "f444w", "f770w"]     # every instrument's
    assert row["tiles"] == ["A1", "A2", "primer"]     # every grid's
    assert row["fiducial_tiles"] == ["A1", "A2"]      # the default grid's
    assert row["epochs"] == ["CW", "y2"]
    assert row["jwst_program_ids"] == [1727, 5893]    # from the files globs
    assert row["file_globs"] == ["jw01727*", "jw05893*"]
    assert row["center_ra"] == pytest.approx(150.1163)
    assert row["center_dec"] == pytest.approx(2.2009)
    assert "programs" not in row     # resolved at write time (issue #454) —
                                     # absent so upserts never clobber it
    assert row["display_name"] is None                 # RPC derives upper()
    # config is the whole section, verbatim (lossless).
    assert row["config"] == cfg


def test_field_config_row_coerces_string_scalars():
    row = F.field_config_row("x", {
        "tiling": {"cells": {"skymap": "roman", "region": "149p03"}},
        "nircam": {"filters": "f444w", "files": "jw01727*"}})
    assert row["filters"] == ["f444w"]
    assert row["tiles"] == [] and row["fiducial_tiles"] == []
    assert row["jwst_program_ids"] == [1727]
    # a grid on the Roman sky map has no tangent point of its own
    assert row["center_ra"] is None and row["center_dec"] is None


def test_field_config_row_refuses_a_version_1_section():
    with pytest.raises(F.FieldsVersionError, match="not version 2"):
        F.field_config_row("x", {"filters": ["f444w"], "files": ["jw01727*"],
                                 "tangent_point": [1, 2]})


def test_field_config_row_reads_nircams_table_and_every_grids_tiles():
    section = {
        "tiling": {"main": {"tangent_point": [214.9, 52.9], "rotation": -49.7,
                            "tiles": {"NE": {"30mas": {"crpix": [1, 2],
                                                       "naxis": [3, 4]}}}}},
        "nircam": {"filters": "f444w", "files": "jw01345*",
                   "align": {"enabled": True, "refcat": "egs_ref.ecsv"},
                   "epochs": {"spam": {"files": ["jw08559*"]}}},
        "miri": {"filters": ["f770w"], "files": ["jw01345*"],
                 "epochs": {"other": {"files": ["jw01345002*"]}}},
    }
    row = F.field_config_row("egs", section)
    assert row["tiles"] == ["NE"] and row["fiducial_tiles"] == ["NE"]
    # every instrument's, NIRCam's first
    assert row["filters"] == ["f444w", "f770w"] and row["epochs"] == ["other", "spam"]
    assert row["file_globs"] == ["jw01345*"]
    assert (row["center_ra"], row["center_dec"]) == (214.9, 52.9)


# --- grids, tiles and epochs -------------------------------------------------

def _cosmos():
    import tomllib
    return tomllib.loads(textwrap.dedent(_FIELDS_TOML))["cosmos"]


def test_declared_tiles_are_every_grids_and_epochs_the_instruments():
    tiles, epochs = F.declared_tiles_and_epochs(_cosmos())
    assert tiles == {"A1", "A2", "primer"} and epochs == {"CW"}
    assert F.declared_tiles_and_epochs(_cosmos(), "miri")[1] == {"y2"}
    assert F.declared_tiles_and_epochs(_cosmos(), "romanwfi")[1] == set()


def test_the_default_grid_is_the_named_one_or_the_only_one():
    section = _cosmos()
    assert F.default_grid(section) == "cw"
    assert F.default_grid_tiles(section) == ["A1", "A2"]
    grids = F.field_grids(section)
    assert list(grids) == ["cw", "primer"] and grids["cw"]["rotation"] == 20
    assert grids["primer"]["rotation"] == 0 and grids["cw"]["region"] is None
    only = {"tiling": {"main": {"tangent_point": [1, 2]}}}
    assert F.default_grid(only) == "main" and F.default_grid_tiles(only) == []
    assert F.default_grid({}) is None and F.default_grid_tiles({}) == []


# --- the file's version ------------------------------------------------------

def test_the_version_is_checked_and_is_not_a_field(tmp_path, monkeypatch):
    _write_root(tmp_path, monkeypatch)
    assert sorted(F.load_fields_toml()) == ["cosmos", "uds"]


def test_a_version_1_file_is_refused(tmp_path, monkeypatch):
    _write_root(tmp_path, monkeypatch, """
        [cosmos]
        filters = ["f444w"]
        files = ["jw01727*"]
        tangent_point = [150.1, 2.2]
    """)
    with pytest.raises(F.FieldsVersionError, match="version 1"):
        F.load_fields_toml()
    _write_root_text = "config_version = 3\n"
    (tmp_path / "config" / "fields.toml").write_text(_write_root_text)
    with pytest.raises(F.FieldsVersionError, match="Update campfire-jwst"):
        F.load_fields_toml()


def test_a_section_is_told_from_version_1_by_its_shape():
    assert F.is_version_2(_cosmos())
    assert F.is_version_2({"romanwfi": {"filters": ["f158"]}})   # a region-named field
    assert not F.is_version_2({"filters": ["f444w"], "tangent_point": [1, 2]})
    assert not F.is_version_2({"A1": {"30mas": {"crpix": [1, 1], "naxis": [2, 2]}}})
    assert not F.is_version_2(None)


# --- scope_mosaics_to_fields_toml -------------------------------------------

def _mos(tile, epoch=""):
    return {"tile": tile, "epoch": epoch, "storage_key": f"k/{tile}/{epoch}"}


def test_scope_mosaics_keeps_declared_drops_stray(tmp_path, monkeypatch, capsys):
    _write_root(tmp_path, monkeypatch)   # cosmos declares tiles A1, A2 + epoch CW
    mosaics = [
        _mos("A1"), _mos("A2"),          # declared full-field tiles -> kept
        _mos("A1", "CW"),                # declared tile + declared epoch -> kept
        _mos("full"),                    # stray tile -> dropped
        _mos("A2", "bogus"),             # declared tile, undeclared epoch -> dropped
    ]
    kept = nc.scope_mosaics_to_fields_toml(mosaics, "cosmos")
    assert sorted((m["tile"], m["epoch"]) for m in kept) == [
        ("A1", ""), ("A1", "CW"), ("A2", "")]
    out = capsys.readouterr().out
    assert "tile 'full'" in out and "tile not declared" in out
    assert "epoch 'bogus'" in out


def test_scope_mosaics_raises_when_field_absent(tmp_path, monkeypatch):
    _write_root(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="no \\[ghost\\] section in fields.toml"):
        nc.scope_mosaics_to_fields_toml([_mos("t1")], "ghost")


def test_scope_mosaics_empty_is_noop_without_fields_toml(tmp_path, monkeypatch):
    # No mosaics -> nothing to scope, so a missing section never bites.
    _write_root(tmp_path, monkeypatch)
    assert nc.scope_mosaics_to_fields_toml([], "ghost") == []


# --- read_layout_coverage ---------------------------------------------------

def test_read_layout_coverage(tmp_path):
    (tmp_path / "cosmos_layout.json").write_text(
        json.dumps({"coverage_area_arcmin2": 1944.0, "coverage_area_deg2": 0.54}))
    cov = F.read_layout_coverage(tmp_path, "cosmos")
    assert cov["coverage_area_arcmin2"] == 1944.0
    assert F.read_layout_coverage(tmp_path, "absent") is None


# --- upsert_field_on_deploy -------------------------------------------------

def test_upsert_field_on_deploy_writes_config_area_and_deployment(tmp_path, monkeypatch):
    _write_root(tmp_path, monkeypatch)
    products = tmp_path / "products"
    products.mkdir()
    (products / "cosmos_layout.json").write_text(
        json.dumps({"coverage_area_arcmin2": 1944.0, "coverage_area_deg2": 0.54,
                    "pixel_scale_arcsec": 0.5}))
    client = FakePostgrest()
    assert F.upsert_field_on_deploy(client, products, "cosmos", 42) is True
    (name, on_conflict, row), = client.upserts
    assert name == "fields" and on_conflict == "field"
    assert row["latest_deployment_id"] == 42
    assert row["coverage_area_arcmin2"] == 1944.0
    assert row["coverage_area_deg2"] == 0.54
    assert row["expmap_pixel_scale_arcsec"] == 0.5
    assert row["filters"] == ["f115w", "f444w", "f770w"]     # every instrument's


def test_upsert_field_on_deploy_lifts_pixel_scale_without_coverage(tmp_path, monkeypatch):
    """The expmap grid scale rides its own guard: a layout JSON that records the
    scale but no coverage area still populates the column the web Scale column
    reads. (Pre-AREA layout JSONs exist in the wild.)"""
    _write_root(tmp_path, monkeypatch)
    products = tmp_path / "products"
    products.mkdir()
    (products / "cosmos_layout.json").write_text(
        json.dumps({"pixel_scale_arcsec": 0.5}))
    client = FakePostgrest()
    assert F.upsert_field_on_deploy(client, products, "cosmos", 42) is True
    (_t, _c, row), = client.upserts
    assert row["expmap_pixel_scale_arcsec"] == 0.5
    assert "coverage_area_arcmin2" not in row


def test_upsert_field_on_deploy_without_layout_omits_deploy_owned_columns(tmp_path, monkeypatch):
    """No layout JSON at all: the upsert must not send the deploy-owned columns,
    so a prior deploy's scale/area survive on the existing row."""
    _write_root(tmp_path, monkeypatch)
    products = tmp_path / "products"
    products.mkdir()
    client = FakePostgrest()
    assert F.upsert_field_on_deploy(client, products, "cosmos", 42) is True
    (_t, _c, row), = client.upserts
    assert "expmap_pixel_scale_arcsec" not in row
    assert "coverage_area_arcmin2" not in row


def test_upsert_field_on_deploy_skips_unknown_field(tmp_path, monkeypatch):
    _write_root(tmp_path, monkeypatch)
    client = FakePostgrest()
    assert F.upsert_field_on_deploy(client, tmp_path, "not_a_field", 1) is False
    assert client.upserts == []


# --- sync_fields scoping ----------------------------------------------------

def test_sync_fields_scopes_to_deployed_fields(tmp_path, monkeypatch):
    _write_root(tmp_path, monkeypatch)
    # Only cosmos has a deployment; uds is defined in fields.toml but not deployed.
    client = FakePostgrest(tables={"deployments": [
        {"field": "cosmos"}, {"field": None}, {"field": "cosmos"}]})
    n = F.sync_fields(client)  # field_names=None -> deployed only
    assert n == 1
    names = [row["field"] for (_t, _c, row) in client.upserts]
    assert names == ["cosmos"]
    # config-only sync never sends the deploy-owned columns.
    (_t, _c, row), = client.upserts
    assert "coverage_area_arcmin2" not in row
    assert "latest_deployment_id" not in row


def test_sync_fields_single_field(tmp_path, monkeypatch):
    _write_root(tmp_path, monkeypatch)
    client = FakePostgrest()
    n = F.sync_fields(client, ["uds"])
    assert n == 1
    assert client.upserts[0][2]["field"] == "uds"


def test_sync_fields_dry_run_writes_nothing(tmp_path, monkeypatch):
    _write_root(tmp_path, monkeypatch)
    client = FakePostgrest(tables={"deployments": [{"field": "cosmos"}]})
    n = F.sync_fields(client, dry_run=True)
    assert n == 0
    assert client.upserts == []


# --- new artifact discovery -------------------------------------------------

def test_discover_expmap_tasks_includes_png(tmp_path):
    products = tmp_path / "products" / "nircam" / "cosmos"
    (products / "f444w").mkdir(parents=True)
    fdir = products / "f444w"
    (fdir / "expmap_cosmos_f444w.fits").write_bytes(b"\x00")
    (fdir / "expmap_cosmos_f444w.png").write_bytes(b"\x00")
    (fdir / "expmap_cosmos_f444w_uncal.png").write_bytes(b"\x00")  # excluded
    tasks = nc.discover_expmap_tasks({"products": products}, "cosmos", ["f444w"])
    keys = sorted(t.r2_key for t in tasks)
    assert keys == [
        "data/products/nircam/cosmos/f444w/expmap_cosmos_f444w.fits",
        "data/products/nircam/cosmos/f444w/expmap_cosmos_f444w.png",
    ]
    png = next(t for t in tasks if t.r2_key.endswith(".png"))
    assert png.content_type == "image/png"


def test_discover_layout_tasks(tmp_path):
    products = tmp_path / "products" / "nircam" / "cosmos"
    products.mkdir(parents=True)
    assert nc.discover_layout_tasks({"products": products}, "cosmos") == []
    (products / "cosmos_layout.png").write_bytes(b"\x00")
    (products / "cosmos_layout_uncal.png").write_bytes(b"\x00")  # not deployed
    tasks = nc.discover_layout_tasks({"products": products}, "cosmos")
    assert [t.r2_key for t in tasks] == [
        "data/products/nircam/cosmos/cosmos_layout.png"]
    assert tasks[0].content_type == "image/png"


def test_discover_mosaic_thumbnail_tasks(tmp_path):
    fdir = tmp_path / "products" / "nircam" / "cosmos" / "f444w"
    fdir.mkdir(parents=True)
    base = "mosaic_nircam_f444w_cosmos_30mas_A1"
    (fdir / f"{base}_i2d.fits").write_bytes(b"\x00")
    (fdir / f"{base}_thumb.png").write_bytes(b"\x00")
    (fdir / f"{base}_quicklook.png").write_bytes(b"\x00")
    # two extensions of the same mosaic base -> still ONE task per rendition
    mosaics = [
        {"path": fdir / f"{base}_i2d.fits", "mosaic_name": base},
        {"path": fdir / f"{base}_sci.fits", "mosaic_name": base},
    ]
    tasks = nc.discover_mosaic_thumbnail_tasks(mosaics, "cosmos")
    assert [t.r2_key for t in tasks] == [
        f"data/products/nircam/cosmos/f444w/{base}_thumb.png",
        f"data/products/nircam/cosmos/f444w/{base}_quicklook.png"]
    assert all(t.content_type == "image/png" for t in tasks)


def test_discover_mosaic_thumbnail_tasks_thumb_only(tmp_path):
    # A field reduced before the quicklook existed ships just the thumbnail.
    fdir = tmp_path / "products" / "nircam" / "cosmos" / "f444w"
    fdir.mkdir(parents=True)
    base = "mosaic_nircam_f444w_cosmos_30mas_A1"
    (fdir / f"{base}_i2d.fits").write_bytes(b"\x00")
    (fdir / f"{base}_thumb.png").write_bytes(b"\x00")
    mosaics = [{"path": fdir / f"{base}_i2d.fits", "mosaic_name": base}]
    tasks = nc.discover_mosaic_thumbnail_tasks(mosaics, "cosmos")
    assert [t.r2_key for t in tasks] == [
        f"data/products/nircam/cosmos/f444w/{base}_thumb.png"]


def test_discover_mosaic_thumbnail_tasks_empty_when_absent(tmp_path):
    fdir = tmp_path / "products" / "nircam" / "cosmos" / "f444w"
    fdir.mkdir(parents=True)
    base = "mosaic_nircam_f444w_cosmos_30mas_A1"
    (fdir / f"{base}_i2d.fits").write_bytes(b"\x00")  # no _thumb.png
    mosaics = [{"path": fdir / f"{base}_i2d.fits", "mosaic_name": base}]
    assert nc.discover_mosaic_thumbnail_tasks(mosaics, "cosmos") == []


# --- grids by rule and of one tile ------------------------------------------

_RULE_TOML = """
    config_version = 2

    [cosmos.tiling]
    default = "cos"
    [cosmos.tiling.cos]
    scheme = 1
    tangent_point = [150.1163, 2.2009]
    pixel_scale = "30mas"
    naxis = [20000, 20000]
    overlap = 400
    [cosmos.tiling.cw]
    tangent_point = [150.1163, 2.2009]
    rotation = 20
    [cosmos.tiling.cw.tiles.A1]
    "30mas" = { crpix = [1000, 1000], naxis = [2000, 2000] }
    [cosmos.tiling.primer]
    tangent_point = [150.12, 2.33]
    [cosmos.tiling.primer.30mas]
    crpix = [1000, 1000]
    naxis = [2000, 2000]

    [cosmos.nircam]
    filters = ["f444w"]
    files = ["jw01727*"]
"""

_RECORD = """
    version = 1
    default = "cos"
    [grids.cos]
    kind = "rule"
    [grids.cos.tiles.cosx50y50.30mas]
    crpix = [10000.5, 10000.5]
    naxis = [20000, 20000]
    [grids.cos.tiles.cosx51y50.30mas]
    crpix = [-9599.5, 10000.5]
    naxis = [20000, 20000]
    [grids.cw]
    kind = "list"
    [grids.cw.tiles.A1.30mas]
    crpix = [1000, 1000]
    naxis = [2000, 2000]
"""


def _write_record(root, field="cosmos", body=_RECORD):
    d = root / "reference" / "fields" / field
    d.mkdir(parents=True)
    (d / "tiling.toml").write_text(textwrap.dedent(body))


def test_a_grid_by_rule_and_a_grid_of_one_tile_are_read(tmp_path, monkeypatch):
    _write_root(tmp_path, monkeypatch, _RULE_TOML)
    section = F.load_fields_toml()["cosmos"]
    grids = F.field_grids(section)
    assert {n: g["kind"] for n, g in grids.items()} == {
        "cos": "rule", "cw": "list", "primer": "single"}
    assert grids["cos"]["tiles"] == {} and list(grids["primer"]["tiles"]) == ["primer"]
    assert F.declared_tiles_and_epochs(section)[0] == {"A1", "primer"}
    assert F.grid_of_tile(section, "cosx49y51") == "cos"
    assert F.grid_of_tile(section, "primer") == "primer"
    assert F.grid_of_tile(section, "cwx49y51") is None      # cw is not by rule
    assert F.grid_of_tile(section, "cosx4y5") is None
    assert F.tile_is_declared(section, "A1") and not F.tile_is_declared(section, "full")


def test_scope_mosaics_keeps_the_tiles_of_a_grid_by_rule(tmp_path, monkeypatch, capsys):
    _write_root(tmp_path, monkeypatch, _RULE_TOML)
    mosaics = [_mos("cosx50y50"), _mos("A1"), _mos("primer"), _mos("zzzx50y50")]
    kept = nc.scope_mosaics_to_fields_toml(mosaics, "cosmos")
    assert [m["tile"] for m in kept] == ["cosx50y50", "A1", "primer"]
    assert "tile 'zzzx50y50'" in capsys.readouterr().out


def test_a_rule_grids_tiles_come_from_the_tiling_record(tmp_path, monkeypatch):
    root = _write_root(tmp_path, monkeypatch, _RULE_TOML)
    section = F.load_fields_toml()["cosmos"]
    # no record: the built tiles are unknown, so the row leaves both tile
    # columns to the cloud
    assert F.read_tiling_record("cosmos") is None
    assert F.default_grid_tiles(section, "cosmos") == []
    row = F.field_config_row("cosmos", section)
    assert "tiles" not in row and "fiducial_tiles" not in row
    assert F._n_tiles(row) == "?"
    _write_record(root)
    assert F.read_tiling_record("cosmos") == {
        "cos": ["cosx50y50", "cosx51y50"], "cw": ["A1"]}
    assert F.default_grid_tiles(section, "cosmos") == ["cosx50y50", "cosx51y50"]
    row = F.field_config_row("cosmos", section)
    assert row["fiducial_tiles"] == ["cosx50y50", "cosx51y50"]
    assert row["tiles"] == ["A1", "cosx50y50", "cosx51y50", "primer"]
    assert (row["center_ra"], row["center_dec"]) == (150.1163, 2.2009)


# --- program numbers, per telescope ------------------------------------------

_TILING = {"main": {"tangent_point": [1.0, 2.0], "rotation": 0.0,
                    "tiles": {"t": {"30mas": {"crpix": [1, 2], "naxis": [3, 4]}}}}}


def test_jwst_program_numbers_are_every_jwst_instruments(tmp_path, monkeypatch):
    monkeypatch.setenv("CAMPFIRE_ROOT", str(tmp_path))
    row = F.field_config_row("x", {
        "tiling": _TILING,
        "nircam": {"filters": ["f444w"], "files": ["jw01727*"]},
        "miri": {"filters": ["f770w"], "files": ["jw01727*", "jw02514*"]}})
    assert row["jwst_program_ids"] == [1727, 2514]
    assert row["file_globs"] == ["jw01727*", "jw02514*"]
    assert row["filters"] == ["f444w", "f770w"]
    assert row["roman_program_ids"] == [] and row["hst_program_ids"] == []
    # a field with MIRI alone
    row = F.field_config_row("x", {"tiling": _TILING,
                                   "miri": {"filters": ["f770w"], "files": ["jw01207*"]}})
    assert row["jwst_program_ids"] == [1207]


def test_roman_program_numbers_come_from_its_globs(tmp_path, monkeypatch):
    monkeypatch.setenv("CAMPFIRE_ROOT", str(tmp_path))
    row = F.field_config_row("x", {
        "tiling": _TILING,
        "romanwfi": {"filters": ["f158"], "files": ["r00342*", "r0003201*", "*"]}})
    assert row["roman_program_ids"] == [32, 342]      # `*` names no program
    assert row["jwst_program_ids"] == []


def test_hst_proposal_numbers_come_from_the_exposures_on_disk(tmp_path, monkeypatch):
    from astropy.io import fits
    monkeypatch.setenv("CAMPFIRE_ROOT", str(tmp_path))
    section = {"tiling": _TILING,
               "acswfc": {"filters": ["f606w"], "files": ["jczgn*", "jbkz69*"]},
               "wfc3ir": {"filters": ["f160w"], "files": ["iczgn*"]}}
    # the instruments are configured but nothing is reduced here: unknown, so
    # the column is left to the cloud
    assert "hst_program_ids" not in F.field_config_row("x", section)

    def exposure(inst, filt, name, proposal):
        d = tmp_path / "products" / inst / "x" / filt
        d.mkdir(parents=True, exist_ok=True)
        hdr = fits.Header()
        hdr["PROPOSID"] = proposal
        fits.PrimaryHDU(header=hdr).writeto(d / name)

    exposure("acswfc", "f606w", "jczgn3a1q_wfc1.fits", 14096)
    exposure("acswfc", "f606w", "jbkz69cqq_wfc2.fits", 12166)
    exposure("wfc3ir", "f160w", "iczgn2cbq_ir.fits", 14096)
    exposure("acswfc", "f606w", "mosaic_acswfc_f606w_x_30mas_t_sci.fits", 99999)
    row = F.field_config_row("x", section)
    assert row["hst_program_ids"] == [12166, 14096]
    assert row["jwst_program_ids"] == []


# --- regions ------------------------------------------------------------------

def _cosmos_section():
    import tomllib
    return tomllib.loads(textwrap.dedent(_FIELDS_TOML))["cosmos"]


def test_a_fields_regions_are_lifted_into_its_row():
    section = {**_cosmos_section(), "regions": [
        {"name": "PRIMER", "center": [150.125, 2.333], "radius_arcmin": 6},
        {"name": "CANDELS", "polygon": [[150.06, 2.17], [150.2, 2.17], [150.2, 2.48]]}]}
    row = F.field_config_row("cosmos", section)
    assert row["regions"] == [
        {"name": "PRIMER", "center": [150.125, 2.333], "radius_arcmin": 6.0},
        {"name": "CANDELS", "polygon": [[150.06, 2.17], [150.2, 2.17], [150.2, 2.48]]}]
    assert F.field_config_row("cosmos", _cosmos_section())["regions"] == []


@pytest.mark.parametrize("region", [
    {"center": [150.0, 2.0], "radius_arcmin": 1},
    {"name": "a"},
    {"name": "a", "center": [150.0, 2.0], "radius_arcmin": 1, "polygon": [[1, 1], [2, 1], [2, 2]]},
    {"name": "a", "center": [150.0, 2.0], "radius_arcmin": 0},
    {"name": "a", "polygon": [[1, 1], [2, 1]]},
])
def test_a_malformed_region_is_refused(region):
    with pytest.raises(ValueError, match="region"):
        F.field_regions("cosmos", {"regions": [region]})
