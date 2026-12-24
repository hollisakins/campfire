"""IFU stage 2: observation mode, masks, per-slice background, source mask."""

import functools

import numpy as np
import pytest
from astropy.io import fits

from campfire_pipeline.config import get_stage_config, load_config
from campfire_pipeline.nirspec.ifu import rowoffset, slicebg, sourcemask, stage2
from campfire_pipeline.nirspec.ifu.stage2 import flag_bad_regions
from campfire_pipeline.nirspec.observation import Observation


# --- observation mode, targets, config --------------------------------------

def _write_observations(tmp_path, body):
    path = tmp_path / 'observations.toml'
    path.write_text(body)
    return str(path)


IFU_OBS = """
[qso]
field = "a2744"
program = "bt"
data_subdir = "5015"
mode = "ifu"
files = ["jw05015022001*"]
[qso.stage2]
slice_edge = 3
[qso.stage2.source_mask]
grow = 0.2
[[qso.targets]]
id = 1
ra = 3.58
dec = -30.40
[[qso.targets]]
id = 2
ra = 3.59
dec = -30.41
mask_radius = 0.5
"""


def test_ifu_observation_loads_mode_and_targets(tmp_path, monkeypatch):
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    obs = Observation.load('qso', _write_observations(tmp_path, IFU_OBS))
    assert obs.mode == 'ifu'
    assert [t['id'] for t in obs.targets] == [1, 2]
    assert obs.targets[1]['mask_radius'] == 0.5


def test_observation_defaults_to_msa(tmp_path, monkeypatch):
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    body = '[o]\nfield="f"\nprogram="p"\ndata_subdir="1"\nfiles=["jw00001*"]\n'
    obs = Observation.load('o', _write_observations(tmp_path, body))
    assert obs.mode == 'msa' and obs.targets == []


@pytest.mark.parametrize('bad, message', [
    ('mode = "mos"', 'mode'),
    ('[[o.targets]]\nid = 1\nra = 1.0', 'missing'),
    ('[[o.targets]]\nid = 1\nra = 1.0\ndec = 2.0\nradius = 0.3\na = 0.4\nb = 0.2', 'not both'),
    ('[[o.targets]]\nid = 1\nra = 1.0\ndec = 2.0\na = 0.4', 'needs both'),
    ('[[o.targets]]\nid = 1\nra = 1.0\ndec = 2.0\nradius = 0.0', 'positive'),
    ('[[o.targets]]\nid = 1\nra = 1.0\ndec = 2.0\npoint_source = "yes"', 'true or false'),
    ('[[o.targets]]\nid = 1\nra = 1.0\ndec = 2.0\npoint_source = true\nradius = 0.8', 'circular'),
    ('[[o.targets]]\nid = 1\nra = 1.0\ndec = 2.0\npoint_source = true\na = 0.4\nb = 0.2',
     'circular'),
    ('[[o.targets]]\nid = "a"\nra = 1.0\ndec = 2.0', 'integer'),
    ('[[o.targets]]\nid = 1\nra = 1.0\ndec = 2.0\n[[o.targets]]\nid = 1\nra = 1.0\ndec = 2.0',
     'repeated'),
])
def test_bad_ifu_observation_is_refused(tmp_path, monkeypatch, bad, message):
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    body = f'[o]\nfield="f"\nprogram="p"\ndata_subdir="1"\nfiles=["jw00001*"]\n{bad}\n'
    with pytest.raises(ValueError, match=message):
        Observation.load('o', _write_observations(tmp_path, body))


def test_mode_selects_raw_exposures(tmp_path, monkeypatch):
    """An IFU observation takes NRS_IFU science exposures only: not MSA
    exposures matching its file pattern, and not leakage exposures."""
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    for name, exp_type, imprint in (('a', 'NRS_IFU', False), ('b', 'NRS_IFU', True),
                                    ('c', 'NRS_MSASPEC', False)):
        hdu = fits.PrimaryHDU()
        hdu.header['EXP_TYPE'] = exp_type
        hdu.header['IS_IMPRT'] = imprint
        hdu.writeto(tmp_path / f'jw05015022001_{name}_uncal.fits')
    obs = Observation.load('qso', _write_observations(tmp_path, IFU_OBS))
    found = obs.glob('_uncal.fits', check_exp_type=True, directory=str(tmp_path))
    assert [f.split('_')[-2] for f in found] == ['a']
    obs.mode = 'msa'
    found = obs.glob('_uncal.fits', check_exp_type=True, directory=str(tmp_path))
    assert [f.split('_')[-2] for f in found] == ['c']


