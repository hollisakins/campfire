"""Several processes on one local index, as on a network drive two hosts share (#575).

SQLite's ``nolock=1`` stands in for the drive: no process sees another's SQLite
locks, so only ``campfire.db.lock`` keeps their writes apart.
"""
import os
import sqlite3
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import campfire.db.lock as lock
import campfire.db.store as store_mod
from campfire.db.store import LocalStore, rebuild_store
from campfire.exceptions import IndexBusy


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "meta" / "campfire.db"
    LocalStore(path).close()
    return path


def _files(db):
    """The files beside the index, without SQLite's journal when it is spent."""
    journal = Path(f"{db}-journal")
    spent = journal.exists() and not any(journal.read_bytes()[:8])
    return sorted(p.name for p in db.parent.iterdir() if not (spent and p == journal))


def _python(code, *args, **kw):
    return subprocess.Popen([sys.executable, "-c", textwrap.dedent(code), *map(str, args)], text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kw)


NOLOCK = """
    import sqlite3, sys
    import campfire.db.store as m
    connect = sqlite3.connect
    m.sqlite3.connect = lambda db, **kw: connect(db + "&nolock=1", **kw)
    path, me, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
    store = m.LocalStore(m.Path(path))
"""


def test_hosts_that_do_not_see_each_others_locks_do_not_corrupt_the_index(db):
    writers = [_python(NOLOCK + """
    for k in range(n):
        store.upsert_storage_objects([{"storage_key": f"{me}/{k}/{i}", "product_type": "nirspec_spec",
                                       "content_hash": "x" * 200} for i in range(40)])
        store.set_meta(me, str(k))
    """, db, who, 25) for who in ("n21", "n31", "n32")]
    reader = _python(NOLOCK + """
    for k in range(n):
        try:
            store.get_object_summary()
        except sqlite3.DatabaseError:
            pass      # a read may catch another host in the middle of a commit
    """, db, "n33", 200)
    for p in (*writers, reader):
        out, _ = p.communicate(timeout=60)
        assert p.returncode == 0, out
    with LocalStore(db) as s:
        assert [r[0] for r in s._conn.execute("PRAGMA integrity_check")] == ["ok"]
        assert s._conn.execute("SELECT count(*) FROM storage_objects").fetchone()[0] == 3 * 25 * 40
        assert [s.get_meta(w) for w in ("n21", "n31", "n32")] == ["24"] * 3
    assert _files(db) == ["campfire.db"]


def test_a_store_that_only_reads_cannot_write(db):
    with LocalStore(db) as s:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            s._conn.execute("DELETE FROM _meta")
        s.set_meta("k", "v")
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            s._conn.execute("DELETE FROM _meta")
        assert s.get_meta("k") == "v"


def test_writing_is_one_transaction(db):
    with LocalStore(db) as s, LocalStore(db) as other:
        with s.writing():
            s.set_meta("a", "1")
            s.set_meta("b", "2")
            assert s.get_meta("a") == "1" and other.get_meta("a") is None
        assert (other.get_meta("a"), other.get_meta("b")) == ("1", "2")
        with pytest.raises(RuntimeError):
            with s.writing():
                s.set_meta("a", "3")
                raise RuntimeError
        assert s.get_meta("a") == "1"
        assert _files(db) == ["campfire.db"]


def test_a_reader_sees_what_another_process_wrote_since_it_opened(db):
    with LocalStore(db) as s, LocalStore(db) as other:
        assert s.get_meta("k") is None
        other.set_meta("k", "v")
        assert s.get_meta("k") == "v"


def test_an_index_replaced_by_another_process_is_opened_again(db):
    with LocalStore(db) as s:
        s.set_meta("k", "old")
        rebuild_store(db)
        s.set_meta("k", "new")
        assert s.get_meta("k") == "new"
        with LocalStore(db) as other:
            assert other.get_meta("k") == "new"


def test_a_large_write_does_not_leave_a_large_journal(db):
    with LocalStore(db) as s:
        rows = [{"storage_key": str(i), "content_hash": "x" * 500} for i in range(8000)]
        s.upsert_storage_objects(rows)
        s.upsert_storage_objects(rows)              # overwritten: the old pages go to the journal
    assert Path(f"{db}-journal").stat().st_size <= 1_000_000 < db.stat().st_size


