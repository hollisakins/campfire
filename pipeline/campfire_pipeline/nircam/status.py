"""
In-memory CFP_* status cache for the NIRCam orchestrator.

Built once at the top of ``run_process`` / ``run_combine`` / ``run_step``
by scanning the primary header of every canonical exposure file. Steps
then consult the cache via ``StepStatus.has(path, key)`` instead of
reopening each FITS for their skip check.

Cache freshness: each step has its own CFP_* key, and that key is only
ever set by that step. So per-step skip checks remain correct without
in-flight updates. The orchestrator still calls ``mark_all`` after each
step finishes so that ``Field.get_exposure_files(..., with_step=...)``
sees freshly-stamped keys (the only place within-phase changes are
observed — resample reads ``CFP_OUT`` written by outlier earlier in the
same combine phase).

The same scan records each step's config hash (the ``CFH_*`` card beside
its ``CFP_*`` card, see ``common/cfp.py``), read through
:meth:`StepStatus.hash`.
"""

import os

from astropy.io import fits

from campfire_pipeline.common import cfp


def _read(path):
    """``(CFP keys present, {CFP key: config hash})`` from *path*'s header.

    A missing, corrupt or unreadable file reads as no keys present, so the
    step itself can decide to fail loudly instead of being silently skipped.
    """
    if not os.path.exists(path):
        return set(), {}
    try:
        with fits.open(path, memmap=False) as hdul:
            hdr = hdul[0].header
            return ({k for k in cfp.CFP_KEYS if k in hdr},
                    cfp.get_hashes(hdr))
    except (OSError, IOError):
        return set(), {}


class StepStatus:
    """A path → set-of-CFP-keys snapshot, plus optional in-memory updates."""

    def __init__(self, present=None):
        self._present = dict(present) if present else {}
        self._hashes = {}

    @classmethod
    def scan(cls, paths):
        """Read primary headers once and record which CFP keys are present."""
        status = cls()
        for p in paths:
            status._present[p], status._hashes[p] = _read(p)
        return status

    def has(self, path, key):
        """True if ``key`` is recorded on ``path``.

        Falls back to a live FITS read for paths not seen during the
        initial scan (e.g. files written between scan and the check).
        """
        if key not in cfp.CFP_KEYS:
            raise ValueError(f"Unknown CFP key: {key}")
        if path in self._present:
            return key in self._present[path]
        if not os.path.exists(path):
            return False
        return cfp.has_step(path, key)

    def hash(self, path, key):
        """The config hash recorded for ``key`` on ``path``, or None.

        None means the step's card carries no hash: the exposure was processed
        before config hashes existed, or the step has not run.
        """
        if key not in cfp.CFP_KEYS:
            raise ValueError(f"Unknown CFP key: {key}")
        if path not in self._hashes:
            self._hashes[path] = _read(path)[1]
        return self._hashes[path].get(key)

    def mark(self, path, key):
        self._present.setdefault(path, set()).add(key)
        # The step that just stamped ``key`` wrote the active config hash too.
        active = cfp.config_hashes().get(key)
        if active:
            self._hashes.setdefault(path, {})[key] = active

    def mark_all(self, paths, key):
        for p in paths:
            self.mark(p, key)

    def forget(self, path):
        """Treat ``path`` as carrying no step at all, whatever is on disk.

        Used by the process phase for an exposure whose config hashes no
        longer match: with every key forgotten, detector1 regenerates the
        canonical from its uncal and each later step runs again.
        """
        self._present[path] = set()
        self._hashes[path] = {}

    def add_paths(self, paths):
        """Scan additional paths into the cache (used when new files appear)."""
        for p in paths:
            if p in self._present:
                continue
            self._present[p], self._hashes[p] = _read(p)

    def load_flags(self, paths, flags_dir):
        """Take the combine stamps (``CFP_BPIX`` / ``CFP_OUT``) of ``paths``
        from their flag files in ``flags_dir`` (``nircam/flags.py``).

        Those stamps belong to the combine and live beside the exposure, never
        on it, so whatever the canonical header says about them is ignored.
        """
        from campfire_pipeline.nircam import flags
        self.add_paths(paths)
        for p in paths:
            present = self._present.setdefault(p, set())
            present.difference_update(flags.FLAG_KEYS)
            present.update(flags.steps(flags_dir, p))

    def rescan(self, paths):
        """Force a re-read of ``paths``, overwriting any cached entry.

        Unlike :meth:`add_paths` (which leaves already-seen paths untouched),
        this refreshes the snapshot from disk — used when a file's on-disk CFP
        state was reset out from under the cache.
        """
        for p in paths:
            self._present.pop(p, None)
            self._hashes.pop(p, None)
        self.add_paths(paths)