def test_ifu_stage_config(tmp_path, monkeypatch):
    """stage1 is the MSA's with the IFU differences; stage2 and stage3 are
    the IFU's own; observation overrides merge into nested tables."""
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    config = load_config(None)
    obs = Observation.load('qso', _write_observations(tmp_path, IFU_OBS))
    s1 = get_stage_config('stage1', config, obs)
    assert s1['flicker_fit_method'] == 'fft'
    assert s1['do_col_1f'] == config['nirspec']['stage1']['do_col_1f']
    s2 = get_stage_config('stage2', config, obs)
    assert s2['slice_edge'] == 3 and s2['failed_open_grow'] == 2
    assert s2['source_mask']['grow'] == 0.2
    assert s2['source_mask']['threshold'] == 3.0
    assert 'extend_g140m_g235m' not in s2
    assert get_stage_config('stage3', config, obs)['outlier']['guard'] == 3.0
    obs.mode = 'msa'
    assert get_stage_config('stage1', config, obs)['flicker_fit_method'] == \
        config['nirspec']['stage1']['flicker_fit_method']


def test_cli_refuses_the_other_modes_commands(tmp_path, monkeypatch):
    import click
    from campfire_pipeline.nirspec import cli
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    obs = Observation.load('qso', _write_observations(tmp_path, IFU_OBS))
    cli._require_mode(obs, 'ifu', 'stage2')
    with pytest.raises(click.UsageError, match='IFU observation'):
        cli._require_mode(obs, 'msa', 'stage2a')
    with pytest.raises(click.UsageError, match='IFU observation'):
        cli._run_ifu({}, obs, 1, False, do_stage2a=True)


# --- masks ------------------------------------------------------------------

def test_flag_bad_regions():
    from stdatamodels.jwst.datamodels import dqflags
    dq = np.zeros((40, 30), np.uint32)
    dq[20, 10] = dqflags.pixel['MSA_FAILED_OPEN']
    in_slice = np.zeros((40, 30), bool)
    in_slice[5:15] = True
    bad = flag_bad_regions(dq, in_slice, failed_open_grow=2, slice_edge=2)
    assert bad[20, 8:13].all() and bad[18:23, 10].all() and not bad[20, 13]
    # two rows at each edge of the slice, none inside it
    assert bad[5:7].all() and bad[13:15].all() and not bad[7:13].any()
    assert not flag_bad_regions(dq * 0, in_slice, 0, 0).any()


# --- per-slice background ---------------------------------------------------

def _slices(n_slices=6, height=12, width=512, gap=4, seed=0):
    rng = np.random.default_rng(seed)
    shape = (n_slices * (height + gap), width)
    slicemap = np.full(shape, -1, int)
    lam = np.full(shape, np.nan)
    for k in range(n_slices):
        rows = slice(k * (height + gap), k * (height + gap) + height)
        slicemap[rows] = k
        lam[rows] = np.linspace(3.0, 5.0, width) + 0.01 * k
    sky = np.where(slicemap >= 0, 1.0 + 0.5 * np.nan_to_num(lam - 3.0) ** 2, np.nan)
    offsets = rng.normal(0, 0.05, n_slices)
    offsets -= np.median(offsets)
    sci = sky + rng.normal(0, 0.02, shape)
    for k in range(n_slices):
        sci[slicemap == k] += offsets[k]
    return sci, lam, slicemap, offsets


def test_slice_background_recovers_offsets():
    sci, lam, slicemap, offsets = _slices()
    model, measured = slicebg.slice_background(
        sci, lam, slicemap, slicemap >= 0, min_slice_pixels=100)
    assert len(measured) == 6
    for k, value in enumerate(offsets):
        assert np.allclose(measured[k], value, atol=0.01)
    assert (model[slicemap < 0] == 0).all()


def test_slice_background_leaves_a_masked_source():
    """A source filling part of one slice is not subtracted when masked, and
    is when it is not: the reason the mask exists."""
    sci, lam, slicemap, offsets = _slices()
    source = (slicemap == 2) & (np.abs(np.arange(sci.shape[0])[:, None] - 38) < 4)
    sci = sci + 0.5 * source
    masked, _ = slicebg.slice_background(sci, lam, slicemap, ~source, min_slice_pixels=100,
                                         min_block_pixels=100)
    unmasked, _ = slicebg.slice_background(sci, lam, slicemap, slicemap >= 0,
                                           min_slice_pixels=100, min_block_pixels=100)
    assert abs(np.median(masked[source]) - offsets[2]) < 0.02
    assert np.median(unmasked[source]) - offsets[2] > 0.1


