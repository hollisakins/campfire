"""Each imaging instrument's field class extends the shared one, not NIRCam's.

``imaging.field.Field`` holds what a field is for any instrument; NIRCam's,
MIRI's and Roman's classes add where their table is in ``fields.toml`` and
their reference directories.
"""

import pytest

from campfire_pipeline.imaging.field import Field as BaseField
from campfire_pipeline.miri.field import MiriField
from campfire_pipeline.nircam.field import Field as NircamField
from campfire_pipeline.roman.field import RomanField


@pytest.mark.parametrize('cls, instrument', [
    (NircamField, 'nircam'), (MiriField, 'miri'), (RomanField, 'romanwfi')])
def test_an_instruments_field_extends_the_shared_one(cls, instrument):
    assert issubclass(cls, BaseField) and cls is not BaseField
    assert cls.instrument == instrument
    assert cls.known_steps


def test_miri_and_roman_fields_are_not_nircam_fields():
    assert not issubclass(MiriField, NircamField)
    assert not issubclass(RomanField, NircamField)


def test_the_shared_field_names_no_instrument():
    assert BaseField.instrument is None
    assert BaseField.known_steps == frozenset()


def test_each_instrument_reads_its_own_table_of_a_field():
    fc = {'nircam': {'filters': ['f444w'], 'files': ['jw01727*']},
          'miri': {'filters': ['f770w']}}
    assert NircamField._instrument_table('f', fc) is fc['nircam']
    with pytest.raises(ValueError, match=r'\[f\.miri\] is missing `files`'):
        MiriField._instrument_table('f', fc)
    with pytest.raises(ValueError, match=r'no \[f\.romanwfi\] table'):
        RomanField._instrument_table('f', fc)


def test_only_nircam_has_two_channels():
    kwargs = dict(name='f', filters=['f115w', 'f444w'], files=[],
                  tangent_point=(0.0, 0.0), tiles={})
    nircam = NircamField(**kwargs)
    assert nircam.is_sw_filter('F115W') and nircam.is_lw_filter('f444w')
    assert not nircam.is_lw_filter('f115w')
    base = BaseField(**kwargs)
    assert not base.is_sw_filter('f115w') and not base.is_lw_filter('f444w')


def test_the_old_helper_names_are_importable_from_nircam():
    from campfire_pipeline.imaging import field as shared
    from campfire_pipeline.nircam import field as nircam
    for name in ('KNOWN_STEPS', 'RESERVED_KEYS', '_expand_braces',
                 '_extract_pid', '_parse_epochs', '_parse_wcs_shift_rules'):
        assert getattr(nircam, name) is getattr(shared, name)
