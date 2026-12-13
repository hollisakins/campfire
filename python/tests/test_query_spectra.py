"""Smoke tests for the flat spectra query surface (local store)."""

import pytest

from campfire.db.store import LocalStore
from campfire.flags import DQFlags, parse_flag_input


@pytest.fixture
def store(tmp_path):
    db_path = tmp_path / "meta" / "campfire.db"
    s = LocalStore(db_path)

    s.upsert_objects([
        {
            "object_id": 1,
            "object_name": "OBJ-A",
            "field": "cosmos",
            "ra": 150.0,
            "dec": 2.0,
            "redshift": 2.5,
            "redshift_quality": 3,
            "n_targets": 1,
            "n_spectra": 2,
            "programs": ["prog-a"],
            "gratings": ["PRISM", "G395M"],
            "member_target_names": ["t_a"],
            "has_photometry": True,
            "is_active": True,
        },
        {
            "object_id": 2,
            "object_name": "OBJ-B",
            "field": "uds",
            "ra": 34.0,
            "dec": -5.0,
            "redshift": 0.5,
            "redshift_quality": 0,
            "n_targets": 1,
            "n_spectra": 1,
            "programs": ["prog-b"],
            "gratings": ["PRISM"],
            "member_target_names": ["t_b"],
            "has_photometry": False,
            "is_active": True,
        },
    ])

    s.upsert_spectra([
        {
            "spectrum_id": 1,
            "spectrum_name": "obs1_prism_a",
            "target_name": "t_a",
            "object_name": "OBJ-A",
            "grating": "PRISM",
            "fits_path": "obs1/obs1_prism_a_spec.fits",
            "dq_flags": 0,
            "program_slug": "prog-a",
            "observation": "obs1",
            "field": "cosmos",
            "signal_to_noise": 20.0,
        },
        {
            "spectrum_id": 2,
            "spectrum_name": "obs1_g395m_a",
            "target_name": "t_a",
            "object_name": "OBJ-A",
            "grating": "G395M",
            "fits_path": "obs1/obs1_g395m_a_spec.fits",
            "dq_flags": 2,  # CONTAMINATION
            "program_slug": "prog-a",
            "observation": "obs1",
            "field": "cosmos",
            "signal_to_noise": 8.0,
        },
        {
            "spectrum_id": 3,
            "spectrum_name": "obs2_prism_b",
            "target_name": "t_b",
            "object_name": "OBJ-B",
            "grating": "PRISM",
            "fits_path": "obs2/obs2_prism_b_spec.fits",
            "dq_flags": 0,
            "program_slug": "prog-b",
            "observation": "obs2",
            "field": "uds",
            "signal_to_noise": 5.0,
        },
    ])

    yield s
    s.close()


def test_query_spectra_all(store):
    rows = store.query_spectra()
    assert len(rows) == 3
    names = {r["spectrum_name"] for r in rows}
    assert "obs1_prism_a" in names
    assert "obs1_g395m_a" in names
    assert "obs2_prism_b" in names
    assert {r["spectrum_id"] for r in rows} == {1, 2, 3}


def test_query_spectra_field_filter(store):
    rows = store.query_spectra(fields=["cosmos"])
    assert all(r["field"] == "cosmos" for r in rows)
    assert len(rows) == 2


def test_query_spectra_dq_flags_exclude(store):
    q = parse_flag_input(~DQFlags.CONTAMINATION, DQFlags)
    rows = store.query_spectra(dq_flags={
        "include_any": q.include_any,
        "include_all": q.include_all,
        "exclude": q.exclude,
    })
    names = {r["spectrum_name"] for r in rows}
    assert "obs1_g395m_a" not in names
    assert "obs1_prism_a" in names


def test_query_spectra_inspected_only_joins_object(store):
    rows = store.query_spectra(inspected_only=True)
    # Only OBJ-A's spectra have redshift_quality=3
    assert {r["object_name"] for r in rows} == {"OBJ-A"}
    assert {r["object_id"] for r in rows} == {1}


