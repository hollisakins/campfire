"""The WCS of an exposure as a database row, and back (campfire.exposure_wcs)."""
import json

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from campfire.deploy import nircam as nc
from campfire.exposure_wcs import read_wcs, table_ids, to_wcs
from campfire.storage.hashing import exposure_identity, wcs_hash

from .fakes import FakePostgrest

NX, NY = 400, 200


def exposure(lookup=False, **cards):
    """A small exposure with a strongly distorted WCS; *lookup* adds ACS's tables."""
    h = fits.Header()
    for k, v in {'WCSAXES': 2, 'RADESYS': 'ICRS', 'CTYPE1': 'RA---TAN-SIP', 'CTYPE2': 'DEC--TAN-SIP',
                 'CUNIT1': 'deg', 'CUNIT2': 'deg', 'CRPIX1': 190.3, 'CRPIX2': 110.7, 'CRVAL1': 34.4123456789012,
                 'CRVAL2': -5.1987654321098, 'CD1_1': -1.3e-5, 'CD1_2': 2e-6, 'CD2_1': 2.1e-6, 'CD2_2': 1.4e-5,
                 'A_ORDER': 3, 'B_ORDER': 2, 'A_2_0': 1.2e-5, 'A_1_1': -3e-6, 'A_0_3': 4e-9, 'B_0_2': 9e-6,
                 'B_1_1': 2e-6, **cards}.items():
        if v is not None:
            h[k] = v
    hdus = [fits.PrimaryHDU(), fits.ImageHDU(np.zeros((NY, NX), 'f4'), header=h, name='SCI')]
    if lookup:
        rng = np.random.default_rng(1)
        for kind, rec, ext, shape in (('CPDIS', 'DP', 'WCSDVARR', (5, 9)), ('D2IMDIS', 'D2IM', 'D2IMARR', (3, 9))):
            for axis in (1, 2):
                sci = hdus[1].header
                sci[f'{kind}{axis}'] = 'LOOKUP'
                for name, value in (('EXTVER', axis), ('NAXES', 2), ('AXIS.1', 1), ('AXIS.2', 2)):
                    sci.append(fits.Card(f'{rec}{axis}', f'{name}: {value}'), end=True)
                t = fits.ImageHDU(rng.normal(0, 0.05, shape).astype('f4'), name=ext, ver=axis)
                t.header.update(CRPIX1=1.0, CRPIX2=1.0, CRVAL1=1.0, CRVAL2=1.0,
                                CDELT1=(NX - 1) / (shape[1] - 1), CDELT2=(NY - 1) / (shape[0] - 1))
                hdus.append(t)
    return fits.HDUList(hdus)


def sky(wcs):
    y, x = np.mgrid[0:NY:20, 0:NX:20]
    return np.array(wcs.all_pix2world(x.ravel(), y.ravel(), 0))


@pytest.mark.parametrize('lookup', [False, True])
def test_a_row_gives_back_the_wcs_of_the_file(lookup):
    hdul = exposure(lookup)
    want = sky(WCS(hdul['SCI'].header, hdul))
    row, tables = read_wcs(hdul)
    # through JSON, as the row travels
    got = to_wcs(json.loads(json.dumps(row)), json.loads(json.dumps(tables)))
    assert np.abs(sky(got) - want).max() * 3600 < 1e-8
    assert len(tables) == (4 if lookup else 0)
    if lookup:   # the tables do matter, and both kinds are read
        for column in ('cpdis_tables', 'd2im_tables'):
            assert np.abs(sky(to_wcs({**row, column: None}, tables)) - want).max() * 3600 > 1e-4
        with pytest.raises(ValueError, match='lookup table'):
            to_wcs(row)


def test_pc_and_cdelt_are_the_same_matrix():
    cd = read_wcs(exposure()).row
    pc = read_wcs(exposure(CD1_1=None, CD1_2=None, CD2_1=None, CD2_2=None, CDELT1=1e-5, CDELT2=2e-5,
                           PC1_1=-1.3, PC1_2=0.2, PC2_1=0.105, PC2_2=0.7)).row
    assert [pc[f'cd{i}{j}'] for i, j in (('1', '_1'), ('1', '_2'), ('2', '_1'), ('2', '_2'))] == pytest.approx(
        [cd['cd1_1'], cd['cd1_2'], cd['cd2_1'], cd['cd2_2']])


def test_the_footprint_follows_the_edge_of_the_image():
    hdul = exposure()
    f = np.array(read_wcs(hdul).row['footprint']).reshape(32, 2)
    x, y = WCS(hdul['SCI'].header).all_world2pix(f[:, 0], f[:, 1], 1)
    assert x[::8] == pytest.approx([0.5, NX + .5, NX + .5, 0.5], abs=1e-3)
    assert y[::8] == pytest.approx([0.5, 0.5, NY + .5, NY + .5], abs=1e-3)
    # the points between the corners are on the distorted edge, in order
    assert x[:9] == pytest.approx(np.linspace(0.5, NX + .5, 9), abs=1e-3) and y[:8] == pytest.approx(0.5, abs=1e-3)
    assert y[8:17] == pytest.approx(np.linspace(0.5, NY + .5, 9), abs=1e-3)


