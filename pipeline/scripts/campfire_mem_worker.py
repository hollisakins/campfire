"""Child-side half of ``measure_nirspec_memory.py``.

Runs one pipeline task inside a fresh forkserver worker process and records
that worker's kernel-tracked peak RSS (VmHWM). The task's real return value
goes back unchanged, so the orchestration sees exactly what it would see with
the production pool.

This module must be importable from forkserver children: the measuring
harness puts its own directory on ``sys.path`` before the first pool is
created, and children inherit that path from the forkserver helper.

VmHWM is read at the end of the task body, before the result is pickled back
and the worker tears down; the residual (result pickling, GC) is small and is
not part of the recorded peak.
"""

import json
import os
import time
import traceback


def vmhwm_kb():
    """This process's peak RSS in kB, as tracked by the kernel (Linux)."""
    try:
        with open('/proc/self/status') as f:
            for line in f:
                if line.startswith('VmHWM:'):
                    return int(line.split()[1])
    except OSError:
        pass
    return -1


def run_measured_task(payload):
    """Run ``payload['func'](*payload['args'], **payload['kwargs'])``.

    Writes one JSON record to ``payload['rec_path']`` (atomically) whether
    the task succeeds or raises; the exception then propagates to the parent
    exactly as the production pool would deliver it.
    """
    t0 = time.time()
    ok = True
    err = None
    tb = None
    try:
        return payload['func'](*payload.get('args', ()), **payload.get('kwargs', {}))
    except BaseException as exc:  # noqa: BLE001 - recorded, then re-raised
        ok = False
        err = f'{type(exc).__name__}: {exc}'
        tb = traceback.format_exc(limit=8)
        raise
    finally:
        rec = {
            'type': 'task',
            'step': payload.get('step'),
            'call_id': payload.get('call_id'),
            'task_index': payload.get('task_index'),
            'label': payload.get('label'),
            'ok': ok,
            'error': err,
            'wall_s': round(time.time() - t0, 2),
            'peak_rss_kb': vmhwm_kb(),
            'pid': os.getpid(),
        }
        if tb is not None:
            rec['traceback'] = tb
        tmp = payload['rec_path'] + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(rec, f)
        os.replace(tmp, payload['rec_path'])