"""Unit tests for the NIRCam canonical-exposure deploy (epic #261, N1).

Pure/local: the science-only content hash (SCI+DQ, stable across a header-only
re-save), the astrometric wcs_hash that goes with it (so a re-alignment is not
mistaken for a re-save), canonical FITS/expmap upload-task keys, the registry row
identity for a NIRCam exposure (field-scoped, admin-only, carrying both digests +
an exposure_ref), and digest threading through build_registry_rows. The full
upload + registry round-trip is exercised live against local Supabase in CI.
"""
import numpy as np
import pytest
from astropy.io import fits

from campfire.deploy import nircam as nc
from campfire.deploy import registry as reg
from campfire.deploy.r2 import UploadTask
from campfire_layout import KeyScheme, Scope, storage_key

ROOT = "jw01727028001_04101_00003_nrcalong"
EXP_KEY = f"data/products/nircam/cosmos/f444w/{ROOT}.fits"


def _make_exposure(path, sci, dq, *, extra_header=None, with_sci=True, with_dq=True):
    hdus = [fits.PrimaryHDU()]
    for k, v in (extra_header or {}).items():
        hdus[0].header[k] = v
    if with_sci:
        hdus.append(fits.ImageHDU(data=sci.astype("float32"), name="SCI"))
    if with_dq:
        hdus.append(fits.ImageHDU(data=dq.astype("int32"), name="DQ"))
    fits.HDUList(hdus).writeto(path, overwrite=True)
    return path


# --- _sci_dq_hash -----------------------------------------------------------

def test_sci_dq_hash_prefixed_and_stable_over_header_change(tmp_path):
    sci = np.arange(16, dtype="float32").reshape(4, 4)
    dq = np.zeros((4, 4), dtype="int32")
    a = _make_exposure(tmp_path / "a.fits", sci, dq)
    # Same SCI+DQ, different primary header (mimics a pipeline re-save that only
    # bumps timestamps) → identical digest.
    b = _make_exposure(tmp_path / "b.fits", sci, dq, extra_header={"DATE": "2026-07-01"})
    ha, hb = nc._sci_dq_hash(a), nc._sci_dq_hash(b)
    assert ha.startswith("sha256:") and len(ha) == len("sha256:") + 64
    assert ha == hb


def test_sci_dq_hash_changes_when_science_changes(tmp_path):
    dq = np.zeros((4, 4), dtype="int32")
    a = _make_exposure(tmp_path / "a.fits", np.zeros((4, 4), "float32"), dq)
    c = _make_exposure(tmp_path / "c.fits", np.ones((4, 4), "float32"), dq)
    assert nc._sci_dq_hash(a) != nc._sci_dq_hash(c)
    # A DQ change also flips it.
    d = _make_exposure(tmp_path / "d.fits", np.zeros((4, 4), "float32"),
                       np.ones((4, 4), "int32"))
    assert nc._sci_dq_hash(a) != nc._sci_dq_hash(d)


def test_sci_dq_hash_none_without_sci_or_dq(tmp_path):
    p = tmp_path / "e.fits"
    fits.HDUList([fits.PrimaryHDU()]).writeto(p, overwrite=True)
    assert nc._sci_dq_hash(p) is None


def test_sci_dq_hash_includes_cfmask(tmp_path):
    # A manual-mask edit (N7 records it as a CFMASK extension on the canonical,
    # without touching SCI/DQ) must still change the digest so the exposure
    # re-uploads; an un-masked exposure (no CFMASK) hashes as before.
    sci = np.arange(16, dtype="float32").reshape(4, 4)
    dq = np.zeros((4, 4), dtype="int32")
    plain = _make_exposure(tmp_path / "p.fits", sci, dq)
    masked = _make_exposure(tmp_path / "m.fits", sci, dq)
    cf = np.zeros((4, 4), dtype="uint8")
    cf[1, 1] = 1
    with fits.open(masked, mode="update") as hdul:
        hdul.append(fits.ImageHDU(data=cf, name="CFMASK"))
        hdul.flush()
    assert nc._sci_dq_hash(masked) != nc._sci_dq_hash(plain)


def test_sci_dq_hash_includes_cfspike(tmp_path):
    # The pipeline's diffraction-spike mask follows the CFMASK contract: on the
    # canonical, SCI/DQ untouched. A changed mask must re-upload the exposure,
    # and an exposure without one must hash as before.
    sci = np.arange(16, dtype="float32").reshape(4, 4)
    dq = np.zeros((4, 4), dtype="int32")
    plain = _make_exposure(tmp_path / "p.fits", sci, dq)
    digests = []
    for k, pix in enumerate([(1, 1), (2, 2)]):
        path = _make_exposure(tmp_path / f"s{k}.fits", sci, dq)
        spike = np.zeros((4, 4), dtype="uint8")
        spike[pix] = 1
        with fits.open(path, mode="update") as hdul:
            hdul.append(fits.ImageHDU(data=spike, name="CFSPIKE"))
            hdul.flush()
        digests.append(nc._sci_dq_hash(path))
    assert digests[0] != digests[1]
    assert nc._sci_dq_hash(plain) not in digests


# --- wcs_hash (the astrometric half of the exposure identity) ----------------

def _wcs_cards(crval1=150.0, crval2=2.0):
    return {
        "CTYPE1": "RA---TAN", "CTYPE2": "DEC--TAN",
        "CRPIX1": 1024.0, "CRPIX2": 1024.0,
        "CRVAL1": crval1, "CRVAL2": crval2,
        "CD1_1": -8.6e-6, "CD1_2": 0.0, "CD2_1": 0.0, "CD2_2": 8.6e-6,
    }


