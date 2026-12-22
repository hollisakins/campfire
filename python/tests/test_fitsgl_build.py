"""Tests for `campfire fitsgl build`'s pure config-generation layer (epic #337).

Exercises the fitsgl-free functions in ``campfire.fitsgl.build`` — mosaic
selection, band grouping, RGB-viewer derivation, and fitsgl.toml assembly — so CI
covers the logic without the FitsGL producer installed or any real NIRCam data.
The producer-import contract lives in ``test_fitsgl_packaging.py``.
"""

import json

import toml

from campfire.fitsgl.build import (
    _drop_split_lattice_bands,
    _load_rgb_config,
    _rgb_config_from_fields_toml,
    band_scales,
    build_fitsgl_toml,
    derive_viewer,
    group_bands,
    nest_level,
    select_mosaics,
)


# --- build_fitsgl_toml ------------------------------------------------------

def test_build_fitsgl_toml_composite_inputs_are_lists(tmp_path):
    a, b, c = tmp_path / "a.fits", tmp_path / "b.fits", tmp_path / "c.fits"
    for p in (a, b, c):
        p.write_bytes(b"\x00")
    bands = {"f150w": [a, b], "f444w": [c]}
    viewer = {"default": "single", "band": "f444w", "stretch": "asinh"}

    d = build_fitsgl_toml("cosmos", bands=bands, viewer=viewer,
                          pixel_scale="30mas", single_tile=False)

    assert d["dataset"]["name"] == "cosmos"
    assert d["build"]["shared_grid"] is True
    assert d["build"]["quantize_level"] == 8
    by_name = {b["name"]: b for b in d["dataset"]["bands"]}
    assert isinstance(by_name["f150w"]["input"], list) and len(by_name["f150w"]["input"]) == 2
    assert isinstance(by_name["f444w"]["input"], list) and len(by_name["f444w"]["input"]) == 1
    assert by_name["f150w"]["label"] == "F150W"
    # paths are absolutized so the toml can live anywhere
    assert all(p.startswith("/") for p in by_name["f150w"]["input"])


def test_build_fitsgl_toml_single_tile_input_is_str(tmp_path):
    x = tmp_path / "x.fits"
    x.write_bytes(b"\x00")
    d = build_fitsgl_toml("cosmos", bands={"f444w": x}, viewer={"default": "single"},
                          pixel_scale="30mas", single_tile=True, tile="PRIMER")
    assert d["dataset"]["name"] == "cosmos__PRIMER"
    assert isinstance(d["dataset"]["bands"][0]["input"], str)


def test_build_fitsgl_toml_serializes_as_array_of_tables(tmp_path):
    a = tmp_path / "a.fits"
    a.write_bytes(b"\x00")
    d = build_fitsgl_toml("cosmos", bands={"f444w": [a]},
                          viewer={"default": "single", "band": "f444w"},
                          pixel_scale="30mas", single_tile=False)
    # round-trips through the toml serializer FitsGL will parse
    reparsed = toml.loads(toml.dumps(d))
    assert reparsed["dataset"]["bands"][0]["name"] == "f444w"
    assert reparsed["build"]["shared_grid"] is True


# --- derive_viewer ----------------------------------------------------------

def test_derive_viewer_rgb_from_color_weights():
    rgb = {"f444w": (1.0, 0.0, 0.0), "f277w": (0.0, 1.0, 0.0), "f150w": (0.0, 0.0, 1.0)}
    v = derive_viewer(rgb, ["f150w", "f277w", "f444w"])
    assert v["default"] == "rgb"
    assert v["r"] == "f444w" and v["g"] == "f277w" and v["b"] == "f150w"
    assert v["stretch"] == "trilogy"
    # the FULL weight table ships (faithful weighted composite), band order kept
    assert v["weights"] == {
        "f150w": [0.0, 0.0, 1.0],
        "f277w": [0.0, 1.0, 0.0],
        "f444w": [1.0, 0.0, 0.0],
    }
    assert "trilogy" not in v  # no knobs -> viewer defaults


