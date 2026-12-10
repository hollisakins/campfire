"""Tests for the object/spectra LocalStore."""

import pytest

from campfire.db.store import LocalStore, SchemaMismatchError, SCHEMA_VERSION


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
            "id": 1,
            "object_id": "CAMPFIRE-J0001+0001",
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
            "observations": ["ember_uds_p4"],
            "member_target_ids": ["ember_uds_p4_100"],
            "max_snr": 15.5,
            "max_exposure_time": 3600.0,
            "has_photometry": False,
            "is_active": True,
            "lists": ["lrd"],
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
        },
        {
            "id": 2,
            "object_id": "CAMPFIRE-J0002+0002",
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
            "observations": ["ember_cosmos_p1"],
            "member_target_ids": ["ember_cosmos_p1_200"],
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
    return [
        {
            "id": 10,
            "spectrum_id": "ember_uds_p4_prism_clear_100",
            "target_id": "ember_uds_p4_100",
            "object_id": "CAMPFIRE-J0001+0001",
            "grating": "PRISM",
            "fits_path": "ember_uds_p4/ember_uds_p4_PRISM_CLEAR_100_spec.fits",
            "file_hash": "sha256:aaa",
            "file_size": 1024,
            "signal_to_noise": 15.5,
            "exposure_time": 3600.0,
            "cfpipe_version": "v1.0",
            "crds_context": "jwst_1210.pmap",
            "jwst_version": "1.14.0",
            "date_obs": "2024-01-01",
            "reduced_at": "2026-06-01T00:00:00+00:00",
            "redshift_auto": 2.54,
            "dq_flags": 0,
            "program_slug": "ember-uds",
            "observation": "ember_uds_p4",
            "field": "uds",
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
        },
        {
            "id": 11,
            "spectrum_id": "ember_uds_p4_g395m_f290lp_100",
            "target_id": "ember_uds_p4_100",
            "object_id": "CAMPFIRE-J0001+0001",
            "grating": "G395M",
            "fits_path": "ember_uds_p4/ember_uds_p4_G395M_F290LP_100_spec.fits",
            "file_hash": "sha256:bbb",
            "file_size": 2048,
            "signal_to_noise": 8.2,
            "exposure_time": 7200.0,
            "cfpipe_version": "v1.0",
            "crds_context": "jwst_1322.pmap",
            "jwst_version": "1.14.0",
            "date_obs": "2024-01-02",
            "reduced_at": "2026-06-10T00:00:00+00:00",
            "redshift_auto": 2.54,
            "dq_flags": 0,
            "program_slug": "ember-uds",
            "observation": "ember_uds_p4",
            "field": "uds",
            "updated_at": "2026-01-01T00:00:00Z",
        },
        {
            "id": 20,
            "spectrum_id": "ember_cosmos_p1_prism_clear_200",
            "target_id": "ember_cosmos_p1_200",
            "object_id": "CAMPFIRE-J0002+0002",
            "grating": "PRISM",
            "fits_path": "ember_cosmos_p1/ember_cosmos_p1_PRISM_CLEAR_200_spec.fits",
            "file_hash": "sha256:ccc",
            "file_size": 512,
            "signal_to_noise": 5.0,
            "dq_flags": 2,
            "program_slug": "ember-cosmos",
            "observation": "ember_cosmos_p1",
            "field": "cosmos",
            "updated_at": "2026-01-01T00:00:00Z",
        },
    ]


@pytest.fixture
def sample_storage_objects():
    """Mirror rows for the three sample finals (the file/availability layer)."""
    def _row(key, h, size, spectrum_id, obs, field):
        return {
            "storage_key": key, "id": None, "backend": "r2", "bucket": "data",
            "content_hash": h, "size_bytes": size, "content_type": "application/fits",
            "product_type": "nirspec_spec", "instrument": "nirspec", "status": "active",
            "observation": obs, "field": field, "spectrum_id": spectrum_id,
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


class TestSchema:
    def test_schema_version(self, store):
        assert store._get_schema_version() == SCHEMA_VERSION

    def test_schema_mismatch_raises(self, tmp_path):
        db_path = tmp_path / "meta" / "campfire.db"
        s = LocalStore(db_path)
        s._conn.execute(
            "INSERT OR REPLACE INTO _meta (key, value) VALUES ('schema_version', '1')"
        )
        s._conn.commit()
        s.close()

        with pytest.raises(SchemaMismatchError):
            LocalStore(db_path)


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
        assert obj["object_id"] == "CAMPFIRE-J0001+0001"
        assert obj["redshift_quality"] == 3
        assert len(obj["spectra"]) == 2

    def test_upsert_renamed_object_id(self, store, sample_objects):
        """Server reconcile can rewrite object_id while keeping the same id —
        e.g. sub-arcsec ra/dec shifts changing the IAU name's last digit.
        The upsert must overwrite the stale row, not raise UNIQUE failures."""
        store.upsert_objects(sample_objects)
        renamed = dict(sample_objects[0])
        renamed["object_id"] = "CAMPFIRE-J0001+0002"  # same id=1, new name
        store.upsert_objects([renamed])
        rows = store.query_objects()
        assert len(rows) == 2
        ids = {r["object_id"] for r in rows}
        assert "CAMPFIRE-J0001+0001" not in ids
        assert "CAMPFIRE-J0001+0002" in ids


class TestQueryObjects:
    def test_query_all(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        results = store.query_objects()
        assert len(results) == 2

    def test_field_filter(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        results = store.query_objects(fields=["uds"])
        assert len(results) == 1
        assert results[0]["object_id"] == "CAMPFIRE-J0001+0001"

    def test_program_filter(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        results = store.query_objects(programs=["ember-uds"])
        assert len(results) == 1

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

    def test_list_fields_deserialized(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        obj = store.query_objects(fields=["uds"])[0]
        assert obj["programs"] == ["ember-uds"]
        assert "ember_uds_p4" in obj["observations"]

    def test_dq_flags_filter(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        from campfire.flags import DQFlags
        from campfire.flags import parse_flag_input
        q = parse_flag_input(~DQFlags.CONTAMINATION, DQFlags)
        results = store.query_objects(dq_flags={
            "include_any": q.include_any,
            "include_all": q.include_all,
            "exclude": q.exclude,
        })
        object_ids = {o["object_id"] for o in results}
        assert "CAMPFIRE-J0002+0002" not in object_ids


class TestTagFilters:
    def test_tag_filter(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        results = store.query_objects(tags=["lrd"])
        assert len(results) == 1
        assert results[0]["object_id"] == "CAMPFIRE-J0001+0001"

        results = store.query_objects(tags=["blagn"])
        assert len(results) == 1
        assert results[0]["object_id"] == "CAMPFIRE-J0002+0002"

    def test_tag_union(self, store, sample_objects):
        store.upsert_objects(sample_objects)
        results = store.query_objects(tags=["blagn", "lae"])
        assert len(results) == 1
        assert results[0]["object_id"] == "CAMPFIRE-J0002+0002"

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


class TestQuerySpectra:
    def test_query_all(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        rows = store.query_spectra()
        assert len(rows) == 3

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

    def test_dq_flags_exclude(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        rows = store.query_spectra(dq_flags={"exclude": 2})
        assert all(r["dq_flags"] & 2 == 0 for r in rows)

    def test_redshift_filter_through_object(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        rows = store.query_spectra(redshift_range=(2.0, 3.0))
        assert all(r["object_id"] == "CAMPFIRE-J0001+0001" for r in rows)

    def test_get_spectrum(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        row = store.get_spectrum("ember_uds_p4_prism_clear_100")
        assert row is not None
        assert row["grating"] == "PRISM"

    def test_science_hash_persists_and_updates(self, store, sample_objects, sample_spectra):
        """P0b: the science_hash the /sync/spectra stream returns is written
        on insert, overwritten on conflict, and visible on every read path."""
        h1 = "sha256:" + "ab" * 32
        h2 = "sha256:" + "cd" * 32
        store.upsert_objects(sample_objects)
        first = dict(sample_spectra[0], science_hash=h1)
        store.upsert_spectra([first] + sample_spectra[1:])
        assert store.get_spectrum("ember_uds_p4_prism_clear_100")["science_hash"] == h1
        rows = {r["spectrum_id"]: r for r in store.query_spectra()}
        assert rows["ember_uds_p4_prism_clear_100"]["science_hash"] == h1
        assert rows[sample_spectra[1]["spectrum_id"]]["science_hash"] is None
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
        assert row["jwst_version"] == "1.14.0"
        assert row["date_obs"] == "2024-01-01"
        assert row["reduced_at"] == "2026-06-01T00:00:00+00:00"
        # the collapsed column must be gone entirely
        assert "reduction_version" not in row

    def test_crds_context_filter(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        rows = store.query_spectra(crds_context=["jwst_1322.pmap"])
        assert len(rows) == 1
        assert rows[0]["spectrum_id"] == "ember_uds_p4_g395m_f290lp_100"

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
        assert stale[0]["spectrum_id"] == "ember_uds_p4_prism_clear_100"

    def test_get_pending_objects(self, store, sample_storage_objects):
        store.upsert_storage_objects(sample_storage_objects)
        pending = store.get_pending_objects()
        total = sum(len(v) for v in pending.values())
        assert total == 3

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
            "observation": None, "field": "cosmos", "spectrum_id": None,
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
            "field": "egs", "spectrum_id": None, "exposure_ref": "jw_00001_nrs1_9",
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
        store._conn.execute(
            "UPDATE objects SET _synced_at = '2026-01-01T00:00:00Z' WHERE object_id = 'CAMPFIRE-J0002+0002'"
        )
        store._conn.commit()
        purged = store.purge_stale_objects("2026-01-02T00:00:00Z")
        assert purged >= 1

    def test_purge_stale_spectra(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        store._conn.execute(
            "UPDATE spectra SET _synced_at = '2026-01-01T00:00:00Z' WHERE spectrum_id = 'ember_cosmos_p1_prism_clear_200'"
        )
        store._conn.commit()
        result = store.purge_stale_spectra("2026-01-02T00:00:00Z")
        assert result["purged_spectra"] >= 1


class TestObservationQueries:
    def test_get_synced_observations(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        obs = store.get_synced_observations()
        assert "ember_uds_p4" in obs
        assert "ember_cosmos_p1" in obs

    def test_get_observation_summary(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        summary = store.get_observation_summary()
        assert len(summary) >= 1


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
            "SELECT COUNT(*) FROM object_list_memberships WHERE object_id = ?",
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
                     product_type="nirspec_spectrum_exposure", spectrum_id=None,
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
            {"id": 1, "object_id": "CAMPFIRE-J0001+0001", "field": "uds",
             "photometry": {"bands": {}}, "updated_at": "2026-01-01T00:00:00Z"},
            {"id": 2, "object_id": "CAMPFIRE-J0002+0002", "field": "cosmos",
             "photometry": {"bands": {}}, "updated_at": "2026-01-01T00:00:00Z"},
        ])
        assert store.delete_objects_by_ids([1]) == 1
        left = store._conn.execute("SELECT object_id FROM catalog_matches").fetchall()
        assert [r["object_id"] for r in left] == ["CAMPFIRE-J0002+0002"]

    def test_delete_spectra_by_ids_drops_line_fits(self, store, sample_objects, sample_spectra):
        store.upsert_objects(sample_objects)
        store.upsert_spectra(sample_spectra)
        store.upsert_line_fits([
            {"spectrum_id": 10, "spectrum_name": "ember_uds_p4_prism_clear_100",
             "lines": {}, "updated_at": "2026-01-01T00:00:00Z"},
            {"spectrum_id": 11, "spectrum_name": "other", "lines": {},
             "updated_at": "2026-01-01T00:00:00Z"},
        ])
        assert store.delete_spectra_by_ids([10]) == 1
        left = store._conn.execute("SELECT spectrum_id FROM line_fits").fetchall()
        assert [r["spectrum_id"] for r in left] == [11]

    def test_storage_sync_cursor_ignores_mirror_writes(self, store, sample_storage_objects):
        # No walk recorded yet: the next storage walk is a full one.
        assert store.get_storage_sync_cursor() is None
        store.set_storage_sync_cursor("2026-01-01T00:00:00Z")
        # Rows written by other mirror writers (deploy, on-demand intermediate
        # pulls) never move the walk's cursor.
        inter = dict(sample_storage_objects[0],
                     storage_key="products/nirspec/ember_uds_p4/jw01_nrs1_100.fits",
                     product_type="nirspec_spectrum_exposure", spectrum_id=None,
                     exposure_ref="jw01_nrs1_100", updated_at="2026-06-01T00:00:00Z")
        store.upsert_storage_objects(sample_storage_objects + [inter])
        assert store.get_storage_sync_cursor() == "2026-01-01T00:00:00Z"
        store.set_storage_sync_cursor(None)
        assert store.get_storage_sync_cursor() is None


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
