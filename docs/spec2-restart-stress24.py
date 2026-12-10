"""24-worker check of dispatch(maxtasksperchild=1) with a spec2-like leaky task.

Real campfire dispatch (forkserver, production preloads), synthetic task:
allocate a working set, keep a fixed leak in module state (as spec2 does, ~275
MiB/rate file), then sleep so 24 workers can coexist on a 4-core box. Reports
wall time, workers seen, peak summed RSS of the pool and the worst per-worker
peak, for long-lived workers vs one task per worker. A second run with tiny
no-alloc tasks measures the per-restart cost.

Usage: python docs/spec2-restart-stress24.py OUT.json  (CAMPFIRE_ROOT at a scratch dir)
"""
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'pipeline', 'scripts'))

_LEAK = []
MB = 1024 ** 2


def _vmhwm_kb():
    with open('/proc/self/status') as f:
        for line in f:
            if line.startswith('VmHWM:'):
                return int(line.split()[1])


def leaky_task(args):
    work_mb, leak_mb, sleep_s = args
    work = np.ones(work_mb * MB // 8)          # transient working set
    _LEAK.append(np.ones(leak_mb * MB // 8))   # retained across tasks
    time.sleep(sleep_s)
    del work
    return os.getpid(), _vmhwm_kb()


def tiny_task(sleep_s):
    time.sleep(sleep_s)
    return os.getpid(), _vmhwm_kb()


def run(func, tasks, n, mtpc):
    from campfire_pipeline.common.parallel import dispatch
    from measure_nirspec_memory import _PoolSampler
    sampler = _PoolSampler(interval=0.25)
    sampler.start()
    t0 = time.time()
    out = dispatch(func, tasks, n_processes=n, maxtasksperchild=mtpc)
    wall = time.time() - t0
    sampler.stop()
    per_pid = {}
    for pid, hwm in out:
        per_pid[pid] = max(per_pid.get(pid, 0), hwm)
    return {
        'n_processes': n, 'maxtasksperchild': mtpc, 'n_tasks': len(tasks),
        'wall_s': round(wall, 2),
        'distinct_worker_pids': len(per_pid),
        'max_concurrent_workers': sampler.max_workers,
        'aggregate_peak_mb': round(sampler.peak_kb / 1024),
        'worst_worker_peak_mb': round(max(per_pid.values()) / 1024),
    }


if __name__ == '__main__':
    n = 24
    results = []
    # memory: 96 tasks over 24 workers (4 per worker when they persist)
    leaky = [(200, 50, 2.0)] * 96
    for mtpc in (None, 1, None, 1):
        r = run(leaky_task, leaky, n, mtpc)
        r['kind'] = 'leaky 200MB work + 50MB leak'
        results.append(r)
        print(json.dumps(r), flush=True)
    # restart cost: 480 tiny tasks over 24 workers (20 per worker)
    tiny = [0.2] * 480
    for mtpc in (None, 1, None, 1):
        r = run(tiny_task, tiny, n, mtpc)
        r['kind'] = 'tiny 0.2s no-alloc'
        results.append(r)
        print(json.dumps(r), flush=True)
    json.dump(results, open(sys.argv[1], 'w'), indent=1)