def test_derive_viewer_rescales_weights_and_passes_trilogy_knobs():
    rgb = {"f444w": (2.0, 0.0, 0.0), "f277w": (0.0, 1.0, 0.0), "f150w": (0.0, 0.0, 1.0)}
    v = derive_viewer(rgb, ["f150w", "f277w", "f444w"],
                      trilogy={"noiselum": 0.12, "satpercent": 0.01, "noisesig": 2.0})
    # global max 2.0 rescales everything into the knob UI's [0,1]
    assert v["weights"]["f444w"] == [1.0, 0.0, 0.0]
    assert v["weights"]["f277w"] == [0.0, 0.5, 0.0]
    assert v["trilogy"] == {"noiselum": 0.12, "satpercent": 0.01, "noisesig": 2.0}
    # nested tables land AFTER the scalar keys so the serialized TOML is valid
    keys = list(v)
    assert keys.index("weights") > keys.index("stretch")
    reparsed = toml.loads(toml.dumps({"viewer": v}))
    assert reparsed["viewer"]["trilogy"]["noiselum"] == 0.12


def test_derive_viewer_single_band_fallback_without_rgb():
    v = derive_viewer(None, ["f150w", "f444w"])
    assert v["default"] == "single"
    assert v["band"] == "f444w"  # reddest present
    assert v["stretch"] == "asinh"
    # orientation is the viewer's default (north up), as with an RGB view (#815)
    assert "north_up" not in v


def test_derive_viewer_single_when_fewer_than_three_rgb_filters():
    rgb = {"f444w": (1.0, 0.0, 0.0), "f150w": (0.0, 0.0, 1.0)}
    v = derive_viewer(rgb, ["f150w", "f444w"])
    assert v["default"] == "single"


def test_derive_viewer_empty_bands():
    v = derive_viewer(None, [])
    assert v["default"] == "single" and "band" not in v


# --- _rgb_channels_from_fields_toml / _load_rgb_channels ---------------------

def _write_fields_toml(tmp_path, monkeypatch, body):
    """A $CAMPFIRE_ROOT with config/fields.toml containing ``body``."""
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "fields.toml").write_text(body)
    monkeypatch.setenv("CAMPFIRE_ROOT", str(tmp_path))


def test_rgb_channels_from_fields_toml(tmp_path, monkeypatch):
    _write_fields_toml(tmp_path, monkeypatch, """
config_version = 2

[egs.nircam.rgb]
noiselum = 0.12

[egs.nircam.rgb.channels]
f115w = [0.0, 0.0, 1.0]
F444W = [1.0, 0.0, 0.0]
f277w = [0.0, 1.0, 0.0]
""")
    ch, knobs = _rgb_config_from_fields_toml("egs")
    # weights parsed as float tuples; filter keys lowercased to match band names
    assert ch == {
        "f115w": (0.0, 0.0, 1.0),
        "f444w": (1.0, 0.0, 0.0),
        "f277w": (0.0, 1.0, 0.0),
    }
    assert knobs == {"noiselum": 0.12}
    # end-to-end: this is exactly what derive_viewer needs for an RGB default
    v = derive_viewer(ch, ["f115w", "f277w", "f444w"], trilogy=knobs)
    assert v["default"] == "rgb" and v["stretch"] == "trilogy"
    assert v["trilogy"] == {"noiselum": 0.12}


def test_rgb_channels_from_fields_toml_skips_malformed_entries(tmp_path, monkeypatch):
    _write_fields_toml(tmp_path, monkeypatch, """
config_version = 2

[egs.nircam.rgb.channels]
f115w = [0.0, 0.0, 1.0]
f277w = [0.0, 1.0]
f444w = "red"
""")
    assert _rgb_config_from_fields_toml("egs") == ({"f115w": (0.0, 0.0, 1.0)}, None)


def test_rgb_channels_from_fields_toml_missing(tmp_path, monkeypatch):
    # no rgb block at all
    _write_fields_toml(tmp_path, monkeypatch, "config_version = 2\n[egs.nircam]\n")
    assert _rgb_config_from_fields_toml("egs") == (None, None)
    # no field table
    assert _rgb_config_from_fields_toml("cosmos") == (None, None)
    # no CAMPFIRE_ROOT
    monkeypatch.delenv("CAMPFIRE_ROOT")
    assert _rgb_config_from_fields_toml("egs") == (None, None)


def test_load_rgb_channels_prefers_fields_toml(tmp_path, monkeypatch):
    """fields.toml wins without ever touching the legacy imaging.toml path."""
    _write_fields_toml(tmp_path, monkeypatch, """
config_version = 2

[egs.nircam.rgb.channels]
f115w = [0.0, 0.0, 1.0]
f277w = [0.0, 1.0, 0.0]
f444w = [1.0, 0.0, 0.0]
""")

    def boom(field):
        raise AssertionError("legacy imaging.toml path must not be consulted")

    monkeypatch.setattr("campfire.fitsgl.build._rgb_config_from_imaging_toml", boom)
    ch, _knobs = _load_rgb_config("egs")
    assert set(ch) == {"f115w", "f277w", "f444w"}


