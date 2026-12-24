"""Tests for the object/spectra LocalStore."""

import json
import sqlite3
from pathlib import Path

import pytest

from campfire import model
from campfire.db.store import (
    MIRROR_ONLY, MODEL_TABLES, NOT_SYNCED, LocalStore, SchemaMismatchError, SCHEMA_VERSION,
    rebuild_store, table_columns,
)


@pytest.fixture
def store(tmp_path):
    db_path = tmp_path / "meta" / "campfire.db"
    s = LocalStore(db_path)
    yield s
    s.close()


@pytest.fixture
def sample_objects():
    return [
        {
            "object_id": 1,
            "object_name": "CAMPFIRE-J0001+0001",
            "field": "uds",
            "ra": 34.123,
            "dec": -5.678,
            "redshift": 2.54,
            "redshift_auto": 2.54,
            "redshift_inspected": 2.54,
            "redshift_quality": 3,
            "n_targets": 1,
            "n_spectra": 2,
            "programs": ["ember-uds"],
            "gratings": ["PRISM", "G395M"],
            "member_target_names": ["ember_uds_p4_100"],
            "max_snr": 15.5,
            "max_exposure_time": 3600.0,
            "has_photometry": False,
            "is_active": True,
            "lists": ["lrd"],
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
        },
        {
            "object_id": 2,
            "object_name": "CAMPFIRE-J0002+0002",
            "field": "cosmos",
            "ra": 150.2,
            "dec": 2.7,
            "redshift": 0.8,
            "redshift_auto": 0.8,
            "redshift_inspected": None,
            "redshift_quality": 0,
            "n_targets": 1,
            "n_spectra": 1,
            "programs": ["ember-cosmos"],
            "gratings": ["PRISM"],
            "member_target_names": ["ember_cosmos_p1_200"],
            "max_snr": 5.0,
            "max_exposure_time": 3600.0,
            "has_photometry": False,
            "is_active": True,
            "lists": ["blagn", "lae"],
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
        },
    ]


@pytest.fixture
def sample_spectra():
    """/sync/spectra rows as the stream sends them today: the object by name only."""
    return [
        {
            "spectrum_id": 10,
            "spectrum_name": "ember_uds_p4_prism_clear_100",
            "target_name": "ember_uds_p4_100",
            "object_name": "CAMPFIRE-J0001+0001",
            "grating": "PRISM",
            "fits_path": "ember_uds_p4/ember_uds_p4_PRISM_CLEAR_100_spec.fits",
            "file_hash": "sha256:aaa",
            "file_size": 1024,
            "signal_to_noise": 15.5,
            "exposure_time": 3600.0,
            "cfpipe_version": "v1.0",
            "crds_context": "jwst_1210.pmap",
            "cal_version": "1.14.0",
            "date_obs": "2024-01-01",
            "reduced_at": "2026-06-01T00:00:00+00:00",
            "redshift_auto": 2.54,
            "do_not_use": False,
            "program_slug": "ember-uds",
            "observation": "ember_uds_p4",
            "field": "uds",
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
        },
        {
            "spectrum_id": 11,
            "spectrum_name": "ember_uds_p4_g395m_f290lp_100",
            "target_name": "ember_uds_p4_100",
            "object_name": "CAMPFIRE-J0001+0001",
            "grating": "G395M",
            "fits_path": "ember_uds_p4/ember_uds_p4_G395M_F290LP_100_spec.fits",
            "file_hash": "sha256:bbb",
            "file_size": 2048,
            "signal_to_noise": 8.2,
            "exposure_time": 7200.0,
            "cfpipe_version": "v1.0",
            "crds_context": "jwst_1322.pmap",
            "cal_version": "1.14.0",
            "date_obs": "2024-01-02",
            "reduced_at": "2026-06-10T00:00:00+00:00",
            "redshift_auto": 2.54,
            "do_not_use": False,
            "program_slug": "ember-uds",
            "observation": "ember_uds_p4",
            "field": "uds",
            "updated_at": "2026-01-01T00:00:00Z",
        },
        {
            "spectrum_id": 20,
            "spectrum_name": "ember_cosmos_p1_prism_clear_200",
            "target_name": "ember_cosmos_p1_200",
            "object_name": "CAMPFIRE-J0002+0002",
            "grating": "PRISM",
            "fits_path": "ember_cosmos_p1/ember_cosmos_p1_PRISM_CLEAR_200_spec.fits",
            "file_hash": "sha256:ccc",
            "file_size": 512,
            "signal_to_noise": 5.0,
            "do_not_use": True,
            "program_slug": "ember-cosmos",
            "observation": "ember_cosmos_p1",
            "field": "cosmos",
            "updated_at": "2026-01-01T00:00:00Z",
        },
    ]


@pytest.fixture
def sample_storage_objects():
    """Mirror rows for the three sample finals (the file/availability layer)."""
    def _row(key, h, size, spectrum_name, obs, field):
        return {
            "storage_key": key, "id": None, "backend": "r2", "bucket": "data",
            "content_hash": h, "size_bytes": size, "content_type": "application/fits",
            "product_type": "nirspec_spec", "instrument": "nirspec", "status": "active",
            "observation": obs, "field": field, "spectrum_name": spectrum_name,
            "exposure_ref": None, "deployment_id": 1, "cfpipe_version": "v1.0",
            "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z",
        }
    return [
        _row("spectra/ember_uds_p4/ember_uds_p4_PRISM_CLEAR_100_spec.fits",
             "sha256:aaa", 1024, "ember_uds_p4_prism_clear_100", "ember_uds_p4", "uds"),
        _row("spectra/ember_uds_p4/ember_uds_p4_G395M_F290LP_100_spec.fits",
             "sha256:bbb", 2048, "ember_uds_p4_g395m_f290lp_100", "ember_uds_p4", "uds"),
        _row("spectra/ember_cosmos_p1/ember_cosmos_p1_PRISM_CLEAR_200_spec.fits",
             "sha256:ccc", 512, "ember_cosmos_p1_prism_clear_200", "ember_cosmos_p1", "cosmos"),
    ]


def _line_fit(spectrum_id, spectrum_name, current_object_name, lines, **extra):
    """A /sync/lines row: the fit's scalars and its lines nested by name."""
    return {"spectrum_id": spectrum_id, "spectrum_name": spectrum_name,
            "target_name": spectrum_name.rsplit("_", 3)[0], "grating": "PRISM",
            "fit_object_name": current_object_name, "current_object_name": current_object_name,
            "z_used": 2.54, "z_quality": 3, "lines": lines,
            "stale_redshift": False, "stale_spectrum": False,
            "updated_at": "2026-01-01T00:00:00Z", **extra}


def _match(match_id, object_name, bands, **extra):
    """A /sync/photometry row: the match and its bands nested under photometry."""
    return {"match_id": match_id, "object_name": object_name, "field": "uds",
            "catalog_name": "UNICORN UDS v1", "catalog_id": str(match_id),
            "match_distance_arcsec": 0.1, "photometry": {"flux_unit": "uJy", "bands": bands},
            "has_pz": False, "updated_at": "2026-01-01T00:00:00Z", **extra}