def test_fixed_pattern_follows_a_sharp_edge():
    """An excess in the first columns of one slice, the same in every
    exposure: wide blocks spread it into the columns next to it, the fixed
    pattern does not."""
    frames = []
    for seed in range(6):
        sci, lam, slicemap, _ = _slices(seed=seed)
        x0 = np.nonzero(slicemap == 2)[1].min()
        edge = (slicemap == 2) & (np.arange(sci.shape[1])[None, :] < x0 + 20)
        frames.append((sci + 0.5 * edge, lam, slicemap))
    use = slicemap >= 0
    pattern = slicebg.fixed_pattern([slicebg.fine_medians(s, l, m, use, fine=4)
                                     for s, l, m in frames])
    fixed = slicebg.pattern_image(pattern, slicemap, fine=4)
    sci, lam, slicemap = frames[0]
    kwargs = dict(block=32, min_slice_pixels=100, min_block_pixels=100)
    plain, _ = slicebg.slice_background(sci, lam, slicemap, use, **kwargs)
    both, _ = slicebg.slice_background(sci, lam, slicemap, use, fixed=fixed, **kwargs)
    clean, _ = slicebg.slice_background(sci - 0.5 * edge, lam, slicemap, use, **kwargs)
    beside = (slicemap == 2) & ~edge & (np.arange(sci.shape[1])[None, :] < x0 + 48)
    assert np.median((plain - clean)[beside]) > 0.1
    assert abs(np.median((both - clean)[beside])) < 0.03
    assert abs(np.median((both - clean)[edge]) - 0.5) < 0.05


def test_slice_background_needs_pixels():
    sci, lam, slicemap, _ = _slices()
    with pytest.raises(ValueError):
        slicebg.slice_background(sci, lam, slicemap, np.zeros(sci.shape, bool))


# --- row offsets ------------------------------------------------------------

def test_odd_even_is_measured_per_amplifier_beside_a_source():
    ny = 1024
    parity = np.where(np.arange(ny) % 2, 1, -1) * np.repeat([0.2, -0.1], 512)
    image = parity[:, None] + np.random.default_rng(0).normal(0, 1, (ny, 256))
    image[300:330] += 50                       # a masked source
    use = np.ones(image.shape, bool)
    use[300:330] = False
    assert np.allclose(rowoffset.odd_even(image, use), parity, atol=0.02)   # masked rows too


def _dithered_samples(n_exp=5, drift=3e-4, flux=0.0, line=0.0, seed=0, mask=0.8):
    """Samples of 8 slices of 30 rows and 16 columns blocks, dithered along and
    across the slices, with a source at (0, 0). Returns ``(samples, drift, light)``."""
    from scipy.ndimage import gaussian_filter1d
    rng = np.random.default_rng(seed)
    ny, factor, err = 512, 200.0, 0.02
    k, y, b = (a.ravel() for a in np.meshgrid(np.arange(8), np.arange(30), np.arange(16),
                                              indexing='ij'))
    row = 20 + 60 * k + y
    lam = 2.0 + 0.05 * b
    truth, exposures, light = np.zeros((n_exp, ny)), [], []
    for i in range(n_exp):
        smooth = gaussian_filter1d(rng.normal(size=ny), 6)
        truth[i] = smooth * drift / smooth.std()
        dx, dy = rng.uniform(-0.25, 0.25, 2)
        east, north = 0.1 * (k - 3.5) + dx, 0.1 * (y - 14.5) + dy
        r = np.hypot(east, north)
        psf = 0.8 * np.exp(-r ** 2 / 2 / 0.07 ** 2) + 0.2 * np.exp(-r ** 2 / 2 / 0.18 ** 2)
        light.append(psf * err * (flux + line * (b == 5)))
        exposures.append(dict(
            row=row, value=light[-1] + factor * truth[i, row] + rng.normal(0, err, row.size),
            err=np.full(row.size, err), factor=np.full(row.size, factor), lam=lam,
            ra=10 + east / 3600, dec=north / 3600, source=(r < mask).astype(float)))
    return exposures, truth, light


@functools.lru_cache(maxsize=None)
def _offsets_without_source():
    return rowoffset.solve(_dithered_samples()[0], 512)


