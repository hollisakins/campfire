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

    stale = ()

    def prepare_flags(self, filt, **kw):
        from campfire_pipeline.imaging.field import FlagsNotReady
        self.prepared.append((filt, kw['read_only'], kw['epoch']))
        if self.stale:
            raise FlagsNotReady(self.stale)


def _patched(monkeypatch, pending):
    from campfire_pipeline.imaging import orchestrate
    monkeypatch.setattr(orchestrate, 'activate_config_hashes',
                        lambda *a: {})
    monkeypatch.setattr(orchestrate, 'align_enabled', lambda *a: False)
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
    assert all(kw['epoch'] == 'e1' and kw['flags_read_only']
               for _, kw in steps)
    assert field.prepared == [('f444w', True, 'e1')] * 2      # read only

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
    # nor when an exposure's flag file is missing or not current
    field = _Field()
    field.stale = ['/x/jw2_nrca1.fits']
    with pytest.raises(RuntimeError, match='jw2_nrca1.fits'):
        orchestrate.run_combine_shard(field, {}, (1, 2), filters=['f444w'],
                                      step_runner=run)
    assert steps == ['resample']


def test_a_read_only_preparation_writes_nothing(tmp_path):
    """``Field.prepare_flags(read_only=True)``, on real flag files."""
    import os

    import numpy as np
    from astropy.io import fits

    from campfire_pipeline.imaging import flags
    from campfire_pipeline.imaging.field import Field, FlagsNotReady

    work = tmp_path / 'work'
    flag_dir = str(work)
    paths = []
    for n in (1, 2):
        p = str(tmp_path / f'jw{n}_nrca1.fits')
        fits.PrimaryHDU(np.zeros((4, 4), 'f4')).writeto(p)
        paths.append(p)

    class Fake:
        get_exposure_files = lambda self, filt: paths
        filter_dir = lambda self, filt, work=False: flag_dir
        _quarantine_not_aligned = Field._quarantine_not_aligned

    prepare = lambda **kw: Field.prepare_flags(Fake(), 'f444w',
                                               read_only=True, **kw)
    with pytest.raises(FlagsNotReady) as e:
        prepare()
    assert e.value.exposures == paths and not work.exists()
    flags.ensure(str(work), paths[0])
    with pytest.raises(FlagsNotReady) as e:
        prepare()
    assert e.value.exposures == paths[1:]
    flags.ensure(str(work), paths[1])
    (work / 'jw9_nrca1_flags.fits').write_bytes(b'')   # no longer admitted
    snapshot = lambda: {n: os.stat(work / n).st_mtime_ns
                        for n in os.listdir(work)}
    before = snapshot()
    assert prepare() == sorted(paths)
    # an exposure rewritten with the same content is current, and not touched
    os.utime(paths[0], ns=(1, 1))
    assert prepare() == sorted(paths)
    assert snapshot() == before


def test_a_miri_shard_runs_each_filter_under_its_own_config(monkeypatch):
    from campfire_pipeline.miri import orchestrate as miri
    seen = []
    monkeypatch.setattr(miri, '_field_for_filter',
                        lambda field, config, filt: (field, filt))
    monkeypatch.setattr(
        miri._shared, 'run_combine_shard',
        lambda field, config, shard, **kw: seen.append((field, kw)))
    miri.run_combine_shard('f', {}, (1, 2), filters=['f770w', 'f1800w'],
                           step_runner=miri.run_step, tiles=['t'])
    assert [f for f, _ in seen] == [('f', 'f770w'), ('f', 'f1800w')]
    assert all(kw == {'filters': [f[1]], 'tiles': ['t']} for f, kw in seen)


def test_a_roman_field_of_tiles_has_no_combine_shards():
    from campfire_pipeline.roman import orchestrate as roman

    class F:
        region, filters = None, ['f158']
    with pytest.raises(ValueError, match='projection region'):
        roman.run_combine_shard(F(), {}, (1, 2))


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
