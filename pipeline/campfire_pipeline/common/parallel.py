"""
Parallel dispatch helper: replaces repeated Pool/serial patterns across stages.

The start method is platform-aware:

* **Linux → forkserver.** The Linux default ``fork`` blows past per-process
  commit accounting when forking from a multi-GB parent (e.g. after the
  persistence step's snowblind deep-copies fragment the heap): the kernel must
  reserve ``parent_RSS × n_workers`` bytes at fork time even though
  copy-on-write means actual usage will be far smaller, and ``os.fork()``
  returns ``ENOMEM`` before any real allocation happens. The forkserver helper
  is launched once early, stays small (~tens of MB plus the preloaded modules
  below), and is what does the per-task forks.

* **macOS → spawn.** ``fork()`` (and therefore ``forkserver``, which forks its
  workers from the helper) is unsafe on macOS: Apple's threaded frameworks
  (GCD / Accelerate) and cv2's ``parallel_for_`` pool deadlock in the child.
  This is why Python defaults macOS to ``spawn``. stcal's snowball flagging
  (``stcal.jump.jump.flag_large_events``) calls into cv2, so a forked worker
  hangs (``S`` / 0% CPU) the moment it reaches "Flagging Snowballs". The
  macOS ENOMEM concern that motivates forkserver on candide does not apply
  here, so ``spawn`` is both safe and sufficient.

Preloading the heavy scientific imports into the forkserver lets Linux workers
inherit them via copy-on-write rather than re-importing per pool. ``jhat`` and
``tweakreg`` are intentionally absent — importing them touches CRDS singleton
state in a way that locks the context (see feedback_lazy_jwst_imports), so
those stay as lazy imports inside the worker functions that need them. ``stcal``
and ``snowblind`` are likewise absent: pre-importing cv2 into the forkserver
helper risks the same half-built-pool deadlock there. (``spawn`` ignores the
preload list entirely — each worker re-imports from scratch.)

**macOS: workers run on jemalloc when it is installed.** The macOS allocator
returns mid-sized blocks (about 4-8 MB, and many live smaller ones) to the
kernel on every free, and that kernel path scales badly across processes:
measured on the NIRCam ``bkg`` step, one exposure spends 2.6 s in the kernel
alone and 18.7 s with 24 workers running, half of each worker's CPU time.
With jemalloc loaded the step takes 23 s per exposure instead of 38 s at 24
workers, output bit-identical. Importing this module therefore points
``DYLD_INSERT_LIBRARIES`` at the environment's ``libjemalloc`` (conda-forge
``jemalloc``; the installer adds it), which the spawned workers inherit; the
parent process itself is not affected. Nothing happens when the library is not
installed, when ``DYLD_INSERT_LIBRARIES`` is already set, or with
``CAMPFIRE_JEMALLOC=0``. ``MallocMediumZone=0`` and mimalloc were tried and
do not help.
"""

import os
import sys
from functools import partial
from multiprocessing import get_context
from time import sleep

from campfire_pipeline.common.io import log


def jemalloc_library(prefix=None):
    """Path of the environment's jemalloc dylib, or ``None``."""
    libdir = os.path.join(prefix or sys.prefix, 'lib')
    for name in ('libjemalloc.2.dylib', 'libjemalloc.dylib'):
        path = os.path.join(libdir, name)
        if os.path.exists(path):
            return path
    return None


def enable_jemalloc_for_workers(environ=None, platform=None, prefix=None):
    """On macOS, make spawned workers load jemalloc (see the module docstring).

    Returns the library path when this call set it, else ``None``.
    """
    environ = os.environ if environ is None else environ
    if (platform or sys.platform) != 'darwin':
        return None
    if environ.get('CAMPFIRE_JEMALLOC', '1').strip().lower() in ('0', 'false', 'no', 'off'):
        return None
    if environ.get('DYLD_INSERT_LIBRARIES'):
        return None
    lib = jemalloc_library(prefix)
    if lib is None:
        return None
    environ['DYLD_INSERT_LIBRARIES'] = lib
    return lib


if sys.platform == 'darwin':
    _MP_CTX = get_context('spawn')
    enable_jemalloc_for_workers()
