"""
In-memory CFP_* status cache for the imaging orchestrators.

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
:meth:`StepStatus.hash`, and any other primary cards asked for (*cards*,
such as Roman's Level 2 identity), read through :meth:`StepStatus.card`.
"""

import os

from astropy.io import fits

from campfire_pipeline.common import cfp


def _read(path, keys, cards=()):
    """``(CFP keys present, {CFP key: config hash}, {card: value})`` from
    *path*'s header, for the chain *keys* and the other *cards*.

    A missing, corrupt or unreadable file reads as no keys present, so the
    step itself can decide to fail loudly instead of being silently skipped.
    """
    if not os.path.exists(path):
        return set(), {}, {}
    try:
        with fits.open(path, memmap=False) as hdul:
            hdr = hdul[0].header
            return ({k for k in keys if k in hdr},
                    {k: v for k, v in cfp.get_hashes(hdr).items() if k in keys},
                    {c: hdr[c] for c in cards if c in hdr})
    except (OSError, IOError):
        return set(), {}, {}


class StepStatus:
    """A path → set-of-CFP-keys snapshot, plus optional in-memory updates."""

    def __init__(self, present=None, keys=None, cards=()):
        self._present = dict(present) if present else {}
        # The chain this snapshot tracks: NIRCam's unless another imaging
        # instrument passes its own (``cfp.MIRI.keys``).
        self._keys = list(keys) if keys is not None else cfp.CFP_KEYS
        self._hashes = {}
        self._card_names = tuple(cards)
        self._cards = {}

    @classmethod
    def scan(cls, paths, keys=None, cards=()):
        """Read primary headers once and record which CFP keys are present
        (and the values of *cards*)."""
        status = cls(keys=keys, cards=cards)
        for p in paths:
            status._store(p)
        return status

    def _store(self, path):
        (self._present[path], self._hashes[path],
         self._cards[path]) = _read(path, self._keys, self._card_names)

    def card(self, path, name):
        """The value of primary card *name* (one of the *cards* scanned) on
        *path*, or None."""
        if path not in self._cards:
            self._cards[path] = _read(path, self._keys, self._card_names)[2]
        return self._cards[path].get(name)

    def set_card(self, path, name, value):
        """Record that a step just wrote primary card *name* on *path*."""
        self.card(path, name)                 # the other cards, read first
        self._cards[path][name] = value

    @property
    def keys(self):
        """The CFP key chain this snapshot tracks, in step order."""
        return list(self._keys)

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

    def hash(self, path, key):
        """The config hash recorded for ``key`` on ``path``, or None.

        None means the step's card carries no hash: the exposure was processed
        before config hashes existed, or the step has not run.
        """
        if key not in self._keys:
            raise ValueError(f"Unknown CFP key: {key}")
        if path not in self._hashes:
            self._hashes[path] = _read(path, self._keys)[1]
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

    def unmark(self, path, key):
        """Record that ``key`` no longer holds on ``path`` (a step that
        rewrote the file cleared it)."""
        self._present.setdefault(path, set()).discard(key)
        self._hashes.get(path, {}).pop(key, None)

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
            self._store(p)

    def load_flags(self, paths, flags_dir):
        """Take the combine stamps (``CFP_BPIX`` / ``CFP_OUT``) of ``paths``
        from their flag files in ``flags_dir`` (``imaging/flags.py``).

        Those stamps belong to the combine and live beside the exposure, never
        on it, so whatever the canonical header says about them is ignored.
        """
        from campfire_pipeline.imaging import flags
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
            self._cards.pop(p, None)
        self.add_paths(paths)
