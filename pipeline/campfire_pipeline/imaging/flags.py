"""
Combine flag files: what the combine phase adds to an exposure, kept beside it.

The combine phase must not modify the canonical per-exposure FITS (the frozen
process output that is deployed). It used to work on a full copy of every
exposure; it now reads the canonical exposure and keeps only what it adds in a
small file per exposure, ``<flags_dir>/<rootname>_flags.fits``:

* ``BPIX`` / ``OUT`` image extensions (compressed): the data-quality bits the
  ``bad_pixel`` and ``outlier`` steps add;
* ``CFP_BPIX`` / ``CFP_OUT`` in the primary header: those steps' stamps, each
  with the hash of the step's config beside it (``CFH_BPIX`` / ``CFH_OUT``,
  see ``common/cfp.py``), so flags made under another config are derived
  again (``orchestrate._stale_flags``);
* ``CANSIZE`` / ``CANMTNS``: the size and modification time of the canonical
  exposure the flags were derived from, and ``CANID`` a digest of what the
  flags depend on (``_content_id``: the SCI and DQ pixels, the noise
  arrays, the WCS, the user and spike masks). A flag file whose canonical exposure has since been
  rewritten is stale and is reset, so the steps re-derive their flags, unless
  the digest still matches: an exposure made again unchanged (a Roman
  exposure on a purged scratch) keeps its flags and its ``FLAGID``, so no
  mosaic is rebuilt for it;
* ``MASK`` (optional): the user mask as ``DO_NOT_USE``, with ``MASKREG`` the
  hash of the region file it was made from, for an instrument whose canonical
  exposures are shared by fields and so cannot carry a field's mask (Roman:
  ``RomanField.prepare_flags``). NIRCam and MIRI keep theirs on the canonical
  (``CFMASK``);
* ``SPKFUSED``: whether the diffraction-spike mask is applied for this combine;
* ``FLAGID``: a token that changes on every write, recorded in mosaic manifests
  so a mosaic is rebuilt when its inputs' flags change;
* optionally a linear correction of the exposure's WCS (``TIE*`` cards), used
  by the reference-catalog build to drizzle with its own joint solution without
  writing it to the exposures.

Outlier flags belong to a selection of exposures: the full field, or an
epoch, which is flagged against its own exposures only so that a source
that varies between epochs is not rejected. An epoch's outlier flags are in
a file of their own beside the main one, ``<rootname>_flags_<epoch>.fits``,
holding the ``OUT`` plane, its stamp and hash, ``OUTSET`` and a ``FLAGID``;
everything else is read from the main file. A run for an epoch names its
flag directory with :func:`for_epoch`, and every function here then reads
and writes that epoch's outlier flags and leaves the full field's alone.

``flags_dir`` is ``Field.filter_dir(<filter>, work=True)``. An exposure is part
of the combine exactly when it has a flag file (``Field.prepare_flags`` is the
one gate). Readers take ``flags_dir=None`` to mean "the exposure as it is on
disk", so the engines stay usable on bare files.
"""

import os
import uuid

import numpy as np
from astropy.io import fits

from campfire_pipeline.common import cfp

_DO_NOT_USE = 1
PLANES = ('BPIX', 'OUT')
STAMPS = {'BPIX': 'CFP_BPIX', 'OUT': 'CFP_OUT'}
FLAG_KEYS = tuple(STAMPS.values())
SUFFIX = '_flags.fits'
MASK_PLANE = 'MASK'
MASK_CARD = 'MASKREG'
_ALL_PLANES = PLANES + (MASK_PLANE,)
_MAP_KEYS = ('TIERA0', 'TIEDE0', 'TIERAC', 'TIEDEC', 'TIEDX', 'TIEDY',
             'TIEXX', 'TIEXY', 'TIEYX', 'TIEYY')


#: Card of what an exposure's outlier flags were derived from
#: (``steps/outlier.py``).
SET_CARD = 'OUTSET'
#: The cards that belong to the outlier flags, and so to a selection.
_OUT_CARDS = (STAMPS['OUT'], cfp.hash_key(STAMPS['OUT']), SET_CARD)


