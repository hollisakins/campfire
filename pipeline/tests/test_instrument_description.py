"""An imaging instrument is one description (``imaging/instrument.py``); the
step lists, the hashed-step tables and the CRDS steps are read off it."""

import pytest

from campfire_pipeline import config, instruments
from campfire_pipeline.imaging.instrument import Instrument, Step


def test_every_instrument_is_found_by_the_name_its_fields_carry():
    assert instruments.NAMES == ('nircam', 'miri', 'romanwfi')
    for name in instruments.NAMES:
        assert instruments.get(name).name == name
    with pytest.raises(ValueError, match='no imaging instrument'):
        instruments.get('nirspec')


@pytest.mark.parametrize('name', instruments.NAMES)
def test_the_hashed_tables_are_the_descriptions(name):
    inst = instruments.get(name)
    table = config.HASHED_STEPS[name]
    assert table.process == {s.name: s.card for s in inst.process if s.hashed}
    assert table.combine == {s.name: s.card for s in inst.combine if s.hashed}
    assert set(table.enabled_default) == {
        s.name for s in inst.steps if s.enabled_default is not None}


def test_a_step_hashed_with_another_section_is_in_the_extra_table():
    assert config._HASH_EXTRA['miri'] == {'superbg': [('bkg', None)]}
    assert config._HASH_EXTRA['nircam'] == {}
    assert Step('a', 'CFP_A', hashed=True,
                hash_with=['bkg.mask']).hash_sections == [('bkg', 'mask')]


@pytest.mark.parametrize('package,name', [
    ('nircam', 'nircam'), ('miri', 'miri'), ('roman', 'romanwfi')])
def test_an_orchestrator_runs_the_chain_of_its_description(package, name):
    from importlib import import_module
    orch = import_module(f'campfire_pipeline.{package}.orchestrate')
    inst = instruments.get(name)
    assert orch.PROCESS_STEPS == inst.process_cards
    assert orch.COMBINE_STEPS == inst.combine_cards
    assert orch.CFP_STEPS == inst.cards
    assert orch.STEP_NAMES == inst.step_names


def test_resample_closes_every_combine_and_stamps_no_exposure():
    for name in instruments.NAMES:
        last = instruments.get(name).combine[-1]
        assert (last.name, last.card, last.hashed) == ('resample', None, False)


def test_a_description_that_cannot_be_hashed_is_refused():
    with pytest.raises(ValueError, match='must be hashed'):
        Step('a', 'CFP_A', enabled_default=False)
    with pytest.raises(ValueError, match='stamps no card'):
        Step('a', hashed=True)
    with pytest.raises(ValueError, match='twice'):
        Instrument('x', [Step('a', 'CFP_A')], [Step('a', 'CFP_B')])
    with pytest.raises(ValueError, match='same card'):
        Instrument('x', [Step('a', 'CFP_A')], [Step('b', 'CFP_A')])
    with pytest.raises(ValueError, match='not one of its steps'):
        Instrument('x', [Step('a', 'CFP_A', hashed=True, hash_with=['b'])], [])