def test_load_rgb_channels_none_when_no_config(tmp_path, monkeypatch, capsys):
    """No fields.toml block and no imaging.toml → None, but never silent."""
    _write_fields_toml(tmp_path, monkeypatch, "config_version = 2\n[egs.nircam]\n")
    monkeypatch.setattr(
        "campfire.fitsgl.build._rgb_config_from_imaging_toml", lambda field: (None, None)
    )
    assert _load_rgb_config("egs") == (None, None)
    out = capsys.readouterr().out
    assert "no RGB config" in out and "[egs.rgb.channels]" in out


# --- select_mosaics / group_bands (real discover_mosaics on a fake tree) -----

def _write_mosaic(products, field, filt, tile, scale, exts, epoch=""):
    """Create a version-free mosaic slot (manifest + given extension files).

    ``epoch`` non-empty writes a subset epoch mosaic (``..._<epoch>``, as
    ``cfpipe nircam combine --epoch`` produces), which `discover_mosaics`
    reconstructs from the manifest's ``epoch`` field.
    """
    fdir = products / filt
    fdir.mkdir(parents=True, exist_ok=True)
    base = f"mosaic_nircam_{filt}_{field}_{scale}_{tile}"
    if epoch:
        base += f"_{epoch}"
    manifest = {
        "mosaic_name": base, "field": field, "filter": filt,
        "tile": tile, "pixel_scale": scale,
    }
    if epoch:
        manifest["epoch"] = epoch
    (fdir / f"{base}_manifest.json").write_text(json.dumps(manifest))
    for suffix in exts:
        (fdir / f"{base}{suffix}").write_bytes(b"\x00")


def _fake_field(tmp_path):
    """A cosmos products tree: A1/B2 at 30mas (fiducial), PRIMER + a 60mas slot."""
    products = tmp_path / "products" / "nircam" / "cosmos"
    # A1: sci + i2d present (extension preference should pick sci)
    _write_mosaic(products, "cosmos", "f444w", "A1", "30mas", ("_sci.fits", "_i2d.fits"))
    _write_mosaic(products, "cosmos", "f150w", "A1", "30mas", ("_sci.fits",))
    # B2: only i2d present (fallback)
    _write_mosaic(products, "cosmos", "f444w", "B2", "30mas", ("_i2d.fits",))
    _write_mosaic(products, "cosmos", "f150w", "B2", "30mas", ("_sci.fits",))
    # PRIMER: off-grid, not in the fiducial set
    _write_mosaic(products, "cosmos", "f444w", "PRIMER", "30mas", ("_i2d.fits",))
    # a coarser scale of a filter that has the reference scale: not taken
    _write_mosaic(products, "cosmos", "f444w", "A1", "60mas", ("_i2d.fits",))
    # an epoch subset of f444w/A1: same (filter, tile) as the full-field mosaic,
    # sorts BEFORE it (`A1_CW_manifest` < `A1_manifest`), so absent an epoch filter
    # it would win the (filter, tile) slot and yield an incomplete map.
    _write_mosaic(products, "cosmos", "f444w", "A1", "30mas", ("_sci.fits",), epoch="CW")
    return {"products": products}


def test_select_mosaics_filters_scale_and_tiles(tmp_path):
    dirs = _fake_field(tmp_path)
    picked = select_mosaics(dirs, "cosmos", ["f150w", "f444w"],
                            pixel_scale="30mas", tiles={"A1", "B2"})
    # PRIMER and f444w's 60mas slot are excluded
    assert {(m["filter"], m["tile"]) for m in picked} == {
        ("f444w", "A1"), ("f444w", "B2"), ("f150w", "A1"), ("f150w", "B2"),
    }
    # extension preference: sci wins for A1/f444w (both present); i2d for B2/f444w
    ext = {(m["filter"], m["tile"]): m["extension"] for m in picked}
    assert ext[("f444w", "A1")] == "sci"
    assert ext[("f444w", "B2")] == "i2d"


