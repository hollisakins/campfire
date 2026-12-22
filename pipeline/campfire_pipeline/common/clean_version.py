"""Rewrite a ``+dev`` / ``+local`` ``CMPFRVER`` to a release version, in place.

Escape hatch for the case where products were reduced with an unreleased
pipeline (``1.0.5.dev3+g7f4e2c1``) whose changes did not touch their science
path (a NIRCam-only patch while re-reducing NIRSpec, say), so cutting a release
only to get a clean provenance string is pure overhead. Use sparingly: it edits
provenance, and the caller is vouching that the products are those the release
produces.

NIRSpec (``clean_nirspec_obs``), per observation directory:

* ``*_spec.fits`` and ``*_lines.fits``: the primary-header ``CMPFRVER`` card
  (plus a ``HISTORY`` line recording the old value). ``*_zfit.fits`` carries no
  version card.
* ``*_lines.fits`` staleness cards. ``CMPFRVER`` is *not* a volatile card of
  the science hash (``metadata/science_hash.py``), so changing it changes the
  spectrum's ``SCIHASH`` and, as bytes, its ``SPECHASH``. A line fit that was
  in sync with its spectrum is re-pointed at the new hashes so ``linefit``
  does not refit it; one that was already stale is left stale.
* The caller regenerates ``<obs>_summary.ecsv`` afterwards.

NIRCam (``clean_nircam_filter_dir``), per ``<field>/<filter>`` directory:

* every ``*.fits`` whose primary header carries ``CMPFRVER`` (canonical
  exposures and mosaic extensions) and the ``pipeline_version`` of each
  ``mosaic_*_manifest.json``. No ``HISTORY`` card: it can push a mosaic header
  into a new 2880-byte block, which makes astropy rewrite the whole file. No
  resync is needed: manifest input hashes cover only SCI/DQ pixels and the WCS
  (``imaging/manifest.py``), so a header-only edit does not read as "modified".

Only versions that parse as PEP 440 and are not already clean releases are
touched, and only when the target is at or after the release they were built
from. ``common/version.py`` bumps the patch for commits past a tag, so
``1.0.5.dev3`` was built from ``pipeline-v1.0.4`` plus three commits: it may
become ``1.0.4`` (the usual case) or a later release such as ``1.0.5``, but not
``1.0.3``, which would also disown the changes released in 1.0.4. A dirty or
unresolved build at a tag (``1.0.4+d20260504``) was built from that tag, 1.0.4.
Free-form override strings
(``experimental-bkg-tweak``) are reported and skipped. Reference catalogs
(``refcat``) record ``cfpipe_version`` in their ECSV header and are left alone.

Data already deployed keeps the old hashes in the database; this is meant for
products that have not been published yet.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from astropy.io import fits
from packaging.version import InvalidVersion, Version

_RELEASE_RE = re.compile(r'^\d+\.\d+\.\d+$')


@dataclass
class CleanReport:
    """What a run found (and, unless ``dry_run``, changed)."""
    to: str
    dry_run: bool
    changed: dict[str, list[Path]] = field(default_factory=dict)   # old version -> files
    skipped: dict[str, list[Path]] = field(default_factory=dict)   # reason -> files
    clean: int = 0                                                  # already == to
    lines_rehashed: int = 0

    @property
    def n_changed(self):
        return sum(len(v) for v in self.changed.values())


def _tag_exists(to: str) -> bool:
    try:
        out = subprocess.run(
            ['git', 'tag', '--list', f'pipeline-v{to}'],
            cwd=Path(__file__).parent, capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"could not check for tag pipeline-v{to}: {e}") from e
    return out.returncode == 0 and out.stdout.strip() == f'pipeline-v{to}'


def validate_target(to: str) -> None:
    """*to* must be a bare ``X.Y.Z`` with an existing ``pipeline-vX.Y.Z`` tag."""
    if not _RELEASE_RE.match(to):
        raise ValueError(f"--to must be a release like 1.0.4, got {to!r}")
    if not _tag_exists(to):
        raise ValueError(
            f"no git tag pipeline-v{to}; release it first or pass a version that exists")


def _classify(old: str | None, to: str) -> str | None:
    """None when *old* should be rewritten, else the reason to leave it."""
    if not old:
        return 'no CMPFRVER'
    if old == to:
        return 'already clean'
    if _RELEASE_RE.match(old):
        return 'different release'   # a real release is never relabelled
    try:
        v = Version(old)
    except InvalidVersion:
        return 'not PEP 440'
    if Version(to) < _built_from(v):
        return 'built from a later release than target'
    return None


def _built_from(v: Version) -> Version:
    """The release *v* was built from (see ``common/version.py``).

    A ``.devN`` build is N commits past the previous patch release
    (``1.0.5.dev3`` -> 1.0.4); anything else (a dirty or unresolved build at a
    tag) carries its tag's release as the base.
    """
    major, minor, patch = (list(v.release) + [0, 0, 0])[:3]
    if v.is_devrelease and patch > 0:
        patch -= 1
    return Version(f'{major}.{minor}.{patch}')


def _primary_version(path: Path) -> str | None:
    with fits.open(path) as h:
        return h[0].header.get('CMPFRVER')


def _set_version(path: Path, old: str, new: str, *, history: bool = True) -> None:
    with fits.open(path) as h:
        checksum = 'CHECKSUM' in h[0].header
    with fits.open(path, mode='update', checksum=checksum) as h:
        hdr = h[0].header
        hdr['CMPFRVER'] = (new, hdr.comments['CMPFRVER'] or 'campfire-pipeline version (PEP 440)')
        if history:
            hdr.add_history(f'CMPFRVER cleaned from {old} to {new} by cfpipe clean-version-string')


def clean_nirspec_obs(obs_dir, to: str, *, dry_run: bool = True) -> CleanReport:
    """Rewrite non-release ``CMPFRVER`` cards under a NIRSpec *obs_dir* to *to*.

    Does not regenerate the summary; the CLI wrapper does that after a real
    run so it can use the observation's config.
    """
    from campfire_pipeline.metadata.science_hash import science_hash
    from campfire_pipeline.nirspec.linefit_stage import _sha256

    validate_target(to)
    obs_dir = Path(obs_dir)
    rep = CleanReport(to=to, dry_run=dry_run)
    triage = _triager(rep, to)

    specs = triage(sorted(obs_dir.glob('*_spec.fits')))
    lines = triage(sorted(obs_dir.glob('*_lines.fits')))
    for p, old in specs + lines:
        rep.changed.setdefault(old, []).append(p)
    if dry_run:
        return rep

    # Hashes of spec files before/after, keyed by file name, so in-sync line
    # fits can be re-pointed. Computed per spec only when a lines file names it.
    lines_by_spec: dict[str, list[Path]] = {}
    for p in sorted(obs_dir.glob('*_lines.fits')):
        with fits.open(p) as h:
            name = h[0].header.get('SPECFILE')
        if name:
            lines_by_spec.setdefault(name, []).append(p)

    for p, old in specs:
        before = {q: _line_state(q) for q in lines_by_spec.get(p.name, [])}
        old_sci, old_hash = science_hash(p), _sha256(p)
        _set_version(p, old, to)
        new_sci, new_hash = science_hash(p), _sha256(p)
        for q, (sci, spec) in before.items():
            if (sci in (None, old_sci)) and spec == old_hash:
                _rehash_lines(q, new_hash, new_sci if sci else None)
                rep.lines_rehashed += 1
    for p, old in lines:
        _set_version(p, old, to)
    return rep


def _triager(rep: CleanReport, to: str):
    def triage(paths):
        todo = []
        for p in paths:
            old = _primary_version(p)
            why = _classify(old, to)
            if why is None:
                todo.append((p, old))
            elif why == 'already clean':
                rep.clean += 1
            elif why != 'no CMPFRVER':
                rep.skipped.setdefault(why + (f' ({old})' if old else ''), []).append(p)
        return todo
    return triage


def clean_nircam_filter_dir(filter_dir, to: str, *, dry_run: bool = True) -> CleanReport:
    """Rewrite non-release versions in one NIRCam ``<field>/<filter>`` directory."""
    validate_target(to)
    filter_dir = Path(filter_dir)
    rep = CleanReport(to=to, dry_run=dry_run)
    triage = _triager(rep, to)

    fits_todo = triage(sorted(filter_dir.glob('*.fits')))
    manifests = []
    for m in sorted(filter_dir.glob('mosaic_*_manifest.json')):
        old = json.loads(m.read_text()).get('pipeline_version')
        why = _classify(old, to)
        if why is None:
            manifests.append((m, old))
        elif why == 'already clean':
            rep.clean += 1
        elif why != 'no CMPFRVER':
            rep.skipped.setdefault(why + (f' ({old})' if old else ''), []).append(m)
    for p, old in fits_todo + manifests:
        rep.changed.setdefault(old, []).append(p)
    if dry_run:
        return rep

    for p, old in fits_todo:
        _set_version(p, old, to, history=False)
    for m, old in manifests:
        data = json.loads(m.read_text())
        data['pipeline_version'] = to
        m.write_text(json.dumps(data, indent=2))
    return rep


def _line_state(path: Path):
    with fits.open(path) as h:
        hdr = h[0].header
        return hdr.get('SCIHASH'), hdr.get('SPECHASH')


def _rehash_lines(path: Path, spec_hash: str, sci_hash: str | None) -> None:
    with fits.open(path, mode='update') as h:
        hdr = h[0].header
        hdr['SPECHASH'] = spec_hash
        if sci_hash:
            hdr['SCIHASH'] = sci_hash


def format_report(rep: CleanReport, label: str) -> list[str]:
    """Human-readable summary lines for the CLI wrappers."""
    verb = 'would rewrite' if rep.dry_run else 'rewrote'
    out = [f"{label}: {verb} {rep.n_changed} file(s) to {rep.to}; {rep.clean} already clean"]
    out += [f"  {old}: {len(files)}" for old, files in sorted(rep.changed.items())]
    out += [f"  skipped {len(files)}: {why}" for why, files in sorted(rep.skipped.items())]
    return out