def test_an_index_in_wal_mode_is_converted(db):
    old = sqlite3.connect(db)
    old.execute("PRAGMA journal_mode=WAL")
    old.execute("INSERT INTO _meta VALUES ('from', 'an older client')")
    old.commit()
    assert db.read_bytes()[18:20] == b"\x02\x02"
    with LocalStore(db) as s:                       # still open there: read and written as it is
        assert s.get_meta("from") == "an older client"
        s.set_meta("k", "v")
    assert db.read_bytes()[18:20] == b"\x02\x02"
    old.close()
    with LocalStore(db) as s:
        assert (s.get_meta("from"), s.get_meta("k")) == ("an older client", "v")
    assert db.read_bytes()[18:20] == b"\x01\x01"
    assert _files(db) == ["campfire.db"]


def test_an_index_whose_writer_was_killed_is_repaired_when_opened(db, monkeypatch):
    p = _python("""
    import os, sys
    from campfire.db.store import LocalStore, Path
    s = LocalStore(Path(sys.argv[1]))
    s.set_meta("k", "before")
    with s.writing():
        s._conn.execute("PRAGMA cache_size=2")      # so that the file itself is written before the commit
        s.set_meta("k", "after")
        s.upsert_storage_objects([{"storage_key": str(i), "content_hash": "x" * 500} for i in range(2000)])
        os._exit(9)
    """, db)
    assert p.wait(timeout=30) == 9
    assert _files(db) == ["campfire.db", "campfire.db-journal", "campfire.db.lock"]
    monkeypatch.setattr(lock, "STALE_S", -1.0)      # as if two minutes had passed
    with LocalStore(db) as s:
        assert s.get_meta("k") == "before"
        assert s._conn.execute("SELECT count(*) FROM storage_objects").fetchone()[0] == 0
    assert _files(db) == ["campfire.db"]


def test_an_index_caught_in_the_middle_of_a_commit_is_opened_under_the_lock(db, monkeypatch):
    """What a drive that does not pass locks on can show: the journal of a live transaction."""
    seen = []
    has_meta = LocalStore._has_meta

    def torn(self):
        seen.append(Path(f"{db}.lock").exists())
        if len(seen) == 1:
            raise sqlite3.OperationalError("attempt to write a readonly database")
        return has_meta(self)
    monkeypatch.setattr(LocalStore, "_has_meta", torn)
    with LocalStore(db) as s:
        assert s._get_schema_version() == store_mod.SCHEMA_VERSION
    assert seen == [False, True]


def test_a_file_that_is_not_a_database_is_left_alone(db):
    db.write_bytes(b"x" * 8192)
    with pytest.raises(sqlite3.DatabaseError, match="not a database"):
        LocalStore(db)
    assert db.read_bytes() == b"x" * 8192


def test_a_tree_this_user_cannot_write_to_is_read(db, monkeypatch):
    def refuse(path, me):
        raise PermissionError(path)
    monkeypatch.setattr(lock, "_create", refuse)
    con = sqlite3.connect(db)
    con.execute("PRAGMA journal_mode=WAL")
    con.close()
    with LocalStore(db) as s:
        assert s._get_schema_version() == store_mod.SCHEMA_VERSION
        with pytest.raises(PermissionError):
            s.set_meta("k", "v")
        assert s.get_meta("k") is None


# --- the lock ------------------------------------------------------------------------

@pytest.fixture
def held(db):
    """The index at `db`, locked by a process of another host."""
    path = Path(f"{db}.lock")
    path.write_text("pid 123 on n31\nabc\n")
    return path


def test_a_writer_waits_then_says_who_has_the_index(db, held, monkeypatch, caplog):
    clock = [0.0]
    monkeypatch.setattr(lock, "time", SimpleNamespace(
        time=time.time, monotonic=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + 1)))
    with LocalStore(db) as s:
        with pytest.raises(IndexBusy, match=r"pid 123 on n31 has been writing the local index .*campfire\.db"):
            s.set_meta("k", "v")
        assert s.get_meta("k") is None              # still readable
    assert clock[0] > lock.WAIT_S
    assert caplog.text.count("Waiting for pid 123 on n31") == 1
    assert held.read_text() == "pid 123 on n31\nabc\n"


