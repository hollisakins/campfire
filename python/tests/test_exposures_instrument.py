"""The ``exposures`` review table holds every imaging instrument.

What the client has to get right now that the imaging instruments share one
table told apart by ``instrument``: each instrument is one
:class:`~campfire.deploy.nircam.ImagingProfile`, a deploy discovers its own
files under its own tree, and writes and reads only its own rows.

The second instrument here is ``testcam`` (the ``second_instrument`` fixture),
registered for the test the way a real one is. Pure Python: the shared
PostgREST fake, files under ``tmp_path``. The review loop's side is
``test_nircam_review.py``; the database's is ``supabase/tests``.
"""
import pytest
from astropy.io import fits

from campfire.deploy import nircam as nc
from campfire.deploy.deploy_plan import render_nircam_plan
from campfire.modality import IMAGING
from campfire_layout.products import PRODUCTS
from tests.fakes import FakePostgrest

# The layout kinds a profile's deploy builds keys for (ImagingProfile.kind):
# those of every instrument, and those of one whose vocabulary has `expmaps`
# (every instrument registered today; the split is for one that has none).
_PROFILE_PRODUCTS = ('exposure', 'exposure_preview', 'exposure_full', 'mosaic',
                     'mosaic_thumbnail', 'mosaic_quicklook')
_EXPMAP_PRODUCTS = ('expmap', 'expmap_plot', 'layout')


def _record(filename, filt='f770w', instrument=None):
    rec = {'field': 'cosmos', 'filter': filt, 'filename': filename,
           'detector': 'tc1', 'stage': 'two', 'visit': 'tc01',
           'png_path': None, 'full_png_path': None,
           'image_width': 1024, 'image_height': 1024,
           'date_obs': '2026-01-01', 'ra_center': 150.0, 'dec_center': 2.0}
    if instrument:
        rec['instrument'] = instrument
    return rec


def _exposure(path, **cards):
    path.parent.mkdir(parents=True, exist_ok=True)
    hdr = fits.Header()
    for key, value in cards.items():
        hdr[key] = value
    fits.PrimaryHDU(header=hdr).writeto(path)
    return path


# ---------------------------------------------------------------------------
# the registry
# ---------------------------------------------------------------------------

def test_every_profile_has_a_vocabulary_entry_and_its_layout_kinds():
    """Adding an instrument is a profile plus a vocabulary entry (plus its
    kinds in ``campfire_layout``); this holds the three in step."""
    assert list(nc.IMAGING_PROFILES) == list(IMAGING.instruments)
    assert nc.IMAGING_INSTRUMENTS == tuple(nc.IMAGING_PROFILES)
    for name, profile in nc.IMAGING_PROFILES.items():
        assert profile.instrument == name
        products = _PROFILE_PRODUCTS + (
            _EXPMAP_PRODUCTS if 'expmaps' in IMAGING.instruments[name] else ())
        for product in products:
            assert profile.kind(product) in PRODUCTS, profile.kind(product)
        for kind in IMAGING.instruments[name].values():
            assert all(t.startswith(f'{name}_') and t in PRODUCTS for t in kind.types)


def test_a_registered_profile_is_all_an_instrument_needs(second_instrument):
    assert nc.imaging_instruments() == ('nircam', 'miri', 'acswfc', 'wfc3ir', second_instrument)
    profile = nc.imaging_profile(second_instrument)
    assert profile.kind('exposure_preview') == 'testcam_exposure_preview'
    assert profile.png_glob('full') == 'tc*_cal_full.png'
    assert profile.stage_from_header({}) == 'zero'
    assert profile.stage_from_header({'CFP_ONE': 1, 'CFP_TWO': 1}) == 'two'
    # its settings of a field are its own table of the field's section
    section = {'nircam': {'align': {'enabled': True}},
               'testcam': {'filters': ['f770w']}}
    assert profile.field_config(section) == {'filters': ['f770w']}
    assert nc.imaging_profile('nircam').field_config(section) == {
        'align': {'enabled': True}}
    assert nc.imaging_profile('miri').field_config(section) == {}
    assert nc.imaging_profile(None).instrument == 'nircam'
    with pytest.raises(ValueError, match='unknown imaging instrument'):
        nc.imaging_profile('nope')