class EpochDir(str):
    """A flag directory as one epoch reads it (:func:`for_epoch`)."""

    def __new__(cls, path, epoch):
        self = super().__new__(cls, path)
        self.epoch = str(epoch)
        return self

    def __reduce__(self):
        return (EpochDir, (str(self), self.epoch))


def for_epoch(flags_dir, epoch):
    """*flags_dir* for a run on *epoch*: the same directory, with the
    outlier flags read from and written to the epoch's own files. Without
    an epoch, *flags_dir* itself."""
    if not epoch or flags_dir is None:
        return flags_dir
    return EpochDir(str(flags_dir), epoch)


def flag_path(flags_dir, exposure_path):
    """The flag file of a canonical exposure."""
    root = os.path.basename(exposure_path).removesuffix('.fits')
    return os.path.join(flags_dir, root + SUFFIX)


def out_path(flags_dir, exposure_path):
    """The file holding the exposure's outlier flags: its flag file, or for
    an epoch (:func:`for_epoch`) the epoch's file beside it."""
    path = flag_path(flags_dir, exposure_path)
    epoch = getattr(flags_dir, 'epoch', None)
    if not epoch:
        return path
    return f"{path.removesuffix('.fits')}_{epoch}.fits"


def rootname_of(flag_file):
    return os.path.basename(flag_file).removesuffix(SUFFIX)


def _canon_id(exposure_path):
    st = os.stat(exposure_path)
    return int(st.st_size), str(st.st_mtime_ns)


_CONTENT_EXTS = ('ERR', 'VAR_POISSON', 'VAR_RNOISE', 'VAR_FLAT', 'GWCS',
                 'CFMASK', 'CFSPIKE', 'WCSDVARR', 'D2IMARR')


def _content_id(exposure_path):
    """Digest of what an exposure's combine flags depend on: the SCI and DQ
    pixels (``manifest.compute_file_hash``, memoized, so the mosaic manifests
    reuse the read), the noise arrays the outlier test weighs by (ERR and the
    variances), the WCS (header cards, a GWCS extension, HST's lookup
    tables), and the user and spike masks the combine takes from the
    exposure."""
    import hashlib
    from campfire_pipeline.imaging.manifest import (
        _hash_key, compute_file_hash, compute_wcs_hash, save_digests,
        saved_digests)
    key = _hash_key(exposure_path)
    if key is not None and key in _CONTENT_MEMO:
        return _CONTENT_MEMO[key]
    digest = saved_digests(exposure_path).get(_CONTENT_DIGEST)
    if digest is not None:
        if key is not None:
            _CONTENT_MEMO[key] = digest
        return digest
    h = hashlib.sha256()
    h.update(compute_file_hash(exposure_path).encode())
    h.update(str(compute_wcs_hash(exposure_path)).encode())
    with fits.open(exposure_path, memmap=False,
                   do_not_scale_image_data=True) as hdul:
        for name in _CONTENT_EXTS:
            # every extension of the name: HST's lookup tables come in pairs
            for hdu in (x for x in hdul if x.name == name):
                h.update(name.encode())
                if name == 'CFSPIKE':
                    h.update(str(bool(hdu.header.get('SPKFUSE', False))).encode())
                if hdu.data is not None:
                    h.update(np.ascontiguousarray(hdu.data).tobytes())
    digest = h.hexdigest()[:24]
    save_digests(exposure_path, **{_CONTENT_DIGEST: digest})
    if key is not None:
        _CONTENT_MEMO[key] = digest
    return digest


_CONTENT_MEMO = {}
#: The content digest's name among an exposure's saved digests
#: (``manifest.save_digests``); a change of recipe takes a new name.
_CONTENT_DIGEST = 'content_id_1'


def needs_digest(flags_dir, exposure_path, fuse_spike=False):
    """Whether :func:`ensure` will need the exposure's content digest: its
    flag file is missing, or was made for another size, time or spike
    setting of the exposure."""
    hdr = read_header(flags_dir, exposure_path)
    if hdr is None or bool(hdr.get('SPKFUSED', False)) != bool(fuse_spike):
        return True
    size, mtime_ns = _canon_id(exposure_path)
    return not (int(hdr.get('CANSIZE', -1)) == size
                and str(hdr.get('CANMTNS', '')) == mtime_ns)