def test_an_index_that_stays_locked_can_still_be_opened(db, held, monkeypatch):
    monkeypatch.setattr(lock, "WAIT_S", -1.0)
    con = sqlite3.connect(db)
    con.execute("PRAGMA journal_mode=WAL")          # opening it would convert it
    con.close()
    with LocalStore(db) as s:
        assert s._get_schema_version() == store_mod.SCHEMA_VERSION


def test_a_writer_takes_its_turn_when_the_lock_goes(db, held, monkeypatch):
    monkeypatch.setattr(lock, "time", SimpleNamespace(
        time=time.time, monotonic=time.monotonic, sleep=lambda s: held.unlink()))
    with LocalStore(db) as s:
        s.set_meta("k", "v")
        assert s.get_meta("k") == "v"


def test_a_stale_lock_is_taken_over(db, held):
    old = time.time() - lock.STALE_S - 5
    os.utime(held, (old, old))
    with LocalStore(db) as s:
        s.set_meta("k", "v")
    assert _files(db) == ["campfire.db"]


@pytest.mark.parametrize("seen", ["pid 7 on n21\ndef\n", ""])
def test_a_lock_that_followed_the_stale_one_is_never_moved(held, monkeypatch, seen):
    """Another process cleared the stale lock this one saw, and took its turn."""
    read = lock._read

    def watched(path):
        assert held.exists()                        # not gone even for a moment: a third would take it
        return read(path)
    monkeypatch.setattr(lock, "_read", watched)
    assert lock._remove(held, seen, if_stale=True)
    assert held.read_text() == "pid 123 on n31\nabc\n"
    assert _files(held.with_suffix("")) == ["campfire.db", "campfire.db.lock"]


def test_one_process_alone_removes_a_stale_lock(held):
    old = time.time() - lock.STALE_S - 5
    os.utime(held, (old, old))
    claim = Path(f"{held}.abc")
    claim.write_text("pid 7 on n21\ndef\n")         # another process is about to
    assert not lock._remove(held, "pid 123 on n31\nabc\n", if_stale=True)
    assert held.exists() and claim.exists()
    os.utime(claim, (old, old))                     # it was killed before it did
    assert not lock._remove(held, "pid 123 on n31\nabc\n", if_stale=True)
    assert held.exists() and not claim.exists()
    assert lock._remove(held, "pid 123 on n31\nabc\n", if_stale=True)
    assert _files(held.with_suffix("")) == ["campfire.db"]


def test_a_live_lock_is_renewed_and_only_its_owner_removes_it(tmp_path, monkeypatch):
    db = tmp_path / "campfire.db"
    path = Path(f"{db}.lock")
    monkeypatch.setattr(lock, "RENEW_S", 0.001)
    monkeypatch.setattr(lock, "_renewer", None)
    renewed = threading.Event()
    monkeypatch.setattr(lock.os, "utime", lambda p: renewed.set() if p == path else None)
    with lock.write_lock(db):
        assert f"pid {os.getpid()} on " in path.read_text()
        assert renewed.wait(5)
        monkeypatch.setattr(lock, "RENEW_S", 3600)  # let the thread rest
    assert not path.exists() and not lock._held
    monkeypatch.setattr(lock, "STALE_S", -1.0)      # as if held for longer than that
    with lock.write_lock(db):
        path.write_text("pid 123 on n31\nabc\n")    # taken over meanwhile
    assert path.exists()


def test_a_rebuild_is_kept_from_other_writers(db, held, monkeypatch):
    monkeypatch.setattr(lock, "WAIT_S", -1.0)
    before = db.read_bytes()
    with pytest.raises(IndexBusy):
        rebuild_store(db)
    assert db.read_bytes() == before


def test_the_command_line_prints_a_busy_index_as_one_message(monkeypatch):
    from click.testing import CliRunner

    from campfire import cli

    def busy(*a, **kw):
        raise IndexBusy("pid 123 on n31 has been writing the local index")
    monkeypatch.setattr(cli.cli.commands["sync"], "callback", busy)
    result = CliRunner().invoke(cli.cli, ["sync"])
    assert result.exit_code == 1
    assert result.output == "✗ pid 123 on n31 has been writing the local index\n"
