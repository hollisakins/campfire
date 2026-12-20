"""The table built from a Legacy Surveys DR10 result (no network)."""

import numpy as np
import pytest
from astropy.table import MaskedColumn, Table

from campfire_pipeline.imaging.refcat.motion import has_proper_motion
from campfire_pipeline.imaging.refcat.query import _ls_dr10_table, query_ls_dr10


def _result():
    """Seven rows as ``ls_dr10.tractor`` returns them. In order: a Gaia star
    with a proper motion; a Gaia star without one; a Gaia galaxy without one;
    a bright point source Gaia does not list (S/N 40); a faint point source
    (S/N 8), the survey's fallback type; a galaxy; a galaxy with no usable
    flux."""
    return Table({
        'ra': [150.0, 150.01, 150.02, 150.03, 150.04, 150.05, 150.06],
        'dec': [2.0, 2.01, 2.02, 2.03, 2.04, 2.05, 2.06],
        'mag_i': [18.0, 20.5, 18.5, 21.7, 23.5, 22.0, np.nan],
        'flux_i': [63.0, 6.3, 40.0, 2.0, 0.4, 1.6, 0.0],
        'flux_ivar_i': [400.0, 400.0, 400.0, 400.0, 400.0, 400.0, 0.0],
        'type': ['PSF', 'PSF', 'SER', 'PSF', 'PSF', 'REX', 'EXP'],
        'ref_cat': MaskedColumn(['GE', 'GE', 'GE', '', '', '', ''],
                                mask=[False, False, False, True, True, True, True]),
        'ref_id': [3836262246168776960, 3836262246168776961, 3836262246168776962, 0, 0, 0, 0],
        'ref_epoch': [2016.0, 2016.0, 2016.0, 0.0, 0.0, 0.0, 0.0],
        'pmra': [-3.5, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        'pmdec': [1.25, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        'parallax': [0.4, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        'pmra_ivar': [4.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        'pmdec_ivar': [16.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    })


def test_keep_lists_every_source_where_the_survey_has_it():
    table, info = _ls_dr10_table(_result(), 'i', 'keep')
    assert table.colnames == ['RA', 'DEC', 'mag', 'mag_err']
    assert len(table) == 6                      # the row with no flux is gone
    assert not has_proper_motion(table)
    assert info == {'stars': 'keep'}


def test_gaia_drops_recognizable_stars_that_have_no_proper_motion():
    table, info = _ls_dr10_table(_result(), 'i', 'gaia')
    # Kept: the Gaia star with a proper motion, the Gaia galaxy, the faint
    # point source (not recognizable as a star) and the galaxy. Dropped: the
    # Gaia star without a proper motion and the bright unlisted point source.
    np.testing.assert_allclose(table['RA'], [150.0, 150.02, 150.04, 150.05])
    assert info['n_gaia_stars'] == 1
    assert info['n_dropped_no_motion'] == 1
    assert info['n_dropped_point'] == 1
    assert info['n_faint_point'] == 1
    assert info['n_extended'] == 2
    # The star carries what the align step needs to move it to an exposure's date.
    assert has_proper_motion(table)
    star = table[0]
    assert star['source_id'] == 3836262246168776960
    assert star['ref_epoch'] == 2016.0
    assert (star['pmra'], star['pmdec']) == (-3.5, 1.25)
    assert star['pmra_err'] == pytest.approx(0.5)
    assert star['pmdec_err'] == pytest.approx(0.25)
    # Nothing else carries any of it, so nothing else is ever moved.
    for name in ('ref_epoch', 'pmra', 'pmdec', 'parallax', 'pmra_err', 'pmdec_err'):
        assert np.all(np.isnan(np.asarray(table[name][1:], float)))
    assert list(table['source_id'][1:]) == [0, 0, 0]


def test_the_signal_to_noise_limit_decides_which_point_sources_are_stars():
    # The bright unlisted point source has S/N 40, the faint one S/N 8.
    table, info = _ls_dr10_table(_result(), 'i', 'gaia', star_snr_min=50.0)
    assert info['n_dropped_point'] == 0 and info['n_faint_point'] == 2
    table, info = _ls_dr10_table(_result(), 'i', 'gaia', star_snr_min=5.0)
    assert info['n_dropped_point'] == 2 and info['n_faint_point'] == 0
    # A Gaia point source without a proper motion goes whatever the limit.
    assert info['n_dropped_no_motion'] == 1


def test_unknown_stars_mode_is_refused_before_any_query():
    with pytest.raises(ValueError, match='stars must be one of'):
        query_ls_dr10((150.0, 2.0), 0.01, stars='drop')


# --- source='bricks': the per-brick tractor files ---------------------------

def _brick_file(path, ra, dec, *, primary, maskbits, ptype, flux):
    """A tractor brick FITS with the columns the bricks source reads."""
    n = len(ra)
    Table({
        'ra': np.asarray(ra, float), 'dec': np.asarray(dec, float),
        'type': np.asarray(ptype), 'ref_cat': np.asarray(['GE'] + [''] * (n - 1)),
        'ref_id': np.arange(n, dtype=np.int64),
        'ref_epoch': np.full(n, 2016.0, dtype=np.float32),
        'pmra': np.zeros(n, np.float32), 'pmdec': np.zeros(n, np.float32),
        'parallax': np.zeros(n, np.float32),
        'pmra_ivar': np.zeros(n, np.float32), 'pmdec_ivar': np.zeros(n, np.float32),
        'brick_primary': np.asarray(primary, bool),
        'maskbits': np.asarray(maskbits, np.int16),
        'flux_i': np.asarray(flux, np.float32),
        'flux_ivar_i': np.full(n, 400.0, np.float32),
        'flux_z': np.asarray(flux, np.float32),
        'flux_ivar_z': np.full(n, 400.0, np.float32),
    }).write(path)
    return str(path)


@pytest.fixture
def bricks(tmp_path, monkeypatch):
    """Serve a brick table (one brick at the cone, one beside it with no DR10
    file, one far away) and one tractor file through a patched download_file."""
    from urllib.error import HTTPError

    import astropy.utils.data as data_mod
    from campfire_pipeline.imaging.refcat import query as query_mod

    Table({'BRICKNAME': ['1500p020', '1502p020', '2000p300'],
           'RA': [150.0, 150.2, 200.0], 'DEC': [2.0, 2.0, 30.0]}).write(
        tmp_path / 'bricks.fits')
    tractor = _brick_file(
        tmp_path / 'tractor.fits',
        # in the cone: kept, off-primary, masked, extended; then one outside it
        ra=[150.0, 150.001, 150.002, 150.003, 150.5],
        dec=[2.0, 2.0, 2.0, 2.0, 2.0],
        primary=[True, False, True, True, True],
        maskbits=[0, 0, 2, 0, 0],
        ptype=['PSF', 'PSF', 'PSF', 'REX', 'PSF'],
        flux=[10.0, 10.0, 10.0, 10.0, 10.0])
    fetched = []

    def fake_download(url, cache=True, show_progress=False):
        fetched.append(url)
        if url.endswith('survey-bricks.fits.gz'):
            return str(tmp_path / 'bricks.fits')
        if url.endswith('tractor-1500p020.fits'):
            return tractor
        raise HTTPError(url, 404, 'Not Found', None, None)

    monkeypatch.setattr(data_mod, 'download_file', fake_download)
    monkeypatch.setattr(query_mod, 'log', lambda msg: None)
    return fetched


def test_bricks_source_applies_the_tap_cuts_locally(bricks):
    table = query_ls_dr10((150.0, 2.0), 0.05, stars='keep', source='bricks')
    assert len(table) == 1
    assert table['RA'][0] == pytest.approx(150.0)
    # Data Lab's mag: the nanomaggy flux on the AB scale
    assert table['mag'][0] == pytest.approx(22.5 - 2.5 * np.log10(10.0))
    # only bricks within reach of the cone are fetched; a 404 is skipped
    names = [u.rsplit('/', 1)[-1] for u in bricks]
    assert 'tractor-1500p020.fits' in names and 'tractor-1502p020.fits' in names
    assert not any('2000p300' in n for n in names)
    assert any('/south/tractor/150/' in u for u in bricks)


def test_bricks_source_extended_sources_and_mag_cut(bricks):
    table = query_ls_dr10((150.0, 2.0), 0.05, stars='keep', source='bricks',
                          point_sources=False)
    assert len(table) == 2  # the PSF and the REX source
    assert len(query_ls_dr10((150.0, 2.0), 0.05, stars='keep', source='bricks',
                             mag_max=19.0)) == 0


def test_dr9_north_bricks_read_the_northern_tree(bricks):
    table = query_ls_dr10((150.0, 2.0), 0.05, stars='keep',
                          source='bricks-dr9-north', mag_band='z')
    assert len(table) == 1
    tractor_urls = [u for u in bricks if 'tractor-' in u]
    assert tractor_urls and all('/dr9/north/tractor/150/' in u for u in tractor_urls)


def test_dr9_north_has_no_i_band():
    with pytest.raises(ValueError, match='no i band'):
        query_ls_dr10((150.0, 2.0), 0.01, source='bricks-dr9-north', mag_band='i')


def test_unknown_source_is_refused():
    with pytest.raises(ValueError, match='source must be one of'):
        query_ls_dr10((150.0, 2.0), 0.01, source='sweeps')
