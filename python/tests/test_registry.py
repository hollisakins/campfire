"""Unit tests for the storage_objects registry helpers (#214).

Pure functions only — no DB, no bucket. The DB-backed behavior (RLS, the
get_storage_budget gate, seed coverage) is exercised by `supabase db reset` +
the `campfire deploy registry` CLI against a local instance.
"""

from pathlib import Path

import pytest

from campfire.deploy import registry as reg
from campfire.deploy.r2 import UploadTask


# ---------------------------------------------------------------------------
# hashing
# ---------------------------------------------------------------------------

def test_hash_file_sha256_prefixed_and_sized(tmp_path):
    p = tmp_path / "x.fits"
    p.write_bytes(b"hello world" * 1000)
    content_hash, size = reg.hash_file(p)
    assert content_hash.startswith("sha256:")
    assert len(content_hash) == len("sha256:") + 64  # hex sha256
    assert size == 11000


def test_normalize_etag_strips_quotes_and_prefixes():
    assert reg.normalize_etag('"abc123"') == "etag:abc123"
    assert reg.normalize_etag("abc-2") == "etag:abc-2"
    assert reg.normalize_etag(None) is None
    assert reg.normalize_etag('""') is None


def test_row_for_key_skips_dead_products():
    # rgb/sed are dead (superseded by the cutout API) -> never registered.
    sha = "sha256:" + "a" * 64
    assert reg.row_for_key("rgb/ember_egs_p1/ember_egs_p1_100_rgb.png", backend="r2",
                           content_hash=sha, size_bytes=1, content_type="image/png") is None
    assert reg.row_for_key("sed/ember_egs_p1/ember_egs_p1_100_sed.pdf", backend="r2",
                           content_hash=sha, size_bytes=1, content_type="application/pdf") is None
    # a real product still registers.
    assert reg.row_for_key("spectra/ember_egs_p1/ember_egs_p1_prism_clear_100_spec.fits",
                           backend="r2", content_hash=sha, size_bytes=1,
                           content_type="application/fits") is not None


def test_normalize_sha256_collapses_to_single_prefix():
    hexd = "a" * 64
    # already-prefixed (the common case) -> unchanged.
    assert reg.normalize_sha256(f"sha256:{hexd}") == f"sha256:{hexd}"
    # bare hex -> prefixed once.
    assert reg.normalize_sha256(hexd) == f"sha256:{hexd}"
    assert reg.normalize_sha256("  sha256:" + hexd + "  ") == f"sha256:{hexd}"
    # pre-doubled value -> repaired to a single prefix, not propagated.
    assert reg.normalize_sha256(f"sha256:sha256:{hexd}") == f"sha256:{hexd}"
    assert reg.normalize_sha256(None) is None
    assert reg.normalize_sha256("") is None
    assert reg.normalize_sha256("sha256:") is None


# ---------------------------------------------------------------------------
# row_for_key — key → row mapping via the campfire_layout contract
# ---------------------------------------------------------------------------

OBS = "ember_egs_p1"
SPEC_KEY = f"spectra/{OBS}/{OBS}_prism_clear_12345_spec.fits"
JSON_KEY = f"spectra/{OBS}/{OBS}_prism_clear_12345_spec.json"
ZFIT_KEY = f"spectra/{OBS}/{OBS}_prism_clear_12345_zfit.json"
RGB_KEY = f"rgb/{OBS}/12345_rgb.png"
SED_KEY = f"sed/{OBS}/12345_sed.pdf"
NIRCAM_PREVIEW_KEY = "nircam/exposures/cosmos/f444w/jw1234_nrcalong_preview.png"
PHOT_KEY = "photometry/cosmos/12345_pz.json"
TILE_KEY = "cosmos/f444w/5/10/12.png"


def _row(key, **kw):
    kw.setdefault("backend", "r2")
    kw.setdefault("content_hash", "sha256:" + "a" * 64)
    kw.setdefault("size_bytes", 10)
    kw.setdefault("content_type", "application/octet-stream")
    return reg.row_for_key(key, **kw)


def test_row_for_nirspec_spec():
    row = _row(SPEC_KEY)
    assert row["product_type"] == "nirspec_spec"
    assert row["bucket"] == "data"
    assert row["instrument"] == "nirspec"
    assert row["observation"] == OBS
    assert row["field"] is None
    assert row["spectrum_name"] == f"{OBS}_prism_clear_12345"
    assert row["status"] == "active"
    assert row["exposure_ref"] is None  # reserved for intermediates


def test_row_spectrum_name_for_json_but_not_zfit():
    assert _row(JSON_KEY)["spectrum_name"] == f"{OBS}_prism_clear_12345"
    assert _row(ZFIT_KEY)["spectrum_name"] is None
    # rgb/sed are dead products and no longer registered at all (see
    # test_row_for_key_skips_dead_products).
    assert _row(RGB_KEY) is None
    assert _row(SED_KEY) is None


