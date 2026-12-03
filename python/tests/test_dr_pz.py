"""The compact P(z) curve and template of a release (dr_pz)."""
import json

import numpy as np

from campfire import dr_pz


def _sidecar(z=3.0):
    grid = np.linspace(0, 20, 2001)
    pz = np.exp(-0.5 * ((grid - z) / 0.1) ** 2)
    wav = np.geomspace(1e-4, 1e4, 11000)
    return {'z_best': z, 'chi2': 9.5, 'z_grid': grid.tolist(), 'pz': pz.tolist(),
            'template_wav': wav.tolist(), 'template_flux_ujy': (wav ** 0.5).tolist()}


def test_the_curve_keeps_its_peak_and_its_weight_in_a_few_hundred_points():
    side = _sidecar()
    z, p = dr_pz.compact_curve(side['z_grid'], side['pz'])
    assert 2 <= len(z) == len(p) <= dr_pz.PZ_POINTS
    assert 2.0 < z[0] < 3.0 < z[-1] < 4.0                      # the range with weight, not the whole grid
    assert abs(z[int(np.argmax(p))] - 3.0) < 0.02 and max(p) > 0.99
    # all but the tails is inside
    full = np.trapezoid(side['pz'], side['z_grid'])
    assert abs(np.trapezoid(p, z) - full) / full < 5e-3
    assert dr_pz.compact_curve([], []) == (None, None)
    assert dr_pz.compact_curve([0, 1, 2], [0, 0, 0]) == (None, None)
    assert dr_pz.compact_curve([0, 1, 2], [0, float('nan'), 0]) == (None, None)


def test_the_template_covers_the_plotted_wavelengths_evenly_in_the_logarithm():
    side = _sidecar()
    w, f = dr_pz.compact_template(side['template_wav'], side['template_flux_ujy'])
    assert len(w) == len(f) == dr_pz.TEMPLATE_POINTS
    assert w[0] == 0.05 and abs(w[-1] - 30.0) < 1e-9
    ratios = np.diff(np.log(w))
    assert np.allclose(ratios, ratios[0], rtol=5e-3)            # even, up to the rounding of each wavelength
    assert np.allclose(f, np.sqrt(w), rtol=1e-3)                # the same curve, resampled
    assert dr_pz.compact_template([1, 2], [1]) == (None, None)


class _S3:
    def __init__(self, objects):
        self.objects = objects

    def get_object(self, Bucket, Key):
        import io
        return {'Body': io.BytesIO(self.objects[Key])}


def test_rows_are_the_matches_with_a_file_in_match_order():
    objects = [{'id': 1, 'object_id': 'J1'}, {'id': 2, 'object_id': 'J2'}, {'id': 3, 'object_id': 'J3'}]
    photometry = [
        {'id': 30, 'object_id': 3, 'field': 'egs', 'has_pz': True, 'catalog_name': 'CAT v1'},
        {'id': 10, 'object_id': 1, 'field': 'egs', 'has_pz': True, 'catalog_name': 'CAT v1'},
        {'id': 20, 'object_id': 2, 'field': 'egs', 'has_pz': False, 'catalog_name': 'CAT v1'},     # no fit
    ]
    s3 = _S3({'data/photometry/egs/J1_pz.json': json.dumps(_sidecar(2.0)).encode()})                # J3's file is gone
    rows = dr_pz.pz_rows(s3, 'b', photometry, objects)
    assert [r['match_id'] for r in rows] == [10]
    assert rows[0]['object_name'] == 'J1' and rows[0]['catalog_name'] == 'CAT v1' and rows[0]['z_best'] == 2.0
    assert len(rows[0]['z_grid']) == len(rows[0]['pz']) and len(rows[0]['template_wav']) == len(rows[0]['template_flux'])


def test_a_store_that_answers_404_without_a_code_is_a_missing_file_and_any_other_error_is_raised():
    import pytest

    class Gone(Exception):
        response = {'Error': {'Code': '', 'Message': ''}, 'ResponseMetadata': {'HTTPStatusCode': 404}}

    class Denied(Exception):
        response = {'Error': {'Code': 'AccessDenied'}, 'ResponseMetadata': {'HTTPStatusCode': 403}}

    class Store:
        def __init__(self, err):
            self.err = err

        def get_object(self, Bucket, Key):
            raise self.err

    match = [{'id': 1, 'object_id': 1, 'field': 'egs', 'has_pz': True}]
    assert dr_pz.pz_rows(Store(Gone()), 'b', match, [{'id': 1, 'object_id': 'J1'}]) == []
    with pytest.raises(Denied):
        dr_pz.pz_rows(Store(Denied()), 'b', match, [{'id': 1, 'object_id': 'J1'}])


def test_band_rows_are_each_catalogs_bands_with_their_wavelengths():
    photometry = [
        {'catalog_name': 'B v1', 'photometry': {'bands': {'f444w': {'flux': 1, 'wav': 4.4, 'wav_min': 3.9, 'wav_max': 5.0}}}},
        {'catalog_name': 'A v1', 'photometry': {'bands': {'f200w': {'flux': 1, 'wav': 2.0}, 'f090w': {'flux': 2, 'wav': 0.9}, 'odd': {'flux': 3}}}},
        {'catalog_name': 'A v1', 'photometry': {'bands': {'odd': {'flux': 3, 'wav': 7.7}, 'f090w': {'flux': 5, 'wav': 0.9}}}},
        {'catalog_name': 'C v1', 'photometry': None},
    ]
    rows = dr_pz.band_rows(photometry)
    assert [(r['catalog_name'], r['band'], r['wav']) for r in rows] == [
        ('A v1', 'f090w', 0.9), ('A v1', 'f200w', 2.0), ('A v1', 'odd', 7.7), ('B v1', 'f444w', 4.4)]
    assert rows[-1]['wav_min'] == 3.9 and rows[0]['wav_min'] is None
