"""Shared fixtures for CAMPFIRE API tests."""

import os

import pytest
import json


# ---------------------------------------------------------------------------
# No test touches a real data root
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _never_the_real_data_root(monkeypatch, tmp_path_factory):
    """On a reduction machine ``$CAMPFIRE_ROOT`` points at real data. A test
    that reaches a path helper its patch no longer covers would write there
    (it has happened: a pulled ``exposures.json`` landed in the real
    ``reference/`` tree). Point the variable at an empty temporary directory
    for every test instead. Left unset where it is unset (CI), so tests of the
    "not set" error still see it unset."""
    if os.environ.get('CAMPFIRE_ROOT'):
        monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path_factory.mktemp('campfire_root')))


# ---------------------------------------------------------------------------
# Shared in-memory fakes (tests/fakes.py, tests/fake_s3.py)
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _test_templates(monkeypatch):
    """Release pages and Zenodo descriptions are written from the tests' own
    templates (tests/templates.py), never from the shipped ones: those are
    the owner's prose, and no test may depend on its wording."""
    from campfire import dr_record

    from .templates import TEMPLATES
    shipped = dr_record.load_template
    monkeypatch.setattr(dr_record, 'load_template', lambda name: TEMPLATES[name] if name in TEMPLATES else shipped(name))


@pytest.fixture
def fake_postgrest():
    """Factory for the shared PostgREST fake: ``fake_postgrest(tables={...},
    rpc_handlers={...}, next_id=..., ...)`` returns a fresh ``FakePostgrest``
    (see ``tests/fakes.py`` for the semantics and the assertion surface)."""
    from tests.fakes import FakePostgrest
    return FakePostgrest


@pytest.fixture
def second_instrument(monkeypatch):
    """A second imaging instrument, ``testcam``, registered for one test the way
    a real one is: a profile in ``deploy.nircam.IMAGING_PROFILES`` and a product
    vocabulary in ``modality.IMAGING``. Everything about it differs from
    NIRCam's profile (exposure names, stage table, config table, filter units),
    so a test that passes is not passing on NIRCam's defaults.

    ``campfire_layout`` has no ``testcam_*`` kinds, so ``deploy.nircam.storage_key``
    is stubbed for them (NIRCam's keys still come from the layout). Returns the
    instrument token.
    """
    from campfire import modality
    from campfire.deploy import nircam as nc

    name = 'testcam'
    monkeypatch.setitem(nc.IMAGING_PROFILES, name, nc.ImagingProfile(
        instrument=name, label='TestCam', exposure_glob='tc*_cal.fits',
        cfp_to_stage=(('CFP_ONE', 'one'), ('CFP_TWO', 'two')), first_stage='zero',
        combine_stamps=('CFP_TWO',),
        name_parts=lambda stem: (stem[:4], 'tc1'), detector_keyword=None,
        config_table=name, filter_unit_nm=1))
    monkeypatch.setitem(modality.IMAGING.instruments, name, {
        'mosaics': modality.ProductKind((f'{name}_mosaic',), final=True),
        'exposures': modality.ProductKind((f'{name}_exposure',)),
        'expmaps': modality.ProductKind((f'{name}_expmap',)),
    })
    real_key = nc.storage_key

    def storage_key(kind, scope, filename, **kw):
        if not kind.startswith(f'{name}_'):
            return real_key(kind, scope, filename, **kw)
        parts = ['data', 'products', name, scope.field]
        if getattr(scope, 'filt', None):
            parts.append(scope.filt)
        gz = '.gz' if kind == f'{name}_mosaic' and filename.endswith('.fits') else ''
        return '/'.join(parts + [filename]) + gz

    monkeypatch.setattr(nc, 'storage_key', storage_key)
    return name


@pytest.fixture
def fake_s3():
    """A fresh in-memory S3 (``tests/fake_s3.py``): the boto3-client subset the
    storage code drives, plus ``.transport`` for presigned PUT/GET."""
    from tests.fake_s3 import FakeS3Client
    return FakeS3Client()


@pytest.fixture
def sample_api_key():
    """Sample API key for testing."""
    return "sk_live_test1234567890abcdef1234567890ab"