def test_every_imaging_instrument_has_the_same_shape_on_disk(monkeypatch, tmp_path,
                                                             second_instrument):
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    for instrument in ('nircam', second_instrument):
        dirs = nc._resolve_imaging_dirs(instrument, 'cosmos')
        assert dirs['products'] == tmp_path / 'products' / instrument / 'cosmos'
        assert dirs['reference'] == tmp_path / 'reference' / instrument / 'cosmos'
        assert dirs['masks'] == tmp_path / 'reference' / instrument / 'cosmos' / 'masks'
    assert nc._resolve_nircam_dirs('cosmos') == nc._resolve_imaging_dirs('nircam', 'cosmos')
    with pytest.raises(ValueError):
        nc._resolve_imaging_dirs('nope', 'cosmos')


def test_instruments_on_disk_are_those_with_products_of_the_field(monkeypatch, tmp_path,
                                                                 second_instrument):
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    assert nc.instruments_on_disk('cosmos') == []
    (tmp_path / 'products' / second_instrument / 'cosmos').mkdir(parents=True)
    (tmp_path / 'products' / 'nircam' / 'uds').mkdir(parents=True)
    assert nc.instruments_on_disk('cosmos') == [second_instrument]
    (tmp_path / 'products' / 'nircam' / 'cosmos').mkdir(parents=True)
    assert nc.instruments_on_disk('cosmos') == ['nircam', second_instrument]


# ---------------------------------------------------------------------------
# discovery: the profile's file names, stages and detector rule
# ---------------------------------------------------------------------------

def test_exposures_are_discovered_by_the_profiles_rules(tmp_path, second_instrument):
    products = tmp_path / 'products' / second_instrument / 'cosmos'
    _exposure(products / 'f770w' / 'tc01a_cal.fits', CFP_ONE='x', DETECTOR='ignored')
    _exposure(products / 'f770w' / 'tc01b_cal.fits', CFP_ONE='x', CFP_TWO='y')
    _exposure(products / 'f770w' / 'jw01_02101_00001_nrca1.fits')       # NIRCam's name
    _exposure(products / 'f770w' / 'mosaic_testcam_f770w_cosmos_30mas_A1_sci.fits')
    profile = nc.imaging_profile(second_instrument)
    found = nc.discover_exposures({'products': products}, ['f770w'], profile)

    assert sorted(found) == [('f770w', 'tc01a_cal'), ('f770w', 'tc01b_cal')]
    a, b = found[('f770w', 'tc01a_cal')], found[('f770w', 'tc01b_cal')]
    assert (a['stage'], a['visit'], a['detector']) == ('one', 'tc01', 'tc1')
    assert not a['combine_stamped']
    assert b['stage'] == 'two' and b['combine_stamped']      # CFP_TWO is its combine stamp

    # a canonical with a combine stamp is refused, in the instrument's words
    with pytest.raises(RuntimeError, match=r'CFP_TWO.*cfpipe testcam process'):
        nc.build_fits_upload_tasks('cosmos', found, profile)
    del found[('f770w', 'tc01b_cal')]
    (task,) = nc.build_fits_upload_tasks('cosmos', found, profile)
    assert task.r2_key == 'data/products/testcam/cosmos/f770w/tc01a_cal.fits'


def test_nircam_discovery_is_what_it_was(tmp_path):
    products = tmp_path / 'products' / 'nircam' / 'cosmos'
    _exposure(products / 'f444w' / 'jw01727001001_02101_00001_nrcalong.fits',
              CFP_DET1='x', CFP_BKG='y', DETECTOR='NRCALONG')
    _exposure(products / 'f444w' / 'tc01a_cal.fits')                   # not a NIRCam name
    found = nc.discover_exposures({'products': products}, ['f444w'])   # no profile: NIRCam
    (key,) = found
    info = found[key]
    assert key == ('f444w', 'jw01727001001_02101_00001_nrcalong')
    assert (info['stage'], info['visit'], info['detector']) == (
        'bkg', 'jw01727001001', 'NRCALONG')
    (task,) = nc.build_fits_upload_tasks('cosmos', found)
    assert task.r2_key == f'data/products/nircam/cosmos/f444w/{key[1]}.fits'


