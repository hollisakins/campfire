"""verify_local_objects: bulk-scan reconcile with size-match hash adoption.

The reducer-scale regression (CANDIDE, post-#364): a fresh mirror over a
pipeline-written tree made verify full-hash ~60k files over NFS. Verify is now
an rsync-style quick check — one scandir pass, adopt the server hash for a file
not on record when the size matches, read file contents ONLY under --deep. A
recorded file that changed is noted, never dropped or presumed (#717).
"""

import hashlib
import os
from pathlib import Path

import pytest

from campfire.db.store import LocalStore
from campfire.storage.hashing import compute_file_hash
from campfire_layout import KeyScheme, Scope, storage_key


@pytest.fixture()
def store(tmp_path):
    s = LocalStore(tmp_path / "campfire.db")
    yield s
    s.close()


@pytest.fixture()
def products(tmp_path):
    d = tmp_path / "products"
    d.mkdir()
    return d


def _seed_row(store, name="a_spec.fits", obs="obs1", content=b"x" * 100,
              size=None, content_hash=None, product_type='nirspec_spec'):
    """Insert a server-mirrored row for a spectrum final; returns (key, rel)."""
    key = storage_key(product_type, Scope(obs=obs), name, scheme=KeyScheme.CANONICAL)
    h = content_hash or f"sha256:{hashlib.sha256(content).hexdigest()}"
    store.upsert_storage_objects([{
        "storage_key": key, "backend": "osn", "bucket": "data",
        "content_hash": h, "size_bytes": size if size is not None else len(content),
        "product_type": product_type, "status": "active", "observation": obs,
        "updated_at": "2026-07-11T00:00:00+00:00",
    }])
    from campfire.config import products_relpath
    return key, products_relpath(key)


def _materialize(products, rel, content=b"x" * 100):
    p = products / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    return p


def _row(store, key):
    return store.get_storage_rows_by_keys([key])[key]


def _pending(store, key, obs="obs1"):
    rows = store.get_pending_objects(observations=[obs], product_types=["nirspec_spec"])
    return any(r["storage_key"] == key for r in rows.get(obs, []))


NOTHING = {"cleared": 0, "rehashed": 0, "discovered": 0, "changed": 0}


# --- adoption (the quick check) ----------------------------------------------

def test_discovery_adopts_server_hash_on_size_match_without_reading(store, products, monkeypatch):
    key, rel = _seed_row(store)
    _materialize(products, rel)

    # No file content may be read on the default path.
    import campfire.db.store as store_mod
    def _boom(*a, **k):
        raise AssertionError("default verify must not hash file contents")
    monkeypatch.setattr("campfire.storage.hashing.hash_file", _boom)

    res = store.verify_local_objects(products)
    assert res["discovered"] == 1 and res["changed"] == 0
    row = _row(store, key)
    assert row["local_path"] == rel
    assert row["local_file_hash"] == row["content_hash"]  # adopted, not computed
    assert row["synced_hash"] == row["content_hash"]
    assert row["local_file_size"] == 100


def test_a_file_of_another_size_is_recorded_as_changed(store, products):
    key, rel = _seed_row(store, content=b"x" * 100)
    _materialize(products, rel, content=b"x" * 37)

    res = store.verify_local_objects(products)
    assert res["discovered"] == 0 and res["changed"] == 1
    row = _row(store, key)
    assert row["local_path"] == rel
    assert row["local_file_hash"] is None and row["synced_hash"] is None
    # still not the server's: a pull looks at it
    assert _pending(store, key)


def test_etag_row_not_adopted(store, products):
    # Provisional etag: hashes are not authoritative — never presume them.
    key, rel = _seed_row(store, content_hash="etag:abc123")
    _materialize(products, rel)
    res = store.verify_local_objects(products)
    assert res["discovered"] == 0 and res["changed"] == 1


# --- tracked-row transitions ---------------------------------------------------

def test_vanished_file_cleared(store, products):
    key, rel = _seed_row(store)
    p = _materialize(products, rel)
    store.verify_local_objects(products)
    p.unlink()

    res = store.verify_local_objects(products)
    assert res["cleared"] == 1
    assert _row(store, key)["local_path"] is None


def test_unchanged_stat_is_noop(store, products):
    key, rel = _seed_row(store)
    _materialize(products, rel)
    store.verify_local_objects(products)
    assert store.verify_local_objects(products) == NOTHING


