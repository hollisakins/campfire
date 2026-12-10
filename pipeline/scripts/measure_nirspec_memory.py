#!/usr/bin/env python3
"""Measure per-task peak memory for every parallel step of the NIRSpec pipeline.

Phase 1 of ``docs/plan-nirspec-memory-limits.md``. Runs the real stage
functions (``run_stage1``, ``run_stage2a``, ``run_stage2b``, ``run_stage3``)
against a scratch ``CAMPFIRE_ROOT`` with ``common.parallel.dispatch`` replaced
by a measuring dispatcher. Every task runs in a fresh forkserver worker
(the production start method, preloads included) via
``Pool(processes=1, maxtasksperchild=1, chunksize=1)``, and records that
worker's kernel-tracked peak RSS (VmHWM) to a JSONL file. Because each task
gets a fresh worker, the recorded peak belongs to exactly one task, and it
includes the preload baseline as in production.

The scratch root must already exist and hold: ``raw`` (symlink to the real
tree is fine), ``config/`` (a copy of the real config dir, so observations.toml
is used as-is), ``reference/nirspec/<obs>`` (copied from the real tree),
``cache/`` (copied), and an empty ``products/``. The real tree is only read.
The pipeline's own skip logic makes an interrupted run resumable: rerun with
the same arguments and completed work is skipped.

``--worker-mode persistent`` answers a different question: does a long-lived
pool worker (production ``dispatch`` keeps workers for the whole call, with no
``maxtasksperchild``) peak higher than a fresh one? One worker then runs every
task of a dispatch call in sequence; before each task it records its carried
RSS and resets VmHWM (``/proc/self/clear_refs``), so each task's peak is
measured in a used worker and can be compared task by task with a fresh-mode
run of the same inputs.

``--worker-mode production`` checks the real thing: the original
``dispatch`` runs every call with the stage's ``-p`` and the call site's
``maxtasksperchild`` (``--maxtasksperchild none`` forces long-lived workers,
for an A/B against the site setting). Each task records its worker's VmHWM
(not reset, so the per-pid maximum is that worker's peak) and carried RSS; a
sampler thread records the summed RSS of all pool workers - the number a
``-mem`` budget has to cover - and each call writes a ``dispatch`` record
(wall time, workers seen, aggregate peak).

Not measured here: ``zfit`` and ``summary`` (serial, out of scope per the
plan), ``linefit`` (separate command, raw Pool), and ``stage3.combine`` unless
``--stage3-combine-method 1d`` is passed (the default combine method is '2d').

Usage:
    python pipeline/scripts/measure_nirspec_memory.py \
        --root /home/ataylor/campfire-memory-lab \
        --obs capers_egs_p1 \
        --stages stage1,stage2a,stage2b,stage3 \
        --out /home/ataylor/campfire-memory-lab/results/capers_egs_p1.jsonl

Run B (stage2b/stage3 on a source sample of pre-computed stage2a products):
    # pass 1 — default combine method ('2d'): stage2b + the stage3 main path
    python pipeline/scripts/measure_nirspec_memory.py \
        --root /home/ataylor/campfire-memory-lab/capers_egs_p1 \
        --obs capers_egs_p1 \
        --stages stage2b,stage3 \
        --source-ids 360,915,1008
    # pass 2 — '1d' combine on the multi-group sources (stage3.combine fires)
    python pipeline/scripts/measure_nirspec_memory.py \
        --root /home/ataylor/campfire-memory-lab/capers_egs_p1 \
        --obs capers_egs_p1 \
        --stages stage3 --source-ids 915,1008 \
        --stage3-combine-method 1d --overwrite
"""

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from functools import partial
from pathlib import Path

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

# Orchestrator function names whose dispatch calls map to a pipeline step.
_ORCHESTRATORS = {
    'run_stage1', 'run_stage2a', 'run_stage2b', 'run_stage3',
    'detect_stuck_shutters', 'detect_stuck', 'run', 'run_linefit',
}