def test_query_spectra_cone_search(store):
    # Cone search near OBJ-A; OBJ-B is at 34/-5 so excluded at small radius
    rows = store.query_spectra(cone_search=(150.0, 2.0, 2.0))
    object_names = {r["object_name"] for r in rows}
    assert "OBJ-A" in object_names
    assert "OBJ-B" not in object_names


def test_get_spectrum_single(store):
    row = store.get_spectrum("obs1_prism_a")
    assert row["grating"] == "PRISM"
    assert row["object_name"] == "OBJ-A"
    assert row["object_id"] == 1


def test_query_spectra_nirspec_filter(store):
    """#683: G140M pairs with F070LP and F100LP; filters= tells them apart."""
    store.upsert_spectra([
        {"spectrum_id": 4, "spectrum_name": "obs1_g140m_f070lp_a", "target_name": "t_a", "object_name": "OBJ-A",
         "grating": "G140M", "filter": "F070LP", "program_slug": "prog-a", "observation": "obs1", "field": "cosmos"},
        {"spectrum_id": 5, "spectrum_name": "obs1_g140m_f100lp_a", "target_name": "t_a", "object_name": "OBJ-A",
         "grating": "G140M", "filter": "F100LP", "program_slug": "prog-a", "observation": "obs1", "field": "cosmos"},
    ])
    rows = store.query_spectra(gratings=["G140M"], filters=["F070LP"])
    assert [r["spectrum_name"] for r in rows] == ["obs1_g140m_f070lp_a"]
    assert rows[0]["filter"] == "F070LP"
    assert len(store.query_spectra(gratings=["G140M"])) == 2


def test_filter_plan_never_drops_a_legacy_selection():
    """A request carrying q ignores the legacy parameters, so the filter goes
    as a tree node only when it would not replace them."""
    from campfire.client import _normalize_nirspec_filters, _plan_filter

    assert _normalize_nirspec_filters("f070lp") == ["F070LP"]
    assert _normalize_nirspec_filters(None) is None
    node = {"col": "filter", "op": "in", "v": ["F070LP"]}
    # alone: the tree
    assert _plan_filter(None, ["F070LP"], {}) == (node, False)
    assert _plan_filter(None, ["F070LP"], {"gratings": None, "tags": []}) == (node, False)
    # with q: ANDed onto it
    q = {"col": "grating", "op": "eq", "v": "G140M"}
    assert _plan_filter(q, ["F070LP"], {}) == ({"and": [q, node]}, False)
    # with a legacy selection: no tree, the rows are filtered client-side
    assert _plan_filter(None, ["F070LP"], {"gratings": ["G140M"]}) == (None, True)
    assert _plan_filter(None, ["F070LP"], {"inspected_only": False}) == (None, True)
    # no filter: untouched
    assert _plan_filter(q, None, {"gratings": ["G140M"]}) == (q, False)


def test_remote_filter_with_gratings_keeps_the_grating_selection():
    from unittest.mock import MagicMock
    from campfire.client import Campfire

    cf = Campfire.__new__(Campfire)
    cf._local = None
    cf._api = MagicMock()
    cf._api.query_spectra.return_value = ([
        {"spectrum_name": "a", "grating": "G140M", "filter": "F070LP"},
        {"spectrum_name": "b", "grating": "G140M", "filter": "F100LP"},
    ], {})
    cf._stamp = lambda t: t
    t = cf.query_spectra(gratings=["g140m"], filters="f070lp", remote=True)
    kw = cf._api.query_spectra.call_args.kwargs
    assert kw["gratings"] == ["G140M"] and kw["q"] is None
    assert list(t["spectrum_name"]) == ["a"]

    cf._api.iter_spectra.return_value = iter([
        {"spectrum_name": "a", "filter": "F070LP"}, {"spectrum_name": "b", "filter": "F100LP"},
    ])
    rows = list(cf.iter_spectra(gratings=["G140M"], filters=["F070LP"], remote=True))
    assert [r["spectrum_name"] for r in rows] == ["a"]
    assert "q" not in cf._api.iter_spectra.call_args.kwargs
