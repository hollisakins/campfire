"""Two-session check that a line fit's stored staleness serializes with an
inspection of its object (Catalog Read Model phase 2a; Codex finding on #652).

line_fits.stale_redshift is computed by a BEFORE trigger from the
object's redshift / quality / version, and recomputed by a statement trigger
when the object is inspected. In isolation the two can interleave: a fit
inserted while the object is being inspected computes "fresh" from the old
redshift, the inspection's recompute cannot see the uncommitted fit, and the
fit commits fresh for good. The trigger therefore reads the object FOR SHARE,
which conflicts with the row lock the inspection's UPDATE holds, so one side
waits for the other. This drives both orderings through two psql sessions and
asserts the second waits and the committed flag is stale.

Skips when no local Supabase Postgres is reachable (see ``_localdb.py``).
"""
from __future__ import annotations

import uuid

import pytest

from ._localdb import requires_local_db, run_sql
from .test_is_public_race import Session, _scalar, _wait_until_blocked

SUFFIX = uuid.uuid4().hex[:8]
PROGRAM = "zzz_lfr_" + SUFFIX
OBS = "lfr_obs_" + SUFFIX
OBJECT = "TEST-LFR-" + SUFFIX
OBJECT2 = "TEST-LFR2-" + SUFFIX
TARGET = "test-lfr-" + SUFFIX
TARGET2 = "test-lfr2-" + SUFFIX   # a second target of OBJECT, the destination of the spectrum move
FITS = f"/tmp/lfr_{SUFFIX}.fits"


@pytest.fixture
def fixtures():
    r = run_sql(
        f"""
        INSERT INTO programs (program_slug, program_name, is_public) VALUES ('{PROGRAM}', 'Stale race', true);
        INSERT INTO observations (observation, program_slug, jwst_program_id, field) VALUES ('{OBS}', '{PROGRAM}', 9987, 'zzz_lfr_field');
        INSERT INTO objects (object_name, field, ra, dec, programs, observations, has_published_spectrum, redshift_inspected, redshift_quality)
          VALUES ('{OBJECT}', 'zzz_lfr_field', 155.0, 2.0, '{{{PROGRAM}}}', '{{{OBS}}}', true, 5.0, 3),
                 ('{OBJECT2}', 'zzz_lfr_field', 155.01, 2.0, '{{{PROGRAM}}}', '{{{OBS}}}', true, 2.0, 3);
        INSERT INTO targets (target_name, field, ra, dec, program_slug, observation, object_id)
          VALUES ('{TARGET}', 'zzz_lfr_field', 155.0, 2.0, '{PROGRAM}', '{OBS}', (SELECT object_id FROM objects WHERE object_name = '{OBJECT}')),
                 ('{TARGET2}', 'zzz_lfr_field', 155.0, 2.001, '{PROGRAM}', '{OBS}', (SELECT object_id FROM objects WHERE object_name = '{OBJECT}'));
        INSERT INTO spectra (target_name, grating, fits_path, signal_to_noise, exposure_time, deploy_status)
          VALUES ('{TARGET}', 'PRISM', '{FITS}', 10.0, 1000.0, 'published');
        """
    )
    assert r.returncode == 0, r.stdout + r.stderr
    try:
        yield
    finally:
        run_sql(
            f"""
            DELETE FROM line_fits WHERE spectrum_id IN (SELECT spectrum_id FROM spectra WHERE fits_path = '{FITS}');
            DELETE FROM spectra WHERE fits_path = '{FITS}';
            DELETE FROM targets WHERE target_name IN ('{TARGET}', '{TARGET2}');
            DELETE FROM objects WHERE object_name IN ('{OBJECT}', '{OBJECT2}');
            DELETE FROM observations WHERE observation = '{OBS}';
            DELETE FROM programs WHERE program_slug = '{PROGRAM}';
            """
        )


def _insert_fit_sql() -> str:
    # a fit at the object's CURRENT redshift and version: fresh if nothing moves
    # written as the deploy writes it: the writer RPC, fit row + lines rows
    return (
        "SELECT public.line_fits_upsert(jsonb_build_array(jsonb_build_object("
        f"'spectrum_id', s.spectrum_id, 'grating', 'PRISM', 'program_slug', '{PROGRAM}', 'observation', '{OBS}', "
        f"'z_used', 5.0, 'z_source', 'inspected', 'z_quality', 3, 'fit_object_name', '{OBJECT}', 'object_version', o.version, "
        "'n_lines', 1, 'n_detected', 1, 'fit_version', 'test', "
        "'lines', jsonb_build_object('CIII1908', jsonb_build_object('component','doublet','wave_rest',1907.7,'flux',1e-18,'flux_err',1e-19,'snr',10.0))))) "
        f"FROM spectra s, objects o WHERE s.fits_path = '{FITS}' AND o.object_name = '{OBJECT}';"
    )


def _flag() -> str:
    return _scalar(f"\\t on\nSELECT f.stale_redshift FROM line_fits f JOIN spectra s ON s.spectrum_id = f.spectrum_id WHERE s.fits_path = '{FITS}';")


