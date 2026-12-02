"""run_stage2a stamps only the canonicals that survive the stuck-shutter re-run.

The re-run regenerates the canonicals of sources with detected stuck shutters;
a source whose stuck shutters leave no usable data becomes a nodata marker and
its canonical is deleted. The final CFEXPGRP stamping must not use the table
discovered before the re-run (it crashed with FileNotFoundError on RXCJ2211).
"""
import os
import types

from astropy.table import Table

import campfire_pipeline.common.parallel as parallel
import campfire_pipeline.nirspec.plots as plots
import campfire_pipeline.nirspec.stuck_shutters as ss
from campfire_pipeline.nirspec import stage2


class _Obs:
    """Canonicals are files on disk; discovery lists those that exist."""

    name = 'fake'
    directories_setup = True
    manual_masks = {}
    rate_files = ['r1']

    def __init__(self, tmp_path):
        self.dir = tmp_path
        self.stuck_closed_shutters_file = str(tmp_path / 'stuck.toml')
        open(self.stuck_closed_shutters_file, 'w').close()
        self.bkg_overrides = {}

    def path(self, sid):
        return str(self.dir / f'jw_00001_nrs1_{sid}.fits')

    def discover_files(self, ext, source_ids):
        rows = [(self.path(s), 'jw', s) for s in source_ids if os.path.exists(self.path(s))]
        return Table(rows=rows or None, names=('path', 'root', 'source_id'),
                     dtype=(str, str, int))


def test_stamping_skips_canonicals_dropped_by_the_stuck_rerun(tmp_path, monkeypatch):
    obs = _Obs(tmp_path)
    for sid in (1, 2):
        open(obs.path(sid), 'w').close()

    def fake_single_rate(rate, obs, source_ids, **kw):
        # The re-run (source_ids=[2]) finds source 2 fully stuck: nodata.
        if source_ids != 'all':
            for sid in source_ids:
                os.remove(obs.path(sid))
            return []
        return [1, 2]

    stamped = []

    def fake_dispatch(func, tasks, n_processes=1, retry=False, **kw):
        if func is stage2.run_stage2a_single_rate:
            return [fake_single_rate(t, **kw) for t in tasks]
        if func is stage2.stamp_exp_group_single:
            stamped.extend(row['path'] for row in tasks)
        return []

    monkeypatch.setattr(parallel, 'dispatch', fake_dispatch)
    monkeypatch.setattr(stage2.Observation, 'group_files', staticmethod(lambda t: t))
    monkeypatch.setattr(ss, 'detect_stuck_shutters', lambda *a, **k: {'jw': {2: [1, 2]}})
    monkeypatch.setattr(ss, 'merge_stuck_shutters', lambda e, d: ({}, [('jw', 2)]))
    monkeypatch.setattr(ss, 'write_stuck_shutters_toml', lambda *a, **k: None)
    monkeypatch.setattr(ss, 'load_stuck_shutters_tagged', lambda f: {})
    monkeypatch.setattr(plots, 'plot_stuck_shutter_diagnostics', lambda *a, **k: None)
    monkeypatch.setitem(__import__('sys').modules, 'campfire_pipeline.nirspec.masks',
                        types.SimpleNamespace(ensure_fresh=lambda *a: None,
                                              read_sentinel=lambda p: None))

    stage2.run_stage2a(obs, {'detect_stuck_shutters': True}, plot=False)

    assert obs.path(2) not in stamped
    assert obs.path(1) in stamped