def test_the_alignment_guard_reads_the_instruments_own_config(monkeypatch, tmp_path,
                                                             second_instrument):
    """An instrument is held to the ``align`` table of its own settings, and
    to nothing without one."""
    import campfire.deploy.fields as fields
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    exposures = {('f770w', 'tc01a_cal'): {'cfp_algn': None}}
    profile = nc.imaging_profile(second_instrument)

    section = {'nircam': {'align': {'enabled': True, 'absolute': 'gaia.ecsv'}}}
    monkeypatch.setattr(fields, 'load_fields_toml', lambda: {'cosmos': section})
    nc.check_alignment('cosmos', exposures, profile)            # no table of its own
    with pytest.raises(RuntimeError, match='does not exist'):   # NIRCam is held to it
        nc.check_alignment('cosmos', exposures)

    section['testcam'] = {'align': {'enabled': True, 'absolute': 'ref.ecsv'}}
    cats = tmp_path / 'reference' / second_instrument / 'cosmos' / 'astrom_cats'
    cats.mkdir(parents=True)
    (cats / 'ref.ecsv').write_text('catalog')
    with pytest.raises(RuntimeError, match=r'cfpipe testcam align --field cosmos'):
        nc.check_alignment('cosmos', exposures, profile)


# ---------------------------------------------------------------------------
# MIRI
# ---------------------------------------------------------------------------

def test_miri_exposures_are_discovered_with_their_stage(tmp_path):
    miri = nc.imaging_profile('miri')
    filter_dir = tmp_path / 'f770w'
    _exposure(filter_dir / 'jw02736002001_02101_00001_mirimage.fits',
          CFP_DET1=1, CFP_IMG2=1, CFP_EDGE=1, CFP_SBKG=1)
    _exposure(filter_dir / 'jw02736002001_02101_00002_mirimage.fits',
          CFP_DET1=1, CFP_IMG2=1, CFP_EDGE=1, CFP_SBKG=1, CFP_BKG=1, CFP_PREV=1,
          CFP_ALGN='rc=abc', DETECTOR='MIRIMAGE')
    _exposure(filter_dir / 'mosaic_miri_f770w_smacs0723_60mas_t1_sci.fits')
    found = nc.discover_exposures({'products': tmp_path}, ['f770w'], miri)
    assert {name: info['stage'] for (_filt, name), info in found.items()} == {
        'jw02736002001_02101_00001_mirimage': 'superbg',
        'jw02736002001_02101_00002_mirimage': 'align'}
    assert miri.png_glob('preview') == 'jw*_mirimage_preview.png'
    assert list(IMAGING.instruments['miri']) == ['mosaics', 'exposures', 'expmaps']


def test_miri_exposure_maps_and_layout_plot_are_deployed(tmp_path):
    miri = nc.imaging_profile('miri')
    filter_dir = tmp_path / 'f770w'
    filter_dir.mkdir()
    for name in ('expmap_goodss_f770w.fits', 'expmap_goodss_f770w.png',
                 'expmap_goodss_f770w.pdf', 'expmap_goodss_f770w_uncal.fits'):
        (filter_dir / name).write_bytes(b'x')
    (tmp_path / 'goodss_layout.png').write_bytes(b'x')
    dirs = {'products': tmp_path}
    assert [t.r2_key for t in nc.discover_expmap_tasks(dirs, 'goodss', ['f770w'], miri)] == [
        'data/products/miri/goodss/f770w/expmap_goodss_f770w.fits',
        'data/products/miri/goodss/f770w/expmap_goodss_f770w.png']
    assert [t.r2_key for t in nc.discover_layout_tasks(dirs, 'goodss', miri)] == [
        'data/products/miri/goodss/goodss_layout.png']


