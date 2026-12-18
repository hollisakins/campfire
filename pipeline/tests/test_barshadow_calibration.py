"""Unit tests for the empirical bar-shadow derivation (synthetic inputs, no data, no CRDS)."""
import numpy as np
import pytest
from astropy.io import fits

from campfire_pipeline.nirspec import barshadow_calibration as B


def test_other_source_columns_count_secondary_sources(tmp_path):
    """A shutter holding a secondary source (background 'N', primary_source 'N') is cut
    from the empty shutters, as step 1 cuts it; at another dither point it is empty."""
    from types import SimpleNamespace
    from astropy.table import Table
    rows = Table(rows=[(1, 7, 1, 1001, 20, 'N', 'Y'), (1, 7, 1, 1001, 21, 'Y', 'N'),
                       (1, 7, 1, 2002, 22, 'N', 'N'), (1, 7, 2, 1001, 21, 'N', 'Y'),
                       (1, 7, 2, 1001, 20, 'Y', 'N'), (1, 7, 2, 1001, 22, 'Y', 'N')],
                 names=('msa_metadata_id', 'slitlet_id', 'dither_point_index', 'source_id', 'shutter_column',
                        'background', 'primary_source'))
    fits.HDUList([fits.PrimaryHDU(), fits.BinTableHDU(Table({'source_id': [1001]}), name='SOURCE_INFO'),
                  fits.BinTableHDU(rows, name='SHUTTER_INFO')]).writeto(tmp_path / 'jw_msa.fits')
    hdu = fits.PrimaryHDU()
    hdu.header['MSAMETFL'] = 'jw_msa.fits'
    hdu.writeto(tmp_path / 'jw_rate.fits')
    c = SimpleNamespace(rate_path=str(tmp_path / 'jw_rate.fits'), workspace=str(tmp_path), msametid=1, dither=1,
                        source_id=1001)
    assert B._other_source_columns(c, 7) == (20, [22], [20, 21, 22])
    c.dither = 2
    assert B._other_source_columns(c, 7) == (21, [], [20, 21, 22])
    c.source_id, c.dither = 0, 1                                        # a background slitlet's view
    assert B._other_source_columns(c, 7) == (None, [20, 22], [20, 21, 22])


def test_segment_map_three_shutter_slitlet():
    # state '1x1': shutters 0 (open), 1 (source), 2 (open); margins at j = -1 and j = 3
    j = np.array([0, 0, 1, 1, 2, 2, -1, 3, 3])
    f = np.array([-0.3, 0.2, -0.1, 0.1, -0.2, 0.4, -0.1, -0.4, 0.3])
    seg, y = B.segment_map(j, f, '1x1')
    S = B.SEGMENTS
    assert seg[0] == S.index('edge_lower') and y[0] == pytest.approx(-0.3)      # closed below the first shutter
    assert seg[1] == S.index('bar_lower') and y[1] == pytest.approx(0.2 - 1.0)  # bar between shutter 0 and the source
    assert seg[2] == S.index('bar_upper') and y[2] == pytest.approx(-0.1)       # the source shutter still maps (caller excludes it)
    assert seg[3] == S.index('bar_lower')
    assert seg[4] == S.index('bar_upper') and y[4] == pytest.approx(-0.2)
    assert seg[5] == S.index('edge_upper') and y[5] == pytest.approx(0.4)       # closed above the last shutter
    assert seg[6] == S.index('edge_lower') and y[6] == pytest.approx(-1.1)      # margin below
    assert seg[7] == S.index('edge_upper') and y[7] == pytest.approx(0.6)       # margin above
    assert seg[8] == S.index('edge_upper') and y[8] == pytest.approx(1.3)


def test_segment_map_closed_shutter_inside():
    # '1x01': shutter 2 is closed; shutter 3's lower half faces a closed shutter -> outer edge
    seg, y = B.segment_map(np.array([2, 3, 1]), np.array([-0.2, -0.2, 0.3]), '1x01')
    S = B.SEGMENTS
    assert seg[0] == -1                                   # closed shutter measures nothing
    assert seg[1] == S.index('edge_lower')
    assert seg[2] == S.index('edge_upper')                # the source's upper half faces the closed shutter


def _trapezoid(y, half_open=0.3, floor=0.45):
    """A shutter profile: 1 inside |y| < half_open, linear to the floor at the bar."""
    a = np.abs(y - np.rint(y))
    return np.clip(1 - (a - half_open) / (0.5 - half_open) * (1 - floor), floor, 1.0)