def _digest_worker(exposure_path, digest_dir, content):
    from campfire_pipeline.imaging import manifest
    manifest.use_digest_cache(digest_dir)
    return (manifest.compute_file_hash(exposure_path),
            _content_id(exposure_path) if content else None)


def warm_digests(paths, processes=1, content=True):
    """Compute the digests of *paths* this process does not have yet, on
    *processes* worker processes: the content digest (a full read of the
    exposure), or with ``content=False`` only the pixel hash a mosaic
    manifest records (``manifest.compute_file_hash``). They are saved when
    a cache is in use (``manifest.use_digest_cache``). Returns how many
    were computed."""
    from campfire_pipeline.imaging import manifest
    from campfire_pipeline.imaging.outlier import _pool

    todo = []
    for p in paths:
        key = manifest._hash_key(p)
        have = key in (_CONTENT_MEMO if content else manifest._HASH_MEMO)
        if not have and (_CONTENT_DIGEST if content else 'file_hash') \
                not in manifest.saved_digests(p):
            todo.append(p)
    pool = _pool(processes, len(todo))
    if pool is None:
        for p in todo:
            _content_id(p) if content else manifest.compute_file_hash(p)
        return len(todo)
    with pool:
        made = list(pool.map(_digest_worker, todo,
                             [manifest._DIGEST_DIR] * len(todo),
                             [content] * len(todo), chunksize=4))
    for p, (file_hash, content_id) in zip(todo, made):
        key = manifest._hash_key(p)
        if key is not None:
            manifest._HASH_MEMO[key] = file_hash
            if content_id is not None:
                _CONTENT_MEMO[key] = content_id
    return len(todo)


def _write(path, header, planes, keep_id=False):
    """Write a flag file atomically. ``planes`` maps name -> uint32 array.
    ``keep_id`` keeps the ``FLAGID`` (the flags themselves are unchanged)."""
    header = header.copy()
    if not (keep_id and 'FLAGID' in header):
        header['FLAGID'] = (uuid.uuid4().hex, 'changes on every write')
    hdus = [fits.PrimaryHDU(header=header)]
    for name in _ALL_PLANES:
        arr = planes.get(name)
        if arr is None:
            continue
        hdus.append(fits.CompImageHDU(np.ascontiguousarray(arr, dtype=np.uint32),
                                      name=name, compression_type='GZIP_1'))
    tmp = path + '.tmp'
    fits.HDUList(hdus).writeto(tmp, overwrite=True)
    os.replace(tmp, path)
    _HEADER_MEMO.pop(path, None)


def _fresh_header(exposure_path, fuse_spike):
    size, mtime_ns = _canon_id(exposure_path)
    hdr = fits.Header()
    hdr['CANSIZE'] = (size, 'size of the canonical exposure (bytes)')
    hdr['CANMTNS'] = (mtime_ns, 'mtime of the canonical exposure (ns)')
    hdr['CANID'] = (_content_id(exposure_path), 'digest of the canonical exposure')
    hdr['SPKFUSED'] = (bool(fuse_spike), 'campfire: CFSPIKE applied in combine')
    return hdr


def read_header(flags_dir, exposure_path):
    """Primary header of the exposure's flag file, or ``None`` if absent.
    For an epoch (:func:`for_epoch`), with the outlier cards of the epoch's
    file in place of the main file's, and a ``FLAGID`` of both."""
    if flags_dir is None:
        return None
    header = _header_of(flag_path(flags_dir, exposure_path))
    if header is None or not getattr(flags_dir, 'epoch', None):
        return header
    own = _header_of(out_path(flags_dir, exposure_path))
    for card in _OUT_CARDS:
        header.remove(card, ignore_missing=True)
        if own is not None and card in own:
            header[card] = own[card]
    header['FLAGID'] = (f"{header.get('FLAGID', '')}"
                        f":{'' if own is None else own.get('FLAGID', '')}")
    return header


