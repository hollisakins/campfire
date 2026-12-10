"""Tests for --msa-only in the download tool.

A reduction that already has its rate products can still need an MSA
metafile the raw tree lacks; ``cfpipe download --msa-only`` fetches just
those metafiles and leaves the (much larger) uncal files on MAST. Coverage
that both search backends drop the uncals from the download list, that the
default path is unchanged, and that the CLI accepts the flag for NIRSpec
and rejects it for the other instruments.
"""

from click.testing import CliRunner

from campfire_pipeline import cli
from campfire_pipeline.common import query
from campfire_pipeline.common.query import download_jwst_data

from test_query_tap import _row, _serve


def _nirspec_rows():
    """One MSA exposure's uncal file plus its MSA metafile, as MAST lists
    them (the metafile row reaches us attached to the exposure's plane)."""
    return [
        _row("jw06585004001_03101_00001_nrs1", exp_type="NRS_MSASPEC"),
        _row("jw06585004001_03101_00001_nrs1", exp_type="NRS_MSASPEC",
             filename="jw06585004001_01_msa.fits"),
    ]


def _record_downloads(monkeypatch):
    """Patch ``download_files``; return the list of filename batches seen."""
    seen = []

    def fake_download_files(files, **kwargs):
        seen.append([f["filename"] for f in files])
        return 0

    monkeypatch.setattr(query, "download_files", fake_download_files)
    return seen


class TestMsaOnly:
    def test_tap_dry_run_lists_only_msa_files(self, monkeypatch, tmp_path,
                                              capsys):
        _serve(monkeypatch, _nirspec_rows())
        download_jwst_data(6585, "NIRSPEC", download_dir=tmp_path / "raw",
                           dry_run=True, msa_only=True, backend="tap")
        out = capsys.readouterr().out
        assert "--msa-only: skipping 1 uncal file(s)" in out
        listed = out.split("Files to download")[1]
        assert "nirspec/6585/jw06585004001_01_msa.fits" in listed
        assert "_uncal.fits" not in listed

    def test_download_receives_only_msa_files(self, monkeypatch, tmp_path):
        _serve(monkeypatch, _nirspec_rows())
        seen = _record_downloads(monkeypatch)
        download_jwst_data(6585, "NIRSPEC", download_dir=tmp_path / "raw",
                           msa_only=True, backend="tap")
        assert seen == [["jw06585004001_01_msa.fits"]]

    def test_search_backend_also_drops_uncals(self, monkeypatch, tmp_path,
                                              capsys):
        monkeypatch.setattr(query, "_select_via_search", lambda *a, **k: (
            [{"filename": "jw06585004001_03101_00001_nrs1_uncal.fits",
              "uri": "u", "size": 1, "exp_type": "NRS_MSASPEC"}],
            [{"filename": "jw06585004001_01_msa.fits",
              "uri": "u", "size": 1048576, "exp_type": "NRS_MSASPEC"}],
        ))
        download_jwst_data(6585, "NIRSPEC", download_dir=tmp_path / "raw",
                           dry_run=True, msa_only=True, backend="search")
        out = capsys.readouterr().out
        listed = out.split("Files to download")[1]
        assert "nirspec/6585/jw06585004001_01_msa.fits" in listed
        assert "_uncal.fits" not in listed

    def test_default_unchanged(self, monkeypatch, tmp_path):
        _serve(monkeypatch, _nirspec_rows())
        seen = _record_downloads(monkeypatch)
        download_jwst_data(6585, "NIRSPEC", download_dir=tmp_path / "raw",
                           backend="tap")
        # Aux first, then the uncal — the order the tool promises.
        assert seen == [["jw06585004001_01_msa.fits"],
                        ["jw06585004001_03101_00001_nrs1_uncal.fits"]]


class TestCliMsaOnly:
    def test_nirspec_passes_the_flag_through(self, monkeypatch):
        seen = {}
        monkeypatch.setattr(query, "download_jwst_data",
                            lambda **kwargs: seen.update(kwargs))
        result = CliRunner().invoke(
            cli.main, ["download", "--program", "6585", "--msa-only"])
        assert result.exit_code == 0, result.output
        assert seen["msa_only"] is True

    def test_rejected_for_other_instruments(self):
        result = CliRunner().invoke(
            cli.main, ["download", "--program", "1727",
                       "--instrument", "nircam", "--msa-only"])
        assert result.exit_code != 0
        assert "--msa-only applies to NIRSpec only" in result.output

    def test_listed_in_help(self):
        result = CliRunner().invoke(cli.main, ["download", "--help"])
        assert "--msa-only" in result.output
