"""Unit tests for deploy.summary record building — focused on JSON-safety of
non-finite floats. PostgREST/httpx serialize with allow_nan=False, so inf/nan
leaking into a record aborts the entire spectra/targets upsert."""

from __future__ import annotations

import math

import pytest

from astropy.table import Table

from campfire.deploy.summary import (
    _finite_or_none,
    format_stale_summary,
    stale_summary_rows,
    get_spectra_records,
    get_unique_objects,
    summary_from_pipeline,
)


def test_finite_or_none():
    assert _finite_or_none(None) is None
    assert _finite_or_none(math.inf) is None
    assert _finite_or_none(-math.inf) is None
    assert _finite_or_none(math.nan) is None
    assert _finite_or_none(0.0) == 0.0
    assert _finite_or_none(3.5) == 3.5


def _spectra_table() -> Table:
    t = Table()
    t['object_id'] = ['t1', 't2']
    t['grating'] = ['prism', 'prism']
    t['fits_filename'] = ['a_spec.fits', 'b_spec.fits']
    t['cfpipe_version'] = ['0.5.0', '0.5.0']
    t['crds_context'] = ['jwst_1210.pmap', 'jwst_1322.pmap']
    t['cal_version'] = ['1.14.0', '1.14.0']
    t['date_obs'] = ['2024-01-01', '2024-01-02']
    t['reduced_at'] = ['2026-06-01T00:00:00+00:00', '2026-06-02T00:00:00+00:00']
    # t1 has a zero-noise division -> inf SNR; t2 is finite
    t['signal_to_noise'] = [math.inf, 12.0]
    t['exposure_time'] = [1000.0, math.nan]
    t['file_hash'] = ['h1', 'h2']
    t['file_size'] = [100, 200]
    t['redshift_auto'] = [math.nan, 3.1]
    t.meta['cfpipe_version'] = '0.5.0'
    # the pipeline's column names, mapped the way load_summary maps them
    return summary_from_pipeline(t)


SCI_HASH = 'sha256:' + 'ab' * 32


def test_get_spectra_records_carries_science_hash_when_present():
    """P0b: the summary's science_hash rides into the spectra upsert body on
    every deploy; an empty cell (product the hasher could not read) is sent as
    NULL rather than dropped, so it cannot keep a stale hash."""
    t = _spectra_table()
    t['science_hash'] = [SCI_HASH, '']
    r1, r2 = get_spectra_records(t, 'obs1')
    assert r1['science_hash'] == SCI_HASH
    assert 'science_hash' in r2 and r2['science_hash'] is None


def test_get_spectra_records_omits_science_hash_for_old_ecsv():
    """A pre-P0b summary has no column: the key is absent so the upsert
    leaves whatever the backfill wrote on the row."""
    r1, _ = get_spectra_records(_spectra_table(), 'obs1')
    assert 'science_hash' not in r1


def test_get_spectra_records_carries_the_coverage_columns():
    """Wavelength range, gap, extraction and the per-exposure list ride into
    the upsert when the summary has them; a missing value is NULL, and a file
    with no exposure table (``null``) is not one with no exposures."""
    t = _spectra_table()
    t['wave_min'], t['wave_max'] = [0.6, 0.97], [5.3, 1.84]
    t['gap_min'], t['gap_max'] = [math.nan, 1.41], [math.nan, 1.44]
    t['extraction'] = ['optimal', '']
    t['exposures'] = ['[{"name": "jw1_nrs1", "exptime": 100.0, "bkg": [2, 3], "stuck": [1]}]', 'null']
    r1, r2 = get_spectra_records(t, 'obs1')
    assert (r1['wave_min'], r1['wave_max'], r1['gap_min'], r1['gap_max']) == (0.6, 5.3, None, None)
    assert (r2['gap_min'], r2['gap_max']) == (1.41, 1.44)
    assert (r1['extraction'], r2['extraction']) == ('optimal', None)
    assert r1['exposures'][0]['stuck'] == [1] and r2['exposures'] is None


def test_get_spectra_records_leaves_the_coverage_columns_alone_for_an_old_summary():
    """A summary from before them has no such columns: the keys are absent, so
    the upsert keeps what the backfill wrote."""
    r1, _ = get_spectra_records(_spectra_table(), 'obs1')
    assert not {'wave_min', 'gap_min', 'extraction', 'exposures', 'do_not_use'} & set(r1)