class TestSchema:
    def test_schema_version(self, store):
        assert store._get_schema_version() == SCHEMA_VERSION == 15

    def test_model_version_recorded(self, store):
        major, minor = model.catalog_version()
        assert store.get_meta("mirror_model_version") == f"{major}.{minor}"

    def test_schema_mismatch_raises(self, tmp_path):
        db_path = tmp_path / "meta" / "campfire.db"
        s = LocalStore(db_path)
        s.set_meta("schema_version", "1")
        s.close()

        with pytest.raises(SchemaMismatchError):
            LocalStore(db_path)

    def test_model_version_mismatch_raises(self, tmp_path):
        """The six tables are built from the model: a database built from
        another catalog model version is not opened as if it were current."""
        db_path = tmp_path / "meta" / "campfire.db"
        s = LocalStore(db_path)
        s.set_meta("mirror_model_version", "0.9")
        s.close()
        with pytest.raises(SchemaMismatchError):
            LocalStore(db_path)

    def test_model_tables_follow_the_model(self, store):
        """Model columns in model order and type, then the mirror's own; a
        column no stream carries is left out, and each one left out is a
        real model column (the list cannot go stale silently)."""
        for table in MODEL_TABLES:
            declared = [r[1] for r in store._conn.execute(f"PRAGMA table_info({table})")]
            model_cols = [c.name for c in model.columns(table, model.CATALOG)]
            assert set(NOT_SYNCED[table]) <= set(model_cols), table
            expected = [c for c in model_cols if c not in NOT_SYNCED[table]] + [n for n, _ in MIRROR_ONLY[table]]
            assert declared == expected, table
            types = {r[1]: r[2] for r in store._conn.execute(f"PRAGMA table_info({table})")}
            for name, type_ in table_columns(table):
                assert types[name] == model.sqlite_type(type_), (table, name)
            assert not set(n for n, _ in MIRROR_ONLY[table]) & set(model_cols), table

    def test_keys(self, store):
        pk = {t: [r[1] for r in sorted(store._conn.execute(f"PRAGMA table_info({t})"), key=lambda r: r[5]) if r[5]]
              for t in MODEL_TABLES}
        assert pk == {"objects": ["object_id"], "spectra": ["spectrum_id"], "line_fits": ["spectrum_id"],
                      "lines": ["spectrum_id", "line"], "catalog_matches": ["match_id"],
                      "photometry": ["match_id", "band"]}