def _make_wcs_exposure(path, sci, dq, wcs_cards, *, extra_header=None):
    p = _make_exposure(path, sci, dq, extra_header=extra_header)
    with fits.open(p, mode="update") as hdul:
        for k, v in wcs_cards.items():
            hdul["SCI"].header[k] = v
        hdul.flush()
    return p


def test_wcs_hash_moves_when_the_solution_moves(tmp_path):
    from campfire.storage.hashing import wcs_hash
    sci = np.arange(16, dtype="float32").reshape(4, 4)
    dq = np.zeros((4, 4), dtype="int32")
    a = _make_wcs_exposure(tmp_path / "a.fits", sci, dq, _wcs_cards())
    # A re-alignment: same pixels, corrected reference position.
    b = _make_wcs_exposure(tmp_path / "b.fits", sci, dq,
                           _wcs_cards(crval1=150.0001))
    assert nc._sci_dq_hash(a) == nc._sci_dq_hash(b)   # science is identical...
    assert wcs_hash(a) != wcs_hash(b)                 # ...astrometry is not.
    assert wcs_hash(a).startswith("sha256:")


def test_wcs_hash_stable_across_a_plain_resave(tmp_path):
    # The property that makes a partial digest usable at all: nothing a re-save
    # touches (timestamps, HISTORY, card order) may move it.
    from campfire.storage.hashing import wcs_hash
    sci = np.arange(16, dtype="float32").reshape(4, 4)
    dq = np.zeros((4, 4), dtype="int32")
    p = _make_wcs_exposure(tmp_path / "a.fits", sci, dq, _wcs_cards())
    before = wcs_hash(p)
    with fits.open(p, mode="update") as hdul:
        hdul[0].header["DATE"] = "2026-07-27T12:00:00"
        hdul[0].header["HISTORY"] = "resaved"
        hdul["SCI"].header["BUNIT"] = "MJy/sr"
        hdul.flush()
    assert wcs_hash(p) == before


def test_wcs_hash_covers_sip_distortion(tmp_path):
    # update_fits_wcsinfo re-fits the SIP approximation from the corrected gwcs
    # on every solve, so a distortion-only change is a real astrometric change
    # that must not slip past the digest.
    from campfire.storage.hashing import wcs_hash
    sci = np.arange(16, dtype="float32").reshape(4, 4)
    dq = np.zeros((4, 4), dtype="int32")
    cards = dict(_wcs_cards(), A_ORDER=2, A_0_2=1e-7, B_ORDER=2, B_2_0=1e-7)
    a = _make_wcs_exposure(tmp_path / "a.fits", sci, dq, cards)
    b = _make_wcs_exposure(tmp_path / "b.fits", sci, dq,
                           dict(cards, A_0_2=2e-7))
    assert wcs_hash(a) != wcs_hash(b)


def test_wcs_hash_none_without_wcs_cards(tmp_path):
    # No WCS → no astrometric component. Must be None, never a digest over an
    # empty card set, so it can't compare equal to some other WCS-less file.
    from campfire.storage.hashing import wcs_hash
    p = _make_exposure(tmp_path / "e.fits", np.zeros((4, 4), "float32"),
                       np.zeros((4, 4), "int32"))
    assert wcs_hash(p) is None


def test_exposure_identity_matches_the_separate_digests(tmp_path):
    # exposure_identity() reads all from one open; it must agree exactly with
    # the standalone readers.
    from campfire.storage.hashing import exposure_identity, wcs_hash
    sci = np.arange(16, dtype="float32").reshape(4, 4)
    dq = np.zeros((4, 4), dtype="int32")
    p = _make_wcs_exposure(tmp_path / "a.fits", sci, dq, _wcs_cards())
    assert exposure_identity(p)[:2] == (nc._sci_dq_hash(p), wcs_hash(p))


def test_exposure_identity_matches_pipeline_recipe(tmp_path):
    # The client re-implements the pipeline's digests (it must not import the
    # pipeline). The two copies drifting apart would silently churn uploads, so
    # pin them together here.
    pipeline_manifest = pytest.importorskip(
        "campfire_pipeline.nircam.manifest",
        reason="campfire-pipeline not installed")
    from campfire.storage.hashing import exposure_identity
    sci = np.arange(16, dtype="float32").reshape(4, 4)
    dq = np.zeros((4, 4), dtype="int32")
    p = _make_wcs_exposure(tmp_path / "a.fits", sci, dq, _wcs_cards())
    assert exposure_identity(str(p))[:2] == (
        pipeline_manifest.compute_file_hash(str(p)),
        pipeline_manifest.compute_wcs_hash(str(p)),
    )


def test_sci_dq_hash_matches_pipeline_exposure_identity(tmp_path):
    # The mosaic manifest (schema 2) records each input's canonical exposure
    # identity with the pipeline's own copy of this recipe; the deploy
    # registers the client's. They must be the same string, masks included.
    pipeline_manifest = pytest.importorskip(
        "campfire_pipeline.nircam.manifest",
        reason="campfire-pipeline not installed")
    from astropy.io import fits
    from campfire.storage.hashing import sci_dq_hash
    mask = np.zeros((4, 4), dtype="uint8")
    mask[1, 2] = 1
    p = tmp_path / "masked.fits"
    fits.HDUList([
        fits.PrimaryHDU(),
        fits.ImageHDU(np.arange(16, dtype="float32").reshape(4, 4), name="SCI"),
        fits.ImageHDU(np.zeros((4, 4), dtype="int32"), name="DQ"),
        fits.ImageHDU(mask, name="CFMASK"),
        fits.ImageHDU(mask.T.copy(), name="CFSPIKE"),
    ]).writeto(p)
    assert sci_dq_hash(str(p)) == pipeline_manifest.compute_exposure_identity(str(p))


# --- upload-task builders ---------------------------------------------------

