"""imaging/shard.py and a combine shard of a field of tiles."""

import pytest

from campfire_pipeline.imaging import shard


def test_shards_share_nothing_and_hold_everything():
    units = list('abcdefg')
    parts = [shard.take(units, (k, 3)) for k in (1, 2, 3)]
    assert parts == [['a', 'd', 'g'], ['b', 'e'], ['c', 'f']]
    assert shard.take(units, None) == units
    assert shard.take(units, (9, 9)) == []          # more shards than units
    assert shard.parse_shard('3/40') == (3, 40)
    assert shard.parse_shard(None) is None
    for bad in ('0/4', '5/4', 'x', '3'):
        with pytest.raises(ValueError):
            shard.parse_shard(bad)


class _Field:
    name, instrument = 'f', 'nircam'
    tiles = {'t3': None, 't1': None, 't2': None}
    filters = ['f444w']

    def __init__(self):
        self.prepared = []

    def prepare_flags(self, filt, **kw):
        self.prepared.append((filt, kw['keep_spike_setting'], kw['epoch']))


def _patched(monkeypatch, pending):
    from campfire_pipeline.imaging import orchestrate
    monkeypatch.setattr(orchestrate, 'activate_config_hashes',
                        lambda *a: {})
    monkeypatch.setattr(orchestrate, 'align_enabled', lambda *a: False)
    monkeypatch.setattr(orchestrate, 'spike_fuse', lambda *a: False)
    monkeypatch.setattr(orchestrate, 'resolve_filters', lambda f, field: f)
    monkeypatch.setattr(orchestrate, 'outlier_pending',
                        lambda field, config, filt, tiles=None, epoch=None:
                        pending(tiles))
    return orchestrate


def test_a_tile_shard_drizzles_its_tiles_and_writes_no_flags(monkeypatch):
    orchestrate = _patched(monkeypatch, lambda tiles: [])
    steps = []
    run = lambda step, field, config, **kw: steps.append((step, kw))
    field = _Field()
    for k in (1, 2):
        orchestrate.run_combine_shard(field, {}, (k, 2), filters=['f444w'],
                                      step_runner=run, epoch='e1')
    assert [s for s, _ in steps] == ['resample', 'resample']
    assert [kw['tiles'] for _, kw in steps] == [['t1', 't3'], ['t2']]
    assert all(kw['epoch'] == 'e1' for _, kw in steps)
    # flag files are prepared as a standalone resample does: none is reset
    assert field.prepared == [('f444w', True, 'e1')] * 2

    # named tiles are the units; a shard with none does nothing
    steps.clear()
    orchestrate.run_combine_shard(field, {}, (2, 2), filters=['f444w'],
                                  tiles=['t2'], step_runner=run)
    assert steps == []


def test_a_tile_shard_stops_when_flags_are_not_current(monkeypatch):
    orchestrate = _patched(
        monkeypatch, lambda tiles: ['/x/jw1_nrca1.fits'] if 't2' in tiles
        else [])
    steps = []
    run = lambda step, field, config, **kw: steps.append(step)
    with pytest.raises(RuntimeError, match='cfpipe nircam outlier --field f'):
        orchestrate.run_combine_shard(_Field(), {}, (2, 2),
                                      filters=['f444w'], step_runner=run)
    assert steps == []
    orchestrate.run_combine_shard(_Field(), {}, (1, 2), filters=['f444w'],
                                  step_runner=run)
    assert steps == ['resample']


def test_the_commands_take_a_shard():
    from click.testing import CliRunner

    from campfire_pipeline.miri.cli import main as miri
    from campfire_pipeline.nircam.cli import main as nircam
    from campfire_pipeline.roman.cli import main as roman
    runner = CliRunner()
    for main in (nircam, miri, roman):
        assert '--shard' in runner.invoke(main, ['combine', '--help']).output
    out = runner.invoke(roman, ['process', '--help']).output
    assert '--shard' in out and '--part' not in out
    out = runner.invoke(roman, ['combine', '--help']).output
    assert '--block' not in out
    assert 'plan' not in roman.commands