def test_nest_level():
    assert nest_level("30mas", "30mas") == 0
    assert nest_level("60mas", "30mas") == 1
    assert nest_level("120mas", "30mas") == 2
    assert nest_level("30mas", "60mas") is None  # finer than the reference
    assert nest_level("40mas", "30mas") is None  # not a power of two
    assert nest_level("90mas", "30mas") is None


def test_select_mosaics_takes_a_band_at_its_own_scale(tmp_path):
    """A filter with no mosaic at the reference scale joins at its finest
    coarser nested scale, every tile of it at that one scale."""
    dirs = _fake_field(tmp_path)
    products = dirs["products"]
    # f770w only at 60mas (as MIRI is combined); f1000w at 60mas and 120mas
    _write_mosaic(products, "cosmos", "f770w", "A1", "60mas", ("_sci.fits",))
    _write_mosaic(products, "cosmos", "f770w", "B2", "60mas", ("_sci.fits",))
    _write_mosaic(products, "cosmos", "f1000w", "A1", "120mas", ("_sci.fits",))
    _write_mosaic(products, "cosmos", "f1000w", "B2", "60mas", ("_sci.fits",))
    # a scale that does not nest is never taken
    _write_mosaic(products, "cosmos", "f1500w", "A1", "40mas", ("_sci.fits",))
    picked = select_mosaics(dirs, "cosmos", ["f444w", "f770w", "f1000w", "f1500w"],
                            pixel_scale="30mas", tiles={"A1", "B2"})
    got = {(m["filter"], m["tile"]): m["pixel_scale"] for m in picked}
    assert got == {
        ("f444w", "A1"): "30mas", ("f444w", "B2"): "30mas",
        ("f770w", "A1"): "60mas", ("f770w", "B2"): "60mas",
        ("f1000w", "B2"): "60mas",  # the 120mas tile is dropped, not mixed in
    }
    assert band_scales(picked) == {"f444w": "30mas", "f770w": "60mas", "f1000w": "60mas"}


def _write_fits(path, crpix):
    from astropy.io import fits
    import numpy as np
    hdu = fits.PrimaryHDU(np.zeros((2, 2), dtype="float32"))
    hdu.header["CRPIX1"], hdu.header["CRPIX2"] = crpix
    hdu.writeto(path)


def test_a_band_with_tiles_off_one_lattice_is_left_out(tmp_path, capsys):
    """Tiles half a pixel apart cannot be placed by FitsGL: the band is dropped
    (with a warning) instead of failing the whole dataset."""
    def mosaic(filt, tile, crpix):
        path = tmp_path / f"{filt}_{tile}.fits"
        _write_fits(path, crpix)
        return {"filter": filt, "tile": tile, "pixel_scale": "60mas", "path": path}
    good = [mosaic("f770w", "A1", (100.25, 50.75)), mosaic("f770w", "A2", (-8549.75, 50.75))]
    split = [mosaic("f1000w", "A1", (100.25, 11545.75)), mosaic("f1000w", "A7", (100.25, 23086.25))]
    single = [mosaic("f2100w", "A7", (100.25, 23086.25))]
    kept = _drop_split_lattice_bands(good + split + single)
    assert {m["filter"] for m in kept} == {"f770w", "f2100w"}
    assert "f1000w" in capsys.readouterr().err


def test_select_mosaics_skips_epoch_subsets(tmp_path):
    dirs = _fake_field(tmp_path)
    picked = select_mosaics(dirs, "cosmos", ["f150w", "f444w"],
                            pixel_scale="30mas", tiles={"A1", "B2"})
    # the epoch mosaic must not appear at all, and the f444w/A1 slot must be the
    # full-field mosaic (no `_CW`) despite the epoch mosaic sorting first
    assert all("_CW" not in str(m["path"]) for m in picked)
    a1_f444 = next(m for m in picked if m["filter"] == "f444w" and m["tile"] == "A1")
    assert a1_f444["path"].name == "mosaic_nircam_f444w_cosmos_30mas_A1_sci.fits"


def test_group_bands_composite_lists_per_filter(tmp_path):
    dirs = _fake_field(tmp_path)
    picked = select_mosaics(dirs, "cosmos", ["f150w", "f444w"],
                            pixel_scale="30mas", tiles={"A1", "B2"})
    bands = group_bands(picked, single_tile=False)
    assert set(bands) == {"f150w", "f444w"}
    assert all(isinstance(v, list) and len(v) == 2 for v in bands.values())
    # blue→red band ordering
    assert list(bands) == ["f150w", "f444w"]