def test_row_for_nircam_preview_has_field_not_obs():
    row = _row(NIRCAM_PREVIEW_KEY)
    assert row["product_type"] == "nircam_exposure_preview"
    assert row["instrument"] == "nircam"
    assert row["field"] == "cosmos"
    assert row["observation"] is None


def test_row_for_photometry_pz_instrument_null():
    row = _row(PHOT_KEY)
    assert row["product_type"] == "photometry_pz"
    assert row["instrument"] is None
    assert row["field"] == "cosmos"


def test_tiles_are_not_registered():
    # Decision F1-B: map tiles never get per-object rows.
    assert reg.row_for_key(TILE_KEY, backend="r2", content_hash="etag:x",
                           size_bytes=1, content_type="image/png", bucket="tiles") is None


# ---------------------------------------------------------------------------
# build_registry_rows — hashing + succeeded_keys filtering
# ---------------------------------------------------------------------------

def test_build_registry_rows_hashes_and_filters(tmp_path):
    spec = tmp_path / "a_spec.fits"
    spec.write_bytes(b"\x00" * 2048)
    rgb = tmp_path / "b_rgb.png"
    rgb.write_bytes(b"\x01" * 512)
    tasks = [
        UploadTask(spec, SPEC_KEY, "application/fits"),
        UploadTask(rgb, RGB_KEY, "image/png"),
    ]

    # Only the spec key "succeeded" → only it is registered.
    rows = reg.build_registry_rows(
        tasks, backend="r2", deployment_id=7, uploaded_by="u1",
        cfpipe_version="1.2.3", succeeded_keys={SPEC_KEY},
    )
    assert len(rows) == 1
    r = rows[0]
    assert r["storage_key"] == SPEC_KEY
    assert r["size_bytes"] == 2048
    assert r["content_hash"].startswith("sha256:")
    assert r["deployment_id"] == 7
    assert r["uploaded_by"] == "u1"
    assert r["cfpipe_version"] == "1.2.3"


def test_build_registry_rows_skips_missing_local_files(tmp_path):
    missing = tmp_path / "gone_spec.fits"  # never created
    tasks = [UploadTask(missing, SPEC_KEY, "application/fits")]
    rows = reg.build_registry_rows(tasks, backend="r2", succeeded_keys={SPEC_KEY})
    assert rows == []


def test_build_registry_rows_none_succeeded_includes_all(tmp_path):
    spec = tmp_path / "a_spec.fits"
    spec.write_bytes(b"z" * 100)
    rows = reg.build_registry_rows(
        [UploadTask(spec, SPEC_KEY, "application/fits")], backend="r2",
    )
    assert len(rows) == 1


# ---------------------------------------------------------------------------
# compute_reconcile — the coverage gate set logic
# ---------------------------------------------------------------------------

def test_reconcile_coverage_gap_when_pointer_unregistered():
    rep = reg.compute_reconcile(["a", "b", "c"], ["a", "b"])
    assert rep.missing == {"c"}
    assert not rep.covered


def test_reconcile_full_coverage():
    rep = reg.compute_reconcile(["a", "b"], ["a", "b", "extra"])
    assert rep.missing == set()
    assert rep.covered


def test_reconcile_dangling_and_orphans_with_bucket():
    live = [SPEC_KEY]
    registry = [SPEC_KEY, "spectra/o/ghost_spec.fits"]  # ghost has no bucket object
    bucket = [SPEC_KEY, RGB_KEY, "evil/../x"]            # rgb orphan + an unknown key
    rep = reg.compute_reconcile(live, registry, bucket)
    assert rep.covered                                   # live pointer is registered
    assert "spectra/o/ghost_spec.fits" in rep.dangling
    assert RGB_KEY in rep.orphans
    assert RGB_KEY in rep.adoptable                      # parses to a known product
    assert "evil/../x" in rep.orphans
    assert "evil/../x" not in rep.adoptable              # not a known key


def test_reconcile_names_unregistered_archive_objects_and_never_adopts_them():
    # P2: an archive object with no registry row is a retain that copied the
    # bytes but never registered them -- reported by name, never adoptable.
    arch = "archive/" + "a" * 64 + "/products/nirspec/o/o_prism_clear_1_spec.fits"
    rep = reg.compute_reconcile([SPEC_KEY], [SPEC_KEY], [SPEC_KEY, arch, RGB_KEY])
    assert arch in rep.orphans and arch not in rep.adoptable
    assert rep.unregistered_archive == {arch}
    assert RGB_KEY not in rep.unregistered_archive
    assert "unregistered_archive=1" in rep.summary()


def test_reconcile_no_bucket_skips_dangling_orphan():
    rep = reg.compute_reconcile(["a"], ["a"], None)
    assert rep.dangling == set()
    assert rep.orphans == set()
    assert rep.covered


