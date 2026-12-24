"""scripts/backfill_spectrum_coverage.py: which rows it reads and what it writes."""
from __future__ import annotations

import importlib.util
import io
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from .fakes import FakePostgrest

pytest.importorskip('campfire_pipeline.metadata.coverage')
pytest.importorskip('tqdm')

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'backfill_spectrum_coverage.py'


@pytest.fixture(scope='module')
def script():
    spec = importlib.util.spec_from_file_location('backfill_spectrum_coverage', SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _spec_fits() -> bytes:
    from astropy.io import fits
    from astropy.table import Table
    wave = np.linspace(1, 5, 50)
    primary = fits.PrimaryHDU()
    primary.header['CMPFROPT'] = 'optimal'
    buf = io.BytesIO()
    fits.HDUList([primary, fits.BinTableHDU(
        Table({'wave': wave, 'fnu': wave, 'fnu_err': np.full(50, 0.1)}), name='SPEC1D')]).writeto(buf)
    return buf.getvalue()


@pytest.fixture
def run(script, monkeypatch):
    """The script over three rows: one done, one to fill, one whose file is missing."""
    key = 'spectra/obs/obs_prism_clear_{}_spec.fits'
    db = FakePostgrest(tables={'spectra': [
        {'spectrum_id': 1, 'spectrum_name': 'obs_prism_clear_1', 'fits_path': key.format(1), 'wave_min': 0.6},
        {'spectrum_id': 2, 'spectrum_name': 'obs_prism_clear_2', 'fits_path': key.format(2), 'wave_min': None},
        {'spectrum_id': 3, 'spectrum_name': 'obs_prism_clear_3', 'fits_path': key.format(3), 'wave_min': None}]})
    read = []

    def get_object(Bucket, Key):
        read.append(Key)
        if '_3_' in Key:
            raise OSError('NoSuchKey')
        return {'Body': io.BytesIO(_spec_fits())}

    monkeypatch.setattr(script, 'load_config', lambda **_: {})
    monkeypatch.setattr(script, 'get_supabase_client', lambda _: db)
    monkeypatch.setattr(script, 'resolve_backend', lambda *_: SimpleNamespace(bucket='data'))
    monkeypatch.setattr(script, 'make_s3_client', lambda *_, **__: SimpleNamespace(get_object=get_object))
    return lambda *argv: (script.main(list(argv)), sorted(read), db)


def test_rows_without_a_range_are_read_once_and_filled(run, capsys):
    code, read, db = run()
    assert read == [f'data/products/nirspec/obs/obs_prism_clear_{i}_spec.fits' for i in (2, 3)]
    assert [(u.table, u.patch) for u in db.updates] == [('spectra', {
        'wave_min': 1.0, 'wave_max': 5.0, 'gap_min': None, 'gap_max': None,
        'extraction': 'optimal', 'exposures': None})]
    # a file that cannot be read is reported and fails the run, which can be started again
    assert code == 1 and 'obs_prism_clear_3: error: NoSuchKey' in capsys.readouterr().out


def test_a_dry_run_writes_nothing(run):
    _, read, db = run('--dry-run', '--limit', '1')
    assert len(read) == 1 and db.updates == []
