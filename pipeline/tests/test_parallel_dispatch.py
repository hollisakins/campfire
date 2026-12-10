"""``common.parallel.dispatch`` worker lifetime: ``maxtasksperchild``.

With ``maxtasksperchild=1`` every task must run in its own worker process
(the pool hands tasks out one at a time, so a chunk cannot smuggle several
tasks into one worker); without it, workers persist and are reused. Results
keep their order either way, for both the map and the starmap path.
"""
import os

from campfire_pipeline.common.parallel import dispatch


def _pid_and_value(x):
    return os.getpid(), x


def _pid_and_sum(a, b):
    return os.getpid(), a + b


def test_maxtasksperchild_one_gives_every_task_a_fresh_worker():
    tasks = list(range(12))
    out = dispatch(_pid_and_value, tasks, n_processes=3, maxtasksperchild=1)
    assert [v for _, v in out] == tasks
    pids = [p for p, _ in out]
    assert len(set(pids)) == len(tasks)
    assert os.getpid() not in pids


def test_default_workers_persist_across_tasks():
    tasks = list(range(12))
    out = dispatch(_pid_and_value, tasks, n_processes=3)
    assert [v for _, v in out] == tasks
    assert len({p for p, _ in out}) <= 3


def test_maxtasksperchild_starmap_keeps_order():
    tasks = [(i, 10 * i) for i in range(6)]
    out = dispatch(_pid_and_sum, tasks, n_processes=2, use_starmap=True,
                   maxtasksperchild=1)
    assert [v for _, v in out] == [11 * i for i in range(6)]
    assert len({p for p, _ in out}) == len(tasks)


def test_maxtasksperchild_ignored_serially():
    out = dispatch(_pid_and_value, [1, 2], n_processes=1, maxtasksperchild=1)
    assert out == [(os.getpid(), 1), (os.getpid(), 2)]
