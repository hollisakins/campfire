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
"""

import os

from astropy.io import fits

from campfire_pipeline.common import cfp


class StepStatus:
    """A path → set-of-CFP-keys snapshot, plus optional in-memory updates."""

    def __init__(self, present=None, keys=None):
        self._present = dict(present) if present else {}
        # The chain this snapshot tracks: NIRCam's unless another imaging
        # instrument passes its own (``cfp.MIRI.keys``).
        self._keys = list(keys) if keys is not None else cfp.CFP_KEYS

    @classmethod
    def scan(cls, paths, keys=None):
        """Read primary headers once and record which CFP keys are present."""
        keys = list(keys) if keys is not None else cfp.CFP_KEYS
        present = {}
        for p in paths:
            if not os.path.exists(p):
                present[p] = set()
                continue
            try:
                with fits.open(p, memmap=False) as hdul:
                    hdr = hdul[0].header
                    present[p] = {k for k in keys if k in hdr}
            except (OSError, IOError):
                # Corrupt or unreadable: treat as no keys present so the
                # step itself can decide to fail loudly instead of being
                # silently skipped here.
                present[p] = set()
        return cls(present, keys=keys)

    def has(self, path, key):
        """True if ``key`` is recorded on ``path``.

        Falls back to a live FITS read for paths not seen during the
        initial scan (e.g. files written between scan and the check).
        """
        if key not in self._keys:
            raise ValueError(f"Unknown CFP key: {key}")
        if path in self._present:
            return key in self._present[path]
        if not os.path.exists(path):
            return False
        with fits.open(path, memmap=False) as hdul:
            return key in hdul[0].header

    def mark(self, path, key):
        self._present.setdefault(path, set()).add(key)

    def mark_all(self, paths, key):
        for p in paths:
            self.mark(p, key)

    def add_paths(self, paths):
        """Scan additional paths into the cache (used when new files appear)."""
        for p in paths:
            if p in self._present:
                continue
            if not os.path.exists(p):
                self._present[p] = set()
                continue
            try:
                with fits.open(p, memmap=False) as hdul:
                    hdr = hdul[0].header
                    self._present[p] = {k for k in self._keys if k in hdr}
            except (OSError, IOError):
                self._present[p] = set()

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
        self.add_paths(paths)