def _synthetic_cells(grid, profile_fn, n=200, sigma=0.02, n_of=None):
    """Histogram cells (seg, ybin, col, N_HIST) sampled from a known profile; ``n_of(yc)``
    overrides the samples per column of a row."""
    total = np.zeros((len(B.SEGMENTS), len(B.Y_CENTRES), grid.n_w, B.N_HIST), np.int32)
    rng = np.random.default_rng(1)
    cols = np.arange(grid.n_w)
    for si, name in enumerate(B.SEGMENTS):
        lo, hi = {'edge_lower': (-1, 0), 'edge_upper': (0, 1), 'bar_lower': (-1, -0.5), 'bar_upper': (-0.5, 0)}[name]
        for bi, yc in enumerate(B.Y_CENTRES):
            if not (lo <= yc <= hi):
                continue
            m = n_of(yc) if n_of is not None else n
            samples = profile_fn(yc) + rng.normal(0, sigma, size=(m, grid.n_w))
            np.add.at(total[si, bi], (np.broadcast_to(cols, samples.shape), B.hist_slot(samples)), 1)
    return total


def test_build_tables_reproduces_a_known_profile():
    grid = B.Grid(w0=1e-6, dw=0.05e-6, n_w=21, y0=-1.0, dy=0.002, n_y=1001)
    total = _synthetic_cells(grid, _trapezoid)
    t = B.build_tables(total, grid, smooth_cols=0, n_min=20)
    rows = grid.rows
    truth = _trapezoid(rows)
    for key in ('data1x1', 'data1x3'):
        arr = t[key]
        inside = np.abs(rows - np.rint(rows)) < 0.48
        assert np.nanmax(np.abs(arr[inside, 10] - truth[inside])) < 0.02, key
        assert np.nanmean(arr[np.abs(rows) < 0.1, :]) == pytest.approx(1.0, abs=0.01)   # normalised at the centre
    # the upper half of DATA1X3 mirrors the lower half
    d3 = t['data1x3']
    assert np.allclose(d3[rows > 0.01][:, 5], d3[rows < -0.01][::-1][: (rows > 0.01).sum()][:, 5], atol=1e-6)


def test_build_tables_margin_rows_follow_the_collapsed_profile():
    """Beyond the outer shutter edge a cutout has one or two pixel rows, too few per
    wavelength column, so those rows must take the wavelength-collapsed decline, not a
    constant floor."""
    grid = B.Grid(w0=1e-6, dw=0.05e-6, n_w=21, y0=-1.0, dy=0.002, n_y=1001)
    decline = lambda y: np.where(np.abs(y) > 0.5, 0.2 * np.exp(-(np.abs(y) - 0.5) / 0.05), _trapezoid(y))
    # the margin rows: 2 samples per column (42 in the collapse), below n_min=20 per column
    total = _synthetic_cells(grid, decline, n=200, n_of=lambda yc: 2 if yc < -0.55 else 200)
    t = B.build_tables(total, grid, smooth_cols=0, n_min=20)
    rows = grid.rows
    far = rows < -0.7
    assert np.nanmax(t['data1x1'][far, 10]) < 0.03          # follows the decline, not a 0.2 floor
    near = (rows > -0.6) & (rows < -0.56)
    assert np.allclose(t['data1x1'][near, 10], decline(rows[near]), atol=0.03)


def test_cell_median_is_unbiased_where_the_noise_exceeds_the_value():
    """Beyond the outer shutter edge the true ratio is a few per cent and a faint-sky pixel
    scatters by ~0.5 of the sky: a mean clipped to (-0.5, 2.5) comes out near 0.2, the
    histogram median at the true value. Outliers far outside the range count for the rank."""
    rng = np.random.default_rng(3)
    x = 0.04 + rng.normal(0, 0.5, 20000)
    x[:200] = 50.0                                   # cosmic rays: overflow
    acc = np.zeros(B.N_HIST, np.int64)
    np.add.at(acc, B.hist_slot(x), 1)
    med, var = B.cell_stats(acc[None, :], n_min=20)
    clipped = x[(x > -0.5) & (x < 2.5)].mean()
    assert clipped > 0.15                            # the old statistic's bias
    assert med[0] == pytest.approx(0.04 + 0.5 * 0.0125, abs=0.015)   # 1 % in overflow moves the median by 0.0125 sigma
    assert np.sqrt(var[0]) == pytest.approx(np.sqrt(np.pi / 2) * 0.5 / np.sqrt(20000), rel=0.1)
    assert B.cell_counts(acc[None, :])[0] == 20000