else:
    _MP_CTX = get_context('forkserver')
    _MP_CTX.set_forkserver_preload([
        'numpy',
        'scipy',
        'astropy.io.fits',
        'astropy.wcs',
        'astropy.table',
        'jwst',
        'jwst.datamodels',
        'stdatamodels',
        'stdatamodels.jwst',
        'crds',
        'campfire_pipeline.common.io',
        'campfire_pipeline.common.cfp',
        'campfire_pipeline.common.parallel',
    ])


class _RetryOnIOError:
    """Picklable retry wrapper for CRDS file race conditions.

    Uses a class instead of a closure so multiprocessing can pickle it
    (closures from @wraps break pickle because the wrapper's qualname
    still points to the original function).
    """

    _CRDS_ERROR_PHRASES = (
        'empty or corrupt fits',
        'no simple card found',
        'cannot reshape array',
        'not a fits file',
    )

    def __init__(self, func, max_retries=2, delays=(3, 10)):
        self.func = func
        self.max_retries = max_retries
        self.delays = delays

    def __call__(self, *args, **kwargs):
        for attempt in range(self.max_retries + 1):
            try:
                return self.func(*args, **kwargs)
            except (OSError, IOError, ValueError) as e:
                err_msg = str(e).lower()
                is_crds_error = any(p in err_msg for p in self._CRDS_ERROR_PHRASES)
                if is_crds_error and attempt < self.max_retries:
                    delay = self.delays[min(attempt, len(self.delays) - 1)]
                    log(f"CRDS cache error (attempt {attempt + 1}/"
                        f"{self.max_retries + 1}): {e}. Retrying in {delay}s...")
                    sleep(delay)
                else:
                    raise


def dispatch(func, tasks, n_processes=1, use_starmap=False, retry=False,
             initializer=None, initargs=(), maxtasksperchild=None, **kwargs):
    """Run *func* over *tasks* serially or in parallel.

    Parameters
    ----------
    func : callable
        Worker function.
    tasks : list
        Items to process.  Each item is either a single positional arg
        (use_starmap=False → Pool.map) or a tuple of positional args
        (use_starmap=True → Pool.starmap).
    n_processes : int
        1 for serial execution, >1 for multiprocessing.
    use_starmap : bool
        If True, each task is unpacked as positional args.
    retry : bool
        If True, wrap worker with retry logic for CRDS file errors.
    initializer, initargs : callable, tuple
        Called as ``initializer(*initargs)`` once in every worker process
        before it takes tasks (and once in this process for a serial run).
        Workers are spawned, not forked, so module state set in the parent
        does not reach them any other way.
    maxtasksperchild : int or None
        Replace each pool worker after this many tasks (None: workers live
        for the whole call). For worker functions whose memory a worker keeps
        between tasks: stage2a's ``run_stage2a_single_rate`` retains ~275 MiB
        per rate file in a long-lived worker (jwst-side, ~1.6 MiB per
        Spec2Pipeline call, not released), so a worker that runs many rate
        files outgrows the one-task peak the ``-mem`` profiles measure. With
        a value set, tasks are handed out one at a time (``chunksize=1``):
        the pool counts a chunk as one task, so a larger chunk would let a
        worker run several tasks before it is replaced. Ignored serially.
    **kwargs
        Extra keyword arguments bound to *func* via functools.partial.

    Returns
    -------
    list
        Collected return values (one per task).
    """
    if retry:
        func = _RetryOnIOError(func)

    if kwargs:
        worker = partial(func, **kwargs)
    else:
        worker = func

    if n_processes > 1:
        log(f"Dispatching {len(tasks)} tasks across {n_processes} workers")
        # chunksize=None keeps Pool's default chunking when workers persist.
        chunksize = 1 if maxtasksperchild else None
        with _MP_CTX.Pool(processes=n_processes, initializer=initializer,
                          initargs=initargs,
                          maxtasksperchild=maxtasksperchild) as pool:
            if use_starmap:
                return pool.starmap(worker, tasks, chunksize=chunksize)
            else:
                return pool.map(worker, tasks, chunksize=chunksize)
    else:
        log(f"Processing {len(tasks)} tasks serially")
        if initializer is not None:
            initializer(*initargs)
        results = []
        for task in tasks:
            if use_starmap:
                results.append(worker(*task))
            else:
                results.append(worker(task))
        return results
