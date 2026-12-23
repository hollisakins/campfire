"""Fixed-slit stage 2a honours ``set_stellarity`` through jwst's srctype override.

Fixed-slit exposures have no MSA metafile whose stellarity could be overwritten,
so without an override jwst takes the APT source type. An APT ``EXTENDED``
target (GO 2285) then got the uniform path-loss correction, ``fix_units`` marked
every exposure ``SRCFLUX=F``, and stage 2b skipped the only source.
"""
import types

import pytest
from astropy.io import fits

from campfire_pipeline.nirspec import stage2
from campfire_pipeline.nirspec.source_selection import SourceSelection


@pytest.mark.parametrize('stellarity, expected', [
    (None, None),
    (False, None),
    (1.0, 'POINT'),
    (0.76, 'POINT'),
    (0.75, 'EXTENDED'),
    (0.0, 'EXTENDED'),
    (-1, 'POINT'),
])
def test_fixedslit_source_type_mirrors_jwst_msa_threshold(stellarity, expected):
    assert stage2.fixedslit_source_type(stellarity) == expected


def _run(tmp_path, monkeypatch, **kwargs):
    rate = tmp_path / 'jw02285002001_03102_00001_nrs1_rate.fits'
    hdr = fits.Header({'EXP_TYPE': 'NRS_FIXEDSLIT', 'FXD_SLIT': 'S200A1',
                       'DETECTOR': 'NRS1', 'GRATING': 'G395M', 'FILTER': 'F290LP'})
    fits.PrimaryHDU(header=hdr).writeto(rate)

    calls = []

    class FakeSpec2:
        @staticmethod
        def call(asn_file, save_results, steps):
            calls.append(steps)

    import jwst.pipeline
    monkeypatch.setattr(jwst.pipeline, 'Spec2Pipeline', FakeSpec2)
    monkeypatch.setattr(stage2, '_finalize_canonical', lambda *a, **k: None)
    obs = types.SimpleNamespace(workspace_dir=str(tmp_path), sources=SourceSelection())

    assert stage2.run_stage2a_single_rate(str(rate), obs, **kwargs) == [1]
    assert len(calls) == 1
    return calls[0]


def test_set_stellarity_overrides_apt_source_type(tmp_path, monkeypatch):
    steps = _run(tmp_path, monkeypatch, set_stellarity=1.0)
    assert steps['srctype'] == {'source_type': 'POINT'}


def test_no_set_stellarity_keeps_apt_source_type(tmp_path, monkeypatch):
    steps = _run(tmp_path, monkeypatch)
    assert 'srctype' not in steps
