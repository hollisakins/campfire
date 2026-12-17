"""The field products of every imaging instrument.

Exposure maps, the layout plot and the sky coverage were NIRCam's alone; each
imaging instrument of a field has its own set now (``cfpipe <instrument>
expmap``), and the map dataset is built from every instrument's mosaics of the
field's tiles. These tests cover the client's side: the uploads carry the
instrument's layout kinds, the coverage is recorded per instrument without
touching NIRCam's, and the map build picks up another instrument's bands in
wavelength order. The second instrument is ``testcam`` (the
``second_instrument`` fixture). The database's side is
supabase/tests/check_field_coverage.sql.
"""

import json
import textwrap

import click
import pytest

from campfire.deploy import fields as F
from campfire.deploy import nircam as nc
from campfire.fitsgl import build as fb
from campfire_layout import parse_key
from tests.fakes import FakePostgrest


_FIELDS_TOML = """
    config_version = 2

    [cosmos.tiling.main]
    tangent_point = [150.1163, 2.2009]
    [cosmos.tiling.main.tiles.A1]
    "30mas" = { crpix = [1000, 1000], naxis = [2000, 2000] }

    [cosmos.nircam]
    filters = ["f115w", "f444w"]
    files = ["jw01727*"]

    [cosmos.testcam]
    filters = ["f814w"]
    files = ["tc*"]
"""


def _write_root(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "fields.toml").write_text(textwrap.dedent(_FIELDS_TOML))
    monkeypatch.setenv("CAMPFIRE_ROOT", str(tmp_path))
    return tmp_path


def _mosaic_on_disk(root, instrument, field, filt, tile, scale="30mas"):
    fdir = root / "products" / instrument / field / filt
    fdir.mkdir(parents=True, exist_ok=True)
    base = f"mosaic_{instrument}_{filt}_{field}_{scale}_{tile}"
    (fdir / f"{base}_manifest.json").write_text(json.dumps({
        "mosaic_name": base, "field": field, "filter": filt, "tile": tile,
        "pixel_scale": scale}))
    (fdir / f"{base}_sci.fits").write_bytes(b"\x00")
    return fdir / f"{base}_sci.fits"


def _field_products(root, instrument, filt):
    products = root / "products" / instrument / "cosmos"
    fdir = products / filt
    fdir.mkdir(parents=True)
    for name in (f"expmap_cosmos_{filt}.fits", f"expmap_cosmos_{filt}.png",
                 f"expmap_cosmos_{filt}.pdf", f"expmap_cosmos_{filt}_uncal.fits"):
        (fdir / name).write_bytes(b"x")
    (products / "cosmos_layout.png").write_bytes(b"\x89PNG")
    (products / "cosmos_layout.json").write_text("{}")
    return {"products": products}


# ---------------------------------------------------------------------------
# uploads: exposure maps and the layout plot, per instrument
# ---------------------------------------------------------------------------

def test_exposure_maps_and_layout_upload_under_the_instruments_kinds(tmp_path,
                                                                    second_instrument):
    dirs = _field_products(tmp_path, second_instrument, "f770w")
    profile = nc.imaging_profile(second_instrument)

    keys = sorted(t.r2_key for t in nc.discover_expmap_tasks(dirs, "cosmos", ["f770w"], profile))
    # the map and its dark plot; the light PDF and a stage-decorated map stay local
    assert keys == [
        "data/products/testcam/cosmos/f770w/expmap_cosmos_f770w.fits",
        "data/products/testcam/cosmos/f770w/expmap_cosmos_f770w.png",
    ]
    (layout,) = nc.discover_layout_tasks(dirs, "cosmos", profile)
    assert layout.r2_key == "data/products/testcam/cosmos/cosmos_layout.png"


def test_nircam_field_products_keep_their_kinds(tmp_path):
    dirs = _field_products(tmp_path, "nircam", "f444w")
    tasks = nc.discover_expmap_tasks(dirs, "cosmos", ["f444w"])
    assert sorted(parse_key(t.r2_key).product_type for t in tasks) == [
        "nircam_expmap", "nircam_expmap_plot"]
    (layout,) = nc.discover_layout_tasks(dirs, "cosmos")
    assert parse_key(layout.r2_key).product_type == "nircam_layout"


# ---------------------------------------------------------------------------
# coverage: one entry per instrument
# ---------------------------------------------------------------------------

