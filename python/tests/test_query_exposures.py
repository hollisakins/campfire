"""``Campfire.query_exposures`` and ``Campfire.exposure_wcs`` over ``POST /sql``."""
from unittest.mock import Mock, patch

import pytest

from campfire import Campfire
from campfire import client as client_module
from campfire.exceptions import DRModeError, ValidationError
from campfire.exposure_wcs import read_wcs

from .test_exposure_wcs import exposure, sky, to_wcs

KEY = ['instrument', 'field', 'filter', 'exposure']


def answer(rows):
    names = list(rows[0]) if rows else KEY
    return {'catalog': 'live', 'truncated': False, 'rows': [list(r.values()) for r in rows], 'columns': [
        {'name': n, 'type': 'double precision[]' if n.startswith('sip') else 'text[]' if n.endswith('tables')
         else 'double precision' if n.startswith(('cr', 'cd')) else 'integer' if n.startswith('naxis') or
         n.endswith('order') else 'text'} for n in names]}


@pytest.fixture
def cf(tmp_path):
    with patch('campfire.client.APISession', return_value=Mock(base_url='http://test')), \
            pytest.warns(UserWarning, match='No local'):
        cf = Campfire(data_dir=tmp_path)
    cf._api = Mock()
    cf._api.sql.return_value = answer([])
    return cf


def asked(cf):
    return [c.args[0] for c in cf._api.sql.call_args_list]


def test_a_position_and_filters_become_one_query(cf):
    assert len(cf.query_exposures(34.5, -5.2, 1.8, fields='UDS', filters=['f444w', "o'k"])) == 0
    assert asked(cf) == [
        "SELECT * FROM exposures WHERE footprint_distance(footprint, 34.5, -5.2) <= 0.0005 AND field IN ('uds') "
        "AND filter IN ('f444w', 'o''k') AND excluded IS NOT TRUE "
        "ORDER BY instrument, field, filter, exposure LIMIT 5000"]
    cf.query_exposures(instruments='miri', include_excluded=True)
    assert "WHERE instrument IN ('miri') ORDER" in asked(cf)[-1]


def test_a_long_answer_is_read_in_pages(cf, monkeypatch):
    monkeypatch.setattr(client_module, '_EXPOSURE_PAGE', 2)
    rows = [dict(zip(KEY, ('nircam', 'uds', 'f444w', f'{c}.fits'))) for c in 'abc']
    cf._api.sql.side_effect = [answer(rows[:2]), answer(rows[2:])]
    assert list(cf.query_exposures(fields='uds')['exposure']) == ['a.fits', 'b.fits', 'c.fits']
    assert ("(instrument, field, filter, exposure) > ('nircam', 'uds', 'f444w', 'b.fits')") in asked(cf)[1]


@pytest.mark.parametrize('kwargs', [
    {}, {'ra': 1.0}, {'ra': 1.0, 'dec': 95.0}, {'ra': float('nan'), 'dec': 0.0}, {'ra': 1.0, 'dec': 1.0, 'radius': -1},
    {'radius': 3.0, 'fields': 'uds'}, {'fields': []}])
def test_a_query_that_makes_no_sense_is_refused_before_it_is_sent(cf, kwargs):
    with pytest.raises(ValidationError):
        cf.query_exposures(**kwargs)
    cf._api.sql.assert_not_called()


def test_the_wcs_of_a_row_fetches_its_lookup_tables_once(cf):
    wcs = read_wcs(exposure(lookup=True))
    cf._api.sql.side_effect = [answer([{**dict(zip(KEY, 'abcd')), **wcs.row}]), answer(list(wcs.tables.values()))]
    row = cf.query_exposures(fields='a2744')[0]
    want = sky(to_wcs(*wcs))
    assert abs(sky(cf.exposure_wcs(row)) - want).max() < 1e-12
    assert abs(sky(cf.exposure_wcs(row)) - want).max() < 1e-12
    assert len(asked(cf)) == 2 and 'FROM wcs_lookup_tables WHERE table_id IN (' in asked(cf)[1]


def test_a_release_has_no_exposures(cf):
    cf._dr = 'nirspec-26.12'
    with pytest.raises(DRModeError, match='no list of imaging exposures'):
        cf.query_exposures(fields='uds')
