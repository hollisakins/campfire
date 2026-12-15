"""Stuck-shutter provenance tags round-trip through the TOML writer/reader.

Guards the contract that `# hand` / `# web` / `# auto` tags survive a
`write_stuck_shutters_toml` -> `load_stuck_shutters_tagged` cycle: the tags travel with
the list on `campfire config push / pull`. Pure TOML text — no jwst — guarded by
importorskip so it skips where the package isn't installed.
"""
import pytest

pytest.importorskip("campfire_pipeline")

from campfire_pipeline.nirspec.stuck_shutters import (  # noqa: E402
    write_stuck_shutters_toml,
    load_stuck_shutters_tagged,
    read_stuck_shutters,
)


def test_load_missing_file_returns_empty(tmp_path):
    assert load_stuck_shutters_tagged(str(tmp_path / "nope.toml")) == {}


def test_write_and_load_tags_roundtrip(tmp_path):
    path = str(tmp_path / "stuck_closed_shutters.toml")
    data = {"jw06368001001_03101": {"1": [5], "2": [3], "3": [1, 2]}}
    provenance = {
        ("jw06368001001_03101", "1"): "hand",
        ("jw06368001001_03101", "2"): "web",
        ("jw06368001001_03101", "3"): "auto",
    }
    write_stuck_shutters_toml(data, path, "obs", provenance=provenance)

    tagged = load_stuck_shutters_tagged(path)
    assert tagged[("jw06368001001_03101", "1")] == ([5], "hand")
    assert tagged[("jw06368001001_03101", "2")] == ([3], "web")
    assert tagged[("jw06368001001_03101", "3")] == ([1, 2], "auto")


def test_legacy_untagged_and_auto_detected_classification(tmp_path):
    # The pre-P7 writer emitted `# auto-detected` on detected entries and left manual
    # entries untagged. The loader must map untagged -> hand and `auto-detected` -> auto.
    path = tmp_path / "stuck_closed_shutters.toml"
    path.write_text(
        "# header\n\n[root_a]\n    100 = [1]\n    200 = [2]  # auto-detected\n"
    )
    tagged = load_stuck_shutters_tagged(str(path))
    assert tagged[("root_a", "100")] == ([1], "hand")
    assert tagged[("root_a", "200")] == ([2], "auto")


# ---------------------------------------------------------------------------
# read_stuck_shutters: toml.load values + line-parser tags
# ---------------------------------------------------------------------------

def test_read_stuck_shutters_missing_file(tmp_path):
    assert read_stuck_shutters(str(tmp_path / "nope.toml")) == {}


def test_read_stuck_shutters_sees_what_toml_load_sees(tmp_path):
    # A multi-line list is valid TOML the line parser cannot see. The pipeline uses
    # it (toml.load), so the reader must return it too -- as `hand` -- or a rewrite
    # that starts from this reader would drop an entry the reduction relies on.
    path = tmp_path / "stuck_closed_shutters.toml"
    path.write_text(
        "[r]\n"
        "    1 = [5]  # auto\n"
        "    2 = [\n        3,\n        4,\n    ]\n"
        "    3 = []\n"
    )
    assert load_stuck_shutters_tagged(str(path)).get(("r", "2")) is None
    entries = read_stuck_shutters(str(path))
    assert entries == {
        ("r", "1"): ([5], "auto"),
        ("r", "2"): ([3, 4], "hand"),
        ("r", "3"): ([], "hand"),      # a veto is an entry
    }


def test_empty_list_round_trips_through_the_writer(tmp_path):
    path = str(tmp_path / "stuck_closed_shutters.toml")
    write_stuck_shutters_toml({"r": {"7": []}}, path, "obs", provenance={("r", "7"): "web"})
    assert read_stuck_shutters(path) == {("r", "7"): ([], "web")}


# ---------------------------------------------------------------------------
# the line parser's tags
# ---------------------------------------------------------------------------

def test_negative_source_ids_keep_their_tag(tmp_path):
    # MSA background / virtual sources carry negative ids; `-7 = [1]  # auto` used to
    # fall through the line parser and read back as `hand`.
    path = str(tmp_path / "stuck_closed_shutters.toml")
    write_stuck_shutters_toml({"r": {"-7": [1], "5": [2]}}, path, "obs",
                              provenance={("r", "-7"): "auto", ("r", "5"): "web"}, quiet=True)
    assert read_stuck_shutters(path) == {("r", "-7"): ([1], "auto"), ("r", "5"): ([2], "web")}


def test_header_with_a_trailing_comment_starts_a_new_root(tmp_path):
    # `[rootB]  # second visit` used to be missed, so rootB's entries were filed under
    # rootA: a hand entry of rootA then read as rootB's `auto` and a refresh dropped it.
    path = tmp_path / "stuck_closed_shutters.toml"
    path.write_text(
        "[rootA]\n    123 = [1]  # hand\n"
        "[rootB]  # second visit\n    123 = [2]  # auto\n"
    )
    assert read_stuck_shutters(str(path)) == {
        ("rootA", "123"): ([1], "hand"), ("rootB", "123"): ([2], "auto")}


def test_tag_is_the_first_word_of_the_comment(tmp_path):
    # Prose that mentions the detector (or the web) does not make an entry a detection.
    path = tmp_path / "stuck_closed_shutters.toml"
    path.write_text(
        "[r]\n"
        "    1 = [1, 2]  # hand: auto-detect missed shutter 2\n"
        "    2 = []  # vetted, autodetect false positive (see web notes)\n"
        "    3 = [3]  # auto-detected\n"
        "    4 = [4]  # WEB\n"
        "    5 = [5]  # automatic\n"
    )
    tags = {k[1]: t for k, (_sh, t) in read_stuck_shutters(str(path)).items()}
    assert tags == {"1": "hand", "2": "hand", "3": "auto", "4": "web", "5": "hand"}


def test_a_list_with_physical_shutter_entries_is_refused(tmp_path):
    # The writer rewrites the whole file from per-source entries, so a sync that read
    # such a file as if it held none would drop what master-background step 1 wrote.
    path = tmp_path / "stuck_closed_shutters.toml"
    path.write_text('[r]\n    5 = [2]  # hand\n[r.shutters]\n'
                    '    "q2r195c64" = {origin = "auto", stuck = true}\n')
    with pytest.raises(ValueError, match="physical shutter"):
        read_stuck_shutters(str(path))
