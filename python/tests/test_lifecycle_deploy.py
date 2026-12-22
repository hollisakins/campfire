"""Unit tests for the B2 (#218) deploy-side lifecycle plumbing.

Pure-Python: a tiny fake Supabase client captures/serves the PostgREST chain so
we can assert the deploy logic without a DB. The DB-backed behaviour (the RPCs,
RLS, recompute) is covered by ``test_lifecycle_rls.py`` against a local instance.
"""
from campfire.deploy.deploy import _count_published_spectra
from campfire.deploy.supabase import insert_deployment, publish_hidden_spectra
from tests.fakes import FakePostgrest


# ---------------------------------------------------------------------------
# _count_published_spectra: the --in-prep "would hide live data" guard
# ---------------------------------------------------------------------------

def test_count_published_spectra_counts_only_matching_pairs():
    existing = [
        {"target_name": "t1", "grating": "prism", "deploy_status": "published"},
        {"target_name": "t1", "grating": "g140m", "deploy_status": "published"},
        {"target_name": "t2", "grating": "prism", "deploy_status": "draft"},  # not published
    ]
    client = FakePostgrest(tables={'spectra': existing})
    # Deploying t1/prism (live) + t2/prism (draft) + t3/prism (new) -> only t1/prism counts.
    spectra = [
        {"target_name": "t1", "grating": "prism"},
        {"target_name": "t2", "grating": "prism"},
        {"target_name": "t3", "grating": "prism"},
    ]
    assert _count_published_spectra(client, spectra) == 1


def test_count_published_spectra_zero_for_all_new():
    client = FakePostgrest()  # nothing exists yet
    spectra = [{"target_name": "t9", "grating": "prism"}]
    assert _count_published_spectra(client, spectra) == 0


# ---------------------------------------------------------------------------
# publish_hidden_spectra: a redeploy over a revoked or draft one (#836)
# ---------------------------------------------------------------------------

def test_publish_hidden_spectra_goes_through_the_lifecycle_rpc():
    def row(i, target, status):
        return {"spectrum_id": i, "target_name": target, "grating": "PRISM", "filter": "CLEAR",
                "deploy_status": status}
    client = FakePostgrest(tables={"spectra": [
        row(1, "t1", "revoked"), row(2, "t2", "draft"), row(3, "t3", "published"),
        row(4, "t4", "revoked"),                                   # not in this deploy
        {**row(5, "t1", "revoked"), "grating": "G395M", "filter": "F290LP"},   # nor this grating
    ]})
    written = [{"target_name": t, "grating": "PRISM", "filter": "CLEAR"} for t in ("t1", "t2", "t3")]

    assert publish_hidden_spectra(client, written, actor="u1", deployment_id=9, host="h") == {
        "revoked": 1, "draft": 1}

    # the RPC recomputes has_published_spectrum; the column alone would not
    assert client.updates == [] and client.upserts == []
    assert client.rpc_names() == ["set_spectra_deploy_status"] * 2
    recover, publish = (r.params for r in client.rpcs)
    assert recover == {"p_spectrum_db_ids": [1], "p_to": "published", "p_action": "recover",
                       "p_actor": "u1", "p_deployment_id": 9, "p_host": "h"}
    assert publish["p_spectrum_db_ids"] == [2] and publish["p_action"] == "publish"


def test_publish_hidden_spectra_with_nothing_hidden_calls_nothing():
    client = FakePostgrest(tables={"spectra": [
        {"spectrum_id": 1, "target_name": "t1", "grating": "PRISM", "filter": "CLEAR",
         "deploy_status": "published"}]})
    assert publish_hidden_spectra(
        client, [{"target_name": "t1", "grating": "PRISM", "filter": "CLEAR"}]) == {}
    assert client.rpcs == []


# ---------------------------------------------------------------------------
# insert_deployment: status threading + published_at stamping
# ---------------------------------------------------------------------------

def test_insert_deployment_published_stamps_published_at():
    client = FakePostgrest(next_id=42)  # the deployments sequence hands back 42
    dep_id = insert_deployment(client, observation="obs", deployed_by="u1",
                               status="published")
    assert dep_id == 42
    rec = client.inserts[-1].data
    assert rec["status"] == "published"
    assert rec.get("published_at")  # stamped on a published deploy


def test_insert_deployment_draft_leaves_published_at_null():
    client = FakePostgrest()
    insert_deployment(client, observation="obs", deployed_by="u1", status="draft")
    rec = client.inserts[-1].data
    assert rec["status"] == "draft"
    assert "published_at" not in rec  # draft: no publish stamp until an admin publishes


def test_insert_deployment_defaults_to_published():
    client = FakePostgrest()
    insert_deployment(client, observation="obs", deployed_by="u1")
    assert client.inserts[-1].data["status"] == "published"