def _flux_moved(flux=0.0, line=0.0):
    """Light within 0.15 arcsec that adding a source moves into the offsets,
    and the light of that source."""
    without, _, _ = _dithered_samples()
    with_source, _, light = _dithered_samples(flux=flux, line=line)
    change = rowoffset.solve(with_source, 512) - _offsets_without_source()
    core = [np.hypot((e['ra'] - 10) * 3600, e['dec'] * 3600) < 0.15 for e in without]
    return (sum((change[i, e['row']] * e['factor'])[c].sum()
                for i, (e, c) in enumerate(zip(without, core))),
            sum(l[c].sum() for l, c in zip(light, core)))


def test_drift_is_recovered_under_a_source():
    exposures, truth, _ = _dithered_samples(flux=8, mask=0.5)
    model = rowoffset.solve(exposures, 512)
    covered = np.zeros(truth.shape, bool)
    for i, e in enumerate(exposures):
        covered[i, np.unique(e['row'][e['source'] > 0])] = True
    assert covered.sum() > 100
    assert np.corrcoef(model[covered], truth[covered])[0, 1] > 0.9
    assert np.std((model - truth)[covered]) < 0.5 * np.std(truth[covered])


@pytest.mark.parametrize('flux', [1, 8, 100])
def test_offsets_take_no_light_from_a_source(flux):
    # (an image that is not solved for moves 3 to 6%)
    moved, light = _flux_moved(flux=flux)
    assert abs(moved / light) < 0.02


def test_blank_part_of_the_mask_is_sky():
    """Rows and image cannot trade a level where the mask covers no light."""
    exposures, truth, _ = _dithered_samples(n_exp=10, flux=8, seed=3)
    model = rowoffset.solve(exposures, 512)
    left = []
    for i, e in enumerate(exposures):
        r = np.hypot((e['ra'] - 10) * 3600, e['dec'] * 3600)
        left.append((e['factor'] * (truth[i] - model[i])[e['row']])[(r > 0.5) & (r < 0.8)])
    assert abs(np.mean(np.concatenate(left))) < 0.1 * 0.02      # of a sample's error


def test_a_narrow_line_makes_no_false_continuum():
    """A line in one sample of 16, as bright as 100 sigma: what it moves is
    compared with a continuum of 8 sigma."""
    moved, light = _flux_moved(line=100)
    continuum = light * 16 * 8 / 100
    assert abs(moved / continuum) < 0.03


def test_row_offsets_are_subtracted_and_put_back(tmp_path, monkeypatch):
    """The whole step on small frames: offsets go out in calibrated units, a
    rerun gives the same frame, and the source keeps its flux."""
    ny, nx = 512, 128
    lam = np.full((ny, nx), np.nan)
    slicemap = np.full((ny, nx), -1)
    for k in range(8):
        slicemap[20 + 60 * k:50 + 60 * k, 16:] = k
    lam[slicemap >= 0] = np.tile(np.linspace(1, 2, nx), (ny, 1))[slicemap >= 0]
    on_source = np.zeros((ny, nx), bool)
    on_source[90:105, 16:] = True
    truth = np.where(slicemap >= 0, 1.0, 0) + 5.0 * on_source
    dec = np.tile(np.arange(ny)[:, None] * 0.1 / 3600, (1, nx))
    monkeypatch.setattr(stage2, '_sky_frame',
                        lambda f, m: (slicemap, on_source, np.full((ny, nx), 10.0), dec, lam))
    files = []
    for i in range(4):
        rng = np.random.default_rng(i)
        offsets = 0.3 * np.where(np.arange(ny) % 2, 1, -1) * (-1) ** i
        rate = (truth + offsets[:, None] + rng.normal(0, 0.2, truth.shape)).astype(np.float32)
        cal = np.where(slicemap >= 0, 7 * rate, np.nan).astype(np.float32)
        path = str(tmp_path / f'jw{i}_nrs1_cal.fits')
        h = fits.Header({'GRATING': 'G235H', 'FILTER': 'F170LP', 'DETECTOR': 'NRS1'})
        err = np.full(truth.shape, 0.2, np.float32)
        fits.HDUList([fits.PrimaryHDU(header=h), fits.ImageHDU(cal, name='SCI'),
                      fits.ImageHDU(7 * err, name='ERR'),
                      fits.ImageHDU(lam, name='WAVELENGTH')]).writeto(path)
        fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(rate, name='SCI'),
                      fits.ImageHDU(err, name='ERR'), fits.ImageHDU(err ** 2, name='VAR_RNOISE'),
                      fits.ImageHDU(np.zeros(truth.shape, np.int32), name='DQ')]
                     ).writeto(path.replace('_cal', '_rate'))
        files.append(path)
    original = fits.getdata(files[0], 'SCI')
    stage2.correct_row_offsets(files, 'mask', smooth=2.0)
    first = fits.getdata(files[0], 'SCI')
    level = lambda sci, rows: np.nanmean(sci[rows, 16:]) / 7
    assert level(original, slice(91, 104, 2)) - level(original, slice(90, 104, 2)) > 0.5
    assert abs(level(first, slice(91, 104, 2)) - level(first, slice(90, 104, 2))) < 0.03
    assert level(first, slice(90, 104)) == pytest.approx(6.0, abs=0.03)
    assert fits.getval(files[0], 'CFROWOFF') is True
    stage2.correct_row_offsets(files, 'mask', smooth=2.0)
    assert np.allclose(fits.getdata(files[0], 'SCI'), first, atol=1e-4, equal_nan=True)