def test_another_instruments_deploy_records_its_coverage_under_its_own_key(tmp_path, monkeypatch):
    _write_root(tmp_path, monkeypatch)
    products = tmp_path / "products" / "testcam" / "cosmos"
    products.mkdir(parents=True)
    (products / "cosmos_layout.json").write_text(json.dumps({
        "instrument": "testcam", "coverage_area_arcmin2": 58.2,
        "coverage_area_deg2": 0.0161667, "pixel_scale_arcsec": 0.5}))
    client = FakePostgrest()
    assert F.upsert_field_on_deploy(client, products, "cosmos", 77, instrument="testcam") is True

    # the config upsert carries nothing of NIRCam's deploy-owned columns
    (name, _conflict, row), = client.upserts
    assert name == "fields"
    for column in ("latest_deployment_id", "coverage_area_arcmin2",
                   "coverage_area_deg2", "expmap_pixel_scale_arcsec",
                   "instrument_coverage"):
        assert column not in row
    # the coverage goes through the merging RPC, one instrument's entry
    (rpc,) = [r for r in client.rpcs if r.name == "set_field_coverage"]
    assert rpc.params == {
        "p_field": "cosmos", "p_instrument": "testcam",
        "p_coverage": {"area_arcmin2": 58.2, "area_deg2": 0.0161667,
                       "pixel_scale_arcsec": 0.5, "deployment_id": 77}}


def test_a_deploy_without_a_layout_file_says_so_and_records_nothing(tmp_path, monkeypatch, capsys):
    _write_root(tmp_path, monkeypatch)
    products = tmp_path / "products" / "testcam" / "cosmos"
    products.mkdir(parents=True)
    client = FakePostgrest()
    assert F.upsert_field_on_deploy(client, products, "cosmos", 5, instrument="testcam") is True
    assert "set_field_coverage" not in client.rpc_names()
    assert "cfpipe testcam expmap --field cosmos" in capsys.readouterr().out
    (_name, _conflict, row), = client.upserts
    assert row["field"] == "cosmos"


def test_a_nircam_deploy_writes_the_typed_columns_as_before(tmp_path, monkeypatch):
    _write_root(tmp_path, monkeypatch)
    products = tmp_path / "products" / "nircam" / "cosmos"
    products.mkdir(parents=True)
    (products / "cosmos_layout.json").write_text(json.dumps({
        "coverage_area_arcmin2": 1944.0, "coverage_area_deg2": 0.54,
        "pixel_scale_arcsec": 0.5}))
    client = FakePostgrest()
    assert F.upsert_field_on_deploy(client, products, "cosmos", 42, instrument="nircam") is True
    (_name, _conflict, row), = client.upserts
    assert row["latest_deployment_id"] == 42
    assert row["coverage_area_arcmin2"] == 1944.0
    assert row["expmap_pixel_scale_arcsec"] == 0.5
    assert "set_field_coverage" not in client.rpc_names()


_LAYOUT_WITH_OUTLINE = {
    "coverage_area_arcmin2": 58.2, "coverage_area_deg2": 0.0161667,
    "pixel_scale_arcsec": 0.5, "texp_range_s": [400.0, 3301.0],
    "footprint": [[[150.0, 2.0], [150.1, 2.0], [150.1, 2.1], [150.0, 2.0]]]}


@pytest.mark.parametrize("instrument", ["nircam", "testcam"])
def test_every_instruments_deploy_records_the_outline_of_its_coverage(tmp_path, monkeypatch, instrument):
    _write_root(tmp_path, monkeypatch)
    products = tmp_path / "products" / instrument / "cosmos"
    products.mkdir(parents=True)
    (products / "cosmos_layout.json").write_text(json.dumps(_LAYOUT_WITH_OUTLINE))
    client = FakePostgrest()
    assert F.upsert_field_on_deploy(client, products, "cosmos", 9, instrument=instrument) is True
    (rpc,) = [r for r in client.rpcs if r.name == "set_field_footprint"]
    assert rpc.params == {
        "p_field": "cosmos", "p_instrument": instrument,
        "p_footprint": {"rings": _LAYOUT_WITH_OUTLINE["footprint"],
                        "texp_range_s": [400.0, 3301.0], "deployment_id": 9}}
    # after the row exists: the upsert comes first
    assert client.upserts and "footprints" not in client.upserts[0][2]