def test_build_fits_upload_tasks_uses_canonical_keys(tmp_path):
    path = tmp_path / f"{ROOT}.fits"
    path.write_bytes(b"\x00")
    exposures = {("f444w", ROOT): {"path": path, "filter": "f444w", "basename": ROOT}}
    tasks = nc.build_fits_upload_tasks("cosmos", exposures)
    assert len(tasks) == 1
    assert tasks[0].r2_key == EXP_KEY
    assert tasks[0].content_type == "application/fits"


def test_read_metadata_flags_only_combine_stamps(tmp_path):
    # CFP_MASK (apply_mask on the canonical) is allowed; CFP_BPIX / CFP_OUT
    # (ensemble steps) mark a mutated canonical the freeze guard must reject.
    sci = np.zeros((4, 4), "float32")
    dq = np.zeros((4, 4), "int32")
    clean = _make_exposure(tmp_path / "clean.fits", sci, dq,
                           extra_header={"CFP_JHAT": "t", "CFP_MASK": "t"})
    stamped = _make_exposure(tmp_path / "stamped.fits", sci, dq,
                             extra_header={"CFP_JHAT": "t", "CFP_OUT": "t"})
    assert nc._read_exposure_metadata(clean)["combine_stamped"] is False
    assert nc._read_exposure_metadata(stamped)["combine_stamped"] is True


def test_build_fits_upload_tasks_refuses_combine_stamped(tmp_path):
    path = tmp_path / f"{ROOT}.fits"
    path.write_bytes(b"\x00")
    exposures = {
        ("f444w", ROOT): {"path": path, "filter": "f444w", "basename": ROOT,
                          "combine_stamped": True},
    }
    with pytest.raises(RuntimeError, match="combine-mutated"):
        nc.build_fits_upload_tasks("cosmos", exposures)


def _align_root(tmp_path, monkeypatch, align):
    """A $CAMPFIRE_ROOT whose fields.toml gives ``cosmos`` this align section,
    with one catalog file; returns the catalog's ``rc=`` hash."""
    import hashlib
    import json
    root = tmp_path / "root"
    cats = root / "reference" / "nircam" / "cosmos" / "astrom_cats"
    cats.mkdir(parents=True)
    (cats / "ref.ecsv").write_bytes(b"reference catalog")
    (cats / "abs.ecsv").write_bytes(b"absolute catalog")
    (root / "config").mkdir()
    lines = ["config_version = 2", "[cosmos.nircam.align]"] + [f"{k} = {json.dumps(v)}" for k, v in align.items()]
    (root / "config" / "fields.toml").write_text("\n".join(lines) + "\n")
    monkeypatch.setenv("CAMPFIRE_ROOT", str(root))
    return {n: hashlib.sha256((cats / n).read_bytes()).hexdigest()[:8]
            for n in ("ref.ecsv", "abs.ecsv")}


def _exposure_info(tmp_path, cfp_algn):
    path = tmp_path / f"{ROOT}.fits"
    path.write_bytes(b"\x00")
    return {("f444w", ROOT): {"path": path, "filter": "f444w", "basename": ROOT,
                              "cfp_algn": cfp_algn}}


def test_read_metadata_carries_the_alignment_stamp(tmp_path):
    sci = np.zeros((4, 4), "float32")
    dq = np.zeros((4, 4), "int32")
    aligned = _make_exposure(tmp_path / "a.fits", sci, dq, extra_header={
        "CFP_ALGN": "dof=general res=0.01 n=30 rc=abcd1234"})
    bare = _make_exposure(tmp_path / "b.fits", sci, dq)
    assert nc._read_exposure_metadata(aligned)["cfp_algn"].endswith("rc=abcd1234")
    assert nc._read_exposure_metadata(bare)["cfp_algn"] is None


def test_deploy_takes_only_exposures_aligned_to_the_named_catalog(tmp_path,
                                                                  monkeypatch):
    rc = _align_root(tmp_path, monkeypatch,
                     {"enabled": True, "absolute": "abs.ecsv", "reference": "ref.ecsv"})
    ok = _exposure_info(tmp_path, f"dof=general res=0.01 n=30 rc={rc['ref.ecsv']}")
    assert len(nc.build_fits_upload_tasks("cosmos", ok)) == 1
    # processed but never aligned: process no longer aligns
    with pytest.raises(RuntimeError, match="not aligned"):
        nc.build_fits_upload_tasks("cosmos", _exposure_info(tmp_path, None))
    # aligned to the absolute catalog, but the config now names a reference one
    stale = _exposure_info(tmp_path, f"dof=general res=0.01 n=30 rc={rc['abs.ecsv']}")
    with pytest.raises(RuntimeError, match="different catalog"):
        nc.build_fits_upload_tasks("cosmos", stale)
    # an exposure align rejected is still deployed (it is kept out of mosaics)
    assert len(nc.build_fits_upload_tasks(
        "cosmos", _exposure_info(tmp_path, "NOT_ALIGNED"))) == 1


def test_deploy_alignment_guard_passes_reviewer_excluded_exposures(tmp_path,
                                                                    monkeypatch):
    import json
    rc = _align_root(tmp_path, monkeypatch,
                     {"enabled": True, "absolute": "abs.ecsv", "reference": "ref.ecsv"})
    stale = _exposure_info(tmp_path, f"dof=general res=0.01 n=30 rc={rc['abs.ecsv']}")
    review = tmp_path / "root" / "reference" / "nircam" / "cosmos" / "exposures.json"
    # approved, or another exposure excluded: still refused
    review.write_text(json.dumps({"version": 2, "approved": {"f444w": [ROOT]},
                                  "excluded": {"f444w": ["jw00000000000_00000_00000_nrcalong"]}}))
    with pytest.raises(RuntimeError, match="different catalog"):
        nc.build_fits_upload_tasks("cosmos", stale)
    # excluded by a reviewer: the pipeline no longer aligns it, so it is let through
    review.write_text(json.dumps({"version": 1, "excluded": {"f444w": [ROOT]}}))
    assert len(nc.build_fits_upload_tasks("cosmos", stale)) == 1
    assert len(nc.build_fits_upload_tasks("cosmos", _exposure_info(tmp_path, None))) == 1