# --- source mask ------------------------------------------------------------

SETTINGS = load_config(None)['nirspec']['ifu']['stage2']['source_mask']


def _samples(ra0=10.0, dec0=-30.0, half=1.5, step=0.1, sources=()):
    """Row samples on a regular grid: Gaussian sources of sigma 0.12 arcsec
    at (east, north) offsets in arcsec."""
    # offsets at the centers of the 0.1 arcsec pixels of the quick image
    off = np.arange(-half + step / 2, half, step)
    east, north = np.meshgrid(off, off)
    value = np.random.default_rng(1).normal(0, 0.01, east.shape)
    for e, n in sources:
        value += np.exp(-((east - e) ** 2 + (north - n) ** 2) / (2 * 0.12 ** 2))
    ra = ra0 + east / 3600 / np.cos(np.radians(dec0))
    dec = dec0 + north / 3600
    return dict(ra=ra.ravel(), dec=dec.ravel(), value=value.ravel(),
                ra_all=ra.ravel(), dec_all=dec.ravel())


def test_sky_grid_is_north_up_and_covers_the_points():
    samples = _samples()
    wcs, shape = sourcemask.sky_grid(samples['ra'], samples['dec'], 0.025, 1.0)
    x, y = wcs.all_world2pix(samples['ra'], samples['dec'], 0)
    assert x.min() > 30 and y.min() > 30 and x.max() < shape[1] - 30 and y.max() < shape[0] - 30
    assert wcs.wcs.cdelt[0] < 0 < wcs.wcs.cdelt[1]


def test_segment_and_grow():
    snr = np.zeros((30, 30))
    snr[5:9, 5:9] = 5
    snr[20, 20] = 9
    seg = sourcemask.segment(snr, 3.0, npixels=4)
    assert seg[5:9, 5:9].all() and not seg[20, 20]
    grown = sourcemask.grow(seg, 2)
    assert grown[3, 6] and grown[10, 8] and not grown[2, 6]
    assert not sourcemask.segment(snr * 0, 3.0, 4).any()


def test_register_recovers_a_shift():
    yy, xx = np.mgrid[:80, :80]
    blob = lambda y, x: np.exp(-((yy - y) ** 2 + (xx - x) ** 2) / (2 * 4.0 ** 2))
    reference = blob(30, 40) + 0.6 * blob(55, 20)
    white = sourcemask.block_mean(blob(34, 34) + 0.6 * blob(59, 14), 4)
    dy, dx, zero, best = sourcemask.register(reference, white, 4, 8)
    assert (dy, dx) == (4, -6) and best > 0.99 > zero


def test_mask_from_targets_only_and_lookup(tmp_path):
    samples = _samples()
    target = dict(id=1, ra=10.0, dec=-30.0)
    hdul = sourcemask.build_source_mask(samples, [], [target], dict(SETTINGS, detect_ifu=False))
    path = tmp_path / 'mask.fits'
    hdul.writeto(path)
    assert hdul[0].header['CFMSKSRC'] == 'targets'
    lookup = sourcemask.SourceMask(str(path))
    radius = SETTINGS['target_radius'] + SETTINGS['grow']
    d = np.array([0.0, radius - 0.05, radius + 0.05, np.nan]) / 3600
    assert lookup(np.full(4, 10.0), -30.0 + d).tolist() == [True, True, False, False]