def _header_of(path):
    """Primary header of the flag file at *path*, or ``None``."""
    # One read per version of the file: a combine asks for an exposure's
    # header eight times over, and a block compares thousands. A write
    # here forgets it (:func:`_write`); another process's replaces the
    # file, which then has a new inode and time.
    try:
        st = os.stat(path)
    except OSError:
        return None
    version = (st.st_ino, st.st_size, st.st_mtime_ns)
    held = _HEADER_MEMO.get(path)
    if held is None or held[0] != version:
        try:
            header = fits.getheader(path, 0)
        except (FileNotFoundError, OSError):
            return None
        if len(_HEADER_MEMO) >= 50000:
            _HEADER_MEMO.clear()
        held = _HEADER_MEMO[path] = (version, header)
    return held[1].copy()


_HEADER_MEMO = {}


def is_current(flags_dir, exposure_path, fuse_spike=False, refresh=True):
    """True when the flag file exists and matches the canonical exposure.
    Without *refresh* nothing is written: a flag file whose exposure was
    rewritten with the same content keeps the old size and time."""
    hdr = read_header(flags_dir, exposure_path)
    if hdr is None:
        return False
    if bool(hdr.get('SPKFUSED', False)) != bool(fuse_spike):
        return False
    size, mtime_ns = _canon_id(exposure_path)
    if (int(hdr.get('CANSIZE', -1)) == size
            and str(hdr.get('CANMTNS', '')) == mtime_ns):
        return True
    # rewritten: current only if its content is what the flags came from,
    # and then the file is brought up to its new size and time (flags kept)
    if not hdr.get('CANID') or hdr['CANID'] != _content_id(exposure_path):
        return False
    if not refresh:
        return True
    path = flag_path(flags_dir, exposure_path)
    header, planes = _read_all(path)
    header['CANSIZE'], header['CANMTNS'] = size, mtime_ns
    _write(path, header, planes, keep_id=True)
    return True


def ensure(flags_dir, exposure_path, fuse_spike=False, overwrite=False,
           wcs_map=None):
    """Create or reset the exposure's flag file when it is missing or stale.

    Returns True when the file was (re)written, i.e. the combine flags of this
    exposure have to be derived again. ``wcs_map`` (see :func:`map_cards`) is
    written to a new or reset file, and to a current one whose map differs.
    """
    os.makedirs(flags_dir, exist_ok=True)
    path = flag_path(flags_dir, exposure_path)
    cards = map_cards(wcs_map)
    if not overwrite and is_current(flags_dir, exposure_path, fuse_spike):
        hdr = fits.getheader(path, 0)
        if all(_same(hdr.get(k), v) for k, v in cards.items()) and (
                cards or not any(k in hdr for k in _MAP_KEYS)):
            return False
    hdr = _fresh_header(exposure_path, fuse_spike)
    for k, v in cards.items():
        hdr[k] = v
    _write(path, hdr, {})
    return True


def _same(a, b):
    if a is None:
        return False
    return abs(float(a) - float(b)) <= 1e-12 * max(1.0, abs(float(b)))


def remove(flags_dir, exposure_path):
    path = flag_path(flags_dir, exposure_path)
    if os.path.exists(path):
        os.remove(path)


def has_step(flags_dir, exposure_path, key):
    hdr = read_header(flags_dir, exposure_path)
    return hdr is not None and key in hdr


def steps(flags_dir, exposure_path):
    """``{CFP key: value}`` of the combine stamps recorded for an exposure."""
    hdr = read_header(flags_dir, exposure_path)
    if hdr is None:
        return {}
    return {k: hdr[k] for k in FLAG_KEYS if k in hdr}


def identity(flags_dir, exposure_path):
    """Token of the flag file's current content (``''`` when there is none)."""
    hdr = read_header(flags_dir, exposure_path)
    return '' if hdr is None else str(hdr.get('FLAGID', ''))


def _read_all(path):
    with fits.open(path, memmap=False) as hdul:
        header = hdul[0].header.copy()
        planes = {h.name: np.asarray(h.data, dtype=np.uint32)
                  for h in hdul[1:] if h.name in _ALL_PLANES}
    return header, planes