def test_group_bands_single_tile_scalar_path(tmp_path):
    dirs = _fake_field(tmp_path)
    picked = select_mosaics(dirs, "cosmos", ["f444w"], pixel_scale="30mas", tiles={"A1"})
    bands = group_bands(picked, single_tile=True)
    assert set(bands) == {"f444w"}
    assert not isinstance(bands["f444w"], list)  # single path, not a list


def test_generated_viewer_block_parses_through_fitsgl(tmp_path):
    """The [viewer] dict derive_viewer emits must survive toml serialization AND
    fitsgl's own load_config validation (the real producer-contract seam)."""
    import pytest
    fitsgl_config = pytest.importorskip("fitsgl.config")

    for n in ("f115w", "f277w", "f444w"):
        (tmp_path / f"{n}.fits").write_bytes(b"\x00")
    rgb = {"f444w": (1.0, 0.0, 0.0), "f277w": (0.0, 1.0, 0.0), "f115w": (0.0, 0.0, 1.0)}
    viewer = derive_viewer(rgb, ["f115w", "f277w", "f444w"],
                           trilogy={"noiselum": 0.12, "satpercent": 0.01})
    d = build_fitsgl_toml(
        "egs",
        bands={n: [tmp_path / f"{n}.fits"] for n in ("f115w", "f277w", "f444w")},
        viewer=viewer, pixel_scale="30mas", single_tile=False,
    )
    p = tmp_path / "egs.toml"
    p.write_text(toml.dumps(d))
    cfg = fitsgl_config.load_config(p)
    assert cfg.viewer.mode == "rgb" and cfg.viewer.stretch == "trilogy"
    assert cfg.viewer.weights == {
        "f115w": (0.0, 0.0, 1.0),
        "f277w": (0.0, 1.0, 0.0),
        "f444w": (1.0, 0.0, 0.0),
    }
    assert cfg.viewer.trilogy == {"noiselum": 0.12, "satpercent": 0.01}


def test_derive_viewer_caps_weights_at_fitsgl_composite_max(capsys):
    """>12 usable filters: keep the strongest by total weight (FitsGL rejects a
    longer [viewer.weights]), preserve wavelength order, and say what dropped."""
    filters = [f"f{100 + 10 * i}w" for i in range(14)]  # wavelength-ordered
    # total weight rises with wavelength, so the two bluest are the weakest
    rgb = {f: (0.1 * (i + 1), 0.0, 0.0) for i, f in enumerate(filters)}
    v = derive_viewer(rgb, filters)
    assert v["default"] == "rgb"
    assert len(v["weights"]) == 12
    assert list(v["weights"]) == filters[2:]  # weakest two dropped, order kept
    out = capsys.readouterr().out
    assert "cap at 12" in out and "f100w" in out and "f110w" in out


def test_the_composite_set_is_the_default_grids_tiles(tmp_path, monkeypatch):
    from campfire.fitsgl.build import _fiducial_tiles_from_toml
    _write_fields_toml(tmp_path, monkeypatch, """
config_version = 2

[cosmos.tiling]
default = "cw"
[cosmos.tiling.primer.tiles.primer.30mas]
crpix = [1, 1]
naxis = [2, 2]
[cosmos.tiling.cw.tiles.A1.30mas]
crpix = [1, 1]
naxis = [2, 2]
[cosmos.tiling.cw.tiles.B2.30mas]
crpix = [3, 1]
naxis = [2, 2]
""")
    assert _fiducial_tiles_from_toml("cosmos") == ["A1", "B2"]
    assert _fiducial_tiles_from_toml("uds") == []


def test_the_composite_set_of_a_rule_grid_is_the_tiles_built(tmp_path, monkeypatch):
    from campfire.fitsgl.build import _fiducial_tiles_from_toml
    _write_fields_toml(tmp_path, monkeypatch, """
config_version = 2

[cosmos.tiling.cos]
scheme = 1
tangent_point = [150.1, 2.2]
pixel_scale = "30mas"
naxis = [20000, 20000]
overlap = 400
""")
    assert _fiducial_tiles_from_toml("cosmos") == []
    record = tmp_path / "reference" / "fields" / "cosmos"
    record.mkdir(parents=True)
    (record / "tiling.toml").write_text(
        'version = 1\n[grids.cos.tiles.cosx50y50.30mas]\n'
        'crpix = [1, 1]\nnaxis = [2, 2]\n')
    assert _fiducial_tiles_from_toml("cosmos") == ["cosx50y50"]