def test_miri_is_held_to_the_fields_nircam_catalogs(monkeypatch, tmp_path):
    """MIRI's ``align`` table is ``[<field>.miri.align]`` and its catalogs are
    the field's NIRCam ones. A filter with its own catalog is checked against
    that one; a borrowed solution is let through."""
    import campfire.deploy.fields as fields
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    miri = nc.imaging_profile('miri')
    section = {'miri': {'align': {'enabled': True, 'reference': 'ref.ecsv',
                                  'reference_by_filter': {'F1800W': 'red.ecsv'}}}}
    monkeypatch.setattr(fields, 'load_fields_toml', lambda: {'cosmos': section})
    with pytest.raises(RuntimeError, match='does not exist'):
        nc.check_alignment('cosmos', {}, miri)

    cats = tmp_path / 'reference' / 'nircam' / 'cosmos' / 'astrom_cats'
    cats.mkdir(parents=True)
    (cats / 'ref.ecsv').write_text('catalog')
    (cats / 'red.ecsv').write_text('another catalog')
    ref, red = nc._refcat_hash(cats / 'ref.ecsv'), nc._refcat_hash(cats / 'red.ecsv')
    nc.check_alignment('cosmos', {
        ('f770w', 'a'): {'cfp_algn': f'n=40 rc={ref}'},
        ('f1800w', 'b'): {'cfp_algn': f'n=12 rc={red}'},
        ('f2100w', 'c'): {'cfp_algn': 'borrowed=f1800w m=1f2e'},
        ('f2100w', 'd'): {'cfp_algn': 'NOT_ALIGNED'},
    }, miri)
    with pytest.raises(RuntimeError, match=r'cfpipe miri align --field cosmos') as err:
        nc.check_alignment('cosmos', {
            ('f770w', 'a'): {'cfp_algn': f'n=40 rc={red}'},
            ('f1800w', 'b'): {'cfp_algn': f'n=12 rc={ref}'},
            ('f1000w', 'e'): {'cfp_algn': None},
        }, miri)
    assert '2 aligned to a different catalog' in str(err.value)
    assert '1 not aligned' in str(err.value)


# ---------------------------------------------------------------------------
# the plan: one instrument's products of one field
# ---------------------------------------------------------------------------

def test_a_plan_is_one_instruments(monkeypatch, tmp_path, second_instrument):
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    for instrument, name in (('nircam', 'jw01_02101_00001_nrca1'), (second_instrument, 'tc01a_cal')):
        _exposure(tmp_path / 'products' / instrument / 'cosmos' / 'f770w' / f'{name}.fits')

    plan = nc._build_nircam_plan('cosmos', None, draft=False, instrument=second_instrument)
    assert (plan.instrument, plan.label) == (second_instrument, 'TestCam')
    assert [(r['instrument'], r['filename']) for r in plan.records] == [
        (second_instrument, 'tc01a_cal')]
    assert [t.r2_key for t in plan.upload_tasks] == [
        'data/products/testcam/cosmos/f770w/tc01a_cal.fits']
    assert 'TestCam' in render_nircam_plan(plan, dry_run=True).splitlines()[1]

    plan = nc._build_nircam_plan('cosmos', None, draft=False)           # NIRCam
    assert (plan.instrument, plan.label) == ('nircam', 'NIRCam')
    assert [(r['instrument'], r['filename']) for r in plan.records] == [
        ('nircam', 'jw01_02101_00001_nrca1')]


# ---------------------------------------------------------------------------
# deploy: rows of one instrument
# ---------------------------------------------------------------------------

def test_a_new_row_carries_its_instrument():
    client = FakePostgrest(tables={'exposures': []})
    n_new = nc._upsert_exposures(client, [_record('tc01a_cal'), _record('tc01b_cal')],
                                 instrument='miri')
    assert n_new == 2
    rows = client.rows('exposures')
    assert [r['instrument'] for r in rows] == ['miri', 'miri']
    assert all(r['review_status'] == 'pending' for r in rows)


def test_the_same_file_name_under_another_instrument_is_another_row():
    """A NIRCam row with this field, filter and file name is not this deploy's."""
    client = FakePostgrest(tables={'exposures': [
        {'instrument': 'nircam', 'field': 'cosmos', 'filter': 'f770w',
         'filename': 'tc01a_cal', 'review_status': 'excluded', 'stage': 'bkg'}]})
    assert nc._upsert_exposures(client, [_record('tc01a_cal')], instrument='miri') == 1
    rows = client.rows('exposures')
    assert sorted(r['instrument'] for r in rows) == ['miri', 'nircam']
    nircam = next(r for r in rows if r['instrument'] == 'nircam')
    assert (nircam['review_status'], nircam['stage']) == ('excluded', 'bkg')


