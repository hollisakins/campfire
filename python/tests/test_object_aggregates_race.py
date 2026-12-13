"""Two-session check that concurrent member writes of one object leave its
object_program_aggregates rows right (Codex finding on #821).

The statement triggers on targets and spectra rebuild an object's per-program
rows from its members (refresh_object_program_aggregates). Two transactions
that change different members of the same object could both compute the rows
before either committed; the row conflict on object_program_aggregates
serialized only the writes, so the second writer stored values computed
without the first one's change. The refresh now takes a transaction-level
advisory lock per bucket of object ids before it reads the members, so the
second refresh waits and computes after the first has committed. A spectrum
write and the assignment of its target to an object (from another object or
from none) meet on a lock per target (lock_object_aggregate_targets), taken
before the spectra trigger reads the target's object: whichever is second
waits for the other and then sees its write.

Skips when no local Supabase Postgres is reachable (see ``_localdb.py``).
"""
from __future__ import annotations

import uuid

import pytest

from ._localdb import requires_local_db, run_sql
from .test_is_public_race import Session, _scalar, _wait_until_blocked

SUFFIX = uuid.uuid4().hex[:8]
PROGRAM = "zzz_oar_" + SUFFIX
OBS = "oar_obs_" + SUFFIX
FIELD = "zzz_oar_field"
OBJ_X = "TEST-OAR-X-" + SUFFIX
OBJ_Y = "TEST-OAR-Y-" + SUFFIX
T1 = "test-oar-1-" + SUFFIX
T2 = "test-oar-2-" + SUFFIX
T3 = "test-oar-3-" + SUFFIX
FITS1 = f"/tmp/oar1_{SUFFIX}.fits"
FITS2 = f"/tmp/oar2_{SUFFIX}.fits"
FITS3 = f"/tmp/oar3_{SUFFIX}.fits"


@pytest.fixture
def fixtures():
    # object X holds targets T1 (S/N 10) and T2 (S/N 5), one program and
    # observation, so both spectra land in the same per-program row
    r = run_sql(
        f"""
        INSERT INTO programs (program_slug, program_name, is_public) VALUES ('{PROGRAM}', 'Aggregate race', true);
        INSERT INTO observations (observation, program_slug, jwst_program_id, field)
          VALUES ('{OBS}', '{PROGRAM}', 9985, '{FIELD}');
        INSERT INTO objects (object_name, field, ra, dec, programs, observations, has_published_spectrum)
          VALUES ('{OBJ_X}', '{FIELD}', 157.0, 2.0, '{{{PROGRAM}}}', '{{{OBS}}}', true),
                 ('{OBJ_Y}', '{FIELD}', 157.1, 2.0, '{{{PROGRAM}}}', '{{{OBS}}}', true);
        INSERT INTO targets (target_name, field, ra, dec, program_slug, observation, object_id)
          SELECT v.n, '{FIELD}', 157.0, 2.0, '{PROGRAM}', '{OBS}', o.object_id
          FROM (VALUES ('{T1}'), ('{T2}')) AS v(n), objects o WHERE o.object_name = '{OBJ_X}';
        -- T3 has no object yet (a deployed target before reconciliation)
        INSERT INTO targets (target_name, field, ra, dec, program_slug, observation)
          VALUES ('{T3}', '{FIELD}', 157.1, 2.0, '{PROGRAM}', '{OBS}');
        INSERT INTO spectra (target_name, grating, fits_path, signal_to_noise, exposure_time, deploy_status)
          VALUES ('{T1}', 'PRISM', '{FITS1}', 10.0, 1000.0, 'published'),
                 ('{T2}', 'PRISM', '{FITS2}', 5.0, 1000.0, 'published'),
                 ('{T3}', 'PRISM', '{FITS3}', 3.0, 1000.0, 'published');
        """
    )
    assert r.returncode == 0, r.stdout + r.stderr
    try:
        yield
    finally:
        run_sql(
            f"""
            DELETE FROM spectra WHERE fits_path IN ('{FITS1}', '{FITS2}', '{FITS3}');
            DELETE FROM targets WHERE target_name IN ('{T1}', '{T2}', '{T3}');
            DELETE FROM objects WHERE object_name IN ('{OBJ_X}', '{OBJ_Y}');
            DELETE FROM observations WHERE observation = '{OBS}';
            DELETE FROM programs WHERE program_slug = '{PROGRAM}';
            """
        )


