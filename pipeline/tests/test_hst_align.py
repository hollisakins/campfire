"""HST align step on synthetic exposures: solve, write-back, backup, re-run.

Two ACS-shaped exposures (two detector files each) with compact sources rendered through
a true WCS; the headers carry a WCS that is off by a known shift and roll, and
the second exposure by a further 30 mas of its own. The reference catalog is the
truth.
"""

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table
from astropy.wcs import WCS

pytest.importorskip('tweakwcs')
pytest.importorskip('sep')

from campfire_pipeline.common import cfp  # noqa: E402
from campfire_pipeline import config as _config  # noqa: E402
from campfire_pipeline.hst.exposure import open_detector  # noqa: E402
from campfire_pipeline.hst.steps import align as _align  # noqa: E402
from campfire_pipeline.hst.steps.align import (  # noqa: E402
    ALIGN_SUFFIX, _BACKUP,
)

_CHIPS = (('wfc2', (180.0, 310.0)), ('wfc1', (180.0, -10.0)))


def align_visit(files, refcat, key, refcat_hash=None, config=None):
    """The step with the shipped ``[acswfc.align]`` and *config* on top."""
    cfg = dict(_config._load_package_defaults()['acswfc']['align'])
    cfg.update(config or {})
    return _align.align_visit(files, refcat, key=key, config=cfg,
                              refcat_hash=refcat_hash)

_NX, _NY, _S, _T = 360, 300, 0.05, 500.0
_ERR = dict(dra=0.35, ddec=-0.20, roll=0.02)        # arcsec, arcsec, degrees
_EXTRA = (0.024, -0.018)                            # second exposure only, arcsec


def _cards(crpix, crval, roll_deg, perturbed, extra=(0.0, 0.0)):
    s = _S / 3600.0
    ra0, dec0 = crval
    if perturbed:
        ra0 += (_ERR['dra'] + extra[0]) / 3600.0 / np.cos(np.radians(dec0))
        dec0 += (_ERR['ddec'] + extra[1]) / 3600.0
        roll_deg += _ERR['roll']
    t = np.radians(roll_deg)
    return {
        'CTYPE1': 'RA---TAN-SIP', 'CTYPE2': 'DEC--TAN-SIP',
        'CRPIX1': crpix[0], 'CRPIX2': crpix[1], 'CRVAL1': ra0, 'CRVAL2': dec0,
        'CD1_1': -s * np.cos(t), 'CD1_2': s * np.sin(t),
        'CD2_1': s * np.sin(t), 'CD2_2': s * np.cos(t),
        'A_ORDER': 2, 'B_ORDER': 2, 'A_2_0': 1e-6, 'A_0_2': 0.0, 'A_1_1': 0.0,
        'B_2_0': 0.0, 'B_0_2': 1e-6, 'B_1_1': 0.0,
    }


def _true_wcs(crpix, crval):
    h = dict(_cards(crpix, crval, 20.0, perturbed=False), NAXIS=2,
             NAXIS1=_NX, NAXIS2=_NY)
    return WCS(h)


def _exposure(folder, rootname, dither, rng, sky_sources, extra=(0.0, 0.0)):
    """Write the two canonical detector files of one exposure; the headers
    carry the perturbed WCS. Returns ``(files, crval)``."""
    crval = (40.0 + dither[0] / 3600.0, 26.0 + dither[1] / 3600.0)
    yy, xx = np.mgrid[:_NY, :_NX]
    files = []
    for chip, crpix in _CHIPS:
        primary = fits.PrimaryHDU()
        primary.header.update({'INSTRUME': 'ACS', 'DETECTOR': 'WFC',
                               'ROOTNAME': rootname, 'FILTER1': 'CLEAR1L',
                               'FILTER2': 'F814W', 'EXPTIME': _T,
                               'XPOSURE': _T, 'CFINSTR': 'acswfc',
                               'EXPSTART': 59000.0, 'EXPEND': 59000.006})
        w = _true_wcs(crpix, crval)
        x, y = w.all_world2pix(sky_sources[:, 0], sky_sources[:, 1], 0)
        sci = rng.normal(0, 7.0, (_NY, _NX))
        for xs, ys, f in zip(x, y, sky_sources[:, 2]):
            if -5 < xs < _NX + 5 and -5 < ys < _NY + 5:
                sci += f * np.exp(-0.5 * ((xx - xs) ** 2 + (yy - ys) ** 2) / 1.1 ** 2)
        hdus = [primary, fits.ImageHDU(sci.astype('float32'), name='SCI')]
        hdus[1].header.update(_cards(crpix, crval, 20.0, perturbed=True,
                                     extra=extra))
        hdus[1].header.update({'BUNIT': 'MJy/sr', 'PHOTMJSR': 1.0,
                               'PIXAR_A2': _S ** 2, 'WCSNAME': 'IDC_test'})
        zeros = np.zeros((_NY, _NX))
        hdus += [fits.ImageHDU(zeros.astype('uint32'), name='DQ'),
                 fits.ImageHDU(np.full((_NY, _NX), 49.0, 'float32'),
                               name='VAR_RNOISE'),
                 fits.ImageHDU(np.clip(sci, 0, None).astype('float32'),
                               name='VAR_POISSON'),
                 fits.ImageHDU(zeros.astype('int16'), name='DQ_HST')]
        path = str(folder / f'{rootname}_{chip}.fits')
        fits.HDUList(hdus).writeto(path)
        files.append(path)
    return files, crval