def test_deploy_alignment_guard_follows_the_config(tmp_path, monkeypatch):
    # only the absolute catalog named (`refcat` is its older name)
    rc = _align_root(tmp_path, monkeypatch, {"enabled": True, "refcat": "abs.ecsv"})
    ok = _exposure_info(tmp_path, f"dof=shift res=0.01 n=30 rc={rc['abs.ecsv']}")
    assert len(nc.build_fits_upload_tasks("cosmos", ok)) == 1
    # the named catalog is missing: cannot verify, refuse
    _align_root(tmp_path / "x", monkeypatch, {"enabled": True, "absolute": "gone.ecsv"})
    with pytest.raises(RuntimeError, match="does not exist"):
        nc.build_fits_upload_tasks("cosmos", ok)
    # a field that does not use align (jhat) is not checked
    _align_root(tmp_path / "y", monkeypatch, {"enabled": False})
    assert len(nc.build_fits_upload_tasks(
        "cosmos", _exposure_info(tmp_path, None))) == 1


def test_discover_expmap_tasks_deploys_only_fiducial(tmp_path):
    # Expmaps live in the canonical per-filter dir (alongside mosaics), keyed off an
    # ``expmap_`` filename prefix so they carry a real filter. Only the fiducial map
    # (undecorated ``expmap_<field>_<filter>.fits``) deploys.
    products = tmp_path / "products" / "nircam" / "cosmos"
    (products / "f444w").mkdir(parents=True)
    (products / "f444w" / "expmap_cosmos_f444w.fits").write_bytes(b"\x00")
    # A non-expmap FITS in the same dir must not be picked up by the expmap glob.
    (products / "f444w" / "jw01_00001_nrcalong.fits").write_bytes(b"\x00")
    dirs = {"products": products}
    tasks = nc.discover_expmap_tasks(dirs, "cosmos", ["f444w"])
    assert len(tasks) == 1
    assert tasks[0].r2_key == \
        "data/products/nircam/cosmos/f444w/expmap_cosmos_f444w.fits"


def test_discover_expmap_tasks_excludes_nonfiducial_stages(tmp_path):
    # The reducer-only ``_uncal`` quick-look and any pre-rename ``_canonical``
    # leftover must NOT deploy — only the undecorated fiducial map ships.
    products = tmp_path / "products" / "nircam" / "cosmos"
    (products / "f444w").mkdir(parents=True)
    (products / "f444w" / "expmap_cosmos_f444w.fits").write_bytes(b"\x00")
    (products / "f444w" / "expmap_cosmos_f444w_uncal.fits").write_bytes(b"\x00")
    (products / "f444w" / "expmap_cosmos_f444w_canonical.fits").write_bytes(b"\x00")
    dirs = {"products": products}
    tasks = nc.discover_expmap_tasks(dirs, "cosmos", ["f444w"])
    assert [t.r2_key for t in tasks] == \
        ["data/products/nircam/cosmos/f444w/expmap_cosmos_f444w.fits"]


def test_discover_expmap_tasks_empty_when_absent(tmp_path):
    dirs = {"products": tmp_path / "nope"}
    assert nc.discover_expmap_tasks(dirs, "cosmos", ["f444w"]) == []


# --- registry identity ------------------------------------------------------

def test_exposure_ref_for_nircam_exposure():
    assert reg._exposure_ref_for("nircam_exposure", f"{ROOT}.fits") == ROOT
    # A preview PNG is not an exposure-level object → no ref.
    assert reg._exposure_ref_for("nircam_exposure_preview", f"{ROOT}_preview.png") is None


def test_row_for_nircam_exposure_identity_and_sci_dq():
    # Deploy tags the row with a field deployment_id (visibility rides
    # deployment.status); row_for_key defaults it to None when not supplied.
    row = reg.row_for_key(
        EXP_KEY, backend="osn", content_hash="sha256:" + "a" * 64,
        size_bytes=100, content_type="application/fits",
        deployment_id=42, sci_dq_hash="sha256:" + "b" * 64,
        wcs_hash="sha256:" + "d" * 64, err_hash="sha256:" + "e" * 64)
    assert row["product_type"] == "nircam_exposure"
    assert row["instrument"] == "nircam"
    assert row["field"] == "cosmos"
    assert row["filter"] == "f444w"
    assert row["observation"] is None
    assert row["spectrum_name"] is None     # not a spectrum
    assert row["deployment_id"] == 42        # tagged with the field deployment
    assert row["exposure_ref"] == ROOT       # one active row per exposure
    assert row["sci_dq_hash"] == "sha256:" + "b" * 64
    assert row["wcs_hash"] == "sha256:" + "d" * 64
    assert row["err_hash"] == "sha256:" + "e" * 64


def test_row_sci_dq_hash_none_by_default():
    # An expmap (and every non-exposure product) carries no science digest, but
    # does carry its per-filter scope column now that it lives in the filter dir.
    row = reg.row_for_key(
        "data/products/nircam/cosmos/f444w/expmap_cosmos_f444w.fits",
        backend="osn", content_hash="sha256:" + "a" * 64, size_bytes=1,
        content_type="application/fits")
    assert row["product_type"] == "nircam_expmap"
    assert row["field"] == "cosmos"
    assert row["filter"] == "f444w"
    assert row["sci_dq_hash"] is None
    assert row["wcs_hash"] is None
    assert row["err_hash"] is None


