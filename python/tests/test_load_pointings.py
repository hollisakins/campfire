"""load_pointings_ecsv splits visit_ids and accepts older ECSVs without them."""

import numpy as np
from astropy.table import Table

from campfire.deploy.discover import load_pointings_ecsv


def _write(path, with_visit):
    row = dict(msametid=1, msametfl='jw08018001001_01_msa.fits', ra_center=189.1,
               dec_center=62.2, pa_aper=0.5, gratings='G140M', filters='F070LP',
               jwst_program=8018, jwst_obs_ids='001', n_exposures=12, n_dithers=3,
               exptime_total=1.0, date_obs_start='2026-02-24', date_obs_end='2026-02-24')
    if with_visit:
        row['visit_ids'] = '08018001001;08018001002'
    t = Table(rows=[row])
    t['footprint'] = np.zeros((1, 4, 4, 2))
    t.write(path, format='ascii.ecsv')


def test_visit_ids_split(tmp_path):
    _write(tmp_path / 'p.ecsv', with_visit=True)
    (rec,) = load_pointings_ecsv(tmp_path / 'p.ecsv')
    assert rec['visit_ids'] == ['08018001001', '08018001002'] and rec['gratings'] == ['G140M']


def test_older_ecsv_without_visit_ids(tmp_path):
    _write(tmp_path / 'p.ecsv', with_visit=False)
    (rec,) = load_pointings_ecsv(tmp_path / 'p.ecsv')
    assert 'visit_ids' not in rec and rec['msametid'] == 1
