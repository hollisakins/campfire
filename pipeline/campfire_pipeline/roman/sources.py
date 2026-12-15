"""An exposure's detections, kept where a scratch purge does not reach.

A canonical Roman exposure is a working file: it lives under
``$CAMPFIRE_SCRATCH`` and is made again from its Level 2 file when it is gone
(``roman/steps/chain.py``). What the align phase needs of it is small (the
``ALGNCAT`` table of ``roman/steps/detect.py``, a few hundred kB) and costs a
pass over the Level 2 file to make again, so it is also kept in a file of its
own, ``<rootname>_cat.fits``, under ``$CAMPFIRE_ROOT``
(``romanwfi_exposure_sources`` in the layout: the exposure's directory, never
on scratch). With it the align phase fits a field whose exposures have been
purged, and a run can tell which exposures were processed without them.

The file holds the table as the exposure has it, and in its primary header
what a reader needs without the exposure:

* ``FILTER`` and the exposure's times (``EXPSTART`` / ``EXPMID`` / ``EXPEND``),
  for the epoch the align phase takes the catalog's stars to;
* ``CRVAL1`` / ``CRVAL2``, the detector's position on the sky;
* ``L2FILE`` / ``L2DATE`` / ``L2SIZE``, the Level 2 file the exposure was made
  from, and ``SRCFP``, the detection settings' fingerprint;
* ``SRCID``, a digest of the table and the epoch: what the align phase keys a
  fit on. An exposure made again with the same detections has the same
  ``SRCID``, and its file is left untouched.

The exposure stays the source: :func:`sync` copies from it, and is called
wherever detections are written (``chain.process_exposure``,
``detect.detect_step``, ``bkg.bkg_step``).
"""

import hashlib
import os

import numpy as np
from astropy.io import fits

SUFFIX = '_cat.fits'
EXTNAME = 'ALGNCAT'
ID_CARD = 'SRCID'
_PRIMARY_CARDS = ('CFINSTR', 'FILTER', 'EXPSTART', 'EXPMID', 'EXPEND',
                  'MJD-AVG', 'L2FILE', 'L2DATE', 'L2SIZE', 'SRCFP')
_SCI_CARDS = ('CRVAL1', 'CRVAL2')


def path_of(field, name, filter_name=None):
    """The detections file of an exposure: *name* is a Level 2 file, a
    canonical exposure or its name (then *filter_name* is needed, as for
    ``RomanField.exposure_path``)."""
    from campfire_layout import Scope, dir_for
    canonical = field.exposure_path(name, filter_name)
    base = os.path.basename(canonical)
    filt = os.path.basename(os.path.dirname(canonical))
    scope = Scope(pid=str(int(base[1:6])), filt=filt)
    return os.path.join(
        str(dir_for('romanwfi_exposure_sources', scope,
                    root=field.campfire_root)),
        base.removesuffix('.fits') + SUFFIX)


def exposure_name(path):
    """The canonical exposure's file name, for a detections file or an
    exposure."""
    base = os.path.basename(path)
    if base.endswith(SUFFIX):
        return base[:-len(SUFFIX)] + '.fits'
    return base


def _digest(table, header):
    h = hashlib.sha1()
    for name in table.names:
        h.update(name.encode())
        h.update(np.ascontiguousarray(table[name]).tobytes())
    for card in ('EXPSTART', 'EXPMID', 'EXPEND', 'MJD-AVG'):
        h.update(f'{card}={header.get(card)}'.encode())
    return h.hexdigest()[:16]


def identity(path):
    """``SRCID`` of a detections file, or ``None`` when there is none."""
    try:
        return fits.getheader(path).get(ID_CARD)
    except (OSError, ValueError):
        return None


def sync(field, exposure_path):
    """Bring the detections file of the canonical exposure at *exposure_path*
    in line with its ``ALGNCAT`` table. Returns the file's path, or ``None``
    when the exposure has no detections. The file is written only when its
    content would change."""
    with fits.open(exposure_path, memmap=False) as hdul:
        if EXTNAME not in hdul:
            return None
        table_hdu = hdul[EXTNAME].copy()
        primary = hdul[0].header
        header = fits.Header()
        for card in _PRIMARY_CARDS:
            if primary.get(card) is not None:
                header[card] = (primary[card], primary.comments[card])
        if 'SCI' in hdul:
            sci = hdul['SCI'].header
            for card in _SCI_CARDS:
                if sci.get(card) is not None:
                    header[card] = (sci[card], sci.comments[card])
    header[ID_CARD] = (_digest(table_hdu.data, header),
                       'digest of the sources and their epoch')
    filt = str(header.get('FILTER', '') or '').lower() or None
    out = path_of(field, os.path.basename(exposure_path), filt) \
        if filt else None
    if out is None:
        return None
    try:
        old = fits.getheader(out)
    except (OSError, ValueError):
        old = None
    if old is not None and all(old.get(c) == header.get(c)
                               for c in (ID_CARD,) + _PRIMARY_CARDS
                               + _SCI_CARDS):
        return out
    os.makedirs(os.path.dirname(out), exist_ok=True)
    # a name of its own per writer: two jobs may make the same exposure
    tmp = f'{out}.{os.getpid()}.tmp'
    fits.HDUList([fits.PrimaryHDU(header=header), table_hdu]).writeto(
        tmp, overwrite=True)
    os.replace(tmp, out)
    return out


def matches_level2(path, row):
    """Whether the detections file at *path* was made from the Level 2 file
    as the index has it now (*row* of ``disk_index``): the same ``file_date``
    and size. A file that does not say, or a Level 2 file that cannot be
    read, is taken to match."""
    from campfire_pipeline.roman.disk_index import UNREADABLE
    try:
        header = fits.getheader(path)
    except (OSError, ValueError):
        return False
    date, size = header.get('L2DATE'), header.get('L2SIZE')
    if date is None or size is None or row['exposure_type'] == UNREADABLE:
        return True
    return str(date) == str(row['file_date']) and int(size) == int(row['size'])


def of_field(field, filter_name, make=True):
    """The detections files of the field's Level 2 files of one filter, by
    canonical exposure name, and how many of its Level 2 files have neither
    one nor an exposure (they are not processed).

    A detections file made from another version of its Level 2 file (the
    archive reprocessed it and the download replaced it) does not count: its
    positions are the old file's. With *make*, an exposure that has
    detections and no file yet (processed before the files existed) gets its
    file here. An exposure without detections stands in for its file: the
    align phase then says so.
    """
    from campfire_pipeline.roman.disk_index import l2_name
    index = field.l2_index()
    found, missing = {}, 0
    for l2 in field.get_l2_files(filter_name):
        canonical = field.exposure_path(l2)
        path = path_of(field, l2)
        if not os.path.exists(path):
            path = None
            if os.path.exists(canonical):
                path = (sync(field, canonical) if make else None) or canonical
        if path is not None and path.endswith(SUFFIX) \
                and not matches_level2(path, index[l2_name(l2)]):
            # process makes the exposure, and with it the file, again
            path = None
        if path is None:
            missing += 1
        else:
            found[os.path.basename(canonical)] = path
    return found, missing