def test_build_registry_rows_threads_sci_dq_hashes(tmp_path):
    p = tmp_path / f"{ROOT}.fits"
    p.write_bytes(b"\x00" * 512)
    tasks = [UploadTask(p, EXP_KEY, "application/fits")]
    rows = reg.build_registry_rows(
        tasks, backend="osn", succeeded_keys={EXP_KEY},
        sci_dq_hashes={EXP_KEY: "sha256:" + "c" * 64},
        wcs_hashes={EXP_KEY: "sha256:" + "d" * 64},
        err_hashes={EXP_KEY: "sha256:" + "e" * 64})
    assert len(rows) == 1
    assert rows[0]["content_hash"].startswith("sha256:")   # whole-file digest
    assert rows[0]["content_hash"] != "sha256:" + "c" * 64  # not the sci_dq one
    assert rows[0]["sci_dq_hash"] == "sha256:" + "c" * 64
    # Every identity component rides the same row.
    assert rows[0]["wcs_hash"] == "sha256:" + "d" * 64
    assert rows[0]["err_hash"] == "sha256:" + "e" * 64


# --- mosaic deploy (N2) -----------------------------------------------------

def _write_manifest(filter_dir, base, *, field, filt, tile, scale):
    import json
    (filter_dir / f"{base}_manifest.json").write_text(json.dumps({
        "mosaic_name": base, "field": field, "filter": filt,
        "tile": tile, "pixel_scale": scale,
    }))


def test_discover_mosaics_manifest_based_version_free_keys(tmp_path):
    # A version-free mosaic slot with i2d + split extensions, discovered via its
    # manifest and keyed under canonical nircam_mosaic keys.
    fdir = tmp_path / "products" / "nircam" / "cosmos" / "f444w"
    fdir.mkdir(parents=True)
    base = "mosaic_nircam_f444w_cosmos_30mas_A1"
    _write_manifest(fdir, base, field="cosmos", filt="f444w", tile="A1", scale="30mas")
    for suffix in ("_i2d.fits", "_sci.fits", "_err.fits", "_wht.fits"):
        (fdir / f"{base}{suffix}").write_bytes(b"\x00")
    # a stray split with no i2d/manifest twin must be ignored
    (fdir / "orphan_sci.fits").write_bytes(b"\x00")

    dirs = {"products": tmp_path / "products" / "nircam" / "cosmos"}
    found = nc.discover_mosaics(dirs, "cosmos", ["f444w"])
    exts = sorted(m["extension"] for m in found)
    assert exts == ["err", "i2d", "sci", "wht"]
    i2d = next(m for m in found if m["extension"] == "i2d")
    assert i2d["tile"] == "A1" and i2d["pixel_scale"] == "30mas"
    # Mosaic FITS are stored gzipped: the cloud key gains '.gz' and the task
    # carries application/gzip (the local .fits path is unchanged).
    assert i2d["storage_key"] == \
        "data/products/nircam/cosmos/f444w/mosaic_nircam_f444w_cosmos_30mas_A1_i2d.fits.gz"
    assert i2d["content_type"] == "application/gzip"
    # every discovered key registers as nircam_mosaic (no version segment); the
    # registry parses the .fits.gz cloud key back to the mosaic product.
    row = reg.row_for_key(i2d["storage_key"], backend="osn",
                          content_hash="sha256:" + "a" * 64, size_bytes=1,
                          content_type="application/gzip")
    assert row["product_type"] == "nircam_mosaic"
    assert row["field"] == "cosmos"


def test_discover_mosaics_ships_exp(tmp_path):
    # The per-tile exposure map (resample's `_exp.fits`) is a deployable split
    # extension like srcmask: discovered, kept by deployable_mosaics, gzipped
    # under a nircam_mosaic key.
    fdir = tmp_path / "products" / "nircam" / "cosmos" / "f444w"
    fdir.mkdir(parents=True)
    base = "mosaic_nircam_f444w_cosmos_30mas_A1"
    _write_manifest(fdir, base, field="cosmos", filt="f444w", tile="A1", scale="30mas")
    for suffix in ("_i2d.fits", "_sci.fits", "_exp.fits"):
        (fdir / f"{base}{suffix}").write_bytes(b"\x00")

    dirs = {"products": tmp_path / "products" / "nircam" / "cosmos"}
    deployable = nc.deployable_mosaics(nc.discover_mosaics(dirs, "cosmos", ["f444w"]))
    exp = next(m for m in deployable if m["extension"] == "exp")
    assert exp["storage_key"] == \
        "data/products/nircam/cosmos/f444w/mosaic_nircam_f444w_cosmos_30mas_A1_exp.fits.gz"
    row = reg.row_for_key(exp["storage_key"], backend="osn",
                          content_hash="sha256:" + "a" * 64, size_bytes=1,
                          content_type="application/gzip")
    assert row["product_type"] == "nircam_mosaic"