def test_profile_selection_admits_the_margin_on_the_shutter_it_borders():
    """A margin pixel's own shutter is the closed neighbour (never clean); it enters the
    cells on the open shutter beside it. Pixels of an unclean shutter and its margin stay out."""
    state = '11x'                      # shutters j = 0, 1, 2 (kx = 2): k = j - 2
    #           margin below | shutter 0 | shutter 1 | margin above (beyond the source shutter)
    j = np.array([-1, -1, 0, 0, 1, 1, 3])
    k = j - 2
    f = np.array([0.4, -0.3, -0.4, 0.2, -0.4, 0.3, -0.4])
    seg, yseg = B.segment_map(j, f, state)
    p = dict(k=k, j=j, seg=seg, state=state)
    col = np.zeros(j.size, int)
    ok = B.profile_selection(p, col, clean_k={-2, -1})
    assert ok.tolist() == [True, True, True, True, True, True, False]
    ok = B.profile_selection(p, col, clean_k={-1})
    assert ok.tolist() == [False, False, False, False, True, True, False]
    # the margin below the slitlet measures the lower outer edge, below its shutter's rows
    assert seg[0] == B.SEGMENTS.index('edge_lower') and yseg[0] == pytest.approx(-0.6)


def test_evaluate_table_reads_the_right_rows():
    grid = B.Grid(w0=1e-6, dw=0.05e-6, n_w=21, y0=-1.0, dy=0.002, n_y=1001)
    d1 = np.tile(np.linspace(0, 1, grid.n_y)[:, None], (1, grid.n_w))     # value == (row+1)/2
    d3 = np.tile(np.linspace(2, 3, grid.n_y)[:, None], (1, grid.n_w))
    table = dict(data1x1=d1, data1x3=d3, grid=grid)
    S = B.SEGMENTS
    v = B.evaluate_table(table, np.array([S.index('edge_lower'), S.index('edge_upper'), S.index('bar_lower')]),
                         np.array([-0.5, 0.5, -0.75]), np.array([1.5, 1.5, 1.5]))
    assert v[0] == pytest.approx(0.25, abs=1e-3)
    assert v[1] == pytest.approx(0.75, abs=1e-3)
    assert v[2] == pytest.approx(2.125, abs=1e-3)


def test_pool_sky_rejects_a_scaled_shutter():
    grid = B.Grid(w0=1e-6, dw=0.05e-6, n_w=21, y0=-1.0, dy=0.002, n_y=1001)
    base = np.linspace(0.2, 1.0, grid.n_w)
    shutters = {('a', i): (base * (1 + 0.01 * (i % 3)), np.full(grid.n_w, 30)) for i in range(12)}
    shutters[('bad', 0)] = (base * 1.5, np.full(grid.n_w, 30))
    sky, n, scales = B.pool_sky(shutters, grid)
    assert not scales[('bad', 0)][1]
    assert sum(cl for _, cl in scales.values()) == 12
    assert np.allclose(sky, base, rtol=0.02)


def test_write_reference_roundtrip(tmp_path):
    grid = B.Grid(w0=1e-6, dw=0.05e-6, n_w=21, y0=-1.0, dy=0.002, n_y=1001)
    # a synthetic template in the CRDS layout
    hdus = [fits.PrimaryHDU()]
    hdus[0].header['REFTYPE'] = 'BARSHADOW'; hdus[0].header['PEDIGREE'] = 'INFLIGHT 2022-01-01 2023-01-01'
    for name in ('DATA1X1', 'VAR1X1', 'DATA1X3', 'VAR1X3'):
        h = fits.ImageHDU(data=np.ones((grid.n_y, grid.n_w)), name=name)
        h.header['CRVAL1'] = grid.w0; h.header['CDELT1'] = grid.dw; h.header['CRPIX1'] = 1.0
        h.header['CRVAL2'] = grid.y0; h.header['CDELT2'] = grid.dy; h.header['CRPIX2'] = 1.0
        hdus.append(h)
    template = tmp_path / 'template.fits'; fits.HDUList(hdus).writeto(template)
    total = _synthetic_cells(grid, _trapezoid)
    t = B.build_tables(total, grid, smooth_cols=0)
    out = tmp_path / 'empirical.fits'
    B.write_reference(t, str(template), str(out), dict(observations=['obs_a', 'obs_b'], n_pixels=123, n_shutters=4,
                                                       version='0.0.test', options=dict(grating='PRISM')))
    with fits.open(out) as h:
        assert [x.name for x in h] == ['PRIMARY', 'DATA1X1', 'VAR1X1', 'DATA1X3', 'VAR1X3']
        assert h[0].header['CFBSNOBS'] == 2 and h[0].header['CFBSNPIX'] == 123
        assert any('observation: obs_a' in str(c) for c in h[0].header['HISTORY'])
        assert h['DATA1X1'].header['CRVAL2'] == -1.0 and h['DATA1X1'].data.dtype.itemsize == 4
    back = B.load_table(str(out))
    assert back['grid'].n_w == grid.n_w
    assert np.allclose(back['data1x1'], t['data1x1'], atol=1e-6)

    # a widened axis: same columns and first wavelength, CDELT1 stretched to the new red end,
    # written into every image's header so lookups (and jwst) read the new wavelengths
    wide = B.widened_grid(grid, 5.3)
    assert wide.n_w == grid.n_w and wide.w0 == grid.w0
    assert wide.wavelengths_um[-1] == pytest.approx(5.3)
    assert B.widened_grid(grid, 1.5) is grid                     # the template already reaches it
    t = B.build_tables(_synthetic_cells(wide, _trapezoid), wide, smooth_cols=0)
    B.write_reference(t, str(template), str(out), dict(observations=['obs_a'], options={}))
    with fits.open(out) as h:
        for name in ('DATA1X1', 'VAR1X1', 'DATA1X3', 'VAR1X3'):
            assert h[name].header['CDELT1'] == pytest.approx(wide.dw) and h[name].header['NAXIS1'] == grid.n_w
        assert any('widened' in str(c) for c in h[0].header['HISTORY'])
    assert B.load_table(str(out))['grid'].wavelengths_um[-1] == pytest.approx(5.3)