# (worker function name, calling orchestrator) -> step ID.  The plan's table.
_STEP_MAP = {
    ('run_stage1_single_uncal', 'run_stage1'): 'stage1.detector1',
    ('subtract_background_from_rate_file', 'run_stage1'): 'stage1.bkgsub',
    ('bkgsub_with_masks', 'run_stage1'): 'stage1.bkgsub',
    ('run_stage2a_single_rate', 'run_stage2a'): 'stage2a.spec2',
    ('fix_units', 'run_stage2a'): 'stage2a.fix_units',
    ('resample_single_exposure', 'run_stage2a'): 'stage2a.resample',
    ('stamp_exp_group_single', 'run_stage2a'): 'stage2a.stamp',
    ('plot_stage2a_results', 'run_stage2a'): 'stage2a.plots',
    ('_analyze_source_task', 'detect_stuck_shutters'): 'stage2a.stuck',
    ('run_stage2b_single_slitlet', 'run_stage2b'): 'stage2b.bkgsub',
    ('stamp_exp_group_single', 'run_stage2b'): 'stage2b.stamp',
    ('plot_stage2a_results', 'run_stage2b'): 'stage2b.plots',
    ('resample_single_exposure', 'detect_stuck'): 'detect-stuck.resample',
    ('plot_stage2a_results', 'detect_stuck'): 'detect-stuck.plots',
    ('run_stage3_single_source', 'run_stage3'): 'stage3.spec3',
    ('opt_ext_single_source', 'run_stage3'): 'stage3.optext',
    ('combine_per_eg_spectra', 'run_stage3'): 'stage3.combine',
}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def vmhwm_self():
    """This process's peak RSS in kB (VmHWM); -1 off Linux."""
    try:
        with open('/proc/self/status') as f:
            for line in f:
                if line.startswith('VmHWM:'):
                    return int(line.split()[1])
    except OSError:
        pass
    return -1


def _forkserver_helper_kb():
    """Peak RSS of the forkserver helper + resource tracker, once (kB)."""
    total, found = 0, False
    for pid in os.listdir('/proc'):
        if not pid.isdigit():
            continue
        try:
            with open(f'/proc/{pid}/cmdline', 'rb') as f:
                cmd = f.read().decode(errors='replace')
        except OSError:
            continue
        if 'forkserver' not in cmd and 'resource_tracker' not in cmd:
            continue
        try:
            with open(f'/proc/{pid}/status') as f:
                for line in f:
                    if line.startswith('VmHWM:'):
                        total += int(line.split()[1])
                        found = True
        except OSError:
            pass
    return total if found else None


def _collect_strings(obj, out, depth=0):
    if depth > 4 or len(out) > 40:
        return
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, (list, tuple)):
        for x in obj:
            _collect_strings(x, out, depth + 1)
    elif isinstance(obj, dict):
        for x in obj.values():
            _collect_strings(x, out, depth + 1)


def _label_and_sizes(task, workspace_dir):
    """Best-effort human label and input file sizes for a task."""
    strings = []
    _collect_strings(task, strings)
    label = None
    sizes = {}
    for s in strings:
        if s.endswith('.fits'):
            if label is None:
                label = os.path.basename(s)
            candidates = [s] if os.path.isabs(s) else [os.path.join(workspace_dir, s)]
            for p in candidates:
                try:
                    if os.path.isfile(p) and os.path.basename(s) not in sizes:
                        sizes[os.path.basename(s)] = os.path.getsize(p)
                        break
                except OSError:
                    continue
    if label is None:
        if hasattr(task, '__len__') and not isinstance(task, (str, bytes)):
            try:
                label = f'{type(task).__name__}[{len(task)}]'
            except TypeError:
                label = None
        if label is None:
            label = repr(task)[:160]
    return label, sizes


def _git_info():
    repo = os.path.abspath(os.path.join(SCRIPT_DIR, '..', '..'))
    try:
        head = subprocess.run(['git', '-C', repo, 'rev-parse', 'HEAD'],
                              capture_output=True, text=True, timeout=10).stdout.strip()
        branch = subprocess.run(['git', '-C', repo, 'rev-parse', '--abbrev-ref', 'HEAD'],
                                capture_output=True, text=True, timeout=10).stdout.strip()
        dirty = bool(subprocess.run(['git', '-C', repo, 'status', '--porcelain'],
                                    capture_output=True, text=True, timeout=10).stdout.strip())
    except Exception:
        head = branch = None
        dirty = None
    return {'repo': repo, 'head': head, 'branch': branch, 'dirty': dirty}