def read_plane(flags_dir, exposure_path, name):
    """The bits a step added (uint32 array), or ``None``."""
    if flags_dir is None:
        return None
    path = (out_path if name == 'OUT' else flag_path)(flags_dir, exposure_path)
    if not os.path.exists(path):
        return None
    with fits.open(path, memmap=False) as hdul:
        if name not in hdul:
            return None
        return np.asarray(hdul[name].data, dtype=np.uint32)


def write_plane(flags_dir, exposure_path, name, bits, stamp_value, drop=()):
    """Record the bits a step added, with its stamp.

    ``drop`` names planes that depend on this one; they and their stamps are
    removed so their steps run again (``bad_pixel`` drops ``OUT``: outlier
    detection saw the previous bad-pixel flags).
    """
    path = flag_path(flags_dir, exposure_path)
    header, planes = _read_all(path)
    planes[name] = np.asarray(bits, dtype=np.uint32)
    header[STAMPS[name]] = stamp_value
    # the active config hash of the step, beside its stamp (none is active
    # outside a pipeline run, e.g. when an engine is driven directly)
    step_hash = cfp.config_hashes().get(STAMPS[name])
    if step_hash:
        header[cfp.hash_key(STAMPS[name])] = step_hash
    else:
        header.remove(cfp.hash_key(STAMPS[name]), ignore_missing=True)
    for other in drop:
        planes.pop(other, None)
        _drop_stamp(header, other)
    _write(path, header, planes)


def set_plane(flags_dir, exposure_path, name, bits, stamp_value, cards=None):
    """Make ``bits`` the step's plane (it replaces the plane, where
    :func:`write_plane` is used to add to one) and set *cards* in the
    header. When the plane and the step's config hash are what the file
    already holds, the flags have not changed: the file keeps its
    ``FLAGID``, so no mosaic is rebuilt for it, and only *cards* are
    brought up to date. Returns True when the flags changed. An epoch's
    outlier plane goes to the epoch's file (:func:`out_path`)."""
    path = flag_path(flags_dir, exposure_path)
    if name == 'OUT' and getattr(flags_dir, 'epoch', None):
        if not os.path.exists(path):
            raise FileNotFoundError(path)
        path = out_path(flags_dir, exposure_path)
    header, planes = (_read_all(path) if os.path.exists(path)
                      else (fits.Header(), {}))
    bits = np.asarray(bits, dtype=np.uint32)
    key = STAMPS[name]
    step_hash = cfp.config_hashes().get(key)
    old = planes.get(name)
    same = (key in header and old is not None and old.shape == bits.shape
            and np.array_equal(old, bits)
            and header.get(cfp.hash_key(key)) == step_hash)
    planes[name] = bits
    if not same:
        header[key] = stamp_value
        if step_hash:
            header[cfp.hash_key(key)] = step_hash
        else:
            header.remove(cfp.hash_key(key), ignore_missing=True)
    for card, value in (cards or {}).items():
        header[card] = value
    _write(path, header, planes, keep_id=same)
    return not same


def clear_step(flags_dir, exposure_path, name):
    """Drop a step's plane and stamp. Returns True if anything was removed.
    For an epoch, its outlier flags only."""
    path = flag_path(flags_dir, exposure_path)
    if name == 'OUT' and getattr(flags_dir, 'epoch', None):
        path = out_path(flags_dir, exposure_path)
        if not os.path.exists(path):
            return False
        os.remove(path)
        _HEADER_MEMO.pop(path, None)
        return True
    if not os.path.exists(path):
        return False
    header, planes = _read_all(path)
    if name not in planes and STAMPS[name] not in header:
        return False
    planes.pop(name, None)
    _drop_stamp(header, name)
    _write(path, header, planes)
    return True


def _drop_stamp(header, name):
    for card in (STAMPS[name], cfp.hash_key(STAMPS[name])):
        header.remove(card, ignore_missing=True)


def mask_bits(exposure_path, fuse_spike):
    """``DO_NOT_USE`` where the canonical's user mask (and, with
    ``fuse_spike``, its spike mask) is set; ``None`` when there is neither."""
    out = None
    with fits.open(exposure_path, memmap=False) as hdul:
        if 'CFMASK' in hdul:
            out = np.asarray(hdul['CFMASK'].data).astype(bool)
        if (fuse_spike and 'CFSPIKE' in hdul
                and hdul['CFSPIKE'].header.get('SPKFUSE', False)):
            spike = np.asarray(hdul['CFSPIKE'].data).astype(bool)
            out = spike if out is None else (out | spike)
    if out is None:
        return None
    return out.astype(np.uint32) * _DO_NOT_USE


