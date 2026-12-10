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

Persistent mode (``payload['reset_hwm']``): the harness keeps one worker alive
across many tasks, as the production pool does. Before each task the worker
records its current RSS (memory carried over from earlier tasks) and resets
VmHWM by writing ``5`` to ``/proc/self/clear_refs``, so the recorded peak is
that task's own peak in a used worker - directly comparable with the
fresh-worker peak of the same task.

Production mode (``payload['record_rss']``): the real ``dispatch`` pool runs
the tasks, so VmHWM is not reset - it is the worker's peak so far, and the
largest value per pid is that worker's peak. The carried RSS is recorded too.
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


def _status_kb(field):
    try:
        with open('/proc/self/status') as f:
            for line in f:
                if line.startswith(field + ':'):
                    return int(line.split()[1])
    except OSError:
        pass
    return -1


def _reset_hwm():
    """Reset this process's VmHWM to its current RSS; False if unsupported."""
    try:
        with open('/proc/self/clear_refs', 'w') as f:
            f.write('5')
        return True
    except OSError:
        return False


#: Tasks this worker process has run so far (persistent mode).
_tasks_run = 0


def run_measured_task(payload):
    """Run ``payload['func'](*payload['args'], **payload['kwargs'])``.

    Writes one JSON record to ``payload['rec_path']`` (atomically) whether
    the task succeeds or raises; the exception then propagates to the parent
    exactly as the production pool would deliver it.
    """
    global _tasks_run
    _tasks_run += 1
    persistent = bool(payload.get('reset_hwm'))
    rss_start = _status_kb('VmRSS')
    hwm_reset = _reset_hwm() if persistent else None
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
        if persistent or payload.get('record_rss'):
            rec.update({
                'worker_mode': 'persistent' if persistent else 'production',
                'worker_task_seq': _tasks_run,
                'rss_start_kb': rss_start,
                'rss_end_kb': _status_kb('VmRSS'),
                'hwm_reset': hwm_reset,
            })
        if tb is not None:
            rec['traceback'] = tb
        tmp = payload['rec_path'] + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(rec, f)
        os.replace(tmp, payload['rec_path'])