def test_mask_detects_on_the_ifu_image_without_imaging():
    samples = _samples(sources=[(0.6, -0.5)])
    hdul = sourcemask.build_source_mask(samples, [], [], SETTINGS)
    assert hdul[0].header['CFMSKSRC'] == 'ifu'
    wcs = sourcemask.WCS(hdul['MASK'].header)
    cosd = np.cos(np.radians(-30.0))
    x, y = wcs.all_world2pix(10.0 + 0.6 / 3600 / cosd, -30.0 - 0.5 / 3600, 0)
    mask = hdul['MASK'].data
    assert mask[int(round(float(y))), int(round(float(x)))] == 1
    assert 0 < mask.mean() < 0.2


def test_mask_from_imaging_stays_in_the_imaging_frame(tmp_path):
    """The image has its sources 0.1 arcsec east and 0.15 arcsec south of
    where the IFU WCS puts them: the offset is measured, the correction for
    the IFU WCS is its opposite (added to one the frames already carry), and
    the mask stays on the imaging positions."""
    cosd = np.cos(np.radians(-30.0))
    samples = _samples(sources=[(0.3, 0.2), (-0.8, -0.6)])
    wcs, shape = sourcemask.sky_grid(samples['ra'], samples['dec'], 0.03, 2.0)
    yy, xx = np.mgrid[:shape[0], :shape[1]]
    image = np.random.default_rng(2).normal(0, 0.01, shape)
    for e, n in ((0.3, 0.2), (-0.8, -0.6)):
        sx, sy = wcs.all_world2pix(10.0 + (e + 0.1) / 3600 / cosd, -30.0 + (n - 0.15) / 3600, 0)
        image += np.exp(-((xx - sx) ** 2 + (yy - sy) ** 2) / (2 * 3.0 ** 2))
    paths = []
    for name, data in (('sci', image), ('err', np.full(shape, 0.01))):
        path = tmp_path / f'{name}.fits'
        fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(data.astype(np.float32),
                                                       header=wcs.to_header(), name='SCI')]
                     ).writeto(path)
        paths.append(str(path))
    hdul = sourcemask.build_source_mask(samples, [('f444w', *paths)], [], SETTINGS,
                                        prior=(0.05, 0.02))
    h = hdul[0].header
    assert h['CFMSKSRC'] == 'imaging'
    assert h['CFSHFTX'] == pytest.approx(-0.1, abs=0.026)
    assert h['CFSHFTY'] == pytest.approx(0.15, abs=0.026)
    assert h['CFWCSDX'] == pytest.approx(0.05 + 0.1, abs=0.026)
    assert h['CFWCSDY'] == pytest.approx(0.02 - 0.15, abs=0.026)
    assert h['CFSHFTC1'] > h['CFSHFTC0']
    mwcs = sourcemask.WCS(hdul['MASK'].header)
    x, y = mwcs.all_world2pix(10.0 + 0.4 / 3600 / cosd, -30.0 + 0.05 / 3600, 0)
    assert hdul['MASK'].data[int(round(float(y))), int(round(float(x)))] == 1
    far = mwcs.all_world2pix(10.0 + 0.4 / 3600 / cosd, -30.0 + 1.05 / 3600, 0)
    assert hdul['MASK'].data[int(round(float(far[1]))), int(round(float(far[0])))] == 0


def test_offset_set_by_hand_replaces_the_registration():
    """An offset set by hand is the total from the frames as calibrated: the
    correction is its opposite whatever the frames already carry, and no
    correlation is measured."""
    samples = _samples(sources=[(0.3, 0.2)])
    for prior in ((0.0, 0.0), (0.05, -0.1)):
        h = sourcemask.build_source_mask(samples, [], [], dict(SETTINGS, offset=[0.02, -0.17]),
                                         prior=prior)[0].header
        assert h['CFSHFTMN']
        assert h['CFSHFTX'] == pytest.approx(0.02 + prior[0])
        assert h['CFSHFTY'] == pytest.approx(-0.17 + prior[1])
        assert (h['CFWCSDX'], h['CFWCSDY']) == pytest.approx((-0.02, 0.17))
        assert h['CFSHFTC1'] == 0.0


def test_offset_set_by_hand_moves_detections_on_the_ifu_image():
    """Without imaging, the detections on the quick image are where the IFU
    WCS puts the source: an offset set by hand moves them to where it is."""
    cosd = np.cos(np.radians(-30.0))
    samples = _samples(sources=[(0.3, 0.2)])
    hdul = sourcemask.build_source_mask(samples, [], [], dict(SETTINGS, offset=[0.2, -0.1]))
    det = np.nan_to_num(hdul['DETECT'].data, nan=-np.inf)
    y, x = np.unravel_index(np.argmax(det), det.shape)
    ra, dec = sourcemask.WCS(hdul['DETECT'].header).all_pix2world(x, y, 0)
    east, north = (float(ra) - 10.0) * 3600 * cosd, (float(dec) + 30.0) * 3600
    assert (east, north) == pytest.approx((0.3 - 0.2, 0.2 + 0.1), abs=0.06)