@pytest.mark.parametrize('kind, axis, column', [('D2IMDIS', 1, 'd2im_tables'), ('CPDIS', 2, 'cpdis_tables')])
def test_a_lookup_table_on_one_axis_only(kind, axis, column):
    hdul = exposure(lookup=True)
    del hdul['SCI'].header[f'{kind}{3 - axis}']
    del hdul['SCI'].header[f"{ {'D2IMDIS': 'D2IM', 'CPDIS': 'DP'}[kind]}{3 - axis}*"]
    row, tables = read_wcs(hdul)
    assert [t is not None for t in row[column]] == [axis == 1, axis == 2]
    assert len(tables) == 3 and len(table_ids(row)) == 3
    got = to_wcs(json.loads(json.dumps(row)), tables)
    assert np.abs(sky(got) - sky(WCS(hdul['SCI'].header, hdul))).max() * 3600 < 1e-8


@pytest.mark.parametrize('cards', [
    {'CTYPE1': 'GLON-TAN'}, {'RADESYS': 'FK5'}, {'LONPOLE': 90.0}, {'B_ORDER': None}, {'CUNIT1': 'arcsec'},
    {'CTYPE1': 'RA---TAN', 'CTYPE2': 'DEC--TAN'}, {'CPDIS1': 'POLYNOMIAL'}])
def test_a_wcs_the_columns_cannot_hold_is_refused(cards):
    with pytest.raises(ValueError):
        read_wcs(exposure(**cards))


def test_a_row_without_a_wcs_says_so():
    with pytest.raises(ValueError, match='no recorded WCS'):
        to_wcs({'crpix1': None})


def test_the_hash_covers_the_lookup_tables(tmp_path):
    a, b, c = (tmp_path / f'{n}.fits' for n in 'abc')
    hdul = exposure(lookup=True)
    hdul.writeto(a)
    hdul['D2IMARR', 2].data[1, 1] += 0.01
    hdul.writeto(b)
    exposure().writeto(c)
    assert wcs_hash(a) != wcs_hash(b)
    assert [exposure_identity(p).wcs for p in (a, b, c)] == [wcs_hash(p) for p in (a, b, c)]
    # the pipeline's copy of the recipe, which the mosaic manifests record
    manifest = pytest.importorskip('campfire_pipeline.imaging.manifest')
    assert [manifest.compute_wcs_hash(p) for p in (a, b, c)] == [wcs_hash(p) for p in (a, b, c)]
    # a file without tables keeps the hash the registry already holds
    assert wcs_hash(c) == 'sha256:a71fb45a02724c19fc863fef210737dd919a19ff77ccb280d235a800cf847872'


# --- the deploy records it ---------------------------------------------------

def test_the_deploy_reads_the_wcs_and_the_exposure_time(tmp_path):
    hdul = exposure(lookup=True)
    hdul[0].header['EFFEXPTM'] = 311.4
    hdul.writeto(tmp_path / 'a.fits')
    info = nc._read_exposure_metadata(tmp_path / 'a.fits')
    assert info['exposure_time'] == 311.4 and info['wcs_error'] is None
    assert info['wcs'] == (wcs_hash(tmp_path / 'a.fits'), read_wcs(hdul))
    # HST keeps the time under another name
    hst = exposure()
    hst[0].header['EXPTIME'] = 507
    hst.writeto(tmp_path / 'b.fits')
    assert nc._read_exposure_metadata(tmp_path / 'b.fits')['exposure_time'] == 507.0


def test_an_exposure_whose_wcs_cannot_be_recorded_still_deploys(tmp_path):
    exposure(CTYPE1='GLON-TAN').writeto(tmp_path / 'a.fits')
    info = nc._read_exposure_metadata(tmp_path / 'a.fits')
    assert info['wcs'] is None and 'unsupported projection' in info['wcs_error']
    assert info['ra_center'] is not None   # the rest of the header was read


def test_a_recorded_wcs_is_never_changed():
    db = FakePostgrest(tables={'exposure_wcs': [], 'wcs_lookup_tables': []})
    wcs = read_wcs(exposure(lookup=True))
    first = [nc.wcs_record('acswfc', 'a2744', 'f814w', f'j{i}_flc', 'sha256:1', wcs) for i in range(3)]
    nc.insert_exposure_wcs(db, first)
    assert len(db.tables['exposure_wcs']) == 3 and len(db.tables['wcs_lookup_tables']) == 4
    # the tables go in before the rows that name them, each once
    assert [(u.table, len(u.data)) for u in db.upserts] == [('wcs_lookup_tables', 4), ('exposure_wcs', 3)]

    moved = read_wcs(exposure(CRVAL1=35.0))
    nc.insert_exposure_wcs(db, [nc.wcs_record('acswfc', 'a2744', 'f814w', 'j0_flc', 'sha256:1', moved),
                                nc.wcs_record('acswfc', 'a2744', 'f814w', 'j0_flc', 'sha256:2', moved)])
    assert [r['crval1'] for r in db.tables['exposure_wcs'] if r['filename'] == 'j0_flc'] == [
        wcs.row['crval1'], 35.0]
