"""Local filesystem path resolution under ``$CAMPFIRE_ROOT``.

Every path the pipeline writes/globs and the client mirrors on download resolves
here. Results are absolute ``Path`` objects (joined onto the resolved root) unless
a ``*_relpath`` helper is used, which returns the POSIX-relative form the storage
keys and the conformance fixture compare against.
"""

from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath
from typing import Mapping, Optional

from . import products
from .scope import Instrument, LayoutError, Scope


def campfire_root(env: Optional[Mapping[str, str]] = None) -> Path:
    """Resolve ``$CAMPFIRE_ROOT`` (default ``~/campfire``).

    Accepts an explicit env mapping for testability; defaults to ``os.environ``.
    """
    e = os.environ if env is None else env
    return Path(e.get("CAMPFIRE_ROOT") or (Path.home() / "campfire"))


def campfire_scratch(env: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    """Resolve ``$CAMPFIRE_SCRATCH``, or ``None`` when it is not set.

    A root for working files the pipeline can make again: products registered
    with ``scratch=True`` and temporary work directories. It is meant for fast
    storage that may be purged (a cluster's scratch) while ``$CAMPFIRE_ROOT``
    sits on slow, permanent storage. The layout under it is the same.
    """
    e = os.environ if env is None else env
    value = e.get("CAMPFIRE_SCRATCH")
    return Path(value) if value else None


def base_root(product_type: str, root: Optional[Path] = None) -> Path:
    """The root a product's local path is under: ``$CAMPFIRE_SCRATCH`` for a
    ``scratch`` product when it is set, otherwise ``root`` (default
    ``$CAMPFIRE_ROOT``)."""
    if products.get(product_type).scratch:
        scratch = campfire_scratch()
        if scratch is not None:
            return scratch
    return roots(root).campfire_root


def scratch_work_dir(env: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    """``$CAMPFIRE_SCRATCH/tmp``: where steps make their temporary work
    directories (each removes its own), or ``None`` when ``$CAMPFIRE_SCRATCH``
    is not set and the step keeps its own default."""
    scratch = campfire_scratch(env)
    return None if scratch is None else scratch / "tmp"


# Top-level tree segments, keyed by the name the registry uses.
_TREES = ("raw", "products", "reference", "cache", "tiles", "meta", "cutouts", "dr")


class Roots:
    """The resolved top-level directories under one ``$CAMPFIRE_ROOT``."""

    __slots__ = ("campfire_root", *_TREES)

    def __init__(self, root: Path):
        self.campfire_root = root
        for tree in _TREES:
            setattr(self, tree, root / tree)

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return f"Roots({self.campfire_root})"


def roots(root: Optional[Path] = None, *, env: Optional[Mapping[str, str]] = None) -> Roots:
    """Return the :class:`Roots` for ``root`` (or the resolved CAMPFIRE_ROOT)."""
    return Roots(Path(root) if root is not None else campfire_root(env))


def _instrument_value(instrument) -> str:
    return instrument.value if isinstance(instrument, Instrument) else str(instrument)


# ---------------------------------------------------------------------------
# Product paths
# ---------------------------------------------------------------------------

def local_relpath(product_type: str, scope: Scope, filename: Optional[str] = None) -> str:
    """POSIX path of a product relative to ``$CAMPFIRE_ROOT``.

    Raises :class:`LayoutError` for key-only products (``mirrored=False``).
    """
    spec = products.get(product_type)
    if not spec.mirrored:
        raise LayoutError(
            f"product '{product_type}' has no local path (it is key-only: "
            f"generated at deploy and stored only in the bucket)"
        )
    fname = spec.resolve_filename(scope, filename)
    return f"{spec.rel_dir(scope)}/{fname}"


def dir_for(product_type: str, scope: Scope, *, root: Optional[Path] = None) -> Path:
    """Absolute directory holding a product type for the given scope."""
    spec = products.get(product_type)
    if not spec.mirrored:
        raise LayoutError(f"product '{product_type}' has no local directory (key-only)")
    return base_root(product_type, root) / PurePosixPath(spec.rel_dir(scope))


def local_path(product_type: str, scope: Scope, filename: Optional[str] = None,
               *, root: Optional[Path] = None) -> Path:
    """Absolute path of a single product file."""
    return base_root(product_type, root) / PurePosixPath(local_relpath(product_type, scope, filename))


def nircam_work_dir(scope: Scope, *, root: Optional[Path] = None) -> Path:
    """Local combine work dir: ``products/nircam_work/<field>/<filt>/``.

    The combine phase (bad-pixel, outlier) keeps one small flag file per
    exposure here, holding what it adds to the exposure, so the canonical
    ``nircam_exposure`` under ``products/nircam/<field>/<filt>/`` stays frozen
    as the process-phase output.

    Deliberately *not* a ``PRODUCTS`` entry, for the same reason ``cache_path`` /
    ``raw_dir`` are plain helpers: it is a regenerable, local-only tree that
    carries no storage key, is never deployed (deploy globs
    ``products/nircam/…``, not this sibling ``nircam_work``), and is never
    reverse-dispatched (:func:`~campfire_layout.bijection.parse_relpath`).
    """
    return imaging_work_dir(Instrument.NIRCAM, scope, root=root)


# The imaging instruments: one tree shape (``<inst>/<field>/<filter>/``), one
# combine work tree, raw files by ``(pid, filter)``.
_IMAGING = (Instrument.NIRCAM.value, Instrument.MIRI.value,
            Instrument.ROMANWFI.value, Instrument.ACSWFC.value,
            Instrument.WFC3IR.value)


def imaging_work_dir(instrument, scope: Scope, *, root: Optional[Path] = None) -> Path:
    """Combine work dir of an imaging instrument:
    ``products/<inst>_work/<field>/<filt>/`` (see :func:`nircam_work_dir`)."""
    inst = _instrument_value(instrument)
    if inst not in _IMAGING:
        raise LayoutError(f"no imaging work tree for instrument '{inst}'")
    scope.require("field", "filt")
    return roots(root).campfire_root / "products" / f"{inst}_work" / scope.field / scope.filt


# ---------------------------------------------------------------------------
# Tree-level helpers (span products, used by Observation/Field setup)
# ---------------------------------------------------------------------------

def reference_dir(instrument, scope: Scope, *, root: Optional[Path] = None) -> Path:
    """Per-scope reducer-decision reference dir (``reference/<inst>/<scope>``)."""
    inst = _instrument_value(instrument)
    if inst == Instrument.NIRSPEC.value:
        scope.require("obs")
        rel = f"reference/nirspec/{scope.obs}"
    elif inst in _IMAGING:
        scope.require("field")
        rel = f"reference/{inst}/{scope.field}"
    else:
        raise LayoutError(f"unknown instrument '{inst}'")
    return roots(root).campfire_root / PurePosixPath(rel)


def field_reference_dir(field: str, *, root: Optional[Path] = None) -> Path:
    """Reference dir of a field itself, shared by its instruments
    (``reference/fields/<field>``): the resolved tiling record."""
    if not field or "/" in field or field in (".", ".."):
        raise LayoutError(f"not a field name: {field!r}")
    return roots(root).campfire_root / "reference" / "fields" / field


def shared_reference_dir(instrument, *, root: Optional[Path] = None) -> Path:
    """Shared (de-fielded) calibration-reference dir (``reference/<inst>/shared``)."""
    inst = _instrument_value(instrument)
    if inst != Instrument.NIRCAM.value:
        raise LayoutError(f"no shared reference tree for instrument '{inst}'")
    return roots(root).campfire_root / "reference" / "nircam" / "shared"


def raw_dir(instrument=None, scope: Optional[Scope] = None, *,
            root: Optional[Path] = None) -> Path:
    """Raw (MAST) directory.

    With no instrument: the ``raw/`` root. With an instrument + scope: the
    instrument-partitioned raw dir the pipeline globs and the downloader writes
    (NIRSpec by ``data_subdir``, NIRCam and MIRI by ``(pid, filt)``).
    """
    base = roots(root).campfire_root / "raw"
    if instrument is None:
        return base
    inst = _instrument_value(instrument)
    if inst == Instrument.NIRSPEC.value:
        scope = scope or Scope()
        if scope.data_subdir is None:
            return base / "nirspec"
        return base / "nirspec" / scope.data_subdir
    if inst in _IMAGING:
        scope = scope or Scope()
        if scope.pid is None:
            return base / inst
        sub = base / inst / scope.pid
        return sub / scope.filt if scope.filt is not None else sub
    raise LayoutError(f"unknown instrument '{inst}'")


def raw_path(instrument, scope: Scope, filename: str, *, root: Optional[Path] = None) -> Path:
    """Absolute path of a single raw file (where download writes / pipeline reads)."""
    return raw_dir(instrument, scope, root=root) / filename


# Cache sub-kinds the contract governs under cache/. (Other regenerable caches
# with idiosyncratic flat names — e.g. empirical wavecorr / extended-wavelength
# asdf — are intentionally left to their call sites; they are not part of the
# layout contract and relocating them would change behavior for no benefit.)
_CACHE_KINDS = {
    "crds": "crds",
    # HST's reference files: another server and context series than JWST's
    "crds_hst": "crds_hst",
    "templates": "templates",
    "wisps": "wisps",
    "spike_models": "spike_models",
}


def cache_path(kind: str, filename: Optional[str] = None, *,
               root: Optional[Path] = None) -> Path:
    """Absolute path under ``cache/`` for a regenerable artifact."""
    if kind not in _CACHE_KINDS:
        raise LayoutError(f"unknown cache kind '{kind}'. Known: {sorted(_CACHE_KINDS)}")
    base = roots(root).campfire_root / "cache" / _CACHE_KINDS[kind]
    return base / filename if filename else base


def glob_pattern(product_type: str, scope: Scope, suffix: str, *,
                 root: Optional[Path] = None) -> str:
    """Absolute glob pattern for files of a product type in a scope's dir.

    ``suffix`` is appended to the product directory (caller supplies the wildcard,
    e.g. ``'*_uncal.fits'``).
    """
    return str(dir_for(product_type, scope, root=root) / suffix)


# ---------------------------------------------------------------------------
# Data-release trees (P1): dr/<tag>/{meta,products}/…
# ---------------------------------------------------------------------------

DR_ROOT = "dr"
# The release tag as the database accepts it (dr_enqueue_freeze): 2-64
# characters of letters, digits, ``.``, ``_`` and ``-``, starting with a letter
# or digit. A release is named by its scope and version (``cosmos-v1.3``,
# ``nirspec-v1.0``); the older ``DR<year>.<n>`` form matches too.
_DR_TAG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$")


def is_dr_tag(tag: str) -> bool:
    """A valid data-release tag (the same pattern the database enforces)."""
    return bool(_DR_TAG.match(tag))


def dr_dir(tag: str, *, root: Optional[Path] = None) -> Path:
    """``$CAMPFIRE_ROOT/dr/<tag>``: a release's own tree (its sqlite under
    ``meta/``, its bytes under ``products/<relpath>``). Lifecycle RELEASE: the
    live mirror's purge / tombstone / rebuild logic never touches it."""
    if not is_dr_tag(tag):
        raise LayoutError(f"not a data-release tag: '{tag}'")
    return roots(root).dr / tag


def dr_relpath(tag: str, relpath: str) -> str:
    """Relpath of a live product's bytes inside a release tree."""
    if not is_dr_tag(tag):
        raise LayoutError(f"not a data-release tag: '{tag}'")
    return f"{DR_ROOT}/{tag}/{relpath}"