def _broadening_profile(n_rows=40, n_cols=60, noise_red=0.08, seed=1):
    """A segment's cells whose edge broadens with wavelength (one shape change, amplitude
    linear in the column), measured to column 45 with the noise growing as on G140M's
    extended range (0.3 % of the open level in the blue, ~8 % at the last column)."""
    rng = np.random.default_rng(seed)
    y = np.linspace(-0.5, 0.5, n_rows)
    t0 = 1 / (1 + np.exp(-y / 0.08)); t1 = np.exp(-0.5 * (y / 0.08) ** 2)
    amp = np.linspace(0.0, 0.1, n_cols)
    truth = t0[:, None] + t1[:, None] * amp[None, :]
    sigma = 0.003 + noise_red * (np.arange(n_cols) / 45.0) ** 2
    var = np.broadcast_to(sigma ** 2, truth.shape).copy()
    prof = truth + rng.normal(0, 1, truth.shape) * np.sqrt(var)
    prof[:, 46:] = np.nan; var[:, 46:] = np.nan
    return prof, var, truth


def test_low_rank_fit_keeps_the_red_noise_out_and_holds_past_the_data():
    prof, var, truth = _broadening_profile()
    out, vout, rows = B._low_rank_lambda(prof, var, rank=1, deg=3)
    assert rows.all()
    red = slice(35, 46)
    rms = lambda a: np.sqrt(np.nanmean(a ** 2))                              # noqa: E731
    assert rms(out[:, red] - truth[:, red]) < 0.15 * rms(prof[:, red] - truth[:, red])
    assert np.allclose(out[:, 46:], out[:, [45]])                             # held, not extrapolated
    assert np.abs(out[:, :30] - truth[:, :30]).max() < 0.015


def test_weighted_smoothing_ignores_a_noisy_last_column():
    prof = np.full((3, 20), 0.8); var = np.full((3, 20), 1e-4)
    prof[:, 15] = 2.0; var[:, 15] = 1.0                                       # one bad, uncertain column
    prof[:, 16:] = np.nan; var[:, 16:] = np.nan                               # nothing measured past it
    plain, _ = B._fill_and_smooth(prof, var, 2.0)
    weighted, _ = B._fill_and_smooth(prof, var, 2.0, weighted=True)
    assert np.allclose(weighted, 0.8, atol=0.01)
    assert plain[:, -1].min() > 1.4                                           # the fill repeats the bad column


def test_canonical_names_with_a_base36_sequence():
    # the activity counts 1..9, a..z: an observation with more than nine exposure sequences has 0410b, 0410f, ...
    for name, root in (('jw12497004001_04109_00001_nrs1_10059.fits', 'jw12497004001_04109'),
                       ('jw12497004001_0410f_00003_nrs2_4210.fits', 'jw12497004001_0410f')):
        m = B.CANONICAL_RE.match(name)
        assert m is not None and m.group(1) == root
    assert B.CANONICAL_RE.match('jw12497004001_0410f_00001_nrs1_rate.fits') is None


def test_surface_brightness_factor_follows_the_units():
    # a canonical is MJy per pixel, a background slitlet of the bkgslits file MJy/sr
    assert B.surface_brightness_factor('MJy', 5e-13) == pytest.approx(2e12)
    assert B.surface_brightness_factor('MJy/sr', 5e-13) == 1.0
