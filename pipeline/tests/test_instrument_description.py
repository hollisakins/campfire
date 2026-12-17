"""An imaging instrument is one description (``imaging/instrument.py``); the
step lists, the hashed-step tables and the CRDS steps are read off it."""

import pytest

from campfire_pipeline import config, instruments
from campfire_pipeline.imaging.instrument import Instrument, Step


def test_every_instrument_is_found_by_the_name_its_fields_carry():
    assert instruments.NAMES == ('nircam', 'miri', 'romanwfi', 'acswfc',
                                 'wfc3ir')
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


class _Recorder:
    """A field and the runners of its instrument, recording what the shared
    combine and single-step runs do and in which order."""

    def __init__(self, monkeypatch, name):
        from campfire_pipeline.imaging import orchestrate as shared
        from campfire_pipeline.imaging.instrument import Instrument
        self.shared = shared
        self.calls = []
        self.instrument = name
        self.name = 'f'
        self.filters = ['a']
        self.step_overrides = {}
        for attr in ('scan_status', 'activate_config_hashes',
                     'check_combine_config', 'check_resample_inputs',
                     'stale_flags'):
            monkeypatch.setattr(shared, attr, lambda *a, **k: None)
        monkeypatch.setattr(shared, 'resolve_reduction_version',
                            lambda config: 'v0')
        monkeypatch.setattr(shared, 'spike_fuse', lambda field, config: False)
        monkeypatch.setattr(shared, 'align_enabled', lambda config, f: False)

        def runner(inst, step):
            def run(*args, **kwargs):
                self.calls.append((step, sorted(kwargs)))
            return run
        monkeypatch.setattr(Instrument, 'runner', runner)

    def prepare_flags(self, filt, **kwargs):
        self.calls.append(('PREPARE', kwargs.get('overwrite', False)))

    @property
    def order(self):
        return [name for name, _ in self.calls]


@pytest.mark.parametrize('name,order', [
    ('nircam', ['apply_mask', 'spike_mask', 'PREPARE', 'bad_pixel', 'outlier',
                'resample']),
    ('miri', ['PREPARE', 'outlier', 'resample']),
    ('romanwfi', ['apply_mask', 'PREPARE', 'outlier', 'resample']),
])
def test_a_combine_brings_the_flags_up_to_date_before_its_first_flag_step(
        monkeypatch, name, order):
    field = _Recorder(monkeypatch, name)
    field.shared.run_combine(field, {})
    assert field.order == order
    assert field.calls[-1] == ('resample', ['epoch', 'flags', 'tiles'])
    assert all(kw == ['epoch', 'tiles'] for step, kw in field.calls[:-1]
               if step != 'PREPARE')


@pytest.mark.parametrize('name,step,calls', [
    ('nircam', 'apply_mask', [('apply_mask', ['epoch', 'tiles'])]),
    ('nircam', 'bad_pixel', [('PREPARE', True), ('bad_pixel', ['epoch', 'tiles'])]),
    ('nircam', 'outlier', [('PREPARE', False), ('outlier', ['epoch', 'tiles'])]),
    ('miri', 'outlier', [('PREPARE', False), ('outlier', ['epoch', 'tiles'])]),
    ('romanwfi', 'outlier', [('PREPARE', False), ('outlier', ['epoch', 'tiles'])]),
    ('romanwfi', 'resample', [('PREPARE', False),
                              ('resample', ['epoch', 'flags', 'tiles'])]),
])
def test_a_forced_single_step_resets_the_flags_only_for_bad_pixel(
        monkeypatch, name, step, calls):
    field = _Recorder(monkeypatch, name)
    field.shared.run_step(step, field, {}, overwrite=True)
    assert field.calls == calls


def test_a_single_step_run_knows_only_the_steps_of_the_instrument(monkeypatch):
    field = _Recorder(monkeypatch, 'miri')
    with pytest.raises(ValueError, match='Unknown step'):
        field.shared.run_step('bad_pixel', field, {})


def test_a_chain_that_writes_exposures_after_a_flag_step_is_refused():
    from campfire_pipeline.imaging.instrument import APPLY_MASK, OUTLIER
    with pytest.raises(ValueError, match='follows a step'):
        Instrument('x', [], [OUTLIER, APPLY_MASK])
    with pytest.raises(ValueError, match='only a combine'):
        Instrument('x', [OUTLIER], [])


def test_a_step_is_run_by_its_own_function_or_its_instruments_table():
    from campfire_pipeline.imaging import orchestrate as shared
    from campfire_pipeline.nircam import orchestrate as nircam
    inst = instruments.get('nircam')
    assert inst.runner('outlier') is shared.run_outlier
    assert inst.runner('resample') is shared.run_resample
    assert inst.runner('bad_pixel') is nircam._RUNNERS['bad_pixel']
    for name in instruments.NAMES:
        inst = instruments.get(name)
        for step in inst.steps:
            assert callable(inst.runner(step.name)), (name, step.name)


def test_a_section_taken_from_another_instrument_fills_what_the_own_leaves():
    """MIRI and Roman take the align defaults from NIRCam; their own table and
    the field's overrides win. No other section crosses instruments."""
    import types
    cfg = {'nircam': {'align': {'a': 1, 'b': 1}, 'bkg': {'x': 1}},
           'miri': {'align': {'b': 2}}, 'romanwfi': {}}
    def field(name, **overrides):
        return types.SimpleNamespace(instrument=name, step_overrides=overrides)
    assert config.get_step_config('align', cfg, field('miri')) == {'a': 1, 'b': 2}
    assert config.get_step_config(
        'align', cfg, field('miri', align={'a': 3})) == {'a': 3, 'b': 2}
    assert config.get_step_config('align', cfg, field('romanwfi')) == {
        'a': 1, 'b': 1}
    assert config.get_step_config('bkg', cfg, field('miri')) == {}
    assert config.get_step_config('align', cfg, field('nircam')) == {
        'a': 1, 'b': 1}
    assert instruments.get('nircam').config_from == {}
    assert config.get_nircam_step_config is config.get_step_config