def test_a_redeploy_updates_its_own_row_and_keeps_the_review():
    client = FakePostgrest(tables={'exposures': [
        {'instrument': 'miri', 'field': 'cosmos', 'filter': 'f770w', 'filename': 'tc01a_cal',
         'review_status': 'approved', 'mask_regions': {'version': 1, 'polygons': []},
         'stage': 'one'},
        {'instrument': 'nircam', 'field': 'cosmos', 'filter': 'f770w', 'filename': 'tc01a_cal',
         'review_status': 'pending', 'stage': 'bkg'}]})
    assert nc._existing_exposure_keys(client, [_record('tc01a_cal', instrument='miri')]) == {
        ('cosmos', 'f770w', 'tc01a_cal')}
    assert nc._upsert_exposures(client, [_record('tc01a_cal')], instrument='miri') == 0
    (upsert,) = client.upserts
    assert upsert.on_conflict == 'instrument,field,filter,filename'
    rows = {r['instrument']: r for r in client.rows('exposures')}
    assert rows['miri']['stage'] == 'two' and rows['miri']['review_status'] == 'approved'
    assert rows['miri']['mask_regions'] == {'version': 1, 'polygons': []}
    assert rows['nircam']['stage'] == 'bkg'


# ---------------------------------------------------------------------------
# HST (ACS/WFC, WFC3/IR)
# ---------------------------------------------------------------------------

def test_hst_exposures_are_one_per_chip_named_for_it(tmp_path):
    """The header's DETECTOR is the camera (WFC), so the chip comes from the
    name; the visit is the first six characters of the rootname."""
    acs = nc.imaging_profile('acswfc')
    filter_dir = tmp_path / 'f814w'
    _exposure(filter_dir / 'jczgn1biq_wfc1.fits', DETECTOR='WFC', CFP_CAL='x', CFP_CR='x')
    _exposure(filter_dir / 'jczgn1biq_wfc2.fits', DETECTOR='WFC', CFP_CAL='x', CFP_CR='x',
              CFP_BKG='x', CFP_TRL='x', CFP_PREV='x', CFP_ALGN='x')
    _exposure(filter_dir / 'jczgn1biq_wfc1_flags.fits')
    _exposure(filter_dir / 'mosaic_acswfc_f814w_rxcj2211_30mas_main_sci.fits')
    found = nc.discover_exposures({'products': tmp_path}, ['f814w'], acs)
    assert {k[1]: (v['stage'], v['visit'], v['detector']) for k, v in found.items()} == {
        'jczgn1biq_wfc1': ('crreject', 'jczgn1', 'wfc1'),
        'jczgn1biq_wfc2': ('align', 'jczgn1', 'wfc2')}
    assert acs.png_glob('preview') == 'j*_wfc[12]_preview.png'

    ir = nc.imaging_profile('wfc3ir')
    _exposure(tmp_path / 'f160w' / 'iczgn2cbq_ir.fits', DETECTOR='IR', CFP_CAL='x',
              CFP_CR='x', CFP_PERS='x')
    found = nc.discover_exposures({'products': tmp_path}, ['f160w'], ir)
    assert [(v['stage'], v['visit'], v['detector']) for v in found.values()] == [
        ('persistence', 'iczgn2', 'ir')]


def test_hst_products_are_keyed_like_miris(tmp_path):
    acs = nc.imaging_profile('acswfc')
    filter_dir = tmp_path / 'f814w'
    filter_dir.mkdir()
    for name in ('expmap_rxcj2211_f814w.fits', 'expmap_rxcj2211_f814w.png',
                 'expmap_rxcj2211_f814w.pdf'):
        (filter_dir / name).write_bytes(b'x')
    (tmp_path / 'rxcj2211_layout.png').write_bytes(b'x')
    dirs = {'products': tmp_path}
    assert [t.r2_key for t in nc.discover_expmap_tasks(dirs, 'rxcj2211', ['f814w'], acs)] == [
        'data/products/acswfc/rxcj2211/f814w/expmap_rxcj2211_f814w.fits',
        'data/products/acswfc/rxcj2211/f814w/expmap_rxcj2211_f814w.png']
    assert [t.r2_key for t in nc.discover_layout_tasks(dirs, 'rxcj2211', acs)] == [
        'data/products/acswfc/rxcj2211/rxcj2211_layout.png']
    assert (acs.catalog_instrument, acs.filter_unit_nm) == ('nircam', 1)
    assert nc.imaging_profile('wfc3ir').filter_unit_nm == 10