def test_get_spectra_records_sanitizes_non_finite():
    records = get_spectra_records(_spectra_table(), 'obs1')

    r1, r2 = records
    # inf SNR and nan exposure_time / redshift become NULL, not a crash
    assert r1['signal_to_noise'] is None
    assert r1['redshift_auto'] is None
    assert r2['exposure_time'] is None
    # finite values pass through untouched
    assert r2['signal_to_noise'] == 12.0
    assert r2['redshift_auto'] == 3.1
    assert r1['exposure_time'] == 1000.0


def test_get_spectra_records_carries_provenance():
    """Every provenance field rides verbatim from the summary into the record,
    and the collapsed reduction_version key never appears."""
    r1, r2 = get_spectra_records(_spectra_table(), 'obs1')
    assert r1['cfpipe_version'] == '0.5.0'
    assert r1['crds_context'] == 'jwst_1210.pmap'
    assert r2['crds_context'] == 'jwst_1322.pmap'
    assert r1['cal_version'] == '1.14.0'
    assert r1['date_obs'] == '2024-01-01'
    assert r1['reduced_at'] == '2026-06-01T00:00:00+00:00'
    assert 'reduction_version' not in r1


def test_get_spectra_records_reads_legacy_reduction_version():
    """A pre-collapse ECSV (per-row reduction_version, no cfpipe_version column)
    still populates cfpipe_version from the old column."""
    t = _spectra_table()
    t.remove_column('cfpipe_version')
    t['reduction_version'] = ['v0.3-legacy', 'v0.3-legacy']
    del t.meta['cfpipe_version']
    r1, _ = get_spectra_records(t, 'obs1')
    assert r1['cfpipe_version'] == 'v0.3-legacy'
    assert 'reduction_version' not in r1


def test_get_spectra_records_reads_legacy_jwst_version():
    """A summary written before the rename (column and meta key
    ``jwst_version``) still fills ``cal_version``."""
    from campfire.deploy.summary import meta_cal_version_of
    t = _spectra_table()
    t.rename_column('cal_version', 'jwst_version')
    r1, _ = get_spectra_records(t, 'obs1')
    assert r1['cal_version'] == '1.14.0' and 'jwst_version' not in r1
    # the observation-level value: the old meta key alone, then the new one preferred
    t.remove_column('jwst_version')
    t.meta['jwst_version'] = '1.13.0'
    assert meta_cal_version_of(t) == '1.13.0'
    assert get_spectra_records(t, 'obs1')[0]['cal_version'] == '1.13.0'
    t.meta['cal_version'] = '1.14.0'
    assert meta_cal_version_of(t) == '1.14.0'


def test_get_unique_objects_names_the_target():
    """The pipeline's ``object_id`` column is the target's name; the records
    carry it as ``target_name``. ``redshift_best`` (it went to the dropped
    targets.redshift_auto) is no longer carried."""
    t = Table()
    t['object_id'] = ['t1', 't1']
    t['source_id'] = [1, 1]
    t['ra'] = [150.0, 150.0]
    t['dec'] = [2.0, 2.0]
    t['redshift_best'] = [math.inf, math.inf]
    t.meta['program_slug'] = 'prog'
    t.meta['obs_name'] = 'obs1'

    objects = get_unique_objects(summary_from_pipeline(t))
    assert objects == [{'target_name': 't1', 'source_id': '1', 'program_slug': 'prog',
                        'observation': 'obs1', 'ra': 150.0, 'dec': 2.0}]


def test_get_spectra_records_carries_rls_scope_columns():
    """Perf T2-A (#504): observation always, program_slug when the ECSV meta has it.

    The database trigger owns both columns; the deploy sends them as belt and
    braces, so they must agree with the targets upsert built from the same
    summary (program_slug from meta, observation from the obs name).
    """
    t = _spectra_table()
    r1, r2 = get_spectra_records(t, 'obs1')
    assert r1['observation'] == 'obs1' and r2['observation'] == 'obs1'
    assert 'program_slug' not in r1  # old ECSV: no meta, let the trigger fill it

    t.meta['program_slug'] = 'capers'
    r1, r2 = get_spectra_records(t, 'obs1')
    assert r1['program_slug'] == 'capers' and r2['program_slug'] == 'capers'