@pytest.mark.parametrize("content", [b"y" * 100, b"y" * 55], ids=["same size", "other size"])
def test_a_rewritten_file_stays_on_record_as_changed(store, products, content):
    # A size match says nothing: FITS is padded to whole blocks, so a
    # re-reduction often has the size of the file it replaces.
    key, rel = _seed_row(store, content=b"x" * 100)
    p = _materialize(products, rel)
    store.verify_local_objects(products)
    p.write_bytes(content)
    os.utime(p, (1e9, 1e9))

    assert store.verify_local_objects(products) == {**NOTHING, "changed": 1}
    row = _row(store, key)
    assert row["local_path"] == rel and row["local_file_hash"] is None
    assert row["synced_hash"] == row["content_hash"]     # what it was before
    [changed] = store.get_changed_objects()
    assert changed["storage_key"] == key and not changed["server_moved"]
    assert store.get_stale_objects() == []
    # noted once: the next check has nothing to report, the state is on record
    assert store.verify_local_objects(products) == NOTHING
    assert len(store.get_changed_objects()) == 1


def test_a_touched_old_download_still_gets_the_servers_update(store, products):
    # Codex P1 on #375: cloud object re-deployed (new hash, same size) + any
    # local mtime change must NOT promote the old bytes to "current", or pull
    # skips the update forever.
    from campfire.storage.pull_plan import plan_pull

    key, rel = _seed_row(store, content=b"x" * 100)
    p = _materialize(products, rel)
    store.verify_local_objects(products)
    _seed_row(store, content=b"y" * 100)  # cloud update: same size, new hash
    os.utime(p, (2e9, 2e9))  # local touch

    store.verify_local_objects(products)
    pending = store.get_pending_objects(observations=["obs1"], stale_only=True)
    plan = plan_pull(store, pending, products, progress=False)
    assert [(r["storage_key"], r["status"]) for r in plan.rows] == [(key, "updated")]
    assert plan.kept == []


def test_both_sides_changed(store, products):
    key, rel = _seed_row(store, content=b"x" * 100)
    p = _materialize(products, rel)
    store.verify_local_objects(products)
    _seed_row(store, content=b"y" * 80)  # cloud update: 80 bytes
    p.write_bytes(b"z" * 80)  # local rewrite, coincidentally matching size

    assert store.verify_local_objects(products)["changed"] == 1
    [changed] = store.get_changed_objects()
    assert changed["server_moved"] and changed["local_file_hash"] is None
    assert _pending(store, key)


# --- deep mode ------------------------------------------------------------------

def test_deep_hashes_real_content(store, products):
    content = b"real-bytes"
    key, rel = _seed_row(store, content=b"x" * len(content))  # server hash differs
    p = _materialize(products, rel, content=content)

    res = store.verify_local_objects(products, deep=True)
    assert res["discovered"] == 1
    row = _row(store, key)
    assert row["local_file_hash"] == compute_file_hash(p)
    assert row["local_file_hash"] != row["content_hash"]  # true state recorded
    # not known to be an old download, so not one the server updated:
    assert [r["storage_key"] for r in store.get_changed_objects()] == [key]
    assert store.get_stale_objects() == []


def test_deep_settles_what_the_quick_check_only_noted(store, products):
    key, rel = _seed_row(store)
    p = _materialize(products, rel)
    store.verify_local_objects(products)
    os.utime(p, (1e9, 1e9))
    store.verify_local_objects(products)
    assert store.get_changed_objects()

    assert store.verify_local_objects(products, deep=True) == {**NOTHING, "rehashed": 1}
    assert store.get_changed_objects() == [] and not _pending(store, key)


# --- scoping ---------------------------------------------------------------------

def test_scoped_verify_only_touches_selection(store, products):
    k1, r1 = _seed_row(store, name="a_spec.fits", obs="obs1")
    k2, r2 = _seed_row(store, name="b_spec.fits", obs="obs2")
    _materialize(products, r1)
    _materialize(products, r2)

    res = store.verify_local_objects(products, observations=["obs1"])
    assert res["discovered"] == 1
    assert _row(store, k1)["local_path"] == r1
    assert _row(store, k2)["local_path"] is None  # out of scope, untouched


def test_legacy_observation_kwarg_still_works(store, products):
    key, rel = _seed_row(store, obs="obs1")
    _materialize(products, rel)
    res = store.verify_local_objects(products, observation="obs1")
    assert res["discovered"] == 1