def _package_versions():
    from importlib.metadata import version, PackageNotFoundError
    names = ['campfire-pipeline', 'campfire-layout', 'jwst', 'stcal', 'crds',
             'numpy', 'scipy', 'astropy', 'stdatamodels', 'spectres', 'numba']
    out = {}
    for n in names:
        try:
            out[n] = version(n)
        except PackageNotFoundError:
            out[n] = None
    return out


class _PoolSampler(threading.Thread):
    """Sum the RSS of this process's pool workers every *interval* seconds.

    Pool workers are children of the forkserver helper (itself a child of this
    process); with spawn they are direct children. Records the peak summed RSS,
    the most workers alive at once, and every worker pid seen.
    """

    def __init__(self, interval=0.5):
        super().__init__(daemon=True)
        self.interval = interval
        self.peak_kb = 0
        self.max_workers = 0
        self._pids = set()
        self._stop_evt = threading.Event()

    @property
    def workers_seen(self):
        return len(self._pids)

    @staticmethod
    def _ppid_rss(pid):
        ppid = rss = None
        try:
            with open(f'/proc/{pid}/status') as f:
                for line in f:
                    if line.startswith('PPid:'):
                        ppid = int(line.split()[1])
                    elif line.startswith('VmRSS:'):
                        rss = int(line.split()[1])
        except (OSError, ValueError):
            pass
        return ppid, rss

    def _sample(self):
        me = os.getpid()
        procs = {}
        for name in os.listdir('/proc'):
            if name.isdigit():
                ppid, rss = self._ppid_rss(int(name))
                if ppid is not None:
                    procs[int(name)] = (ppid, rss or 0)
        helpers = {p for p, (pp, _) in procs.items() if pp == me}
        workers = {p: rss for p, (pp, rss) in procs.items()
                   if pp in helpers or (pp == me and rss > 0)}
        # drop the forkserver helper / resource tracker themselves
        for p in helpers:
            try:
                with open(f'/proc/{p}/cmdline', 'rb') as f:
                    cmd = f.read()
            except OSError:
                cmd = b''
            if b'forkserver' in cmd or b'resource_tracker' in cmd:
                workers.pop(p, None)
        self._pids.update(workers)
        self.max_workers = max(self.max_workers, len(workers))
        self.peak_kb = max(self.peak_kb, sum(workers.values()))

    def run(self):
        while not self._stop_evt.is_set():
            self._sample()
            self._stop_evt.wait(self.interval)

    def stop(self):
        self._stop_evt.set()
        self.join(timeout=5)


# ---------------------------------------------------------------------------
# the measuring dispatcher
# ---------------------------------------------------------------------------