def test_get_spectra_records_carries_zfit_scalars_when_present():
    t = _spectra_table()
    t['chi2_min'] = [math.nan, 41.25]
    t['redshift_confidence'] = [math.inf, 87.5]
    r1, r2 = get_spectra_records(t, 'obs1')
    # Present columns are always sent (null clears a stale value on re-fit).
    assert r1['chi2_min'] is None and r1['confidence'] is None
    assert r2['chi2_min'] == 41.25 and r2['confidence'] == 87.5


def test_get_spectra_records_omits_zfit_scalars_for_old_ecsv():
    r1, _ = get_spectra_records(_spectra_table(), 'obs1')
    assert 'chi2_min' not in r1 and 'confidence' not in r1


def _summary_on_disk(tmp_path, files: dict[str, bytes]) -> Table:
    import hashlib
    t = Table()
    t['spec_file'] = list(files)
    t['file_hash'] = ['sha256:' + hashlib.sha256(b).hexdigest() for b in files.values()]
    for name, body in files.items():
        (tmp_path / name).write_bytes(body)
    return t


def test_stale_summary_rows_accepts_a_fresh_summary(tmp_path):
    t = _summary_on_disk(tmp_path, {'a_spec.fits': b'aaa', 'b_spec.fits': b'bbb'})
    assert stale_summary_rows(t, tmp_path) == []


def test_stale_summary_rows_names_a_final_rewritten_after_the_summary(tmp_path):
    """The rehearsal case (#665): one FITS reprocessed in place, summary not regenerated."""
    import hashlib
    t = _summary_on_disk(tmp_path, {'a_spec.fits': b'aaa', 'b_spec.fits': b'bbb'})
    (tmp_path / 'b_spec.fits').write_bytes(b'reprocessed')
    stale = stale_summary_rows(t, tmp_path)
    assert [r['spec_file'] for r in stale] == ['b_spec.fits']
    assert stale[0]['file_hash'] == hashlib.sha256(b'reprocessed').hexdigest()
    assert stale[0]['summary_hash'] == hashlib.sha256(b'bbb').hexdigest() and stale[0]['mtime']
    msg = format_stale_summary('obs_x', stale)
    assert 'b_spec.fits' in msg and 'cfpipe nirspec summary --obs obs_x' in msg and '1 final(s)' in msg


def test_stale_summary_rows_reports_a_missing_final(tmp_path):
    t = _summary_on_disk(tmp_path, {'a_spec.fits': b'aaa'})
    (tmp_path / 'a_spec.fits').unlink()
    stale = stale_summary_rows(t, tmp_path)
    assert stale == [{'spec_file': 'a_spec.fits', 'summary_hash': stale[0]['summary_hash'], 'file_hash': None, 'mtime': None}]
    assert 'missing on disk' in format_stale_summary('obs_x', stale)


def test_stale_summary_rows_compares_without_the_prefix(tmp_path):
    t = _summary_on_disk(tmp_path, {'a_spec.fits': b'aaa'})
    t['file_hash'] = [h.split(':', 1)[1] for h in t['file_hash']]      # an old ECSV with bare hex
    assert stale_summary_rows(t, tmp_path) == []


def test_get_spectra_records_carries_filter_when_present():
    """#683: every record carries the filter, the spectrum's key part: the
    summary's (upper-cased), else the file name, else the grating's only one."""
    t = _spectra_table()
    t['grating'] = ['G140M', 'G140M']
    t['fits_filename'] = ['obs1_g140m_f070lp_1_spec.fits', 'obs1_g140m_f100lp_2_spec.fits']
    t['filter'] = ['f070lp', '']
    r1, r2 = get_spectra_records(t, 'obs1')
    assert r1['filter'] == 'F070LP'
    assert r2['filter'] == 'F100LP'  # empty cell: from the file name


def test_get_spectra_records_derives_filter_for_old_ecsv():
    # no column: the file name, else the grating's only filter (PRISM: CLEAR)
    t = _spectra_table()
    t['fits_filename'] = ['obs1_prism_clear_1_spec.fits', 'b_spec.fits']
    r1, r2 = get_spectra_records(t, 'obs1')
    assert r1['filter'] == 'CLEAR' and r2['filter'] == 'CLEAR'