@requires_local_db
def test_fit_insert_then_inspection_serializes(fixtures):
    """A inserts the fit (fresh, uncommitted, FOR SHARE on the object). B inspects the
    object -> must wait. After A commits, B's recompute sees the fit: stale."""
    a, b = Session("a"), Session("b")
    try:
        a.send_and_wait("BEGIN;", "A_BEGUN")
        a.send_and_wait(_insert_fit_sql(), "A_INSERTED")
        b.send(f"UPDATE objects SET redshift_inspected = 5.1 WHERE object_name = '{OBJECT}';")
        b.send("\\echo B_DONE")
        _wait_until_blocked("race_b")
        a.send_and_wait("COMMIT;", "A_COMMITTED")
        b.wait_for("B_DONE", timeout=20)
        assert _flag() == "t", "fit inserted during an inspection committed fresh"
    finally:
        a.close(); b.close()


@requires_local_db
def test_inspection_then_fit_insert_serializes(fixtures):
    """B inspects (uncommitted, holds the objects row). A inserts the fit -> its
    FOR SHARE must wait. After B commits, A computes from the new redshift: stale."""
    a, b = Session("a"), Session("b")
    try:
        b.send_and_wait("BEGIN;", "B_BEGUN")
        b.send_and_wait(f"UPDATE objects SET redshift_inspected = 5.1 WHERE object_name = '{OBJECT}';", "B_UPDATED")
        a.send("BEGIN;")
        a.send(_insert_fit_sql())
        a.send("\\echo A_INSERTED")
        _wait_until_blocked("race_a")
        b.send_and_wait("COMMIT;", "B_COMMITTED")
        a.wait_for("A_INSERTED", timeout=20)
        a.send_and_wait("COMMIT;", "A_COMMITTED")
        assert _flag() == "t", "fit inserted after an inspection began committed fresh"
    finally:
        a.close(); b.close()


def _line_object() -> str:
    return _scalar(
        "\\t on\n"
        f"SELECT o.object_name FROM lines l JOIN spectra s ON s.spectrum_id = l.spectrum_id "
        f"JOIN objects o ON o.object_id = l.object_id WHERE s.fits_path = '{FITS}' LIMIT 1;"
    )


@requires_local_db
def test_fit_insert_then_target_regroup_serializes(fixtures):
    """A inserts the fit and its lines (object link = OBJECT, uncommitted, FOR SHARE on
    the target). B regroups the target to OBJECT2 -> must wait. After A commits, B's
    relink sees the lines: they point at OBJECT2."""
    a, b = Session("a"), Session("b")
    try:
        a.send_and_wait("BEGIN;", "A_BEGUN")
        a.send_and_wait(_insert_fit_sql(), "A_INSERTED")
        b.send(f"UPDATE targets SET object_id = (SELECT object_id FROM objects WHERE object_name = '{OBJECT2}') WHERE target_name = '{TARGET}';")
        b.send("\\echo B_DONE")
        _wait_until_blocked("race_b")
        a.send_and_wait("COMMIT;", "A_COMMITTED")
        b.wait_for("B_DONE", timeout=20)
        assert _line_object() == OBJECT2, "lines written during a target regroup kept the old object"
    finally:
        a.close(); b.close()


@requires_local_db
def test_target_regroup_then_fit_insert_serializes(fixtures):
    """B regroups the target (uncommitted, holds the targets row). A inserts the fit ->
    its FOR SHARE on the target must wait. After B commits, A links to OBJECT2."""
    a, b = Session("a"), Session("b")
    try:
        b.send_and_wait("BEGIN;", "B_BEGUN")
        b.send_and_wait(f"UPDATE targets SET object_id = (SELECT object_id FROM objects WHERE object_name = '{OBJECT2}') WHERE target_name = '{TARGET}';", "B_UPDATED")
        a.send("BEGIN;")
        a.send(_insert_fit_sql())
        a.send("\\echo A_INSERTED")
        _wait_until_blocked("race_a")
        b.send_and_wait("COMMIT;", "B_COMMITTED")
        a.wait_for("A_INSERTED", timeout=20)
        a.send_and_wait("COMMIT;", "A_COMMITTED")
        assert _line_object() == OBJECT2, "lines written after a target regroup began kept the old object"
    finally:
        a.close(); b.close()


@requires_local_db
def test_spectrum_move_then_destination_regroup_serializes(fixtures):
    """Fit committed on TARGET (object OBJECT). A moves the spectrum to TARGET2, also of
    OBJECT (uncommitted; the relink holds FOR SHARE on TARGET2). B regroups TARGET2 to
    OBJECT2 -> must wait. After A commits, B's relink sees the moved spectrum: OBJECT2."""
    r = run_sql(_insert_fit_sql())
    assert r.returncode == 0, r.stdout + r.stderr
    assert _line_object() == OBJECT
    a, b = Session("a"), Session("b")
    try:
        a.send_and_wait("BEGIN;", "A_BEGUN")
        a.send_and_wait(f"UPDATE spectra SET target_name = '{TARGET2}' WHERE fits_path = '{FITS}';", "A_MOVED")
        b.send(f"UPDATE targets SET object_id = (SELECT object_id FROM objects WHERE object_name = '{OBJECT2}') WHERE target_name = '{TARGET2}';")
        b.send("\\echo B_DONE")
        _wait_until_blocked("race_b")
        a.send_and_wait("COMMIT;", "A_COMMITTED")
        b.wait_for("B_DONE", timeout=20)
        assert _line_object() == OBJECT2, "lines of a spectrum moved during a regroup of its destination kept the old object"
    finally:
        a.close(); b.close()