class Measurer:
    """Drop-in replacement for ``common.parallel.dispatch`` that measures.

    Runs every task in a fresh forkserver worker (``processes=1``,
    ``maxtasksperchild=1``, ``chunksize=1``) so each recorded VmHWM belongs to
    exactly one task. Returns the same ordered result list the serial path of
    ``dispatch`` returns, so the orchestration is unchanged.
    """

    def __init__(self, out_path, records_root, workspace_dir='',
                 worker_mode='fresh', mtpc_override='site', orig_dispatch=None):
        self.worker_mode = worker_mode
        self.mtpc_override = mtpc_override
        self.orig_dispatch = orig_dispatch
        self.out_path = out_path
        self.records_root = records_root
        self.workspace_dir = workspace_dir
        self._calls = {}
        self._stats = {}          # step -> list of peak_rss_kb
        self._forkserver_kb = None
        self._out = open(out_path, 'a')

    # -- record helpers ------------------------------------------------------

    def write(self, rec):
        rec.setdefault('timestamp', time.strftime('%Y-%m-%dT%H:%M:%S%z'))
        self._out.write(json.dumps(rec, default=str) + '\n')
        self._out.flush()

    def close(self):
        self._out.close()

    # -- dispatch replacement --------------------------------------------------

    def _caller_name(self):
        frame = sys._getframe(1)
        while frame is not None:
            if frame.f_code.co_name in _ORCHESTRATORS:
                return frame.f_code.co_name
            frame = frame.f_back
        return None

    def dispatch(self, func, tasks, n_processes=1, use_starmap=False, retry=False,
                 initializer=None, initargs=(), maxtasksperchild=None, **kwargs):
        import campfire_pipeline.common.parallel as parallel_mod
        import campfire_mem_worker

        tasks = list(tasks)
        raw = getattr(func, '__name__', None)
        if raw is None:  # functools.partial or similar
            inner = getattr(func, 'func', None)
            raw = getattr(inner, '__name__', type(func).__name__)
        caller = self._caller_name()
        step = _STEP_MAP.get((raw, caller))
        if step is None:
            step = f'UNMAPPED.{raw}@{caller}'

        key = step
        self._calls[key] = self._calls.get(key, 0) + 1
        call_id = f'{key}#call{self._calls[key]}'

        bound = func
        if retry:
            bound = parallel_mod._RetryOnIOError(bound)
        if kwargs:
            bound = partial(bound, **kwargs)

        rec_dir = tempfile.mkdtemp(prefix='memrec-', dir=self.records_root)
        parent_before = vmhwm_self()
        log_start = time.time()

        payloads = []
        for i, task in enumerate(tasks):
            args = tuple(task) if use_starmap else (task,)
            label, sizes = _label_and_sizes(task, self.workspace_dir)
            payloads.append({
                'func': bound,
                'args': args,
                'kwargs': {},
                'rec_path': os.path.join(rec_dir, f'{i:05d}.json'),
                'step': step,
                'call_id': call_id,
                'task_index': i,
                'label': label,
                'sizes': sizes,
                'reset_hwm': self.worker_mode == 'persistent',
                'record_rss': self.worker_mode == 'production',
            })

        results, error = None, None
        sampler = None
        mtpc = None
        try:
            if self.worker_mode == 'production':
                mtpc = (maxtasksperchild if self.mtpc_override == 'site'
                        else None)
                sampler = _PoolSampler()
                sampler.start()
                # map, not starmap: each payload is one dict argument.
                results = self.orig_dispatch(
                    campfire_mem_worker.run_measured_task, payloads,
                    n_processes=n_processes, initializer=initializer,
                    initargs=initargs, maxtasksperchild=mtpc)
            else:
                # fresh: one task per worker; persistent: one worker for the call
                mtpc = 1 if self.worker_mode == 'fresh' else None
                with parallel_mod._MP_CTX.Pool(
                        processes=1, maxtasksperchild=mtpc,
                        initializer=initializer, initargs=initargs) as pool:
                    results = pool.map(campfire_mem_worker.run_measured_task,
                                       payloads, chunksize=1)
        except BaseException as exc:  # noqa: BLE001 - recorded, then re-raised
            error = exc
        finally:
            if sampler is not None:
                sampler.stop()
            wall = time.time() - log_start
            parent_after = vmhwm_self()
            peaks = []
            for i in range(len(payloads)):
                rp = payloads[i]['rec_path']
                if not os.path.exists(rp):
                    continue
                try:
                    with open(rp) as f:
                        rec = json.load(f)
                except (OSError, ValueError):
                    continue
                rec['sizes'] = payloads[i].get('sizes') or {}
                rec['parent_rss_kb_before'] = parent_before
                rec['parent_rss_kb_after'] = parent_after
                rec['call_wall_s'] = round(wall, 2)
                rec['call_task_count'] = len(payloads)
                rec.setdefault('worker_mode', self.worker_mode)
                self.write(rec)
                if rec.get('ok') and rec.get('peak_rss_kb', -1) > 0:
                    peaks.append(rec['peak_rss_kb'])
            self._stats.setdefault(step, []).extend(peaks)
            if self.worker_mode == 'production':
                self.write({
                    'type': 'dispatch', 'step': step, 'call_id': call_id,
                    'n_tasks': len(payloads), 'n_processes': n_processes,
                    'maxtasksperchild': mtpc,
                    'site_maxtasksperchild': maxtasksperchild,
                    'wall_s': round(wall, 2),
                    'workers_seen': sampler.workers_seen if sampler else None,
                    'max_concurrent_workers': sampler.max_workers if sampler else None,
                    'aggregate_peak_rss_kb': sampler.peak_kb if sampler else None,
                    'ok': error is None,
                })
            shutil.rmtree(rec_dir, ignore_errors=True)
            if self._forkserver_kb is None:
                self._forkserver_kb = _forkserver_helper_kb()
                if self._forkserver_kb is not None:
                    self.write({'type': 'forkserver_helper',
                                'peak_rss_kb': self._forkserver_kb,
                                'note': 'forkserver helper + resource tracker, once per run'})
            from campfire_pipeline.common.io import log
            log(f'[mem] {call_id}: {len(payloads)} tasks measured, '
                f'parent VmHWM {parent_before // 1024}->{parent_after // 1024} MB, '
                f'{wall:.0f}s')

        if error is not None:
            raise error
        return results

    # -- summary ---------------------------------------------------------------

    def summary(self):
        lines = []
        for step in sorted(self._stats):
            peaks = self._stats[step]
            if not peaks:
                continue
            peaks_sorted = sorted(peaks)
            n = len(peaks_sorted)
            p95 = peaks_sorted[min(n - 1, int(0.95 * n))]
            lines.append(
                f'  {step:24s} n={n:4d}  max={peaks_sorted[-1] / 1024:8.1f} MB  '
                f'p95={p95 / 1024:8.1f} MB  mean={sum(peaks) / n / 1024:8.1f} MB')
        return '\n'.join(lines)


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def _parse_args():
    p = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument('--root', required=True,
                   help='scratch CAMPFIRE_ROOT (products are written here)')
    p.add_argument('--obs', required=True, help='observation name (observations.toml)')
    p.add_argument('--stages', default='stage1,stage2a,stage2b,stage3',
                   help='comma-separated stages to run, in order')
    p.add_argument('--out', default=None,
                   help='JSONL results file (default <root>/results/<obs>.jsonl)')
    p.add_argument('--config', default=None,
                   help='pipeline config file (default: normal resolution)')
    p.add_argument('--overwrite', action='store_true',
                   help='pass --overwrite through to the stages')
    p.add_argument('--processes', type=int, default=4,
                   help='value handed to the stage functions so their n_processes>1 '
                        'gates (CRDS prefetch) fire as in a real parallel run; the '
                        'measuring dispatcher ignores it')
    p.add_argument('--stage3-combine-method', default=None, choices=['2d', '1d'],
                   help="override [nirspec.stage3].combine_method ('1d' exercises "
                        'stage3.combine)')
    p.add_argument('--source-ids', default=None,
                   help='comma-separated source IDs; restricts stage2a/stage2b/'
                        "stage3 to these sources (default: 'all'). Run B uses it "
                        'to measure a sample of sources per observation.')
    p.add_argument('--worker-mode', default='fresh',
                   choices=['fresh', 'persistent', 'production'],
                   help='fresh: every task in a new worker (the profile '
                        'measurement); persistent: one long-lived worker per '
                        'dispatch call, VmHWM reset before each task; '
                        'production: the real dispatch at the stage\'s -p')
    p.add_argument('--maxtasksperchild', default='site',
                   choices=['site', 'none'],
                   help="production mode: 'site' uses each call site's "
                        "maxtasksperchild, 'none' forces long-lived workers")
    return p.parse_args()


