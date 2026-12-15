"""The Level 2 files on disk, found by name, with what each one is.

Every ``*_cal.asdf`` under ``raw/romanwfi/`` is a Level 2 file, wherever it
sits: the names are unique and say program, filter and detector, so a file
moved to another directory, or filters merged into one, is still found. The
downloader writes new files to ``<pid>/<filter>/``. Two files of one name are
an error naming both.

What a file is comes from the file itself: ``meta.file_date``, the romancal
version, the CRDS context, the exposure type and the footprint of its gwcs.
MAST keeps only the latest version of a file, and reprocessing it changes the
search row's ``filedate`` and the file's size, not always the versions (four
files of program 1037 were reprocessed under the same romancal and CRDS
context). A file is stale when MAST's ``filedate`` is later than its
``file_date``, or the sizes differ (:func:`is_stale`; on all 231 files on disk
on 2026-12-09 the two agreed, 200 current and 31 stale).

``raw/romanwfi/index.ecsv`` caches those properties, because reading the
footprint of 30,000 ASDF files takes a while. It is only a cache: a row is
trusted only while the file's path, size and modification time match it, a
row without a file is dropped, and deleting the index costs one rescan. The
per-program ``manifest.ecsv`` the downloader writes is not read.

The tree may sit on a network file system (NFS), where each operation waits
a round trip. A scan stats every file, so it stats in threads; a first read
of a file opens it and reads about 64 KB of a 200 MB file (the ASDF tree),
and takes about 80 ms of CPU, so the reads are spread over processes.
"""

import os
from datetime import datetime, timezone
from pathlib import Path

INDEX_NAME = 'index.ecsv'
SUFFIX = '_cal.asdf'
# Detector pixels: the footprint is the outer edge of the corner pixels.
_NPIX = 4088
COLUMNS = ('name', 'path', 'size', 'mtime_ns', 'file_date', 'cal_version',
           'crds_context', 'exposure_type', 'footprint')
_INT = ('size', 'mtime_ns')


class DuplicateFileError(ValueError):
    """Two Level 2 files of the same name on disk."""


def l2_name(path):
    """``<fileSetName>`` of a Level 2 file path (the name less ``_cal.asdf``)."""
    return os.path.basename(str(path)).removesuffix(SUFFIX)


def read_file(path):
    """The index row of the Level 2 file at *path*, read from the file."""
    import numpy as np

    from campfire_pipeline.roman.steps.ingest import _get, _open_l2

    st = os.stat(path)
    with _open_l2(path) as af:
        meta = af['roman']['meta']
        crds = _get(meta, 'ref_file', 'crds', default={}) or {}
        context = crds.get('context', crds.get('context_used', '')) or ''
        wcs = _get(meta, 'wcs')
        footprint = ''
        if wcs is not None:
            (x0, x1), (y0, y1) = _pixel_box(wcs, af['roman'])
            ra, dec = wcs(np.array([x0, x1, x1, x0]),
                          np.array([y0, y0, y1, y1]))
            if np.all(np.isfinite(ra)) and np.all(np.isfinite(dec)):
                footprint = 'POLYGON ICRS ' + ' '.join(
                    f'{a:.7f} {d:.7f}' for a, d in zip(ra, dec))
        return {
            'name': l2_name(path),
            'path': str(path),
            'size': int(st.st_size),
            'mtime_ns': int(st.st_mtime_ns),
            'file_date': _iso(_get(meta, 'file_date', default='')),
            'cal_version': str(_get(meta, 'calibration_software_version',
                                    default='')),
            'crds_context': str(context),
            'exposure_type': str(_get(meta, 'exposure', 'type', default='')),
            'footprint': footprint,
        }


UNREADABLE = 'unreadable'


def read_file_or_flag(path):
    """:func:`read_file`, or a row of exposure type ``'unreadable'`` (left
    out of every field; read again once the file changes) for a file that
    can't be opened, such as an interrupted download."""
    try:
        return read_file(path)
    except Exception as e:
        from campfire_pipeline.common.io import log
        log(f'Level 2 index: cannot read {path} ({type(e).__name__}: {e}); '
            'left out until it changes')
        st = os.stat(path)
        return {'name': l2_name(path), 'path': str(path),
                'size': int(st.st_size), 'mtime_ns': int(st.st_mtime_ns),
                'file_date': '', 'cal_version': '', 'crds_context': '',
                'exposure_type': UNREADABLE, 'footprint': ''}


def _pixel_box(wcs, tree):
    """``((x0, x1), (y0, y1))`` of the detector's outer pixel edges: the
    gwcs bounding box when it has one, else the data array's shape."""
    try:
        (x0, x1), (y0, y1) = wcs.bounding_box.bounding_box(order='F')
        return (float(x0), float(x1)), (float(y0), float(y1))
    except Exception:
        pass
    try:
        ny, nx = tree['data'].shape[-2:]
    except Exception:
        ny = nx = _NPIX
    return (-0.5, nx - 0.5), (-0.5, ny - 0.5)


def _iso(value):
    """A date as ``YYYY-MM-DDTHH:MM:SS`` in UTC (astropy Time, datetime or
    string), or ``''``."""
    if value in (None, ''):
        return ''
    iso = getattr(value, 'isot', None)
    if iso is not None:
        return str(iso)[:19]
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        return value.strftime('%Y-%m-%dT%H:%M:%S')
    return str(value).replace(' ', 'T')[:19]