def test_get_spectra_records_refuses_an_ambiguous_grating_without_a_filter():
    t = _spectra_table()
    t['grating'] = ['G140M', 'G140M']
    with pytest.raises(ValueError, match='no NIRSpec filter'):
        get_spectra_records(t, 'obs1')


def test_summary_row_filter_treats_an_empty_cell_as_absent():
    """A masked / '--' / 'None' cell is no filter: the file name, then the
    grating's only filter decide (never a filter named '--')."""
    from campfire.deploy.summary import summary_row_filter
    t = _spectra_table()
    t['grating'] = ['G140M', 'G395M']
    t['fits_filename'] = ['obs1_g140m_f070lp_1_spec.fits', 'b_spec.fits']
    for empty in ('--', 'None', ''):
        t['filter'] = [empty, empty]
        assert summary_row_filter(t, t[0]) == 'F070LP'
        assert summary_row_filter(t, t[1]) == 'F290LP'
    t['grating'] = ['G140M', 'G140H']
    t['fits_filename'] = ['a_spec.fits', 'b_spec.fits']
    assert summary_row_filter(t, t[1]) is None


def test_spectrum_key_and_filter_parser():
    from campfire.deploy.summary import spectrum_filter_from_path, spectrum_key
    # mirrors public.spectrum_filter_from_path (check_spectra_filter.sql)
    assert spectrum_filter_from_path('nirspec/obs/ember_uds_p4_prism_clear_12345_spec.fits') == 'CLEAR'
    assert spectrum_filter_from_path('obs/my_prism_p1_g140m_f100lp_9_spec.fits') == 'F100LP'
    assert spectrum_filter_from_path('obs/G395H_F290LP_SRC_spec.fits') == 'F290LP'
    assert spectrum_filter_from_path('obs/not_a_spectrum.fits') is None
    assert spectrum_filter_from_path(None) is None
    assert spectrum_key({'target_name': 't', 'grating': 'G140M', 'filter': 'f070lp'}) == ('t', 'G140M', 'F070LP')
    assert spectrum_key({'target_name': 't', 'grating': 'G140M',
                         'fits_path': 'x/o_g140m_f100lp_1_spec.fits'}) == ('t', 'G140M', 'F100LP')
    assert spectrum_key({'target_name': 't', 'grating': 'g395m'}) == ('t', 'g395m', 'F290LP')
    assert spectrum_key({'target_name': 't', 'grating': 'G140H'}) == ('t', 'G140H', None)


def test_get_spectra_records_carries_the_mode_when_present():
    t = _spectra_table()
    t['mode'] = ['ifu', '']
    r1, r2 = get_spectra_records(t, 'obs1')
    assert r1['mode'] == 'ifu' and r2['mode'] == 'msa'
    # a summary written before the column leaves the row's value alone
    assert 'mode' not in get_spectra_records(_spectra_table(), 'obs1')[0]


def test_shutters_ecsv_carries_the_shape(tmp_path):
    from campfire.deploy.discover import load_shutters_ecsv

    t = Table()
    t['object_id'] = ['o_1', 'o_1']
    t['source_id'] = [1, 1]
    t['observation'] = ['o', 'o']
    t['field'] = ['f', 'f']
    t['grating'] = ['PRISM', 'PRISM']
    t['center_ra'] = [53.0, 53.0001]
    t['center_dec'] = [-27.0, -27.0]
    t['position_angle'] = [30.0, 70.0]
    t['shutter_idx'] = [0, 1]
    t['shutter_state'] = ['source', 'open']
    t['v3pa'] = [291.0, 291.0]
    t['aperture_name'] = ['IFU', 'IFU_FOV']
    t['aperture_width_arcsec'] = [0.4, 3.9]
    t['aperture_height_arcsec'] = [0.8, 4.0]
    path = tmp_path / 'o_shutters.ecsv'
    t.write(path, format='ascii.ecsv')
    assert {r['shape'] for r in load_shutters_ecsv(path)} == {'rect'}    # an older ECSV
    t['shape'] = ['ellipse', 'rect']
    t.write(path, format='ascii.ecsv', overwrite=True)
    rows = load_shutters_ecsv(path)
    assert [(r['aperture_name'], r['shape']) for r in rows] == [('IFU', 'ellipse'), ('IFU_FOV', 'rect')]