@pytest.fixture
def visit(tmp_path):
    rng = np.random.default_rng(5)
    # sources over the ~18" x 30" footprint of the two chips
    n = 90
    dra = rng.uniform(-13, 13, n)
    ddec = rng.uniform(-18, 18, n)
    flux = rng.uniform(800, 6000, n)
    sky = np.column_stack([40.0 + dra / 3600.0 / np.cos(np.radians(26.0)),
                           26.0 + ddec / 3600.0, flux])
    files, crvals = [], {}
    for root, dither, extra in (('jal01aaq', (0.0, 0.0), (0.0, 0.0)),
                                ('jal01abq', (0.6, 0.35), _EXTRA)):
        made, crval = _exposure(tmp_path, root, dither, rng, sky, extra=extra)
        for path in made:
            crvals[path] = crval
        files.extend(made)
    refcat = Table({'RA': sky[:, 0], 'DEC': sky[:, 1]})
    return files, refcat, crvals


def _offset_from_truth(path, crval):
    """Largest sky offset (arcsec) between a detector file's WCS and the
    true WCS, sampled over the detector."""
    crpix = dict(_CHIPS)[path.rsplit('_', 1)[1].removesuffix('.fits')]
    x = np.array([20.0, 340.0, 20.0, 340.0, 180.0])
    y = np.array([20.0, 20.0, 280.0, 280.0, 150.0])
    ra, dec = open_detector(path).pixel_to_world(x, y)
    tra, tdec = _true_wcs(crpix, crval).all_pix2world(x, y, 0)
    off = np.hypot((ra - tra) * np.cos(np.radians(26.0)), dec - tdec) * 3600.0
    return float(off.max())


def test_align_visit_corrects_and_records(visit):
    files, refcat, crvals = visit
    assert all(0.3 < _offset_from_truth(f, crvals[f]) < 0.6 for f in files)

    sol = align_visit(files, refcat, key='jal01', refcat_hash='abc123')
    assert sol.status == 'SOLVED'
    assert len(sol.detectors) == 4                 # 2 exposures x 2 chips, one pool

    tokens = []
    for f in files:
        assert _offset_from_truth(f, crvals[f]) < 0.005          # 5 mas
        value = cfp.step_value(f, 'CFP_ALGN', keyset=cfp.HST)
        assert value.startswith('fit=') and 'pool=visit' in value
        assert 'rc=abc123' in value and 'chip=' in value
        tokens.append(value.split('rel=')[1].split()[0])
        with fits.open(f) as hdul:
            h = hdul['SCI'].header
            assert h['WCSNAME'] == 'IDC_test' + ALIGN_SUFFIX
            assert all(k in h for k in _BACKUP.values())
            # the backup holds the pre-alignment value, which was moved
            assert h[_BACKUP['CRVAL1']] != h['CRVAL1']
            assert h['A_2_0'] == 1e-6                # distortion untouched
    # one exposure is the reference, the other was tied to it on common sources
    assert 'ref' in tokens
    assert int(next(t for t in tokens if t != 'ref')) > 30

    # a second solve starts from the backed-up WCS and lands in the same place
    with fits.open(files[0]) as hdul:
        first = [hdul['SCI'].header[k] for k in _BACKUP]
        backup = [hdul['SCI'].header[k] for k in _BACKUP.values()]
    align_visit(files, refcat, key='jal01')
    with fits.open(files[0]) as hdul:
        h = hdul['SCI'].header
        np.testing.assert_allclose([h[k] for k in _BACKUP], first, rtol=0, atol=1e-9)
        assert [h[k] for k in _BACKUP.values()] == backup
        assert h['WCSNAME'].count(ALIGN_SUFFIX) == 1