@pytest.fixture
def sample_objects_response():
    """Sample response from /api/v1/objects endpoint.

    One object with inspection state + embedded spectra (each with
    spectrum_id, spectrum_name, do_not_use, and per-spectrum redshift_auto).
    """
    return {
        "data": [
            {
                "object_id": 1,
                "object_name": "CAMPFIRE-J023629.63-053243.2",
                "field": "uds",
                "ra": 34.12345,
                "dec": -5.67890,
                "redshift": 2.5432,
                "redshift_auto": 2.5400,
                "redshift_inspected": 2.5432,
                "redshift_quality": 3,
                "n_targets": 1,
                "n_spectra": 2,
                "programs": ["ember-uds"],
                "gratings": ["PRISM", "G395M"],
                "observations": ["ember_uds_p4"],
                "max_snr": 15.5,
                "max_exposure_time": 3600.0,
                "has_photometry": False,
                "is_active": True,
                "member_targets": [
                    {"target_name": "ember_uds_p4_123456", "program_slug": "ember-uds", "observation": "ember_uds_p4"}
                ],
                "spectra": [
                    {
                        "spectrum_id": 1,
                        "spectrum_name": "ember_uds_p4_prism_clear_123456",
                        "target_name": "ember_uds_p4_123456",
                        "grating": "PRISM",
                        "fits_path": "ember_uds_p4/ember_uds_p4_PRISM_CLEAR_123456_spec.fits",
                        "signal_to_noise": 15.5,
                        "redshift_auto": 2.5400,
                        "do_not_use": False,
                    },
                    {
                        "spectrum_id": 2,
                        "spectrum_name": "ember_uds_p4_g395m_f290lp_123456",
                        "target_name": "ember_uds_p4_123456",
                        "grating": "G395M",
                        "fits_path": "ember_uds_p4/ember_uds_p4_G395M_F290LP_123456_spec.fits",
                        "signal_to_noise": 8.2,
                        "redshift_auto": 2.5400,
                        "do_not_use": False,
                    },
                ],
            },
        ],
        "pagination": {
            "total": 1,
            "limit": 1000,
            "offset": 0,
        },
    }


@pytest.fixture
def sample_spectra_response():
    """Sample response from /api/v1/spectra/list endpoint (flat list)."""
    return {
        "data": [
            {
                "spectrum_id": 1,
                "spectrum_name": "ember_uds_p4_prism_clear_123456",
                "target_name": "ember_uds_p4_123456",
                "parent_object_name": "CAMPFIRE-J023629.63-053243.2",
                "grating": "PRISM",
                "fits_path": "ember_uds_p4/ember_uds_p4_PRISM_CLEAR_123456_spec.fits",
                "signal_to_noise": 15.5,
                "exposure_time": 3600.0,
                "redshift_auto": 2.5400,
                "do_not_use": False,
                "program_slug": "ember-uds",
                "observation": "ember_uds_p4",
                "field": "uds",
            },
        ],
        "pagination": {
            "total": 1,
            "limit": 1000,
            "offset": 0,
        },
    }


@pytest.fixture
def sample_metadata_response():
    """Sample response from /api/v1/metadata endpoint."""
    return {
        "programs": [
            {"program_slug": "ember-uds", "program_name": "EMBER-UDS", "pi_name": "Jane Doe", "is_public": True},
            {"program_slug": "capers", "program_name": "CAPERS", "pi_name": "John Smith", "is_public": False},
        ],
        "fields": ["COSMOS", "UDS", "EGS"],
        "gratings": ["PRISM", "G140M", "G235M", "G395M"],
        "observations": ["ember_uds_p4", "capers_cosmos_p1"],
    }


@pytest.fixture
def sample_spectrum_data():
    """Sample spectrum data for plotting tests."""
    import numpy as np

    n_wave = 100
    n_spatial = 15

    wave = np.linspace(0.6, 5.3, n_wave)
    fnu = np.random.normal(1.0, 0.1, n_wave)
    fnu_err = np.abs(np.random.normal(0.05, 0.01, n_wave))
    snr_2d = np.random.normal(5.0, 2.0, (n_spatial, n_wave))
    profile = np.exp(-0.5 * np.linspace(-3, 3, n_spatial) ** 2)
    profile_fit = profile * 0.9
    profile_pix = np.arange(n_spatial) - n_spatial // 2

    return {
        "wave": wave.tolist(),
        "fnu": fnu.tolist(),
        "fnu_err": fnu_err.tolist(),
        "snr_2d": snr_2d.tolist(),
        "n_spatial": n_spatial,
        "n_wave": n_wave,
        "profile": profile.tolist(),
        "profile_fit": profile_fit.tolist(),
        "profile_pix": profile_pix.tolist(),
    }


@pytest.fixture
def sample_redshift_fit_data():
    """Sample redshift fit data for plotting tests."""
    import numpy as np

    z_grid = np.linspace(0, 10, 500)
    chi2_grid = 100 + 50 * (z_grid - 2.5) ** 2  # Minimum at z=2.5
    chi2_grid = chi2_grid + np.random.normal(0, 5, len(z_grid))
    chi2_grid = np.maximum(chi2_grid, 10)  # Floor

    return {
        "redshift": 2.5,
        "chi2_min": 100.0,
        "confidence": 95.5,
        "z_grid": z_grid.tolist(),
        "chi2_grid": chi2_grid.tolist(),
        "model_wave": np.linspace(0.6, 5.3, 100).tolist(),
        "model_fnu": np.random.normal(1.0, 0.05, 100).tolist(),
    }