def _ifu_like_file(path):
    """A small IFUImageModel whose WCS gives (ra, dec, wavelength), like a
    NIRSpec IFU frame's, through two frames."""
    from astropy import coordinates as coord, units as u
    from astropy.modeling import models
    from gwcs import coordinate_frames as cf, wcs as gwcs_wcs
    from stdatamodels.jwst import datamodels

    det = cf.Frame2D(name='detector', axes_order=(0, 1), unit=(u.pix, u.pix))
    mid = cf.Frame2D(name='v2v3vacorr', axes_order=(0, 1), unit=(u.pix, u.pix))
    sky = cf.CelestialFrame(name='sky', axes_order=(0, 1), reference_frame=coord.ICRS())
    spec = cf.SpectralFrame(name='spectral', axes_order=(2,), unit=(u.micron,))
    world = cf.CompositeFrame([sky, spec], name='world')
    to_sky = (models.Mapping((0, 1, 0)) | (models.Shift(10.0) & models.Shift(-30.0)
              & (models.Scale(0.001) | models.Shift(3.0))))
    to_sky.inverse = models.Mapping((0, 1), n_inputs=3) | (models.Shift(-10.0) & models.Shift(30.0))
    w = gwcs_wcs.WCS([(det, models.Shift(0) & models.Shift(0)), (mid, to_sky), (world, None)])
    model = datamodels.IFUImageModel(np.zeros((4, 4), np.float32))
    model.meta.wcs = w
    model.meta.wcsinfo.dec_ref = -30.0
    model.save(path)
    with fits.open(path, mode='update') as hdul:
        hdul.append(fits.ImageHDU(np.ones((4, 4), np.float32), name='CFSLCBG'))


def test_shift_wcs_moves_the_sky_not_the_wavelength(tmp_path):
    from stdatamodels.jwst import datamodels

    path = str(tmp_path / 'x_cal.fits')
    _ifu_like_file(path)
    with datamodels.open(path) as m:
        ra0, dec0, lam0 = m.meta.wcs(1.0, 2.0)
    assert stage2.shift_wcs(path, 0.2, -0.125)
    assert not stage2.shift_wcs(path, 0.2, -0.125)        # already carried
    assert stage2.shift_wcs(path, 0.3, -0.1)              # only the difference is added
    with datamodels.open(path) as m:
        ra1, dec1, lam1 = m.meta.wcs(1.0, 2.0)
    cosd = np.cos(np.radians(-30.0))
    assert (ra1 - ra0) * 3600 * cosd == pytest.approx(0.3, abs=1e-6)
    assert (dec1 - dec0) * 3600 == pytest.approx(-0.1, abs=1e-6)
    assert lam1 == lam0
    assert stage2.wcs_correction(path) == (0.3, -0.1)
    with fits.open(path) as hdul:
        assert 'CFSLCBG' in hdul                           # extensions are kept


def test_row_samples_are_medians_along_rows():
    slicemap = np.full((6, 200), -1)
    slicemap[1:3] = 0
    slicemap[4:6] = 1
    residual = np.ones((6, 200))
    residual[1] = 3.0
    residual[1, :20] = 1e4          # a cosmic ray does not move the median
    residual[4, 100:] = np.nan      # too few pixels in this row
    residual[4, :160] = np.nan
    ra = np.tile(np.arange(200.0), (6, 1))
    dec = np.tile(np.arange(6.0)[:, None], (1, 200))
    r, d, v = sourcemask.row_samples(residual, slicemap, ra, dec)
    assert d.tolist() == [1.0, 2.0, 5.0] and v.tolist() == [3.0, 1.0, 1.0]