def _max_snr(object_name: str) -> str:
    """The all-status per-program row's max_snr of an object ('' when it has none)."""
    return _scalar(
        "\\t on\n"
        "SELECT COALESCE(max(a.max_snr)::text, '') FROM object_program_aggregates a "
        f"JOIN objects o ON o.object_id = a.object_id WHERE o.object_name = '{object_name}' "
        f"AND a.include_unpublished AND a.program_slug = '{PROGRAM}';"
    )


def _set_snr(fits: str, snr: float) -> str:
    return f"UPDATE spectra SET signal_to_noise = {snr} WHERE fits_path = '{fits}';"


@requires_local_db
def test_concurrent_member_updates_of_one_object(fixtures):
    """A lowers T1's S/N (the maximum) to 1, uncommitted. B raises T2's to 7:
    its refresh must wait for A and compute max(1, 7) = 7. Without the lock B
    computed max(10, 7) = 10 before A committed and stored it after."""
    assert _max_snr(OBJ_X) == "10"
    a, b = Session("oar_a"), Session("oar_b")
    try:
        a.send_and_wait("BEGIN;", "A_BEGUN")
        a.send_and_wait(_set_snr(FITS1, 1.0), "A_UPDATED")
        b.send("BEGIN;")
        b.send(_set_snr(FITS2, 7.0))
        b.send("\\echo B_UPDATED")
        _wait_until_blocked("race_oar_b")
        a.send_and_wait("COMMIT;", "A_COMMITTED")
        b.wait_for("B_UPDATED", timeout=20)
        b.send_and_wait("COMMIT;", "B_COMMITTED")
        assert _max_snr(OBJ_X) == "7", "the second refresh stored a maximum computed before the first committed"
    finally:
        a.close(); b.close()


@requires_local_db
def test_spectrum_update_while_its_target_moves(fixtures):
    """A moves T2 from X to Y, uncommitted. B raises T2's S/N to 50: its
    trigger reads T2 under X, waits for A's lock on X, and must then find T2
    under Y and refresh Y too. Without that Y keeps the 5 A computed."""
    a, b = Session("oar_a"), Session("oar_b")
    try:
        a.send_and_wait("BEGIN;", "A_BEGUN")
        a.send_and_wait(
            f"UPDATE targets SET object_id = (SELECT object_id FROM objects WHERE object_name = '{OBJ_Y}') "
            f"WHERE target_name = '{T2}';", "A_MOVED")
        b.send("BEGIN;")
        b.send(_set_snr(FITS2, 50.0))
        b.send("\\echo B_UPDATED")
        _wait_until_blocked("race_oar_b")
        a.send_and_wait("COMMIT;", "A_COMMITTED")
        b.wait_for("B_UPDATED", timeout=20)
        b.send_and_wait("COMMIT;", "B_COMMITTED")
        assert _max_snr(OBJ_X) == "10", "X kept the moved target's spectrum"
        assert _max_snr(OBJ_Y) == "50", "Y missed a spectrum change made while its target moved"
    finally:
        a.close(); b.close()


@requires_local_db
def test_spectrum_update_while_its_target_gets_an_object(fixtures):
    """A gives T3 (no object) the object Y, uncommitted. B raises T3's S/N to
    40: its trigger must wait for A and then refresh Y. Without that B read
    T3 with no object, took no lock and refreshed nothing, and Y kept the 3
    A computed (finding 13 of the AG review of the #821 stack)."""
    a, b = Session("oar_a"), Session("oar_b")
    try:
        a.send_and_wait("BEGIN;", "A_BEGUN")
        a.send_and_wait(
            f"UPDATE targets SET object_id = (SELECT object_id FROM objects WHERE object_name = '{OBJ_Y}') "
            f"WHERE target_name = '{T3}';", "A_ASSIGNED")
        b.send("BEGIN;")
        b.send(_set_snr(FITS3, 40.0))
        b.send("\\echo B_UPDATED")
        _wait_until_blocked("race_oar_b")
        a.send_and_wait("COMMIT;", "A_COMMITTED")
        b.wait_for("B_UPDATED", timeout=20)
        b.send_and_wait("COMMIT;", "B_COMMITTED")
        assert _max_snr(OBJ_Y) == "40", "Y missed a spectrum change made while its target was given the object"
    finally:
        a.close(); b.close()