class TestUpsertObjects:
    def test_upsert_new(self, store, sample_objects):
        count = store.upsert_objects(sample_objects)
        assert count == 2

    def test_upsert_idempotent(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        store.upsert_objects(sample_objects)
        assert len(store.query_objects()) == 2

    def test_get_object(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        obj = store.get_object("CAMPFIRE-J0001+0001")
        assert obj["object_name"] == "CAMPFIRE-J0001+0001"
        assert obj["object_id"] == 1
        assert obj["redshift_quality"] == 3
        assert len(obj["spectra"]) == 2
        assert [s["spectrum_id"] for s in obj["spectra"]] == [11, 10]  # ordered by name

    def test_upsert_renamed_object(self, store, sample_objects):
        """Server reconcile can rename an object while keeping its key —
        e.g. sub-arcsec ra/dec shifts changing the IAU name's last digit.
        The upsert must overwrite the stale row, not raise UNIQUE failures."""
        store.upsert_objects(sample_objects)
        renamed = dict(sample_objects[0])
        renamed["object_name"] = "CAMPFIRE-J0001+0002"  # same object_id=1, new name
        store.upsert_objects([renamed])
        rows = store.query_objects()
        assert len(rows) == 2
        names = {r["object_name"] for r in rows}
        assert "CAMPFIRE-J0001+0001" not in names
        assert "CAMPFIRE-J0001+0002" in names

    def test_lists_stored_as_json(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        raw = store._conn.execute(
            "SELECT programs, gratings, member_target_names FROM objects WHERE object_id = 1").fetchone()
        assert json.loads(raw["programs"]) == ["ember-uds"]
        assert json.loads(raw["gratings"]) == ["PRISM", "G395M"]
        assert json.loads(raw["member_target_names"]) == ["ember_uds_p4_100"]

    def test_missing_is_active_defaults_true(self, store, sample_objects):
        row = {k: v for k, v in sample_objects[0].items() if k != "is_active"}
        store.upsert_objects([row])
        assert [o["object_id"] for o in store.query_objects()] == [1]


class TestQueryObjects:
    def test_query_all(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        results = store.query_objects()
        assert len(results) == 2

    def test_field_filter(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        results = store.query_objects(fields=["uds"])
        assert len(results) == 1
        assert results[0]["object_name"] == "CAMPFIRE-J0001+0001"

    def test_program_filter(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        results = store.query_objects(programs=["ember-uds"])
        assert len(results) == 1
        # a program name is matched whole, never as a substring of another
        assert store.query_objects(programs=["ember"]) == []

    def test_grating_filter(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        assert [o["object_id"] for o in store.query_objects(gratings=["G395M"])] == [1]
        assert len(store.query_objects(gratings=["PRISM"])) == 2

    def test_observation_filter_through_spectra(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        assert [o["object_id"] for o in store.query_objects(observations=["ember_cosmos_p1"])] == [2]

    def test_search_name_and_member_target(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        assert [o["object_id"] for o in store.query_objects(search="J0002")] == [2]
        assert [o["object_id"] for o in store.query_objects(search="uds_p4_1")] == [1]

    def test_redshift_range(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        results = store.query_objects(redshift_range=(2.0, 3.0))
        assert len(results) == 1

    def test_quality_filter(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        results = store.query_objects(redshift_quality=[3])
        assert len(results) == 1

    def test_inspected_only(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        results = store.query_objects(inspected_only=True)
        assert len(results) == 1

    def test_sort(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        results = store.query_objects(sort="redshift", sort_dir="desc")
        assert results[0]["redshift"] >= results[1]["redshift"]

    def test_default_sort_is_name(self, store, sample_objects):
        store.upsert_objects(list(reversed(sample_objects)))
        assert [o["object_name"] for o in store.query_objects()] == [
            "CAMPFIRE-J0001+0001", "CAMPFIRE-J0002+0002"]

    def test_list_fields_deserialized(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        obj = store.query_objects(fields=["uds"])[0]
        assert obj["programs"] == ["ember-uds"]
        assert obj["member_target_names"] == ["ember_uds_p4_100"]
        assert obj["is_active"] is True and obj["has_photometry"] is False

    def test_do_not_use_filter(self, store, sample_objects, sample_spectra):
        """An object matches on any of its spectra: True on a marked one,
        False on one that is not (a row synced without the column is not marked)."""
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        assert [o["object_name"] for o in store.query_objects(do_not_use=True)] == ["CAMPFIRE-J0002+0002"]
        assert "CAMPFIRE-J0002+0002" not in {o["object_name"] for o in store.query_objects(do_not_use=False)}


class TestTagFilters:
    def test_tag_filter(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        results = store.query_objects(tags=["lrd"])
        assert len(results) == 1
        assert results[0]["object_name"] == "CAMPFIRE-J0001+0001"

        results = store.query_objects(tags=["blagn"])
        assert len(results) == 1
        assert results[0]["object_name"] == "CAMPFIRE-J0002+0002"

    def test_tag_union(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        results = store.query_objects(tags=["blagn", "lae"])
        assert len(results) == 1
        assert results[0]["object_name"] == "CAMPFIRE-J0002+0002"

    def test_tag_no_match(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        assert store.query_objects(tags=["nonexistent"]) == []


class TestUpsertSpectra:
    def test_upsert_new(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        count = store.upsert_spectra(sample_spectra)
        assert count == 3

    def test_preserves_local_fields(self, store, sample_objects, sample_spectra, sample_storage_objects):
        # Local download state lives on the storage_objects mirror now and must
        # survive a metadata refresh of both spectra and the mirror.
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        store.upsert_storage_objects(sample_storage_objects)
        key = "spectra/ember_uds_p4/ember_uds_p4_PRISM_CLEAR_100_spec.fits"
        store.mark_object_synced(
            storage_key=key,
            local_path="nirspec/ember_uds_p4/test.fits",
            local_file_hash="sha256:local",
            local_file_size=1024,
        )
        # Re-upsert (metadata refresh) must not clobber local state.
        store.upsert_spectra(sample_spectra)
        store.upsert_storage_objects(sample_storage_objects)
        row = store.get_spectrum("ember_uds_p4_prism_clear_100")
        assert row["local_path"] == "nirspec/ember_uds_p4/test.fits"
        assert row["file_hash"] == "sha256:aaa"  # server hash, surfaced via the join

    def test_object_id_resolved_from_name(self, store, sample_objects, sample_spectra):
        """The wire carries the object's name only: its key is resolved here."""
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        assert {r["spectrum_id"]: r["object_id"] for r in store.query_spectra()} == {10: 1, 11: 1, 20: 2}

    def test_object_id_resolved_when_objects_come_later(self, store, sample_objects, sample_spectra):
        store.upsert_spectra(sample_spectra)
        assert {r["object_id"] for r in store.query_spectra()} == {None}
        store.upsert_objects(sample_objects)
        assert {r["spectrum_id"]: r["object_id"] for r in store.query_spectra()} == {10: 1, 11: 1, 20: 2}

    def test_object_id_from_the_wire_kept(self, store, sample_objects, sample_spectra):
        """A row that carries object_id keeps it (not overwritten by the name)."""
        store.upsert_objects(sample_objects)
        store.upsert_spectra([dict(sample_spectra[0], object_id=2)])
        assert store.get_spectrum("ember_uds_p4_prism_clear_100")["object_id"] == 2

    def test_renamed_spectrum_replaces_row(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        store.upsert_spectra([dict(sample_spectra[0], spectrum_name="renamed_100")])
        assert store.get_spectrum("ember_uds_p4_prism_clear_100") is None
        assert store.get_spectrum("renamed_100")["spectrum_id"] == 10
        assert store.count_spectra() == 3


class TestQuerySpectra:
    def test_query_all(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        rows = store.query_spectra()
        assert len(rows) == 3
        assert [r["spectrum_name"] for r in rows] == sorted(r["spectrum_name"] for r in sample_spectra)

    def test_grating_filter(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        rows = store.query_spectra(gratings=["PRISM"])
        assert len(rows) == 2
        assert all(r["grating"] == "PRISM" for r in rows)

    def test_observation_filter(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        rows = store.query_spectra(observations=["ember_uds_p4"])
        assert len(rows) == 2

    def test_search_name_and_target(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        assert [r["spectrum_id"] for r in store.query_spectra(search="g395m")] == [11]
        assert [r["spectrum_id"] for r in store.query_spectra(search="cosmos_p1_200")] == [20]

    def test_tag_filter(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        assert [r["spectrum_id"] for r in store.query_spectra(tags=["lae"])] == [20]

    def test_do_not_use_filter(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        marked = store.query_spectra(do_not_use=True)
        kept = store.query_spectra(do_not_use=False)
        assert [r["do_not_use"] for r in marked] == [True]
        assert len(kept) == len(sample_spectra) - 1 and not any(r["do_not_use"] for r in kept)

    def test_exposure_booleans_stay_unknown(self, store, sample_objects, sample_spectra):
        """A spectrum whose exposures are not recorded has neither True nor False."""
        store.upsert_objects(sample_objects)
        store.upsert_spectra([
            {**sample_spectra[0], "has_stuck_shutter": True, "has_bkg_override": False},
            {**sample_spectra[1], "has_stuck_shutter": None, "has_bkg_override": None},
            sample_spectra[2]])
        rows = {r["spectrum_id"]: (r["has_stuck_shutter"], r["has_bkg_override"]) for r in store.query_spectra()}
        assert rows == {10: (True, False), 11: (None, None), 20: (None, None)}

    def test_redshift_filter_through_object(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        rows = store.query_spectra(redshift_range=(2.0, 3.0))
        assert rows and all(r["object_name"] == "CAMPFIRE-J0001+0001" for r in rows)
        assert all(r["object_id"] == 1 for r in rows)

    def test_get_spectrum(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        row = store.get_spectrum("ember_uds_p4_prism_clear_100")
        assert row is not None
        assert row["grating"] == "PRISM"
        assert row["spectrum_id"] == 10 and row["target_name"] == "ember_uds_p4_100"

    def test_science_hash_persists_and_updates(self, store, sample_objects, sample_spectra):
        """P0b: the science_hash the /sync/spectra stream returns is written
        on insert, overwritten on conflict, and visible on every read path."""
        h1 = "sha256:" + "ab" * 32
        h2 = "sha256:" + "cd" * 32
        store.upsert_objects(sample_objects)
        first = dict(sample_spectra[0], science_hash=h1)
        store.upsert_spectra([first] + sample_spectra[1:])
        assert store.get_spectrum("ember_uds_p4_prism_clear_100")["science_hash"] == h1
        rows = {r["spectrum_name"]: r for r in store.query_spectra()}
        assert rows["ember_uds_p4_prism_clear_100"]["science_hash"] == h1
        assert rows[sample_spectra[1]["spectrum_name"]]["science_hash"] is None
        # A later sync with a new value updates the existing row.
        store.upsert_spectra([dict(first, science_hash=h2)])
        assert store.get_spectrum("ember_uds_p4_prism_clear_100")["science_hash"] == h2


class TestProvenance:
    """Provenance is carried verbatim through upsert -> query -> get and is
    filterable, so a sample can be checked/carved by CRDS context, pipeline
    version, and reduction time without opening any FITS."""

    def test_provenance_round_trips(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        row = store.get_spectrum("ember_uds_p4_prism_clear_100")
        assert row["cfpipe_version"] == "v1.0"
        assert row["crds_context"] == "jwst_1210.pmap"
        assert row["cal_version"] == "1.14.0"
        assert row["date_obs"] == "2024-01-01"
        assert row["reduced_at"] == "2026-06-01T00:00:00+00:00"
        # the collapsed column must be gone entirely
        assert "reduction_version" not in row

    def test_crds_context_filter(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        rows = store.query_spectra(crds_context=["jwst_1322.pmap"])
        assert len(rows) == 1
        assert rows[0]["spectrum_name"] == "ember_uds_p4_g395m_f290lp_100"

    def test_cfpipe_version_filter(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        rows = store.query_spectra(cfpipe_version=["v1.0"])
        # spectrum 20 has no cfpipe_version, so only the two v1.0 rows match
        assert len(rows) == 2
        assert all(r["cfpipe_version"] == "v1.0" for r in rows)

    def test_reduced_after_filter(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        rows = store.query_spectra(reduced_after="2026-06-05T00:00:00+00:00")
        assert len(rows) == 1
        assert rows[0]["reduced_at"] == "2026-06-10T00:00:00+00:00"


class TestLineFits:
    """/sync/lines rows carry their lines nested; the mirror keeps them as
    lines rows and hands them back as the nested map."""

    LINES = {
        "Halpha": {"label": "Hα", "wave_rest": 6564.6, "flux": 3e-18, "flux_err": 1e-19, "snr": 30.0, "flags": 0},
        "OIII_5008": {"label": "[OIII]", "wave_rest": 5008.2, "flux": 5e-18, "flux_err": 2e-19, "snr": 25.0,
                      "flags": 1, "members": ["OIII_4960", "OIII_5008"]},
    }

    def test_lines_flattened(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        store.upsert_line_fits([_line_fit(10, "ember_uds_p4_prism_clear_100", "CAMPFIRE-J0001+0001", self.LINES)])
        rows = [dict(r) for r in store._conn.execute(
            "SELECT spectrum_id, spectrum_name, fit_object_name, object_id, line, flux, members "
            "FROM lines ORDER BY wave_rest")]
        assert [(r["spectrum_id"], r["line"]) for r in rows] == [(10, "OIII_5008"), (10, "Halpha")]
        assert {r["spectrum_name"] for r in rows} == {"ember_uds_p4_prism_clear_100"}
        assert {r["fit_object_name"] for r in rows} == {"CAMPFIRE-J0001+0001"}
        assert json.loads(rows[0]["members"]) == ["OIII_4960", "OIII_5008"]
        assert rows[1]["members"] is None

    def test_lines_object_id_resolved_from_the_spectrum_object(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_line_fits([_line_fit(10, "ember_uds_p4_prism_clear_100", "CAMPFIRE-J0001+0001", self.LINES)])
        assert {r[0] for r in store._conn.execute("SELECT object_id FROM lines")} == {1}

    def test_lines_object_id_from_the_wire_kept(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        store.upsert_line_fits([_line_fit(10, "ember_uds_p4_prism_clear_100", "CAMPFIRE-J0001+0001",
                                          self.LINES, object_id=2)])
        assert {r[0] for r in store._conn.execute("SELECT object_id FROM lines")} == {2}

    def test_refit_replaces_the_set(self, store, sample_objects):
        """A line a re-fit dropped is gone from the mirror."""
        store.upsert_objects(sample_objects)
        store.upsert_line_fits([_line_fit(10, "s10", "CAMPFIRE-J0001+0001", self.LINES)])
        store.upsert_line_fits([_line_fit(10, "s10", "CAMPFIRE-J0001+0001", {"Halpha": self.LINES["Halpha"]})])
        assert [r[0] for r in store._conn.execute("SELECT line FROM lines")] == ["Halpha"]

    def test_query_line_fits_rebuilds_the_map(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        store.upsert_line_fits([
            _line_fit(10, "s10", "CAMPFIRE-J0001+0001", self.LINES),
            _line_fit(20, "s20", "CAMPFIRE-J0002+0002", {}, z_quality=2, stale_redshift=True),
        ])
        recs = store.query_line_fits()
        assert [r["spectrum_name"] for r in recs] == ["s10", "s20"]
        assert set(recs[0]["lines"]) == {"Halpha", "OIII_5008"}
        assert recs[0]["lines"]["OIII_5008"]["flux"] == 5e-18
        assert recs[0]["lines"]["OIII_5008"]["members"] == ["OIII_4960", "OIII_5008"]
        assert "spectrum_id" not in recs[0]["lines"]["Halpha"]
        assert recs[1]["lines"] == {} and recs[1]["stale_redshift"] is True
        assert [r["spectrum_id"] for r in store.query_line_fits(object_names=["CAMPFIRE-J0002+0002"])] == [20]
        assert [r["spectrum_id"] for r in store.query_line_fits(target_names=["s10"])] == [10]
        assert [r["spectrum_id"] for r in store.query_line_fits(exclude_stale=True)] == [10]
        assert [r["spectrum_id"] for r in store.query_line_fits(min_quality=3)] == [10]

    def test_purge_and_tombstones_take_the_lines(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        store.upsert_line_fits([_line_fit(10, "s10", "CAMPFIRE-J0001+0001", self.LINES),
                                _line_fit(11, "s11", "CAMPFIRE-J0001+0001", self.LINES)])
        store.delete_line_fits_by_spectrum_ids([10])
        assert {r[0] for r in store._conn.execute("SELECT spectrum_id FROM lines")} == {11}
        with store.writing():
            store._conn.execute("UPDATE line_fits SET _synced_at = '2000-01-01'")
        store.purge_stale_line_fits("2001-01-01")
        assert store._conn.execute("SELECT COUNT(*) FROM lines").fetchone()[0] == 0


class TestPhotometry:
    BANDS = {"f444w": {"flux": 2.0, "flux_err": 0.1, "wav": 4.4, "wav_min": 3.9, "wav_max": 5.0},
             "f115w": {"flux": 1.0, "flux_err": 0.05, "wav": 1.15, "wav_min": 1.0, "wav_max": 1.3}}

    def test_bands_flattened_and_object_id_resolved(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        store.upsert_photometry([_match(7, "CAMPFIRE-J0001+0001", self.BANDS)])
        cm = dict(store._conn.execute("SELECT * FROM catalog_matches").fetchone())
        assert cm["match_id"] == 7 and cm["object_id"] == 1 and cm["object_name"] == "CAMPFIRE-J0001+0001"
        rows = [dict(r) for r in store._conn.execute("SELECT * FROM photometry ORDER BY wav")]
        assert [(r["match_id"], r["object_id"], r["band"]) for r in rows] == [(7, 1, "f115w"), (7, 1, "f444w")]
        assert rows[0]["wav_min"] == 1.0 and rows[1]["flux"] == 2.0

    def test_snr_and_mag_from_the_wire_kept(self, store, sample_objects):
        # bands_jsonb_of carries snr and mag; the mirror must not drop them
        store.upsert_objects(sample_objects)
        bands = {"f444w": dict(self.BANDS["f444w"], snr=20.0, mag=23.1)}
        store.upsert_photometry([_match(7, "CAMPFIRE-J0001+0001", bands)])
        row = dict(store._conn.execute("SELECT * FROM photometry").fetchone())
        assert row["snr"] == 20.0 and row["mag"] == 23.1

    def test_object_id_from_the_wire_kept(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        store.upsert_photometry([_match(7, "CAMPFIRE-J0001+0001", self.BANDS, object_id=2)])
        assert store._conn.execute("SELECT object_id FROM catalog_matches").fetchone()[0] == 2
        assert {r[0] for r in store._conn.execute("SELECT object_id FROM photometry")} == {2}

    def test_rematch_replaces_the_bands(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        store.upsert_photometry([_match(7, "CAMPFIRE-J0001+0001", self.BANDS)])
        store.upsert_photometry([_match(7, "CAMPFIRE-J0001+0001", {"f444w": self.BANDS["f444w"]})])
        assert [r[0] for r in store._conn.execute("SELECT band FROM photometry")] == ["f444w"]

    def test_get_photometry_for_object(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        store.upsert_photometry([_match(7, "CAMPFIRE-J0001+0001", self.BANDS)])
        rec = store.get_photometry_for_object("CAMPFIRE-J0001+0001")
        assert rec["catalog_name"] == "UNICORN UDS v1"
        assert [b["band"] for b in rec["bands"]] == ["f115w", "f444w"]
        assert rec["bands"][0]["wav"] == 1.15
        assert "flux_unit" not in rec
        assert store.get_photometry_for_object("CAMPFIRE-J0002+0002") is None

    def test_purge_takes_the_bands(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        store.upsert_photometry([_match(7, "CAMPFIRE-J0001+0001", self.BANDS)])
        with store.writing():
            store._conn.execute("UPDATE catalog_matches SET _synced_at = '2000-01-01'")
        assert store.purge_stale_photometry("2001-01-01") == 1
        assert store._conn.execute("SELECT COUNT(*) FROM photometry").fetchone()[0] == 0


class TestDownloadTracking:
    """Download/availability bookkeeping lives on the storage_objects mirror."""

    KEY_100 = "spectra/ember_uds_p4/ember_uds_p4_PRISM_CLEAR_100_spec.fits"

    def test_mark_object_synced(self, store, sample_storage_objects):
        store.upsert_storage_objects(sample_storage_objects)
        store.mark_object_synced(
            storage_key=self.KEY_100,
            local_path="nirspec/ember_uds_p4/test.fits",
            local_file_hash="sha256:local",
            local_file_size=1024,
        )
        path = store.find_local_path("ember_uds_p4_prism_clear_100")
        assert path == "nirspec/ember_uds_p4/test.fits"

    def test_find_local_path(self, store, sample_storage_objects):
        store.upsert_storage_objects(sample_storage_objects)
        store.mark_object_synced(
            storage_key=self.KEY_100,
            local_path="nirspec/ember_uds_p4/test.fits",
            local_file_hash="sha256:local",
            local_file_size=1024,
        )
        assert store.find_local_path("ember_uds_p4_prism_clear_100") == "nirspec/ember_uds_p4/test.fits"
        assert store.find_local_path("ember_uds_p4_g395m_f290lp_100") is None

    def test_get_stale_objects(self, store, sample_storage_objects):
        store.upsert_storage_objects(sample_storage_objects)
        store.mark_object_synced(
            storage_key=self.KEY_100,
            local_path="nirspec/ember_uds_p4/test.fits",
            local_file_hash="sha256:OUTDATED",  # differs from server sha256:aaa
            local_file_size=1024,
        )
        stale = store.get_stale_objects()
        assert len(stale) == 1
        assert stale[0]["spectrum_name"] == "ember_uds_p4_prism_clear_100"

    def test_get_pending_objects(self, store, sample_storage_objects):
        store.upsert_storage_objects(sample_storage_objects)
        pending = store.get_pending_objects()
        total = sum(len(v) for v in pending.values())
        assert total == 3

    def test_get_pending_by_grating(self, store, sample_spectra, sample_storage_objects):
        store.upsert_spectra(sample_spectra)
        store.upsert_storage_objects(sample_storage_objects)
        pending = store.get_pending_objects(gratings=["g395m"])
        assert [r["spectrum_name"] for rows in pending.values() for r in rows] == [
            "ember_uds_p4_g395m_f290lp_100"]

    def test_get_pending_after_sync(self, store, sample_storage_objects):
        store.upsert_storage_objects(sample_storage_objects)
        store.mark_object_synced(
            storage_key=self.KEY_100,
            local_path="nirspec/ember_uds_p4/test.fits",
            local_file_hash="sha256:aaa",  # matches server
            local_file_size=1024,
        )
        pending = store.get_pending_objects()
        total = sum(len(v) for v in pending.values())
        assert total == 2

    def test_get_pending_by_product_type(self, store, sample_storage_objects):
        store.upsert_storage_objects(sample_storage_objects)
        # All sample rows are finals; intermediates-only filter yields nothing.
        pending = store.get_pending_objects(product_types=["nirspec_spectrum_exposure"])
        assert sum(len(v) for v in pending.values()) == 0
        pending = store.get_pending_objects(product_types=["nirspec_spec"])
        assert sum(len(v) for v in pending.values()) == 3

    def test_get_pending_by_field_nircam(self, store):
        # A field-scoped NIRCam exposure: observation IS NULL, field set (#261 N6).
        store.upsert_storage_objects([{
            "storage_key": "data/products/nircam/cosmos/f444w/jw1_nrcalong.fits",
            "id": None, "backend": "osn", "bucket": "data",
            "content_hash": "sha256:nc1", "size_bytes": 16777216,
            "content_type": "application/fits", "product_type": "nircam_exposure",
            "instrument": "nircam", "status": "active",
            "observation": None, "field": "cosmos", "spectrum_name": None,
            "exposure_ref": None, "deployment_id": 1, "cfpipe_version": "v1.0",
            "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z",
        }])
        # Observation-keyed selection can't reach it (observation IS NULL)...
        assert store.get_pending_objects(observations=["cosmos"]) == {}
        # ...but field selection finds it, grouped under the field name.
        pending = store.get_pending_objects(fields=["cosmos"])
        assert list(pending.keys()) == ["cosmos"]
        assert len(pending["cosmos"]) == 1
        assert pending["cosmos"][0]["product_type"] == "nircam_exposure"


class TestStatusView:
    """get_object_summary / get_object_stats drive `campfire status`."""

    def test_object_summary_counts(self, store, sample_storage_objects):
        store.upsert_storage_objects(sample_storage_objects)
        # Add a draft-only obs with just an intermediate (no finals).
        store.upsert_storage_objects([{
            "storage_key": "data/products/nirspec/ember_draft/jw_00001_nrs1_9.fits",
            "content_hash": "sha256:exp", "size_bytes": 4096,
            "content_type": "application/fits", "product_type": "nirspec_spectrum_exposure",
            "instrument": "nirspec", "status": "active", "observation": "ember_draft",
            "field": "egs", "spectrum_name": None, "exposure_ref": "jw_00001_nrs1_9",
            "backend": "r2", "bucket": "data", "deployment_id": 2,
        }])
        store.mark_object_synced(
            storage_key="spectra/ember_uds_p4/ember_uds_p4_PRISM_CLEAR_100_spec.fits",
            local_path="nirspec/ember_uds_p4/x.fits", local_file_hash="sha256:aaa",
            local_file_size=1024,
        )
        summary = {r["observation"]: r for r in store.get_object_summary()}

        uds = summary["ember_uds_p4"]
        assert uds["finals_available"] == 2
        assert uds["finals_local"] == 1
        assert uds["intermediates_available"] == 0

        draft = summary["ember_draft"]
        assert draft["finals_available"] == 0
        assert draft["intermediates_available"] == 1
        assert draft["intermediates_local"] == 0

    def test_object_stats(self, store, sample_storage_objects):
        store.upsert_storage_objects(sample_storage_objects)
        store.mark_object_synced(
            storage_key="spectra/ember_uds_p4/ember_uds_p4_PRISM_CLEAR_100_spec.fits",
            local_path="nirspec/ember_uds_p4/x.fits", local_file_hash="sha256:aaa",
            local_file_size=1024,
        )
        stats = store.get_object_stats("ember_uds_p4")
        assert stats["synced_count"] == 1
        assert stats["total_bytes"] == 1024


class TestPurge:
    def test_purge_stale_objects(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        # Force one object to appear stale
        with store.writing():
            store._conn.execute(
                "UPDATE objects SET _synced_at = '2026-01-01T00:00:00Z' WHERE object_name = 'CAMPFIRE-J0002+0002'"
            )
        purged = store.purge_stale_objects("2026-01-02T00:00:00Z")
        assert purged >= 1

    def test_purge_stale_spectra(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        with store.writing():
            store._conn.execute(
                "UPDATE spectra SET _synced_at = '2026-01-01T00:00:00Z' WHERE spectrum_name = 'ember_cosmos_p1_prism_clear_200'"
            )
        result = store.purge_stale_spectra("2026-01-02T00:00:00Z")
        assert result["purged_spectra"] >= 1


class TestObservationQueries:
    def test_get_synced_observations(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        obs = store.get_synced_observations()
        assert "ember_uds_p4" in obs
        assert "ember_cosmos_p1" in obs

    def test_get_observation_summary(self, store, sample_objects, sample_spectra, sample_storage_objects):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        store.upsert_storage_objects(sample_storage_objects)
        store.mark_object_synced(sample_storage_objects[0]["storage_key"], "nirspec/x.fits", "sha256:aaa", 1)
        summary = {r["observation"]: r for r in store.get_observation_summary()}
        assert summary["ember_uds_p4"]["spectrum_count"] == 2
        assert summary["ember_uds_p4"]["object_count"] == 1
        assert summary["ember_uds_p4"]["downloaded_count"] == 1


class TestTombstonesAndScopedPurge:
    """Incremental deletions (server tombstones) and the finals-only mirror."""

    def test_delete_objects_by_ids_drops_row_and_memberships(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        assert store.count_objects() == 2
        n = store.delete_objects_by_ids([1, 999])  # 999: never mirrored -> no-op
        assert n == 1
        assert store.count_objects() == 1
        assert store.get_object("CAMPFIRE-J0001+0001") is None
        rows = store._conn.execute(
            "SELECT COUNT(*) FROM object_list_memberships WHERE object_name = ?",
            ("CAMPFIRE-J0001+0001",),
        ).fetchone()[0]
        assert rows == 0

    def test_delete_spectra_by_ids(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        before = store.count_spectra()
        assert store.delete_spectra_by_ids([10]) == 1
        assert store.count_spectra() == before - 1
        assert store.get_spectrum("ember_uds_p4_prism_clear_100") is None

    def test_delete_in_chunks(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        # ids well past the chunk size: exercises the batching, deletes nothing
        assert store.delete_objects_by_ids(range(1000, 2300)) == 0
        assert store.count_objects() == 2

    def test_delete_storage_objects_by_ids_reports_orphans(self, store, sample_storage_objects):
        rows = [dict(r, id=100 + i) for i, r in enumerate(sample_storage_objects)]
        store.upsert_storage_objects(rows)
        store.mark_object_synced(
            storage_key=rows[0]["storage_key"], local_path="nirspec/ember_uds_p4/a.fits",
            local_file_hash="sha256:aaa", local_file_size=1024,
        )
        res = store.delete_storage_objects_by_ids([100, 101, 555])
        assert res["purged"] == 2
        assert res["orphaned_files"] == ["nirspec/ember_uds_p4/a.fits"]
        left = store._conn.execute("SELECT id FROM storage_objects").fetchall()
        assert [r["id"] for r in left] == [102]

    def test_purge_scoped_to_product_types(self, store, sample_storage_objects):
        finals = sample_storage_objects
        inter = dict(finals[0], storage_key="products/nirspec/ember_uds_p4/jw01_nrs1_100.fits",
                     product_type="nirspec_spectrum_exposure", spectrum_name=None,
                     exposure_ref="jw01_nrs1_100")
        store.upsert_storage_objects(finals + [inter])
        import time
        time.sleep(0.01)
        from datetime import datetime, timezone
        ts = datetime.now(timezone.utc).isoformat()
        time.sleep(0.01)
        # A finals-only walk re-sent only the cosmos final: the two uds finals
        # are stale, the intermediate is outside the walk and must survive.
        store.upsert_storage_objects([finals[2]])
        res = store.purge_stale_storage_objects(ts, product_types=["nirspec_spec"])
        assert res["purged"] == 2
        kinds = sorted(r["product_type"] for r in
                       store._conn.execute("SELECT product_type FROM storage_objects").fetchall())
        assert kinds == ["nirspec_spec", "nirspec_spectrum_exposure"]

    def test_purge_scoped_to_observation(self, store, sample_storage_objects):
        store.upsert_storage_objects(sample_storage_objects)
        import time
        time.sleep(0.01)
        from datetime import datetime, timezone
        ts = datetime.now(timezone.utc).isoformat()
        # Nothing re-sent for ember_uds_p4: only its rows go; cosmos untouched.
        res = store.purge_stale_storage_objects(
            ts, product_types=["nirspec_spec"], observations=["ember_uds_p4"],
        )
        assert res["purged"] == 2
        left = store._conn.execute("SELECT observation FROM storage_objects").fetchall()
        assert [r["observation"] for r in left] == ["ember_cosmos_p1"]

    def test_drop_unmirrored_storage_rows(self, store, sample_storage_objects):
        from campfire.db.store import DOWNLOADABLE_PRODUCT_TYPES
        sidecar = dict(sample_storage_objects[0],
                       storage_key="spectra/ember_uds_p4/x_spec.json", product_type="spectrum_json")
        # A sidecar this machine pushed carries the push fast-path bookkeeping
        # and must survive (a deploy machine pushes sidecars and rate files).
        pushed = dict(sample_storage_objects[0],
                      storage_key="spectra/ember_uds_p4/y_spec.json", product_type="spectrum_json")
        store.upsert_storage_objects(sample_storage_objects + [sidecar, pushed])
        store.mark_object_pushed(pushed["storage_key"], "sha256:aaa", 1.0, 1024)
        assert store.drop_unmirrored_storage_rows(DOWNLOADABLE_PRODUCT_TYPES) == 1
        left = sorted(r["storage_key"] for r in
                      store._conn.execute("SELECT storage_key FROM storage_objects").fetchall())
        assert "spectra/ember_uds_p4/x_spec.json" not in left
        assert "spectra/ember_uds_p4/y_spec.json" in left
        assert len(left) == 4

    def test_delete_objects_by_ids_drops_photometry(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        store.upsert_photometry([
            _match(1, "CAMPFIRE-J0001+0001", {"f444w": {"flux": 1.0, "flux_err": 0.1}}),
            _match(2, "CAMPFIRE-J0002+0002", {"f444w": {"flux": 1.0, "flux_err": 0.1}}),
        ])
        assert store.delete_objects_by_ids([1]) == 1
        left = store._conn.execute("SELECT object_name FROM catalog_matches").fetchall()
        assert [r["object_name"] for r in left] == ["CAMPFIRE-J0002+0002"]
        assert [r[0] for r in store._conn.execute("SELECT match_id FROM photometry")] == [2]

    def test_delete_photometry_by_ids_takes_the_bands(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        store.upsert_photometry([_match(1, "CAMPFIRE-J0001+0001", {"f444w": {"flux": 1.0}})])
        assert store.delete_photometry_by_ids([1]) == 1
        assert store._conn.execute("SELECT COUNT(*) FROM photometry").fetchone()[0] == 0

    def test_delete_spectra_by_ids_drops_line_fits(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        store.upsert_line_fits([
            {"spectrum_id": 10, "spectrum_name": "ember_uds_p4_prism_clear_100",
             "lines": {"Halpha": {"flux": 1.0}}, "updated_at": "2026-01-01T00:00:00Z"},
            {"spectrum_id": 11, "spectrum_name": "other", "lines": {"Halpha": {"flux": 1.0}},
             "updated_at": "2026-01-01T00:00:00Z"},
        ])
        assert store.delete_spectra_by_ids([10]) == 1
        left = store._conn.execute("SELECT spectrum_id FROM line_fits").fetchall()
        assert [r["spectrum_id"] for r in left] == [11]
        assert [r[0] for r in store._conn.execute("SELECT spectrum_id FROM lines")] == [11]

    def test_storage_sync_cursor_ignores_mirror_writes(self, store, sample_storage_objects):
        # No walk recorded yet: the next storage walk is a full one.
        assert store.get_storage_sync_cursor() is None
        store.set_storage_sync_cursor("2026-01-01T00:00:00Z")
        # Rows written by other mirror writers (deploy, on-demand intermediate
        # pulls) never move the walk's cursor.
        inter = dict(sample_storage_objects[0],
                     storage_key="products/nirspec/ember_uds_p4/jw01_nrs1_100.fits",
                     product_type="nirspec_spectrum_exposure", spectrum_name=None,
                     exposure_ref="jw01_nrs1_100", updated_at="2026-06-01T00:00:00Z")
        store.upsert_storage_objects(sample_storage_objects + [inter])
        assert store.get_storage_sync_cursor() == "2026-01-01T00:00:00Z"
        store.set_storage_sync_cursor(None)
        assert store.get_storage_sync_cursor() is None


V13_DDL = (Path(__file__).parent / "data" / "store_v13_schema.sql").read_text()


def _v13_db(path: Path) -> None:
    """A version-13 mirror as the previous client wrote it: text names in
    ``*_id`` columns, ``;``-joined lists, one downloaded file, one pushed
    file, one plain registry row, and recorded sync cursors."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.executescript(V13_DDL)
    conn.executemany("INSERT INTO _meta (key, value) VALUES (?, ?)", [
        ("schema_version", "13"), ("storage_sync_cursor", "2026-11-01T00:00:00+00:00"),
        ("mirrored_product_types", '["nirspec_spec"]')])
    conn.execute("INSERT INTO objects (id, object_id, field, programs, updated_at, _synced_at) "
                 "VALUES (1, 'J1', 'uds', 'ember;capers', '2026-11-01T00:00:00Z', '2026-11-01')")
    conn.execute("INSERT INTO spectra (id, spectrum_id, target_id, object_id, grating, updated_at) "
                 "VALUES (10, 'uds_prism_100', 'uds_100', 'J1', 'PRISM', '2026-11-01T00:00:00Z')")
    so = ("INSERT INTO storage_objects (storage_key, id, content_hash, size_bytes, product_type, status, "
          "observation, spectrum_id, local_path, local_file_hash, local_file_mtime, local_file_size, synced_at, "
          "pushed_identity, pushed_mtime, pushed_size, pushed_at, _synced_at) "
          "VALUES (?, ?, ?, 10, ?, 'active', 'uds_p1', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '2026-11-01')")
    conn.execute(so, ("data/products/nirspec/uds_p1/uds_prism_100_spec.fits", 5, "sha256:a", "nirspec_spec",
                      "uds_prism_100", "nirspec/uds_p1/uds_prism_100_spec.fits", "sha256:a", 12.5, 10,
                      "2026-11-02", None, None, None, None))
    conn.execute(so, ("data/products/nirspec/uds_p1/jw01_nrs1_rate.fits", 6, "sha256:b", "nirspec_rate",
                      None, None, None, None, None, None, "sha256:b", 3.5, 10, "2026-11-03"))
    conn.execute(so, ("data/products/nirspec/uds_p1/uds_g395m_100_spec.fits", 7, "sha256:c", "nirspec_spec",
                      "uds_g395m_100", None, None, None, None, None, None, None, None, None))
    conn.commit()
    conn.close()


class TestRebuild:
    """A database of another schema is rebuilt, not deleted: what this machine
    downloaded and pushed is still on record afterwards."""

    def test_v13_database_refused(self, tmp_path):
        db = tmp_path / "meta" / "campfire.db"
        _v13_db(db)
        with pytest.raises(SchemaMismatchError) as exc:
            LocalStore(db)
        assert exc.value.found_version == 13

    def test_rebuild_carries_local_and_pushed_state(self, tmp_path):
        db = tmp_path / "meta" / "campfire.db"
        _v13_db(db)
        assert rebuild_store(db) == 2
        s = LocalStore(db)
        try:
            assert s._get_schema_version() == SCHEMA_VERSION
            rows = {r["storage_key"]: dict(r) for r in s._conn.execute("SELECT * FROM storage_objects")}
            assert set(rows) == {"data/products/nirspec/uds_p1/uds_prism_100_spec.fits",
                                 "data/products/nirspec/uds_p1/jw01_nrs1_rate.fits"}
            spec = rows["data/products/nirspec/uds_p1/uds_prism_100_spec.fits"]
            assert spec["spectrum_name"] == "uds_prism_100"   # v13 spectrum_id held the name
            assert (spec["local_path"], spec["local_file_hash"], spec["local_file_mtime"],
                    spec["local_file_size"]) == ("nirspec/uds_p1/uds_prism_100_spec.fits", "sha256:a", 12.5, 10)
            assert spec["synced_hash"] == "sha256:a"          # on record as the server's bytes
            assert spec["synced_at"] is None                  # ... perhaps only by its size
            rate = rows["data/products/nirspec/uds_p1/jw01_nrs1_rate.fits"]
            assert rate["synced_hash"] is None
            assert (rate["pushed_identity"], rate["pushed_mtime"], rate["pushed_size"]) == ("sha256:b", 3.5, 10)
            assert s.find_local_path("uds_prism_100") == "nirspec/uds_p1/uds_prism_100_spec.fits"
            # the catalog starts empty and every cursor with it: the next sync is a full one
            assert s.query_objects() == [] and s.query_spectra() == []
            assert s.get_storage_sync_cursor() is None
            assert s.get_max_objects_updated_at() is None and s.get_max_spectra_updated_at() is None
            assert s.get_meta("mirrored_product_types") is None
        finally:
            s.close()

    def test_an_unreadable_database_stops_the_rebuild(self, tmp_path, monkeypatch):
        """A database that cannot be read (locked, I/O) is not replaced by one
        that forgot what this machine downloaded and pushed."""
        import sqlite3
        db = tmp_path / "meta" / "campfire.db"
        _v13_db(db)
        before = db.read_bytes()

        class Locked:
            row_factory = None

            def execute(self, *a):
                raise sqlite3.OperationalError("database is locked")

            def close(self):
                pass

        monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: Locked())
        with pytest.raises(sqlite3.OperationalError):
            rebuild_store(db)
        monkeypatch.undo()
        assert db.read_bytes() == before

    def test_carried_rows_keep_state_through_the_full_walk(self, tmp_path):
        """The full sync's storage walk refreshes a carried row's server
        columns and leaves its local state; a key it does not return goes."""
        from datetime import datetime, timezone
        db = tmp_path / "meta" / "campfire.db"
        _v13_db(db)
        s = LocalStore.open_or_rebuild(db)
        try:
            ts = datetime.now(timezone.utc).isoformat()
            s.upsert_storage_objects([{"storage_key": "data/products/nirspec/uds_p1/uds_prism_100_spec.fits",
                                       "id": 5, "content_hash": "sha256:a", "size_bytes": 10,
                                       "product_type": "nirspec_spec", "status": "active",
                                       "observation": "uds_p1", "spectrum_name": "uds_prism_100"}])
            s.purge_stale_storage_objects(ts, product_types=["nirspec_spec"])
            assert s.find_local_path("uds_prism_100") == "nirspec/uds_p1/uds_prism_100_spec.fits"
            keys = {r[0] for r in s._conn.execute("SELECT storage_key FROM storage_objects")}
            # the pushed rate file is not a mirrored kind: kept for the push fast path
            assert "data/products/nirspec/uds_p1/jw01_nrs1_rate.fits" in keys
        finally:
            s.close()

    def test_client_sync_rebuilds_instead_of_deleting(self, tmp_path, monkeypatch):
        """Campfire.sync() on a version-13 catalog: rebuilt, the downloaded
        file still on record, and the sync handed a store with no cursors."""
        from unittest.mock import patch
        from campfire import Campfire

        monkeypatch.setenv("CAMPFIRE_ROOT", str(tmp_path))
        _v13_db(tmp_path / "meta" / "campfire.db")
        seen = {}

        def fake_sync(api, store, meta_dir, **kw):
            seen["local"] = store.find_local_path("uds_prism_100")
            seen["cursor"] = store.get_storage_sync_cursor()
            return {}

        monkeypatch.setattr("campfire.sync.sync_metadata", fake_sync)
        with patch("campfire.client.APISession"), pytest.warns(UserWarning, match="schema v13"):
            cf = Campfire()
        cf.sync()
        assert seen == {"local": "nirspec/uds_p1/uds_prism_100_spec.fits", "cursor": None}
        cf._local.close()

    def test_cli_open_store_rebuilds_on_yes(self, tmp_path, monkeypatch):
        from campfire import cli as cli_mod

        monkeypatch.setenv("CAMPFIRE_ROOT", str(tmp_path))
        _v13_db(tmp_path / "meta" / "campfire.db")
        monkeypatch.setattr(cli_mod.click, "confirm", lambda *a, **k: True)
        s = cli_mod._open_store()
        try:
            assert s._get_schema_version() == SCHEMA_VERSION
            assert s.find_local_path("uds_prism_100") == "nirspec/uds_p1/uds_prism_100_spec.fits"
        finally:
            s.close()

    def test_open_or_rebuild_on_a_current_database_keeps_it(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        again = LocalStore.open_or_rebuild(store.db_path)
        try:
            assert again.count_objects() == 2
        finally:
            again.close()


def test_export_tolerates_spectrum_without_file_row(store, sample_spectra, tmp_path):
    """A spectrum the storage mirror has no file row for (fits_path NULL from
    the LEFT JOIN) exports with an empty path instead of failing the export."""
    import csv
    from campfire.db.export import export_catalogs

    store.upsert_spectra(sample_spectra)          # no storage_objects rows at all
    export_catalogs(store, tmp_path / "out")
    with open(tmp_path / "out" / "spectra.csv") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == len(sample_spectra)
    assert all(r["local_path"] == "" for r in rows)


def test_export_columns_use_the_new_names(store, sample_objects, sample_spectra, tmp_path):
    import csv
    from campfire.db.export import export_catalogs

    store.upsert_objects(sample_objects)
    store.upsert_spectra(sample_spectra)
    store.upsert_photometry([_match(7, "CAMPFIRE-J0001+0001", TestPhotometry.BANDS)])
    store.upsert_line_fits([_line_fit(10, "ember_uds_p4_prism_clear_100", "CAMPFIRE-J0001+0001",
                                      TestLineFits.LINES)])
    export_catalogs(store, tmp_path / "out")
    with open(tmp_path / "out" / "objects.csv") as f:
        objs = list(csv.DictReader(f))
    assert objs[0]["object_id"] == "1" and objs[0]["object_name"] == "CAMPFIRE-J0001+0001"
    assert objs[0]["programs"] == "ember-uds" and objs[0]["gratings"] == "PRISM;G395M"
    with open(tmp_path / "out" / "spectra.csv") as f:
        spec = {r["spectrum_name"]: r for r in csv.DictReader(f)}
    assert spec["ember_uds_p4_prism_clear_100"]["spectrum_id"] == "10"
    assert spec["ember_uds_p4_prism_clear_100"]["object_id"] == "1"
    assert spec["ember_uds_p4_prism_clear_100"]["target_name"] == "ember_uds_p4_100"
    with open(tmp_path / "out" / "photometry.csv") as f:
        reader = csv.DictReader(f)
        phot = list(reader)
    assert reader.fieldnames[-4:] == ["f_f115w", "e_f115w", "f_f444w", "e_f444w"]
    assert phot[0]["object_id"] == "1" and phot[0]["f_f444w"] == "2.0"
    with open(tmp_path / "out" / "lines.csv") as f:
        reader = csv.DictReader(f)
        lines = list(reader)
    assert lines[0]["spectrum_name"] == "ember_uds_p4_prism_clear_100"
    assert lines[0]["fit_object_name"] == "CAMPFIRE-J0001+0001"
    assert lines[0]["f_Halpha"] == "3e-18"