def test_register_frames_applies_the_mask_correction(tmp_path, monkeypatch):
    """Frames get the mask's WCS correction whichever stage builds the mask,
    and an existing mask is reused."""
    from types import SimpleNamespace

    obs = SimpleNamespace(name='o', workspace_dir=str(tmp_path), targets=[],
                          glob=lambda suffix: [])
    built, shifted = [], []

    def fake_mask(obs, cal_files, settings, root, n_processes=1):
        path = tmp_path / 'o_srcmask.fits'
        h = fits.Header()
        h['CFWCSDX'], h['CFWCSDY'] = -0.2, 0.125
        fits.PrimaryHDU(header=h).writeto(path, overwrite=True)
        built.append(cal_files)
        return str(path)

    monkeypatch.setattr(stage2, 'make_source_mask', fake_mask)
    monkeypatch.setattr(stage2, 'shift_wcs',
                        lambda f, east, north: shifted.append((f, east, north)) or True)
    cal = ['a_cal.fits', 'b_cal.fits']
    mask, rebuilt, moved = stage2.register_frames(obs, cal, {}, str(tmp_path))
    assert rebuilt and moved and built == [cal]
    assert shifted == [(f, -0.2, 0.125) for f in cal]

    shifted.clear()
    _, rebuilt, _ = stage2.register_frames(obs, cal, {}, str(tmp_path))
    assert not rebuilt and len(built) == 1
    assert shifted == [(f, -0.2, 0.125) for f in cal]

    # an offset set by hand that the mask does not carry rebuilds it
    _, rebuilt, _ = stage2.register_frames(obs, cal, {'offset': [0.2, -0.125]}, str(tmp_path))
    assert not rebuilt and len(built) == 1
    _, rebuilt, _ = stage2.register_frames(obs, cal, {'offset': [0.1, 0.0]}, str(tmp_path))
    assert rebuilt and len(built) == 2

# --- calibration of the rate files -------------------------------------------

def _calibrate(monkeypatch, tmp_path, spec2, **kwargs):
    from campfire_pipeline.common import crds_prefetch
    rates = [str(tmp_path / f'jw{i}_nrs1_rate.fits') for i in range(3)]
    fetched = []
    monkeypatch.setattr(crds_prefetch, 'prefetch_references',
                        lambda files, name: fetched.append((list(files), name)))
    monkeypatch.setattr(stage2, 'run_spec2_single', spec2)
    return rates, fetched, lambda: stage2.calibrate(rates, **kwargs)


def test_references_are_fetched_for_the_uncalibrated_exposures(monkeypatch, tmp_path):
    rates, fetched, run = _calibrate(
        monkeypatch, tmp_path,
        lambda f, **k: None if 'jw2' in f else f.replace('_rate', '_cal'))
    (tmp_path / 'jw0_nrs1_cal.fits').write_bytes(b'')
    # jw2 has no data on the detector: skipped, not a failure
    assert run() == [f.replace('_rate', '_cal') for f in rates[:2]]
    assert fetched == [(rates[1:], 'Spec2Pipeline')]


def test_a_failed_exposure_stops_stage2_after_the_others(monkeypatch, tmp_path):
    tried = []

    def spec2(f, **k):
        tried.append(f)
        if 'jw0' in f:
            raise FileNotFoundError('sflat')
        return f.replace('_rate', '_cal')
    rates, _, run = _calibrate(monkeypatch, tmp_path, spec2)
    with pytest.raises(RuntimeError, match='1 of 3 rate files failed.*\n.*jw0_nrs1_rate.*sflat'):
        run()
    assert tried == rates


def test_a_failed_rerun_leaves_no_old_calibrated_file(monkeypatch, tmp_path):
    from jwst.pipeline import Spec2Pipeline
    old = tmp_path / 'jw0_nrs1_cal.fits'
    old.write_bytes(b'old')

    def boom(*a, **k):
        raise FileNotFoundError('sflat')
    monkeypatch.setattr(Spec2Pipeline, 'call', boom)
    with pytest.raises(FileNotFoundError):
        stage2.run_spec2_single(str(tmp_path / 'jw0_nrs1_rate.fits'), overwrite=True)
    assert not old.exists()


def test_prefetch_downloads_each_set_of_references_once(monkeypatch):
    from campfire_pipeline.common import crds_prefetch as cp
    fetched = []
    monkeypatch.setattr(cp, 'pipeline_reftypes', lambda name: ['sflat', 'area', 'pars-x'])
    monkeypatch.setattr(cp, 'crds_params', lambda f: {'grating': f[0]})
    monkeypatch.setattr(cp, 'recommend', lambda p, types: {
        'sflat': f"sflat_{p['grating']}.fits", 'area': 'area.fits', 'pars-x': 'N/A'})
    monkeypatch.setattr(cp, 'fetch', lambda p, types, name: fetched.append((name, types)))
    cp.prefetch_references(['a1', 'a2', 'b1'], 'Spec2Pipeline')
    assert fetched == [('a1', ['area', 'sflat']), ('b1', ['area', 'sflat'])]