def main():
    args = _parse_args()
    root = os.path.abspath(args.root)
    # Must be set before any campfire import resolves paths.
    os.environ['CAMPFIRE_ROOT'] = root

    # --source-ids: restrict the per-source stages to a sample. stage1 is
    # uncal-level and has no source concept; stage2a/stage2b/stage3 honor it.
    source_ids = 'all'
    if args.source_ids:
        source_ids = [int(s) for s in args.source_ids.split(',') if s.strip()]
        if not source_ids:
            raise SystemExit('--source-ids given but no valid IDs parsed')

    import campfire_pipeline.common.parallel as parallel_mod
    from campfire_pipeline.common.io import log
    from campfire_pipeline.config import (
        load_config, setup_environment, resolve_paths, get_stage_config,
        resolve_observations_file,
    )
    from campfire_pipeline.nirspec.observation import Observation
    from campfire_pipeline.nirspec.stage1 import run_stage1
    from campfire_pipeline.nirspec.stage2 import run_stage2a, run_stage2b
    from campfire_pipeline.nirspec.stage3 import run_stage3

    out_path = args.out or os.path.join(root, 'results', f'{args.obs}.jsonl')
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    records_root = os.path.join(root, 'results')
    os.makedirs(records_root, exist_ok=True)

    measurer = Measurer(out_path, records_root, worker_mode=args.worker_mode,
                        mtpc_override=args.maxtasksperchild,
                        orig_dispatch=parallel_mod.dispatch)
    parallel_mod.dispatch = measurer.dispatch  # stage modules import lazily

    config = load_config(args.config)
    setup_environment(config)
    paths = resolve_paths(config)
    obs = Observation.load(args.obs)
    # Production semantics (cli.py): --overwrite bypasses per-product skip
    # checks inside the stages; it never wipes the workspace — that would
    # delete the very products the stages consume (stage2b/stage3 read the
    # canonical files stage2a wrote). Wipe the products dir by hand for a
    # fresh start.
    obs.setup_workspace_directory(paths['data_dir'], paths['products_dir'],
                                  overwrite=False)
    measurer.workspace_dir = obs.workspace_dir

    # --- run metadata ---------------------------------------------------------
    import toml
    with open(resolve_observations_file(), 'r') as f:
        obs_entry = toml.load(f).get(args.obs)
    meminfo = {}
    try:
        with open('/proc/meminfo') as f:
            for line in f:
                if line.startswith(('MemTotal', 'MemAvailable')):
                    meminfo[line.split()[0]] = line.split()[1] + ' kB'
    except OSError:
        pass
    from campfire_pipeline.common.version import get_reduction_version
    measurer.write({
        'type': 'run_meta',
        'obs': args.obs,
        'obs_entry': obs_entry,
        'stages': args.stages,
        'worker_mode': args.worker_mode,
        'maxtasksperchild': args.maxtasksperchild,
        'processes': args.processes,
        'source_ids': source_ids,
        'overwrite': args.overwrite,
        'stage3_combine_method': args.stage3_combine_method,
        'campfire_root': root,
        'workspace_dir': obs.workspace_dir,
        'crds_path': os.environ.get('CRDS_PATH'),
        'crds_context': (config.get('environment') or {}).get('CRDS_CONTEXT'),
        'config_path': args.config,
        'reduction_version': get_reduction_version(),
        'git': _git_info(),
        'packages': _package_versions(),
        'platform': platform.platform(),
        'python': sys.version.split()[0],
        'cpu_count': os.cpu_count(),
        'meminfo': meminfo,
    })

    stages = [s.strip() for s in args.stages.split(',') if s.strip()]
    unknown = set(stages) - {'stage1', 'stage2a', 'stage2b', 'stage3'}
    if unknown:
        raise SystemExit(f'unknown stage(s): {sorted(unknown)}')

    try:
        for stage in stages:
            t0 = time.time()
            parent0 = vmhwm_self()
            log(f'[mem] === {args.obs}: {stage} ===')
            if stage == 'stage1':
                sc = get_stage_config('stage1', config, obs)
                run_stage1(obs, sc, n_processes=args.processes,
                           overwrite=args.overwrite,
                           data_dir=paths['data_dir'],
                           products_dir=paths['products_dir'])
            elif stage == 'stage2a':
                sc = get_stage_config('stage2', config, obs)
                run_stage2a(obs, sc, source_ids=source_ids, n_processes=args.processes,
                            overwrite=args.overwrite, plot=True, cfg=config)
            elif stage == 'stage2b':
                sc = get_stage_config('stage2', config, obs)
                run_stage2b(obs, sc, source_ids=source_ids, n_processes=args.processes,
                            overwrite=args.overwrite)
            elif stage == 'stage3':
                sc = get_stage_config('stage3', config, obs)
                if args.stage3_combine_method:
                    sc['combine_method'] = args.stage3_combine_method
                run_stage3(obs, sc, config, source_ids=source_ids,
                           n_processes=args.processes, overwrite=args.overwrite,
                           data_dir=paths['data_dir'],
                           products_dir=paths['products_dir'])
            measurer.write({
                'type': 'stage_meta',
                'stage': stage,
                'parent_rss_kb_start': parent0,
                'parent_rss_kb_end': vmhwm_self(),
                'wall_s': round(time.time() - t0, 1),
            })
    finally:
        print(f'\n[mem] per-step peak RSS so far ({args.obs}):')
        print(measurer.summary())
        measurer.close()


if __name__ == '__main__':
    main()