def is_stale(row, mast_filedate, mast_size):
    """True if MAST holds a newer version of the file of index *row*: its
    ``filedate`` is later than the file's ``file_date``, or the sizes differ.
    A missing date or size on either side doesn't count against the file."""
    if mast_size is not None and int(mast_size) != int(row['size']):
        return True
    mast = _iso(mast_filedate)
    return bool(mast and row['file_date'] and mast > row['file_date'])


def index_path(raw_root):
    return Path(raw_root) / INDEX_NAME


def find_files(raw_root):
    """``{name: path}`` of the Level 2 files under *raw_root*, following
    symlinked directories. :class:`DuplicateFileError` for a name found
    twice."""
    paths = {}
    for dirpath, dirnames, filenames in os.walk(raw_root, followlinks=True):
        dirnames.sort()
        for fn in sorted(filenames):
            if not fn.endswith(SUFFIX) or fn.startswith('.'):
                continue
            path = Path(dirpath) / fn
            name = l2_name(fn)
            if name in paths:
                raise DuplicateFileError(
                    f'{name} is on disk twice: {paths[name]} and {path}; '
                    'remove one')
            paths[name] = path
    return paths


# Files read between two saves of the index during a scan.
SAVE_EVERY = 500


def scan(raw_root, read=None, log=None, processes=1):
    """``{name: row}`` of every Level 2 file under *raw_root*
    (``raw/romanwfi``), from the index where its row still matches the file,
    else read from the file (in *processes* workers); the index is rewritten
    when anything changed. :class:`DuplicateFileError` when a name is on disk
    twice."""
    read = read or read_file_or_flag
    raw_root = Path(raw_root)
    paths = find_files(raw_root) if raw_root.is_dir() else {}
    cached = _read_index(index_path(raw_root))
    rows, todo = {}, []
    for (name, path), st in zip(paths.items(), _stat_all(paths.values())):
        row = cached.get(name)
        if (row is not None and row['path'] == str(path)
                and row['size'] == st.st_size
                and row['mtime_ns'] == st.st_mtime_ns):
            rows[name] = row
        else:
            todo.append(name)
    if todo and log is not None:
        log(f'Level 2 index: reading {len(todo)} of {len(paths)} file(s) '
            f'under {raw_root}'
            + (f' in {processes} processes' if processes > 1 else ''))
    pool = None
    if processes > 1 and len(todo) > 1:
        from concurrent.futures import ProcessPoolExecutor
        pool = ProcessPoolExecutor(processes)
    try:
        # In batches, the index saved after each: a scan that is stopped
        # keeps what it read, and says how far it is.
        for start in range(0, len(todo), SAVE_EVERY):
            batch = todo[start:start + SAVE_EVERY]
            files = [paths[n] for n in batch]
            got = (list(pool.map(read, files, chunksize=8)) if pool
                   else [read(f) for f in files])
            rows.update(zip(batch, got))
            done = start + len(batch)
            if done < len(todo):
                # rows of files not read yet stay out; cached rows of files
                # still on disk were all taken above
                _write_index(index_path(raw_root), rows)
                if log is not None:
                    log(f'Level 2 index: {done} of {len(todo)} read')
    finally:
        if pool is not None:
            pool.shutdown()
    if todo or set(rows) != set(cached):
        _write_index(index_path(raw_root), rows)
    return rows


# Threads that stat the files at once: on a network file system each stat
# waits a round trip, so 30,000 one after another take 30 s at 1 ms.
STAT_THREADS = 32


def _stat_all(paths):
    from concurrent.futures import ThreadPoolExecutor
    paths = list(paths)
    if len(paths) < 2 * STAT_THREADS:
        return [os.stat(p) for p in paths]
    with ThreadPoolExecutor(STAT_THREADS) as pool:
        return list(pool.map(os.stat, paths, chunksize=64))


def _read_index(path):
    if not path.exists():
        return {}
    from astropy.table import Table
    try:
        table = Table.read(path, format='ascii.ecsv')
    except Exception:
        return {}           # a cache: unreadable means rebuild
    if not set(COLUMNS) <= set(table.colnames):
        return {}
    out = {}
    for r in table:
        row = {c: (int(r[c]) if c in _INT else _text(r[c])) for c in COLUMNS}
        out[row['name']] = row
    return out


def _text(value):
    """A string cell, ``''`` for an empty (masked) one."""
    return '' if value is None or getattr(value, 'mask', False) else str(value)


def _write_index(path, rows):
    from astropy.table import Table
    path.parent.mkdir(parents=True, exist_ok=True)
    table = Table(rows=[[rows[n][c] for c in COLUMNS] for n in sorted(rows)],
                  names=COLUMNS,
                  dtype=[int if c in _INT else str for c in COLUMNS])
    table.meta['comment'] = ['Cache of the Level 2 files on disk '
                             '(roman/disk_index.py); safe to delete.']
    # A name of this process's own: several jobs can save the index at once
    # (block jobs starting together while a download adds files), and with
    # one shared name they would write into each other's file.
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    try:
        table.write(tmp, format='ascii.ecsv', overwrite=True)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