def test_cloud_report_compares_the_data_bucket(monkeypatch):
    registered = ["data/products/nirspec/o/o_prism_clear_1_spec.fits",
                  "data/products/nirspec/o/o_prism_clear_2_spec.fits"]
    monkeypatch.setattr(reg, "live_pointers",
                        lambda c: {"spectra": registered[:1], "mosaics": [], "exposures": []})
    monkeypatch.setattr(reg, "registry_keys", lambda c: registered)
    monkeypatch.setattr(reg, "list_bucket_keys", lambda config: iter(registered[:1]))
    report = reg.cloud_reconcile_report({}, None)
    assert report["missing"] == [] and report["errors"] == {}
    assert report["backends"]["osn"]["dangling"] == registered[1:]
    assert report["ok"] is False


def test_cloud_report_without_storage_keys_still_checks_coverage(monkeypatch):
    monkeypatch.setattr(reg, "live_pointers",
                        lambda c: {"spectra": [SPEC_KEY], "mosaics": [], "exposures": []})
    monkeypatch.setattr(reg, "registry_keys", lambda c: [SPEC_KEY])
    report = reg.cloud_reconcile_report({}, None)
    assert "CAMPFIRE_S3_OSN" in report["errors"]["osn"]
    assert report["backends"] == {} and report["ok"] is True


def test_reconcile_matches_legacy_pointer_to_canonical_registry_key():
    # #249: files are stored and registered under canonical keys, but the live
    # pointer (spectra.fits_path) holds the legacy form. Reconcile must match them
    # by canonical identity, else the coverage gate flags every final 'missing'.
    from campfire_layout import KeyScheme, Scope, storage_key
    legacy = storage_key('nirspec_spec', Scope(obs='ember_egs_p1'),
                         'ember_egs_p1_prism_clear_1_spec.fits', scheme=KeyScheme.LEGACY)
    canonical = storage_key('nirspec_spec', Scope(obs='ember_egs_p1'),
                            'ember_egs_p1_prism_clear_1_spec.fits', scheme=KeyScheme.CANONICAL)
    assert legacy != canonical  # the two schemes really differ

    # live pointer legacy, registry row canonical (osn) -> covered, not missing.
    rep = reg.compute_reconcile([legacy], [canonical])
    assert rep.missing == set()
    assert rep.covered

    # and the bucket holds the canonical key -> no dangling/orphan.
    rep2 = reg.compute_reconcile([legacy], [canonical], [canonical])
    assert rep2.covered
    assert rep2.dangling == set()
    assert rep2.orphans == set()

    # a genuinely unregistered pointer is still missing, reported as its ORIGINAL
    # legacy key (not the canonical form).
    other = storage_key('nirspec_spec', Scope(obs='ember_egs_p1'),
                        'ember_egs_p1_prism_clear_2_spec.fits', scheme=KeyScheme.LEGACY)
    rep3 = reg.compute_reconcile([legacy, other], [canonical])
    assert rep3.missing == {other}
    assert not rep3.covered


# --- parallel hashing (deploy speed, no behaviour change) --------------------

def test_hash_files_parallel_matches_serial(tmp_path):
    paths = []
    for i in range(6):
        p = tmp_path / f"f{i}.bin"
        p.write_bytes(bytes([i]) * (1000 * (i + 1)))
        paths.append(p)
    serial = {p: reg.hash_file(p) for p in paths}
    parallel = reg.hash_files_parallel(paths, max_workers=4)
    assert parallel == serial
    # de-duplicates repeated paths and hashes each once
    assert reg.hash_files_parallel([paths[0], paths[0]]) == {paths[0]: serial[paths[0]]}
    assert reg.hash_files_parallel([]) == {}


def test_default_hash_workers_positive():
    assert reg.default_hash_workers() >= 1


def test_every_cloud_backed_product_is_allowed_by_the_storage_objects_check():
    """The storage_objects product-type CHECK (supabase/schemas/tables.sql)
    tracks the layout registry: a product with a bucket that the CHECK does
    not list uploads fine and then fails registration with a 23514, taking
    the whole registry batch with it. Adding a cloud-backed product means a
    schema edit + migration; this diff catches the omission before a deploy
    does."""
    import re
    from pathlib import Path

    import campfire_layout as L

    sql = (Path(__file__).parents[2] / 'supabase' / 'schemas' / 'tables.sql').read_text()
    m = re.search(
        r'CONSTRAINT "storage_objects_product_type_check" CHECK \(\("product_type" = ANY \(ARRAY\[(.*?)\]\)\)\)',
        sql, re.S)
    assert m, 'storage_objects_product_type_check not found in tables.sql'
    allowed = set(re.findall(r"'([a-z_0-9]+)'::\"text\"", m.group(1)))
    cloud_backed = {name for name, spec in L.PRODUCTS.items() if spec.bucket is not None}
    assert cloud_backed <= allowed, f'cloud-backed products missing from the CHECK: {sorted(cloud_backed - allowed)}'
    assert allowed <= cloud_backed, f'CHECK entries with no registry product: {sorted(allowed - cloud_backed)}'