def _skew(files):
    """Give both chips of every exposure the same scale-and-skew error."""
    m = np.array([[1 + 4e-4, 5e-4], [5e-4, 1 - 4e-4]])
    for f in files:
        with fits.open(f, mode='update') as hdul:
            h = hdul['SCI'].header
            cd = m @ np.array([[h['CD1_1'], h['CD1_2']], [h['CD2_1'], h['CD2_2']]])
            h['CD1_1'], h['CD1_2'], h['CD2_1'], h['CD2_2'] = (float(c) for c in cd.ravel())


def _stamps(files):
    return [cfp.step_value(f, 'CFP_ALGN', keyset=cfp.HST) for f in files]


def test_a_skew_of_the_whole_field_survives_a_rigid_fit_and_not_the_default(visit):
    """A scale-and-skew error common to both chips is not a shift and
    rotation: ``fit = "rigid"`` leaves it. The default, ``"auto"``, takes the
    linear fit when the catalog can hold it (this dense one can)."""
    files, refcat, crvals = visit
    _skew(files)
    align_visit(files, refcat, key='jal01', config={'fit': 'rigid'})
    assert 'fit=rigid' in _stamps(files)[0]
    # arcsec: the skew survives a rigid fit
    assert max(_offset_from_truth(f, crvals[f]) for f in files) > 0.004

    sol = align_visit(files, refcat, key='jal01')        # auto
    assert 'fit=linear' in _stamps(files)[0]
    assert sol.diagnostics['fit'] == ['linear']
    assert max(_offset_from_truth(f, crvals[f]) for f in files) < 0.003


def test_a_linear_fit_is_used_only_where_the_catalog_can_hold_it(visit):
    files, refcat, crvals = visit
    _skew(files)
    align_visit(files, refcat, key='jal01', config={'fit': 'linear'})
    assert 'fit=linear' in _stamps(files)[0]
    assert max(_offset_from_truth(f, crvals[f]) for f in files) < 0.003

    # A catalog of 12 sources with 40 mas of scatter cannot hold a linear term.
    rng = np.random.default_rng(11)
    few = refcat[:12].copy()
    few['RA'] = few['RA'] + rng.normal(0, 0.040 / 3600.0, 12) / np.cos(np.radians(26.0))
    few['DEC'] = few['DEC'] + rng.normal(0, 0.040 / 3600.0, 12)
    sol = align_visit(files, few, key='jal01')
    assert sol.status == 'SOLVED' and 'fit=rigid' in _stamps(files)[0]


def test_no_pool_relies_on_the_dither_offsets_in_the_headers(visit):
    """The second exposure's header is 30 mas off the first. With ``pool =
    "exposure"`` each exposure is fitted to the catalog on its own, and an
    exposure that cannot be fitted to the others is fitted on its own too
    (the default pool, which measures the offset between the exposures, is
    ``test_align_visit_corrects_and_records``)."""
    files, refcat, crvals = visit
    sol = align_visit(files, refcat, key='jal01', config={'pool': 'exposure'})
    assert sol.status == 'SOLVED' and sol.diagnostics['pools'] == [1, 1]
    assert max(_offset_from_truth(f, crvals[f]) for f in files) < 0.005
    assert all('pool=exposure' in v and 'rel=0' in v for v in _stamps(files))

    # more common sources demanded than exist: the exposures cannot be tied
    sol = align_visit(files, refcat, key='jal01',
                      config={'tie_min_matched': 100000})
    assert sol.status == 'SOLVED' and len(sol.detectors) == 4
    assert max(_offset_from_truth(f, crvals[f]) for f in files) < 0.005
    assert all('pool=exposure' in v for v in _stamps(files))     # each on its own
    assert sorted({v.split('rel=')[1].split()[0]
                   for v in _stamps(files)}) == ['0', 'ref']


def test_chip_fits_are_off_unless_asked_for(visit):
    files, refcat, _ = visit
    align_visit(files, refcat, key='jal01')
    assert all('pool=visit' in v and 'chip=-' in v for v in _stamps(files))
    # turned on, a fit per chip and exposure is recorded
    align_visit(files, refcat, key='jal01',
                config={'chip_fits': True, 'exposure_min_significance': 0.0})
    assert all('chip=x' in v for v in _stamps(files))


