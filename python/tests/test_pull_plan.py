"""A pull never replaces a file changed on this machine (#717).

Every case drives the real planner, store and download engine over a scratch
products tree; only the presign and the GET are faked."""

import hashlib
import os
from types import SimpleNamespace

import pytest

from campfire.db.store import LocalStore
from campfire.storage import pull_plan
from campfire.sync import download_objects

OBS = "demo_p1"
V1, V2 = b"server v1 bytes", b"server v2, redeployed"
MINE, MINE_SAME_SIZE = b"a new local reduction, longer", b"local new bytes"
assert len(MINE_SAME_SIZE) == len(V1)


def sha(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


class Tree:
    """A store, its products tree, and a server that serves what it registers."""

    def __init__(self, root):
        self.root = root
        self.store = LocalStore(root / "meta" / "campfire.db")
        self.products = root / "products"
        self.served = {}
        self.clock = 1_700_000_000

    def key(self, source=10):
        return f"data/products/nirspec/{OBS}/{OBS}_prism_clear_{source}_spec.fits"

    def path(self, source=10):
        return self.products / "nirspec" / OBS / f"{OBS}_prism_clear_{source}_spec.fits"

    def server(self, content, source=10):
        self.served[self.key(source)] = content
        self.store.upsert_storage_objects([dict(
            storage_key=self.key(source), id=source, backend="osn", bucket="data", status="active",
            content_hash=sha(content), size_bytes=len(content), product_type="nirspec_spec",
            observation=OBS, field="uds", spectrum_name=f"{OBS}_prism_clear_{source}")])

    def write(self, content, source=10):
        p = self.path(source)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
        self.clock += 100
        os.utime(p, (self.clock, self.clock))

    # the two seams of the download engine
    def presign_keys(self, keys):
        return {k: k for k in keys}

    def get(self, url, **kw):
        return SimpleNamespace(raise_for_status=lambda: None,
                               iter_content=lambda chunk_size: [self.served[url]])

    def pull(self, verify=True, **kw):
        if verify:
            self.store.verify_local_objects(self.products)
        return download_objects(self, [OBS], ["nirspec_spec"], self.store, self.products,
                                download_session=self, **kw)

    def asides(self):
        return [p.read_bytes() for p in self.path().parent.glob(".superseded/*")]


@pytest.fixture
def tree(tmp_path):
    t = Tree(tmp_path)
    yield t
    t.store.close()


@pytest.fixture
def pulled(tree):
    """Version 1 downloaded: file, server and base agree."""
    tree.server(V1)
    assert tree.pull()["downloaded"] == 1
    return tree


def test_only_the_server_moved_replaces_the_old_download(pulled):
    pulled.server(V2)
    assert len(pulled.store.get_stale_objects()) == 1
    stats = pulled.pull()
    assert (stats["downloaded"], stats["kept"]) == (1, 0)
    assert pulled.path().read_bytes() == V2 and pulled.asides() == []
    assert pulled.store.get_stale_objects() == []


@pytest.mark.parametrize("mine", [MINE, MINE_SAME_SIZE], ids=["other size", "same size"])
@pytest.mark.parametrize("server", [V1, V2], ids=["server unchanged", "server moved"])
@pytest.mark.parametrize("verify", [True, False], ids=["verified", "not verified"])
def test_a_local_reduction_is_kept(pulled, mine, server, verify):
    pulled.write(mine)
    pulled.server(server)
    stats = pulled.pull(verify=verify)
    assert stats["downloaded"] == 0 and pulled.path().read_bytes() == mine
    if verify or server is V2:      # else the ledger has no reason to look at it
        assert stats["kept"] == 1
        [row] = pulled.store.get_changed_objects()
        assert row["server_moved"] == (server is V2) and row["local_file_hash"] == sha(mine)
    # and again, now that the ledger knows the file's hash
    assert pulled.pull()["downloaded"] == 0 and pulled.path().read_bytes() == mine


@pytest.mark.parametrize("server", [V1, V2], ids=["server unchanged", "server moved"])
def test_force_replaces_it_and_sets_it_aside(pulled, server):
    pulled.write(MINE)
    pulled.server(server)
    assert pulled.pull(force=True)["downloaded"] == 1
    assert pulled.path().read_bytes() == server and pulled.asides() == [MINE]
    assert pulled.store.get_changed_objects() == []


def test_a_reduction_presumed_the_servers_by_its_size_is_still_kept(tree):
    """A new ledger over a reducer's tree takes a file of the right size for
    the server's; the pull that would replace it reads it first."""
    tree.server(V1)
    tree.write(MINE_SAME_SIZE)
    tree.store.verify_local_objects(tree.products)
    assert tree.store.get_changed_objects() == []       # the presumption
    tree.server(V2)
    assert len(tree.store.get_stale_objects()) == 1
    stats = tree.pull()
    assert (stats["downloaded"], stats["kept"]) == (0, 1)
    assert tree.path().read_bytes() == MINE_SAME_SIZE


def test_force_reads_a_file_presumed_the_servers_by_its_size(tree, monkeypatch):
    tree.server(V1)
    tree.server(V1, source=11)
    tree.write(MINE_SAME_SIZE)              # 10: a reduction of the same size
    tree.write(V1, source=11)               # 11: really the server's
    assert tree.pull()["to_download"] == 0
    assert tree.pull(force=True)["downloaded"] == 1
    assert tree.path().read_bytes() == V1 and tree.asides() == [MINE_SAME_SIZE]
    # once read or downloaded a file is known by its bytes: no second read
    monkeypatch.setattr(pull_plan, "hash_files_parallel",
                        lambda paths, **kw: pytest.fail("read again") if paths else {})
    assert tree.pull(force=True)["to_download"] == 0


def test_a_file_that_was_only_touched_is_neither_changed_nor_downloaded(pulled):
    pulled.write(V1)
    pulled.store.verify_local_objects(pulled.products)
    assert len(pulled.store.get_changed_objects()) == 1     # its contents were not read
    stats = pulled.pull()
    assert (stats["to_download"], stats["kept"]) == (0, 0)
    assert pulled.store.get_changed_objects() == []


def test_a_file_the_ledger_never_saw_is_kept(tree):
    tree.server(V1)
    tree.write(MINE)
    assert tree.pull(verify=False)["kept"] == 1 and tree.path().read_bytes() == MINE


def test_a_known_change_is_not_read_again(pulled, monkeypatch):
    pulled.write(MINE)
    pulled.pull()
    read = []
    real = pull_plan.hash_files_parallel
    monkeypatch.setattr(pull_plan, "hash_files_parallel",
                        lambda paths, **kw: read.extend(paths) or real(paths, **kw))
    assert pulled.pull()["kept"] == 1 and read == []
    pulled.write(MINE + b" again")
    assert pulled.pull()["kept"] == 1 and read == [pulled.path()]


def test_stale_only_takes_the_old_downloads_and_nothing_else(pulled):
    pulled.server(V1, source=11)
    pulled.pull()
    pulled.server(V2)                       # 10: an old download
    pulled.write(MINE, source=11)           # 11: only changed here
    pulled.server(V1, source=12)            # 12: never downloaded
    stats = pulled.pull(stale_only=True, force=True)
    assert stats["downloaded"] == 1 and pulled.path(10).read_bytes() == V2
    assert pulled.path(11).read_bytes() == MINE and not pulled.path(12).exists()


def _plan(tree, **kw):
    tree.store.verify_local_objects(tree.products)
    return pull_plan.plan_pull(tree.store, tree.store.get_pending_objects(observations=[OBS]),
                               tree.products, progress=False, **kw)


def test_a_reduction_that_lands_during_the_pull_is_kept(pulled):
    pulled.server(V2)
    pulled.server(V1, source=11)
    plan = _plan(pulled)                            # 10 to replace, 11 absent
    pulled.write(MINE)
    pulled.write(MINE, source=11)
    stats = pulled.pull(verify=False, plan=plan)
    assert (stats["downloaded"], stats["failed"]) == (0, 2)
    assert pulled.path(10).read_bytes() == pulled.path(11).read_bytes() == MINE
    assert not list(pulled.products.rglob("*.tmp"))


def test_a_forced_download_that_fails_leaves_the_file_where_it_is(pulled):
    pulled.write(MINE)
    plan = _plan(pulled, force=True)
    pulled.served[pulled.key()] = b"not what the registry says"
    assert pulled.pull(verify=False, plan=plan)["failed"] == 1
    assert pulled.path().read_bytes() == MINE and pulled.asides() == []


def test_a_copy_with_no_base_on_record_is_kept(pulled):
    """A ledger of an older client: the copy was out of date already, and
    nothing says whether it is an old download."""
    with pulled.store.writing():
        pulled.store._conn.execute("UPDATE storage_objects SET synced_hash = NULL")
    pulled.server(V2)
    assert pulled.store.get_stale_objects() == []
    assert pulled.pull(stale_only=True)["kept"] == 1
    assert pulled.pull(stale_only=True, force=True)["downloaded"] == 1


def test_a_release_tree_always_gets_the_releases_bytes(pulled):
    pulled.write(MINE)
    pulled.presign_keys = lambda keys, dr: {k: k for k in keys}
    assert pulled.pull(dr="DR1")["downloaded"] == 1
    assert pulled.path().read_bytes() == V1


# ---------------------------------------------------------------------------
# The commands
# ---------------------------------------------------------------------------

@pytest.fixture
def cli(pulled, monkeypatch):
    from click.testing import CliRunner

    import campfire.api.session as session
    import campfire.cli as main_cli

    monkeypatch.setenv("CAMPFIRE_ROOT", str(pulled.root))
    monkeypatch.setattr(pulled.store, "get_synced_observations", lambda: [OBS])
    monkeypatch.setattr(pulled.store, "close", lambda: None)
    monkeypatch.setattr(main_cli, "resolve_base_url", lambda: "http://x")
    monkeypatch.setattr(main_cli, "APISession",
                        lambda **kw: SimpleNamespace(_ensure_valid_token=lambda: None))
    monkeypatch.setattr(main_cli, "APIClient", lambda s: pulled)
    monkeypatch.setattr(main_cli, "_open_store", lambda: pulled.store)
    monkeypatch.setattr(main_cli, "_sync_before_pull", lambda api, st: None)
    monkeypatch.setattr(main_cli, "_maybe_pull_annotations", lambda *a: None)
    monkeypatch.setattr(session, "create_download_session", lambda max_workers=4: pulled)

    def run(*args):
        res = CliRunner().invoke(main_cli.cli, ["pull", *args])
        assert res.exception is None or isinstance(res.exception, SystemExit), res.output
        return res
    return run


def test_pull_names_what_it_keeps_and_how_to_replace_it(pulled, cli):
    pulled.write(MINE)
    out = cli("spec", "--obs", OBS, "--yes").output
    assert f"{OBS}: 1 kept (yours)" in out and "up to date" not in out
    assert "1 changed on this machine since the last pull or deploy." in out
    assert str(pulled.path()) in out and "--force" in out and "Nothing to download." in out
    assert pulled.path().read_bytes() == MINE

    out = cli("spec", "--obs", OBS, "--force", "--dry-run").output
    assert "1 replacing yours (--force)" in out and pulled.path().read_bytes() == MINE
    assert "Files downloaded: 1" in cli("spec", "--obs", OBS, "--force", "--yes").output
    assert pulled.path().read_bytes() == V1 and pulled.asides() == [MINE]


def test_pull_stale_fetches_only_the_stale_files(pulled, cli):
    assert "up to date" in cli("--stale", "--yes").output
    pulled.server(V2)
    pulled.server(V1, source=12)            # same observation, never downloaded
    assert "Files downloaded: 1" in cli("--stale", "--yes").output
    assert pulled.path().read_bytes() == V2 and not pulled.path(12).exists()


def test_pull_stale_keeps_a_file_changed_on_both_sides(pulled, cli):
    pulled.write(MINE)
    pulled.server(V2)
    out = cli("--stale", "--yes").output
    assert "(1 also updated on the server)" in out and pulled.path().read_bytes() == MINE
    cli("--stale", "--force", "--yes")
    assert pulled.path().read_bytes() == V2 and pulled.asides() == [MINE]


@pytest.mark.parametrize("args", [("spec", "--obs", OBS, "--dr", "DR1", "--force"),
                                  ("--force", "im", "--field", "uds", "--dr", "DR1")])
def test_force_is_refused_for_a_release(cli, args):
    res = cli(*args)
    assert res.exit_code == 2 and "--force does not apply to a data release" in res.output


def test_drift_is_reported_by_the_side_that_changed(pulled, capsys):
    from campfire.cli import _show_local_drift

    _show_local_drift(pulled.store)
    assert capsys.readouterr().out == ""
    pulled.server(V1, source=11)
    pulled.pull()
    pulled.server(V2)
    pulled.write(MINE, source=11)
    pulled.store.verify_local_objects(pulled.products)
    _show_local_drift(pulled.store)
    out = capsys.readouterr().out
    assert "1 local file(s) updated on the server. Run: campfire pull --stale" in out
    assert "a pull keeps those: 1 changed on this machine since the last pull or deploy." in out


def test_a_copy_with_no_base_is_not_called_a_change(pulled, cli):
    with pulled.store.writing():
        pulled.store._conn.execute("UPDATE storage_objects SET synced_hash = NULL")
    pulled.server(V2)
    out = cli("--stale", "--yes").output
    assert "1 with no pull or deploy on record." in out and "changed on this machine" not in out


# ---------------------------------------------------------------------------
# The Python client and push
# ---------------------------------------------------------------------------

def _client(tree, monkeypatch):
    import campfire.api.session as session
    from campfire.client import Campfire

    monkeypatch.setattr(session, "create_download_session", lambda max_workers=4: tree)
    cf = Campfire.__new__(Campfire)
    cf._dr, cf._local, cf._products_dir, cf._api = None, tree.store, tree.products, tree
    cf._api_session = SimpleNamespace(_ensure_valid_token=lambda: None)
    return cf


def test_the_client_keeps_local_changes_too(pulled, monkeypatch):
    cf = _client(pulled, monkeypatch)
    assert cf.download(stale_only=True)["message"] == "All files up to date"
    pulled.write(MINE)
    pulled.server(V2)
    assert cf.download(stale_only=True) == {"downloaded": 0, "failed": 0, "bytes": 0, "kept": 1}
    assert cf.download(observations=[OBS], force=True)["downloaded"] == 1
    assert pulled.path().read_bytes() == V2 and pulled.asides() == [MINE]


@pytest.mark.parametrize("mine", [MINE, MINE_SAME_SIZE], ids=["other size", "same size"])
def test_the_client_sees_a_change_made_since_the_last_sync(pulled, monkeypatch, mine):
    cf = _client(pulled, monkeypatch)
    pulled.write(mine)
    assert cf.download(observations=[OBS])["kept"] == 1
    assert cf.download(observations=[OBS], force=True)["downloaded"] == 1
    assert pulled.path().read_bytes() == V1 and pulled.asides() == [mine]


def test_open_spectrum_opens_an_unrecorded_reduction_instead_of_replacing_it(tree, monkeypatch):
    from campfire import client

    tree.server(V1)
    tree.write(MINE)
    cf = client.Campfire.__new__(client.Campfire)
    cf._dr, cf._local, cf._products_dir = None, tree.store, tree.products
    monkeypatch.setattr(cf, "_resolve_spectrum_info", lambda name: {"fits_path": tree.key()})
    monkeypatch.setattr(client.SpectrumData, "from_fits", classmethod(lambda cls, path, **kw: path))
    assert cf.open_spectrum(f"{OBS}_prism_clear_10") == str(tree.path())
    assert tree.path().read_bytes() == MINE


def test_a_push_makes_the_local_reduction_the_base(pulled, monkeypatch):
    """Deployed, or found in the cloud already: no longer changed here, and
    replaced once the server moves on."""
    from campfire.deploy import push
    from campfire.deploy.r2 import UploadTask
    from tests.fakes import FakePostgrest

    monkeypatch.setenv("CAMPFIRE_ROOT", str(pulled.root))
    pulled.write(MINE)
    pulled.pull()
    assert len(pulled.store.get_changed_objects()) == 1
    registry = FakePostgrest(tables={"storage_objects": [dict(
        storage_key=pulled.key(), id=10, status="active", backend="osn", bucket="data",
        content_hash=sha(MINE), size_bytes=len(MINE), product_type="nirspec_spec", observation=OBS)]})
    plan, _ = push.plan_remote_push(registry, pulled.store,
                                    [UploadTask(pulled.path(), pulled.key(), "application/fits")],
                                    backend="osn", progress=False)
    assert len(plan.unchanged) == 1
    assert pulled.store.get_changed_objects() == []
    pulled.server(V2)
    assert pulled.pull()["downloaded"] == 1 and pulled.path().read_bytes() == V2
