"""Fetch what a field selects: ``cfpipe <instrument> download --field``.

The field's ``files`` globs name its programs. For each one, the archive's
list of the program's raw imaging is asked for (``common/query.py``, the
search ``cfpipe download --program`` makes) and narrowed to the field: its
filters, the names its ``files`` match, less ``skip``. What is not on disk
is downloaded, and the program's ``manifest.ecsv`` is brought up to date,
which is what the inventory reads.

This is the JWST form (NIRCam, MIRI), whose raw files are kept by program
and filter. Roman has its own (``roman/download.download_roman_field``).

Nothing here decides what belongs to the field: ``discover`` reports what
the archive holds, the reducer edits ``files``, and this fetches it.
"""

import os
import re
from fnmatch import fnmatchcase

_OBS_RE = re.compile(r'jw\d{5}(\d{3})')


def _globs(patterns):
    return [g if g.endswith('*') else g + '*' for g in patterns]


def selects(field, filename):
    """True if *field*'s ``files`` take the raw file *filename* and ``skip``
    does not."""
    return (any(fnmatchcase(filename, g) for g in _globs(field.files))
            and not any(fnmatchcase(filename, g) for g in _globs(field.skip)))


def observations(field, program):
    """The observation numbers *field*'s globs name in *program*, or
    ``None`` when a glob takes the whole program."""
    prefix = f'{field.file_prefix}{int(program):05d}'
    out = set()
    for g in field.files:
        if not g.startswith(prefix):
            continue
        m = _OBS_RE.match(g)
        if m is None:
            return None
        out.add(int(m.group(1)))
    return sorted(out) or None


def download_field(field, filters=None, dry_run=False, token=None, workers=4,
                   fetch=None):
    """Download the raw files *field* selects that are not on disk.
    *fetch* replaces ``common.query.download_jwst_data``."""
    if fetch is None:
        from campfire_pipeline.common.query import download_jwst_data as fetch
    programs = field.pids
    if not programs:
        raise ValueError(
            f"Field '{field.name}': no `files` glob names a program "
            f"({field.pid_hint}), so there is nothing to look up. "
            f"`cfpipe {field.instrument} discover --field {field.name}` "
            f"lists the programs on the field.")
    filters = [f.lower() for f in (filters or field.filters)]
    for program in programs:
        fetch(program_id=int(program), instrument=field.instrument.upper(),
              download_dir=os.path.dirname(field.raw_root), dry_run=dry_run,
              obs_ids=observations(field, program), filters=filters,
              token=token, workers=workers,
              keep=lambda f: selects(field, f['filename']))