def test_a_layout_file_without_an_outline_records_no_footprint(tmp_path, monkeypatch):
    _write_root(tmp_path, monkeypatch)
    products = tmp_path / "products" / "nircam" / "cosmos"
    products.mkdir(parents=True)
    (products / "cosmos_layout.json").write_text(json.dumps({"coverage_area_arcmin2": 1.0}))
    client = FakePostgrest()
    assert F.upsert_field_on_deploy(client, products, "cosmos", 9) is True
    assert "set_field_footprint" not in client.rpc_names()
    assert F.footprint_payload(None, 3) is None
    assert F.footprint_payload({"footprint": []}, 3) is None


def test_coverage_payload():
    assert F.instrument_coverage_payload(None, 1) is None
    assert F.instrument_coverage_payload({"field": "x"}, 1) is None
    assert F.instrument_coverage_payload({"pixel_scale_arcsec": 0.5}, None) == {
        "pixel_scale_arcsec": 0.5}


# ---------------------------------------------------------------------------
# the map dataset: every instrument's mosaics of the field's tiles
# ---------------------------------------------------------------------------

def test_the_map_build_takes_every_instruments_bands_in_wavelength_order(
        tmp_path, monkeypatch, second_instrument):
    _write_root(tmp_path, monkeypatch)
    _mosaic_on_disk(tmp_path, "nircam", "cosmos", "f444w", "A1")
    _mosaic_on_disk(tmp_path, "nircam", "cosmos", "f115w", "A1")
    other = _mosaic_on_disk(tmp_path, second_instrument, "cosmos", "f814w", "A1")
    _mosaic_on_disk(tmp_path, second_instrument, "cosmos", "f814w", "A9")   # not a declared tile

    mosaics = fb.select_field_mosaics("cosmos", pixel_scale="30mas", tiles=["A1"])
    assert {(m["instrument"], m["filter"]) for m in mosaics} == {
        ("nircam", "f115w"), ("nircam", "f444w"), (second_instrument, "f814w")}
    # testcam counts its filter numbers in nm (its profile's filter_unit_nm), so
    # its f814w is 0.81 micron and sorts ahead of NIRCam's f115w (1.15 micron)
    bands = fb.group_bands(mosaics, single_tile=False)
    assert list(bands) == ["f814w", "f115w", "f444w"]
    assert bands["f814w"] == [other]
    # the storage key the staleness hook hashes is the instrument's own
    key = next(m["storage_key"] for m in mosaics if m["instrument"] == second_instrument)
    assert key.startswith("data/products/testcam/cosmos/f814w/")


def test_a_nircam_only_field_builds_as_before(tmp_path, monkeypatch):
    _write_root(tmp_path, monkeypatch)
    _mosaic_on_disk(tmp_path, "nircam", "cosmos", "f444w", "A1")
    _mosaic_on_disk(tmp_path, "nircam", "cosmos", "f115w", "A1")
    mosaics = fb.select_field_mosaics("cosmos", pixel_scale="30mas", tiles=["A1"])
    assert list(fb.group_bands(mosaics, single_tile=False)) == ["f115w", "f444w"]
    assert fb.select_field_mosaics("uds", pixel_scale="30mas", tiles=["A1"]) == []


def test_the_default_single_band_is_the_reddest_across_instruments(second_instrument):
    instruments = {"f814w": second_instrument, "f115w": "nircam"}
    v = fb.derive_viewer(None, ["f814w", "f115w"], instruments=instruments)
    assert v["band"] == "f115w"
    # read as a NIRCam name, f814w would be 8.14 micron and win
    assert fb.derive_viewer(None, ["f814w", "f115w"])["band"] == "f814w"
    assert fb._filter_wavelength("f814w", second_instrument)[1] == 814
    assert fb._filter_wavelength("f444w")[1] == 4440
    # HST long-pass and extremely wide names
    assert fb._filter_wavelength("f850lp", "acswfc")[1] == 850
    assert fb._filter_wavelength("f350lp", "acswfc")[1] == 350
    assert fb._filter_wavelength("f160w", "wfc3ir")[1] == 1600
    # an instrument without a profile reads as the JWST convention
    assert fb._filter_wavelength("f770w", "unregistered")[1] == 7700


def test_two_instruments_with_one_filter_name_are_refused(tmp_path, monkeypatch,
                                                         second_instrument):
    _write_root(tmp_path, monkeypatch)
    _mosaic_on_disk(tmp_path, "nircam", "cosmos", "f814w", "A1")
    _mosaic_on_disk(tmp_path, second_instrument, "cosmos", "f814w", "A1")
    with pytest.raises(click.ClickException, match="from both nircam and testcam"):
        fb.select_field_mosaics("cosmos", pixel_scale="30mas", tiles=["A1"])