def test_epoch_alias_shares_the_full_mosaics_key(tmp_path):
    # An epoch alias (symlinks + a manifest naming alias_of) is indexed as its
    # own epoch row, keyed under the full mosaic's object, and uploaded once.
    import json
    fdir = tmp_path / "products" / "nircam" / "cosmos" / "f444w"
    fdir.mkdir(parents=True)
    full = "mosaic_nircam_f444w_cosmos_30mas_A1"
    alias = f"{full}_ep01"
    _write_manifest(fdir, full, field="cosmos", filt="f444w", tile="A1", scale="30mas")
    for suffix in ("_i2d.fits", "_sci.fits", "_thumb.png"):
        (fdir / f"{full}{suffix}").write_bytes(b"\x00")
        (fdir / f"{alias}{suffix}").symlink_to(f"{full}{suffix}")
    (fdir / f"{alias}_manifest.json").write_text(json.dumps({
        "mosaic_name": alias, "field": "cosmos", "filter": "f444w", "tile": "A1",
        "pixel_scale": "30mas", "epoch": "ep01", "alias_of": full,
    }))

    dirs = {"products": tmp_path / "products" / "nircam" / "cosmos"}
    sci = [m for m in nc.deployable_mosaics(nc.discover_mosaics(dirs, "cosmos", ["f444w"]))]
    assert sorted(m["epoch"] for m in sci) == ["", "ep01"]
    assert len({m["storage_key"] for m in sci}) == 1
    assert sci[0]["storage_key"].endswith(f"/{full}_sci.fits.gz")

    tasks = nc.mosaic_upload_tasks(sci)
    assert [t.r2_key for t in tasks] == [sci[0]["storage_key"]]
    # the alias row reuses the full mosaic's thumbnail (same base key)
    thumbs = nc.discover_mosaic_thumbnail_tasks(sci, "cosmos")
    assert [t.local_path.name for t in thumbs] == [f"{full}_thumb.png"]


def test_deployable_mosaics_drops_i2d(tmp_path):
    # i2d stays *discoverable* — provenance stamping and the FitsGL pyramid read
    # it locally — but it must never reach the cloud upload / mosaics index
    # set. deployable_mosaics is the filter every cloud-bound path applies.
    fdir = tmp_path / "products" / "nircam" / "cosmos" / "f444w"
    fdir.mkdir(parents=True)
    base = "mosaic_nircam_f444w_cosmos_30mas_A1"
    _write_manifest(fdir, base, field="cosmos", filt="f444w", tile="A1", scale="30mas")
    for suffix in ("_i2d.fits", "_sci.fits", "_err.fits", "_wht.fits"):
        (fdir / f"{base}{suffix}").write_bytes(b"\x00")

    dirs = {"products": tmp_path / "products" / "nircam" / "cosmos"}
    found = nc.discover_mosaics(dirs, "cosmos", ["f444w"])
    # discovery still surfaces i2d (local consumers depend on it)...
    assert "i2d" in {m["extension"] for m in found}
    # ...but the deploy set excludes it, keeping the split extensions.
    deployable = nc.deployable_mosaics(found)
    assert sorted(m["extension"] for m in deployable) == ["err", "sci", "wht"]
    assert all(m["extension"] != "i2d" for m in deployable)
    # a mosaic with only an i2d on disk deploys nothing (no split science product)
    assert nc.deployable_mosaics(
        [{"extension": "i2d", "path": "x", "storage_key": "k"}]) == []


def test_discover_mosaics_skips_stale_versioned_manifest(tmp_path):
    # A field re-reduced after N2 keeps its pre-N2 `..._v0_1_..._manifest.json`
    # on disk next to the new version-free one. discover_mosaics must accept ONLY
    # the canonical version-free slot — else it emits a duplicate (field, tile,
    # filter, scale, extension) row that crashes the batch upsert and re-uploads
    # a version-bearing key to OSN.
    fdir = tmp_path / "products" / "nircam" / "cosmos" / "f444w"
    fdir.mkdir(parents=True)
    canon = "mosaic_nircam_f444w_cosmos_30mas_A1"
    stale = "mosaic_nircam_f444w_cosmos_30mas_v0_1_A1"
    for base in (canon, stale):
        _write_manifest(fdir, base, field="cosmos", filt="f444w", tile="A1", scale="30mas")
        (fdir / f"{base}_i2d.fits").write_bytes(b"\x00")

    dirs = {"products": tmp_path / "products" / "nircam" / "cosmos"}
    found = nc.discover_mosaics(dirs, "cosmos", ["f444w"])
    assert len(found) == 1
    assert found[0]["storage_key"].endswith(f"{canon}_i2d.fits.gz")
    # no version segment leaked into any discovered key
    assert all("_v0_1_" not in m["storage_key"] for m in found)


def test_discover_mosaics_multiunderscore_field(tmp_path):
    # Field name with underscores survives (manifest-driven, not positional).
    fdir = tmp_path / "products" / "nircam" / "ember_egs_p1" / "f356w"
    fdir.mkdir(parents=True)
    base = "mosaic_nircam_f356w_ember_egs_p1_30mas_t2"
    _write_manifest(fdir, base, field="ember_egs_p1", filt="f356w", tile="t2", scale="30mas")
    (fdir / f"{base}_i2d.fits").write_bytes(b"\x00")
    dirs = {"products": tmp_path / "products" / "nircam" / "ember_egs_p1"}
    found = nc.discover_mosaics(dirs, "ember_egs_p1", ["f356w"])
    assert len(found) == 1
    assert found[0]["tile"] == "t2"
    assert found[0]["storage_key"].endswith(
        "ember_egs_p1/f356w/mosaic_nircam_f356w_ember_egs_p1_30mas_t2_i2d.fits.gz")


# --- parallel sci_dq hashing + upload-worker tuning (deploy speed) -----------

def test_compute_sci_dq_hashes_matches_serial(tmp_path):
    sci = np.arange(16, dtype="float32").reshape(4, 4)
    dq = np.zeros((4, 4), dtype="int32")
    tasks = []
    for i in range(5):
        p = _make_exposure(tmp_path / f"jw_{i}.fits", sci + i, dq)
        tasks.append(UploadTask(local_path=p, r2_key=f"k{i}", content_type="application/fits"))
    serial = {t.r2_key: nc._sci_dq_hash(t.local_path) for t in tasks}
    assert nc._compute_sci_dq_hashes(tasks) == serial
    assert nc._compute_sci_dq_hashes([]) == {}