def fused_dq(exposure_path, dq, flags_dir, planes=PLANES):
    """The data-quality array the combine uses for an exposure.

    The canonical ``dq`` with the user mask and spike mask as ``DO_NOT_USE``
    and the bits of the named step ``planes``. With ``flags_dir=None`` the
    array is returned unchanged.
    """
    if flags_dir is None:
        return dq
    hdr = read_header(flags_dir, exposure_path)
    if hdr is None:
        raise FileNotFoundError(
            f"no combine flag file for {os.path.basename(exposure_path)} in "
            f"{flags_dir}")
    out = np.array(dq, dtype=np.uint32, copy=True)
    mask = mask_bits(exposure_path, bool(hdr.get('SPKFUSED', False)))
    if mask is not None:
        out |= mask
    for name in tuple(planes) + (MASK_PLANE,):
        bits = read_plane(flags_dir, exposure_path, name)
        if bits is not None:
            out |= bits
    return out


def mask_reg(flags_dir, exposure_path):
    """The region-file hash the flag file's ``MASK`` plane was made from, or
    ``None`` (no mask, or no flag file)."""
    hdr = read_header(flags_dir, exposure_path)
    return None if hdr is None else hdr.get(MASK_CARD)


def write_mask(flags_dir, exposure_path, mask, reg_stamp):
    """Record the user mask (boolean array, or ``None`` to remove it) made
    from the region file of hash *reg_stamp*. The outlier flags saw the
    previous mask, so they are dropped and derived again."""
    path = flag_path(flags_dir, exposure_path)
    header, planes = _read_all(path)
    if mask is None:
        planes.pop(MASK_PLANE, None)
        header.remove(MASK_CARD, ignore_missing=True)
    else:
        planes[MASK_PLANE] = np.asarray(mask, bool).astype(np.uint32) * _DO_NOT_USE
        header[MASK_CARD] = reg_stamp
    planes.pop('OUT', None)
    _drop_stamp(header, 'OUT')
    _write(path, header, planes)


# ---------------------------------------------------------------------------
# WCS correction carried by a flag file
# ---------------------------------------------------------------------------

def map_cards(wcs_map):
    """Header cards for a linear WCS correction, ``{}`` for ``None``.

    ``wcs_map`` is a unit map of the visit tie (``align/tiemap.py``): ``ra0`` /
    ``dec0`` (deg, the tangent point), ``rac`` / ``decc`` (deg, the centre the
    matrix acts about), ``dx`` / ``dy`` (mas) and ``xx`` / ``xy`` / ``yx`` /
    ``yy`` (mas per arcmin).
    """
    if not wcs_map:
        return {}
    return {'TIERA0': float(wcs_map['ra0']), 'TIEDE0': float(wcs_map['dec0']),
            'TIERAC': float(wcs_map['rac']), 'TIEDEC': float(wcs_map['decc']),
            'TIEDX': float(wcs_map['dx']), 'TIEDY': float(wcs_map['dy']),
            'TIEXX': float(wcs_map['xx']), 'TIEXY': float(wcs_map['xy']),
            'TIEYX': float(wcs_map['yx']), 'TIEYY': float(wcs_map['yy'])}


def read_map(flags_dir, exposure_path):
    """The WCS correction recorded for an exposure, or ``None``."""
    hdr = read_header(flags_dir, exposure_path)
    if hdr is None or 'TIERA0' not in hdr:
        return None
    return dict(ra0=hdr['TIERA0'], dec0=hdr['TIEDE0'],
                rac=hdr['TIERAC'], decc=hdr['TIEDEC'],
                dx=hdr['TIEDX'], dy=hdr['TIEDY'],
                xx=hdr['TIEXX'], xy=hdr['TIEXY'],
                yx=hdr['TIEYX'], yy=hdr['TIEYY'])