def test_nircam_names_for_the_fit_are_refused(visit):
    files, refcat, _ = visit
    for key in ('fine_fitgeom', 'coarse_fitgeom', 'relative'):
        with pytest.raises(ValueError, match='not a setting of the HST align step'):
            align_visit(files, refcat, key='jal01', config={key: 'none'})


def test_sources_on_saturated_pixels_are_not_used(visit):
    """A star with a saturated core is detected as biased pieces of its wings;
    detection drops anything on or next to DQ 256."""
    files, _, _ = visit
    cfg = _config._load_package_defaults()['acswfc']['align']
    before = _align.detect(open_detector(files[0]), cfg)
    x0, y0 = float(before['x'][0]), float(before['y'][0])       # the brightest
    with fits.open(files[0], mode='update') as hdul:
        j, i = int(round(y0)), int(round(x0))
        hdul['DQ_HST'].data[j - 1:j + 2, i - 1:i + 2] = 256
        hdul['DQ'].data[j - 1:j + 2, i - 1:i + 2] = 1
    after = _align.detect(open_detector(files[0]), cfg)
    near = np.hypot(np.asarray(after['x']) - x0, np.asarray(after['y']) - y0) < 6
    assert not near.any()
    assert len(after) >= len(before) - 2            # nothing else was lost
    # the cut can be switched off, and then the star's remains come back
    kept = _align.detect(open_detector(files[0]),
                         {**cfg, 'saturation_grow': -1})
    assert len(kept) > len(after)


def test_a_failed_solve_preserves_the_wcs_and_says_so(visit):
    files, refcat, crvals = visit
    far = Table({'RA': refcat['RA'] + 1.0, 'DEC': refcat['DEC']})   # 1 degree away
    with fits.open(files[0]) as hdul:
        before = [hdul['SCI'].header[k] for k in _BACKUP]
    sol = align_visit(files, far, key='jal01')
    assert sol.status == 'NOT_ALIGNED'
    for f in files:
        assert cfp.step_value(f, 'CFP_ALGN', keyset=cfp.HST) == cfp.NOT_ALIGNED
    with fits.open(files[0]) as hdul:
        h = hdul['SCI'].header
        assert [h[k] for k in _BACKUP] == before
        assert h['WCSNAME'] == 'IDC_test'
    # and solves from there once the catalog is right
    assert align_visit(files, refcat, key='jal01').status == 'SOLVED'


def test_the_phase_solves_a_visit_once_per_catalog(visit, tmp_path, monkeypatch):
    """``run_align`` solves the visits whose files are through ``bkg``, leaves
    a solved visit alone, and solves it again against another catalog."""
    import types

    from campfire_pipeline.hst import orchestrate

    files, refcat, _ = visit
    for f in files[:2] + files[2:3]:          # one file of the second exposure
        with fits.open(f, mode='update') as hdul:
            hdul[0].header.update(cfp.format(keyset=cfp.HST, CFP_BKG='done'))
    catalogs = tmp_path / 'cats'
    catalogs.mkdir()
    refcat.write(catalogs / 'one.ecsv', format='ascii.ecsv')
    field = types.SimpleNamespace(
        name='test', instrument='acswfc', filters=['f814w'],
        refcat_dir=str(catalogs), get_exposure_files=lambda filt: list(files))
    cfg = {**_config._load_package_defaults()['acswfc']['align'],
           'reference': 'one.ecsv'}
    monkeypatch.setattr(orchestrate, 'get_step_config', lambda *a, **k: cfg)
    asked = []

    def solve(task, refcat=None, config=None, refcat_hash=None):
        key, members = task
        asked.append((key, sorted(members), len(refcat)))
        for f in members:
            _align._write_back(f, None, f'fit=rigid rc={refcat_hash}')
        return key, 'SOLVED', members

    monkeypatch.setattr(_align, 'align_visit_task', solve)
    orchestrate.run_align(field, {})
    assert asked == [('jal01a:f814w', sorted(files[:3]), len(refcat))]
    orchestrate.run_align(field, {})                    # solved: nothing to do
    assert len(asked) == 1
    refcat[:40].write(catalogs / 'two.ecsv', format='ascii.ecsv')
    cfg['reference'] = 'two.ecsv'
    orchestrate.run_align(field, {})                    # another catalog
    assert len(asked) == 2 and asked[1][2] == 40