def test_upload_workers_env_override(monkeypatch):
    monkeypatch.delenv("CAMPFIRE_DEPLOY_UPLOAD_WORKERS", raising=False)
    assert nc._upload_workers() == 16
    monkeypatch.setenv("CAMPFIRE_DEPLOY_UPLOAD_WORKERS", "24")
    assert nc._upload_workers() == 24
    monkeypatch.setenv("CAMPFIRE_DEPLOY_UPLOAD_WORKERS", "0")
    assert nc._upload_workers() == 1            # clamped to >= 1
    monkeypatch.setenv("CAMPFIRE_DEPLOY_UPLOAD_WORKERS", "not-a-number")
    assert nc._upload_workers() == 16           # falls back to default


# --- provenance under --no-mosaics ------------------------------------------

def test_provenance_prefers_mosaic_by_default(tmp_path, monkeypatch):
    """Default: the i2d mosaic header wins (it is the only mosaic product
    carrying the version cards)."""
    p = _make_exposure(tmp_path / "m_i2d.fits", np.zeros((2, 2)), np.zeros((2, 2)),
                       extra_header={'CMPFRVER': '9.9.9', 'CAL_VER': '1.2.3',
                                     'CRDS_CTX': 'jwst_9999.pmap'})
    monkeypatch.setattr(nc, 'discover_mosaics',
                        lambda *a, **k: [{'path': str(p), 'extension': 'i2d'}])
    prov = nc._read_field_provenance({}, 'egs', ['f070w'])
    assert prov[0] == '9.9.9'


def test_provenance_skips_mosaic_when_not_deploying_it(tmp_path, monkeypatch):
    """--no-mosaics: a stale on-disk i2d must NOT stamp the deployment, since
    the mosaics are not part of it.

    The stub RECORDS the call rather than raising: ``_read_field_provenance``
    wraps discovery in ``except Exception``, which would swallow an
    AssertionError and let this pass with the guard removed.
    """
    calls = []
    stale = _make_exposure(tmp_path / "stale_i2d.fits", np.zeros((2, 2)),
                           np.zeros((2, 2)),
                           extra_header={'CMPFRVER': 'STALE', 'CAL_VER': '0.0.0',
                                         'CRDS_CTX': 'jwst_0000.pmap'})
    exp = _make_exposure(tmp_path / "e.fits", np.zeros((2, 2)), np.zeros((2, 2)),
                         extra_header={'CMPFRVER': '1.1.1', 'CAL_VER': '4.5.6',
                                       'CRDS_CTX': 'jwst_1111.pmap'})

    def _record(*a, **k):
        calls.append(a)
        return [{'path': str(stale), 'extension': 'i2d'}]

    monkeypatch.setattr(nc, 'discover_mosaics', _record)
    monkeypatch.setattr(nc, 'discover_exposures',
                        lambda *a, **k: {'e': {'path': str(exp)}})
    prov = nc._read_field_provenance({}, 'egs', ['f070w'], prefer_mosaic=False)
    assert calls == [], "discover_mosaics consulted with prefer_mosaic=False"
    assert prov[0] == '1.1.1', "provenance came from the stale mosaic, not the exposures"


# ---------------------------------------------------------------------------
# Deploy changelog: asked only when mosaics change, never required
# ---------------------------------------------------------------------------

def test_ask_changelog_only_when_mosaics_change_on_a_terminal(capsys):
    from campfire.deploy.nircam import _ask_changelog

    def never(prompt):
        raise AssertionError('asked')

    # nothing changes: no question, no note
    assert _ask_changelog('cosmos', 0, ask=never, interactive=True) is None
    assert capsys.readouterr().out == ''
    # not a terminal: a note names the flags, nothing is asked
    assert _ask_changelog('cosmos', 3, ask=never, interactive=False) is None
    assert '--changelog' in capsys.readouterr().out
    # a terminal: the answer is the entry, Enter (or a closed stdin) skips
    assert _ask_changelog('cosmos', 3, ask=lambda p: '  F444W re-reduced\n', interactive=True) == 'F444W re-reduced'
    assert _ask_changelog('cosmos', 3, ask=lambda p: '', interactive=True) is None

    def closed(prompt):
        raise EOFError
    assert _ask_changelog('cosmos', 3, ask=closed, interactive=True) is None
    # an over-long answer is asked again
    answers = iter(['x' * 2001, 'short'])
    assert _ask_changelog('cosmos', 3, ask=lambda p: next(answers), interactive=True) == 'short'


def test_insert_deployment_sends_the_changelog_only_when_there_is_one():
    from campfire.deploy.supabase import insert_deployment, set_deployment_changelog

    sent = []

    class Table:
        def insert(self, data):
            sent.append(('insert', data))
            return self

        def update(self, data):
            sent.append(('update', data))
            return self

        def eq(self, col, val):
            sent.append(('eq', col, val))
            return self

        def execute(self):
            import types
            return types.SimpleNamespace(data=[{'id': 5}])

    client = type('C', (), {'table': lambda self, name: Table()})()
    insert_deployment(client, field='cosmos')
    assert 'changelog' not in sent[-1][1]
    insert_deployment(client, field='cosmos', changelog='F444W re-reduced')
    assert sent[-1][1]['changelog'] == 'F444W re-reduced'
    set_deployment_changelog(client, 5, 'later')
    assert sent[-2:] == [('update', {'changelog': 'later'}), ('eq', 'id', 5)]


# ---------------------------------------------------------------------------
# Manifests and alignment catalog copies ride the mosaic deploy
# ---------------------------------------------------------------------------

def _mosaic_tree(tmp_path, *, copy="astrom_cat_gaia_cosmos.fits"):
    import json
    root = tmp_path / "products" / "nircam" / "cosmos"
    fdir = root / "f444w"
    fdir.mkdir(parents=True)
    base = "mosaic_nircam_f444w_cosmos_30mas_A1"
    _write_manifest(fdir, base, field="cosmos", filt="f444w", tile="A1", scale="30mas")
    mpath = fdir / f"{base}_manifest.json"
    if copy:
        doc = json.loads(mpath.read_text())
        doc["alignment"] = {"method": "align", "catalogs": [
            {"name": "gaia_cosmos.fits", "sha256": "ab", "copy": copy}]}
        mpath.write_text(json.dumps(doc))
    for suffix in ("_i2d.fits", "_sci.fits", "_wht.fits"):
        (fdir / f"{base}{suffix}").write_bytes(b"\x00")
    # the outlier step's manifest shares the directory and is not a product
    (fdir / "outlier_jw01234001001_manifest.json").write_text("{}")
    dirs = {"products": root}
    mosaics = nc.deployable_mosaics(nc.discover_mosaics(dirs, "cosmos", ["f444w"]))
    return dirs, mosaics, base


def test_one_manifest_task_per_mosaic_under_its_own_kind(tmp_path):
    dirs, mosaics, base = _mosaic_tree(tmp_path)
    pairs = nc.discover_mosaic_manifest_tasks(mosaics, "cosmos")
    assert len(pairs) == 1
    task, mosaic_keys = pairs[0]
    assert task.r2_key == f"data/products/nircam/cosmos/f444w/{base}_manifest.json"
    assert task.content_type == "application/json"
    assert mosaic_keys == {m["storage_key"] for m in mosaics} and len(mosaic_keys) == 2
    row = reg.row_for_key(task.r2_key, backend="osn", content_hash="sha256:" + "a" * 64,
                          size_bytes=1, content_type="application/json")
    assert row["product_type"] == "nircam_mosaic_manifest"
    assert row["field"] == "cosmos" and row["filter"] == "f444w"


def test_a_manifest_is_sent_only_with_its_mosaic_or_the_first_time(tmp_path):
    dirs, mosaics, _ = _mosaic_tree(tmp_path)
    pairs = nc.discover_mosaic_manifest_tasks(mosaics, "cosmos")
    key = pairs[0][0].r2_key
    sci = next(m["storage_key"] for m in mosaics if m["extension"] == "sci")
    T0, T1 = "2026-11-01T00:00:00+00:00", "2026-11-02T00:00:00+00:00"

    def send(changed, manifest_at, uploaded, mosaic_at=T0, failed=frozenset()):
        manifest_rows = {} if manifest_at is None else {key: {"updated_at": manifest_at}}
        mosaic_rows = {m["storage_key"]: {"updated_at": mosaic_at} for m in mosaics}
        return [t.r2_key for t in nc._manifests_to_send(
            pairs, changed, manifest_rows, mosaic_rows, uploaded, failed)]

    # rebuilt mosaic: its manifest goes with it
    assert send({key}, T1, {sci}) == [key]
    # only the manifest's timestamp moved: the cloud copy stays
    assert send({key}, T1, set()) == []
    # never uploaded (the mosaic was deployed before manifests were): sent once
    assert send({key}, None, set()) == [key]
    # byte-identical: nothing to send, whatever the mosaic does
    assert send(set(), T1, {sci}) == []
    # the mosaic went up with `campfire push im` (or an earlier deploy's
    # manifest upload failed): it was registered after the cloud manifest
    assert send({key}, T0, set(), mosaic_at=T1) == [key]
    # a mosaic file failed to upload: the cloud keeps the previous mosaic and
    # its manifest, even when another extension of it did go up
    assert send({key}, T1, set(), failed={sci}) == []
    assert send({key}, None, set(), failed={sci}) == []
    other = next(m["storage_key"] for m in mosaics if m["extension"] != "sci")
    assert send({key}, T1, {other}, failed={sci}) == []


def test_alignment_catalog_copies_named_by_the_manifests_are_deployed(tmp_path):
    dirs, mosaics, _ = _mosaic_tree(tmp_path)
    (dirs["products"] / "astrom_cat_gaia_cosmos.fits").write_bytes(b"cat")
    # a leftover copy no deployed manifest names stays local
    (dirs["products"] / "astrom_cat_old.fits").write_bytes(b"old")
    tasks = nc.discover_align_catalog_tasks(dirs, mosaics, "cosmos")
    assert [t.r2_key for t in tasks] == ["data/products/nircam/cosmos/astrom_cat_gaia_cosmos.fits"]
    row = reg.row_for_key(tasks[0].r2_key, backend="osn", content_hash="sha256:" + "a" * 64,
                          size_bytes=3, content_type="application/fits")
    assert row["product_type"] == "nircam_align_catalog" and row["field"] == "cosmos"


def test_alignment_catalog_discovery_tolerates_old_and_odd_manifests(tmp_path, capsys):
    # a manifest that predates the copy names none
    dirs, mosaics, _ = _mosaic_tree(tmp_path / "a", copy=None)
    assert nc.discover_align_catalog_tasks(dirs, mosaics, "cosmos") == []
    # a named copy that is not on disk is reported, not uploaded
    dirs, mosaics, _ = _mosaic_tree(tmp_path / "b")
    assert nc.discover_align_catalog_tasks(dirs, mosaics, "cosmos") == []
    assert "astrom_cat_gaia_cosmos.fits" in capsys.readouterr().out
    # a name that is not a catalog copy (or reaches outside the field root) is ignored
    for bad in ("../secrets.fits", "gaia_cosmos.fits", "astrom_cat_x/../../y"):
        dirs, mosaics, _ = _mosaic_tree(tmp_path / ("c" + str(abs(hash(bad)))), copy=bad)
        assert nc.discover_align_catalog_tasks(dirs, mosaics, "cosmos") == []
