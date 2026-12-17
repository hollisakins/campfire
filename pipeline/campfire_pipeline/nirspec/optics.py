"""Diffraction model of the MSA in the slit direction: the profile fit's PSF and shutter for every
disperser (design doc, docs/design-nirspec-pipeline-v2.md, section 6.3).

A point source at slit position c: the telescope's field at the MSA is the Fourier transform of
its pupil, whose amplitude across the slit direction is (1 - u^2)^ALPHA (u the pupil coordinate
over its half-width). The open shutters pass that field (open half-height H_OPEN, shutters
PITCH_AS apart); the spectrograph's pupil stop removes spatial frequencies beyond rho times the
telescope pupil's edge, which is where light diffracted at the shutter edges is lost. The
detector intensity is the squared modulus, blurred by a Gaussian of s0 + s1 (lambda - 3 um)
arcsec (detector, charge diffusion, spectrograph aberrations) and integrated over a detector row.

Before the shutter, each point is spread by an empirical kernel: a non-negative table over source
offsets (31 points within +-2 slit units) per detector at the centres of the calibration's
wavelength ranges, linear in ln(lambda) between them (the telescope's wavefront error and pointing
jitter, which uniform light does not feel). The kernel and the diffraction numbers were fitted to
the PRISM calibration stars' nod differences and master-background single frames
(``data/nirspec_optics.json``; the tests are in the design doc, docs/design-nirspec-pipeline-v2.md).
The gratings use the same model: the light before the shutter is the same, and the gratings' bar
shadow and calibration stars fit it as well as their own tables did.

Along the dispersion the data do not show the source's shape, so only the light passed is
modelled: jwst's point-source path loss times a correction fitted to stars (``x_correction``),
times the model's ratio for an extended source over a point there (``x_extended_ratio``: the
same diffraction through one shutter X_HALF wide each side, the source taken to be round).

A Gaussian source of width w (the profile fit's galaxy) is the sum of point images across it:
exactly over the tables interpolated linearly in source position (``_source_weights``); a fit
reads that sum from a table of it over centre x width, built like the others (``source_table``,
``SourceGrid``).

Tables per open-shutter pattern (offsets from the source's shutter), per detector: light per
detector row at slit positions Y for a point source at C, at wavelengths LAM, and the light a
point source sends through the pattern. They are built on first use (about a minute each) and
cached under ``$CAMPFIRE_ROOT/cache/optics``, keyed by the model's numbers and the kernel's
content, and read memory-mapped so parallel workers share them.

The openings are symmetric, of half-height H_OPEN. A model file may move every opening's lower and upper edge
('shutter'); the shipped one does not: the empty-shutter background of five survey fields and 1133 puts the two
edges where the symmetric opening has them, to 0.002 slit units (design doc, appendix A). The cache key carries
ENGINE_VERSION: bump it whenever the computation of a table changes, or old tables are read back unchanged.

Units: slit-frame units (one unit = the open height, 0.46 arcsec) unless noted.
"""
import hashlib
import json
import math
import os
import time
from pathlib import Path

import numpy as np
from numba import njit
from scipy.ndimage import map_coordinates
from scipy.special import ndtr

H_OPEN = 0.23                 # open half-height of a shutter [arcsec]
PITCH_AS = 0.53               # shutter pitch along the slit [arcsec]
ROW = 0.105                   # detector row [arcsec]
SLIT = 2 * H_OPEN             # one slit-frame unit [arcsec]
D_TEL = 6.5                   # telescope pupil [m]
RAD = np.pi / 180 / 3600
LAM = np.exp(np.linspace(np.log(0.55), np.log(5.5), 30))       # table wavelengths [um]
C = np.round(np.arange(-5.5, 5.5001, 0.0125), 5)               # source positions
Y = np.round(np.arange(-5.5, 5.5001, 0.025), 5)                # detector positions
DY_ROW = ROW / SLIT
# Along the dispersion, fitted to the NGC 2506 stars' fluxes against SRCXPOS (design doc, check 1): the open
# half-width, and the scatter of a source's true position about its planned one (acquisition, catalogue
# astrometry). Without that scatter a point's transmission falls from 0.9 to 0.3 within 0.05 arcsec of the edge,
# and the ratio for an extended source there swings by factors of two.
X_HALF = 0.110                # open half-width of a shutter along the dispersion [arcsec]
X_BLUR = 0.030                # a source's position scatter along the dispersion [arcsec]
X_PITCH = 0.27                # shutter pitch along the dispersion [arcsec] (the unit of SRCXPOS)
XC = np.round(np.arange(-2.5, 2.5001, 0.005), 4)               # source x [arcsec]
SOURCE_SIGMAS = 5.0           # a Gaussian source is summed over the tables out to this many widths
GRID_W_MIN = 0.06             # the source table: narrowest tabulated width (narrower sources are summed directly)
GRID_W_MAX = 3.5              # widest tabulated width: the fit's bounds, 1.5 + 0.6 log2(5.3 / 0.6) over the PRISM, times the trace's stretch
GRID_C_MAX = 3.0              # tabulated centres, each side of the source's shutter: a three-shutter slitlet over its nods (the neighbour scan)
GRID_DLNW = 0.1               # step between tabulated widths, in ln(width)
GRID_PER_SCALE = 8.0          # tabulated centres per sqrt(width^2 + GRID_SCALE_FLOOR^2)
GRID_SCALE_FLOOR = 0.05       # slit units: the tables' own scale along the slit (the image of a point)
K_MAX = 5                     # shutters beyond this offset do not change the tables' +-5.5 range
ENGINE_VERSION = '2'          # part of the cache key: bump when the table computation changes (2: continuous edges)
OPTICS_FILE = Path(__file__).parent.parent / 'data' / 'nirspec_optics.json'
LOCK_WAIT = 900.0             # seconds to wait for another process building the same table


def default_cache_dir():
    """``$CAMPFIRE_ROOT/cache/optics`` (the layout's root and its default)."""
    from campfire_layout.paths import campfire_root
    return os.path.join(str(campfire_root()), 'cache', 'optics')


# ---------------------------------------------------------------------------
# One point source through the shutters (arcsec)
# ---------------------------------------------------------------------------
def _grid(n=4096, step=0.0025):
    y = (np.arange(n) - n // 2) * step
    f = np.fft.fftfreq(n, d=step * RAD)                         # cycles per radian
    return y, f


def opening_mask(y, shutters, edges=(0.0, 0.0)):
    """The open area of shutters ``shutters`` (offsets from the source's shutter) on the grid ``y`` [arcsec]: 1 between
    each opening's edges, ramping linearly over the one grid step an edge falls in, so an edge moves the light
    continuously and every opening passes the same light wherever it falls on the grid (an edge on a grid point gives
    the plain 0 / 1 mask). ``edges`` as in ``point_image``."""
    mask = np.zeros_like(y)
    lo, hi = edges
    dy = y[1] - y[0]
    for k in shutters:
        a, b = k * PITCH_AS - H_OPEN + lo, k * PITCH_AS + H_OPEN + hi
        mask = np.maximum(mask, np.clip((y - a) / dy, 0.0, 1.0) * np.clip((b - y) / dy, 0.0, 1.0))
    return mask


def point_image(c, lam_um, shutters, rho, sigma_det, alpha, y, f, edges=(0.0, 0.0)):
    """Detector intensity per arcsec (before row integration) of a point source at ``c`` arcsec
    with unit light entering the telescope, through open shutters ``shutters`` (offsets from the
    source's shutter): (intensity, transmitted fraction). ``edges``: how far every opening's lower
    and upper edge sit from the symmetric opening of half-height H_OPEN [arcsec, + toward +y]."""
    fmax = D_TEL / (2 * lam_um * 1e-6)
    pupil = np.clip(1.0 - (f / fmax) ** 2, 0.0, None) ** alpha if alpha > 0 else (np.abs(f) < fmax).astype(float)
    field = np.fft.fftshift(np.fft.ifft(pupil * np.exp(-2j * np.pi * f * (c * RAD))))
    norm = np.sum(np.abs(field) ** 2)
    spec = np.fft.fft(np.fft.ifftshift(field * opening_mask(y, shutters, edges)))
    spec[np.abs(f) > rho * fmax] = 0.0
    inten = np.abs(np.fft.fftshift(np.fft.ifft(spec))) ** 2 / norm
    if sigma_det > 0:
        ker = np.exp(-0.5 * (y / sigma_det) ** 2)
        ker /= ker.sum()
        inten = np.real(np.fft.fftshift(np.fft.ifft(np.fft.fft(np.fft.ifftshift(inten))
                                                    * np.fft.fft(np.fft.ifftshift(ker)))))
    return inten / (y[1] - y[0]), float(np.sum(inten))


def row_integrate(y, inten):
    """Mean of the intensity over a detector row centred at each y."""
    # KNOWN OFFSET, fix at the next refit of the optics model: the row is 42 grid steps (ROW /
    # 0.0025 arcsec), an even box, so ``mode='same'`` centers it half a step off and every table
    # sits +0.00125 arcsec (+0.0027 slit units) toward +y. The kernel, the center law, the
    # quadrant pattern and every bar offset were fitted with the shift in place, and the measured
    # bar offset cancels it (with ``bar_offset = "off"`` a 0.0027 bias remains). Fixing it alone
    # would leave those calibrations 0.0027 off: center the box (odd length, or shift by half a
    # step), bump ENGINE_VERSION and refit the kernel and the center law together.
    # (Design doc, section 10; 2026-11-08.)
    n = max(int(round(ROW / (y[1] - y[0]))), 1)
    return np.convolve(inten, np.ones(n) / n, mode='same')


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------
def _cached(path, build):
    """The array saved at ``path``, built by ``build()`` and saved first if missing; memory-
    mapped. One process builds while the others wait for it (a lock file beside it); a lock
    older than LOCK_WAIT is taken to be left by a process that died."""
    if os.path.exists(path):
        return np.load(path, mmap_mode='r')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lock = path + '.lock'
    token = f'{os.getpid()} {time.time()!r}'.encode()
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, token)
            os.close(fd)
            break
        except FileExistsError:
            pass
        if os.path.exists(path):
            return np.load(path, mmap_mode='r')
        try:
            age = time.time() - os.path.getmtime(lock)
        except FileNotFoundError:                 # released meanwhile: try again
            continue
        if age > LOCK_WAIT:                       # left by a process that died (or a very slow build:
            try:                                  # then both build, and the replace keeps one result)
                os.remove(lock)
            except FileNotFoundError:
                pass
            continue
        time.sleep(1.0)
    try:
        if not os.path.exists(path):              # else finished just before this process took the lock
            tab = build()
            tmp = f'{path}.{os.getpid()}.tmp.npy'
            np.save(tmp, tab)
            os.replace(tmp, path)
    finally:
        try:                                      # only this process's lock, not one taken over since
            with open(lock, 'rb') as fh:
                mine = fh.read() == token
            if mine:
                os.remove(lock)
        except FileNotFoundError:
            pass
    return np.load(path, mmap_mode='r')


class Optics:
    """The model for one disperser and detector: diffraction numbers ``rho`` (stop size over the
    telescope pupil's image), ``s0`` / ``s1`` (detector blur [arcsec] at 3 um and per um),
    ``alpha`` (pupil amplitude profile), and ``kernel`` (list of dict(lam [um], delta [slit
    units], k): the table before the shutter at each wavelength node), ``x_loss``
    (dict(b, lam0), or None: the correction to jwst's along-dispersion point loss,
    ``x_correction``) and ``edges`` (lower, upper: where every opening's two edges sit against the
    symmetric opening [slit units, + toward +y]; ``SHUTTER_EDGES``)."""

    def __init__(self, rho, s0, s1, alpha, kernel, cache_dir=None, x_loss=None, edges=(0.0, 0.0)):
        self.params = dict(rho=float(rho), s0=float(s0), s1=float(s1), alpha=float(alpha))
        if any(edges):
            # in the cache key only when set, so the tables of the symmetric opening keep theirs
            self.params.update(edge_lower=float(edges[0]), edge_upper=float(edges[1]))
        self.kernel = [dict(lam=float(n['lam']), delta=[float(x) for x in n['delta']], k=[float(x) for x in n['k']])
                       for n in kernel]
        self.x_loss = None if x_loss is None else dict(b=float(x_loss['b']), lam0=float(x_loss['lam0']))
        self.cache_dir = cache_dir
        self._img, self._tr, self._tx, self._src = {}, {}, None, {}
        self._no_msa = None

    def without_msa(self):
        """These optics with no MSA in the way: every opening widened to the full pitch (no
        bars, no edges), the telescope, kernel and the spectrograph's stop unchanged. Its image
        through ``ALL_OPEN`` is the source's light with nothing removed by the shutters, the
        denominator of the transmission (``profile_fit.transmission_frame``). Its tables are
        cached like the others (about 15 s per detector the first time)."""
        if self._no_msa is None:
            ext = 0.5 * (PITCH_AS - SLIT) / SLIT + 0.01
            p = self.params
            self._no_msa = Optics(p['rho'], p['s0'], p['s1'], p['alpha'], self.kernel, cache_dir=self.cache_dir,
                                  x_loss=self.x_loss, edges=(-ext, ext))
        return self._no_msa

    # -- along the dispersion -------------------------------------------------
    def x_correction(self, lam, srcx):
        """The factor on jwst's point-source path loss for a source at SRCXPOS ``srcx`` (shutter
        pitches along the dispersion): exp(-b (lambda - lam0)+ srcx^2), one at the centre and
        below lam0. jwst's table loses too little light off centre in the red; fitted to the
        NGC 2506 stars seen at several positions (design doc). One without ``x_loss``."""
        lam = np.asarray(lam, float)
        if self.x_loss is None or not np.isfinite(srcx):
            return np.ones(lam.shape)
        return np.exp(-self.x_loss['b'] * np.maximum(lam - self.x_loss['lam0'], 0.0) * float(srcx) ** 2)

    def _raw_x_transmission(self):
        p = self.params
        y, f = _grid(n=8192, step=0.00125)
        mask = (np.abs(y) < X_HALF).astype(float)
        tab = np.zeros((LAM.size, XC.size))
        for i, L in enumerate(LAM):
            fmax = D_TEL / (2 * L * 1e-6)
            pupil = np.clip(1.0 - (f / fmax) ** 2, 0.0, None) ** p['alpha'] if p['alpha'] > 0 \
                else (np.abs(f) < fmax).astype(float)
            for j, x in enumerate(XC):
                field = np.fft.fftshift(np.fft.ifft(pupil * np.exp(-2j * np.pi * f * (x * RAD))))
                spec = np.fft.fft(np.fft.ifftshift(field * mask))
                spec[np.abs(f) > p['rho'] * fmax] = 0.0
                tab[i, j] = np.sum(np.abs(np.fft.ifft(spec)) ** 2) / np.sum(np.abs(field) ** 2)
        return tab

    def x_transmission_table(self):
        """(LAM, XC) the light of a point source planned at x (arcsec from the shutter centre
        along the dispersion) one shutter passes: the same pupil and stop as in the slit
        direction, the shutter X_HALF wide each side, spread before the shutter by the kernel
        (the telescope's blur, taken to be round) and by the position scatter X_BLUR. Its
        neighbours along the dispersion belong to other slitlets."""
        if self._tx is None:
            kind = f'xtr{X_HALF:g}_{XC[0]:g}_{XC.size}'

            def smear():
                raw = np.asarray(_cached(self._path(kind, (0,), False), self._raw_x_transmission), float)
                offs = np.round(np.arange(-2.0, 2.0001, C[1] - C[0]), 5)
                g = np.exp(-0.5 * (XC / X_BLUR) ** 2)
                out = np.empty(raw.shape)
                for i, L in enumerate(LAM):
                    k = np.interp(XC, offs * SLIT, self.kernel_at(L, offs), left=0.0, right=0.0)
                    k = np.convolve(k, g, mode='same')
                    out[i] = np.convolve(raw[i], k / k.sum(), mode='same')
                return out
            self._tx = _cached(self._path(f'{kind}_b{X_BLUR:g}', (0,), True), smear)
        return self._tx

    def x_extended_ratio(self, lam, srcx, width):
        """The light a Gaussian source of ``width`` (slit units, per ``lam``, taken as its width
        along the dispersion too: a round source) at SRCXPOS ``srcx`` passes along the
        dispersion, over a point source's there (``x_transmission_table``). One for a point."""
        lam = np.asarray(lam, float)
        if lam.size == 0:
            return np.ones(lam.shape)
        tab = self.x_transmission_table()
        x = (float(srcx) if np.isfinite(srcx) else 0.0) * X_PITCH
        o = np.argsort(lam)
        sig = np.interp(np.log(LAM), np.log(lam[o]), np.broadcast_to(np.asarray(width, float), lam.shape)[o]) * SLIT
        r = np.ones(LAM.size)
        for i in range(LAM.size):
            if sig[i] < 2 * (XC[1] - XC[0]):          # narrower than the grid resolves: a point
                continue
            g = np.exp(-0.5 * ((x - XC) / sig[i]) ** 2)
            r[i] = (g @ tab[i] / g.sum()) / max(np.interp(x, XC, tab[i]), 1e-9)
        return np.interp(np.log(lam), np.log(LAM), r)

    # -- the kernel before the shutter -------------------------------------
    def kernel_at(self, lam, offsets):
        """The kernel at ``lam`` over source offsets ``offsets`` (slit units), summing to one:
        each node's table linear between its points and zero beyond, the nodes linear in
        ln(lambda) and held beyond the end ones."""
        lams = np.array([n['lam'] for n in self.kernel])

        def prof(n):
            k = np.interp(offsets, n['delta'], n['k'], left=0.0, right=0.0)
            return k / k.sum() if k.sum() > 0 else k
        if lam <= lams[0]:
            return prof(self.kernel[0])
        if lam >= lams[-1]:
            return prof(self.kernel[-1])
        i = int(np.searchsorted(lams, lam)) - 1
        t = (np.log(lam) - np.log(lams[i])) / (np.log(lams[i + 1]) - np.log(lams[i]))
        k = (1 - t) * prof(self.kernel[i]) + t * prof(self.kernel[i + 1])
        return k / k.sum()

    def _smear(self, tab):
        """Each source position's light spread by the kernel along the C axis: the light of a
        source at C[j] lands at C[j] + delta with weight k(delta)."""
        out = np.empty(tab.shape, np.float32)
        idx = np.arange(C.size)
        sh = idx[None, :] - idx[:, None] + C.size // 2
        ok = (sh >= 0) & (sh < C.size)
        offsets = (idx - C.size // 2) * (C[1] - C[0])
        for i, L in enumerate(LAM):
            k = self.kernel_at(L, offsets)
            W = np.where(ok, k[np.clip(sh, 0, C.size - 1)], 0.0)
            out[i] = W @ np.asarray(tab[i], float)
        return out

    # -- cache ---------------------------------------------------------------
    def _path(self, kind, mask, with_kernel, grid=None):
        content = dict(engine=ENGINE_VERSION, params=self.params, kind=kind, mask=list(mask),
                       lam=[float(LAM[0]), float(LAM[-1]), int(LAM.size)], c=[float(C[0]), float(C[-1]), int(C.size)],
                       y=[float(Y[0]), float(Y[-1]), int(Y.size)], kernel=self.kernel if with_kernel else None)
        if grid is not None:
            content['grid'] = grid
        h = hashlib.sha1(json.dumps(content, sort_keys=True).encode()).hexdigest()[:20]
        return os.path.join(self.cache_dir or default_cache_dir(), f'{kind}_{h}.npy')

    @staticmethod
    def _mask(mask):
        return tuple(int(k) for k in mask if abs(int(k)) <= K_MAX)

    @property
    def edges_as(self):
        """The openings' lower and upper edges against the symmetric opening [arcsec]."""
        return (self.params.get('edge_lower', 0.0) * SLIT, self.params.get('edge_upper', 0.0) * SLIT)

    def _raw_image(self, mask):
        p = self.params
        y, f = _grid()
        tab = np.zeros((LAM.size, C.size, Y.size), dtype=np.float32)
        for i, L in enumerate(LAM):
            sd = max(p['s0'] + p['s1'] * (L - 3.0), 1e-4)
            for j, c in enumerate(C):
                I, _ = point_image(c * SLIT, L, mask, p['rho'], sd, p['alpha'], y, f, edges=self.edges_as)
                tab[i, j] = np.interp(Y * SLIT, y, row_integrate(y, I) * ROW)     # light per detector row
        return tab

    def _raw_transmission(self, mask):
        p = self.params
        y, f = _grid()
        return np.array([[point_image(c * SLIT, L, mask, p['rho'], max(p['s0'] + p['s1'] * (L - 3.0), 1e-4),
                                      p['alpha'], y, f, edges=self.edges_as)[1] for c in C] for L in LAM])

    def raw_image_table(self, mask):
        """``image_table`` without the kernel: a point source's light through the diffraction
        alone (what the kernel calibration spreads, ``optics_calibration``)."""
        mask = self._mask(mask)
        return _cached(self._path('img', mask, False), lambda: self._raw_image(mask))

    def image_table(self, mask):
        """(LAM, C, Y) light per detector row (DY_ROW slit units high) of a point source."""
        mask = self._mask(mask)
        if mask not in self._img:
            self._img[mask] = _cached(self._path('img', mask, True), lambda: self._smear(self.raw_image_table(mask)))
        return self._img[mask]

    def transmission_table(self, mask):
        """(LAM, C) the light of a point source the open shutters ``mask`` pass."""
        mask = self._mask(mask)
        if mask not in self._tr:
            raw = lambda: _cached(self._path('tr', mask, False), lambda: self._raw_transmission(mask))  # noqa: E731
            self._tr[mask] = _cached(self._path('tr', mask, True), lambda: self._smear(raw()[:, :, None])[:, :, 0])
        return self._tr[mask]

    # -- sources -------------------------------------------------------------
    @staticmethod
    def _li(lam):
        return np.interp(np.log(lam), np.log(LAM), np.arange(LAM.size))

    @staticmethod
    def _ci(c):
        return (np.asarray(c, float) - C[0]) / (C[1] - C[0])

    @staticmethod
    def _source_weights(centre, width):
        """(first table row along C, (n_sources, n_rows) weights of the rows from it on) for Gaussian
        sources, exact over the table interpolated linearly in source position: a triangle of
        half-width h convolved with a Gaussian of width w is (R(u + h) - 2 R(u) + R(u - h)) / h, with
        R(x) = x Phi(x / w) + w phi(x / w) (``_gauss_ramp``). At w -> 0 it is linear interpolation,
        and it stays smooth in w below the table step (a star's width of 0.01-0.03 slit units can
        move). The rows reach ``SOURCE_SIGMAS`` times the largest width. Until 2026-12-15 a source
        wider than 0.06 was summed at sample points 0.025 apart instead, whose number changed with
        the width: 1e-4 to 1e-3 of the peak off this sum, and not smooth in the width."""
        h = C[1] - C[0]
        centre, width = np.asarray(centre, float), np.asarray(width, float)
        base = np.floor((centre - C[0]) / h).astype(np.int64)
        w = np.maximum(width, 1e-6)[:, None]
        m = int(np.ceil(SOURCE_SIGMAS * float(np.max(w)) / h)) + 1
        k = np.arange(-m - 1, m + 3)
        r = _gauss_ramp((centre - C[0] - base * h)[:, None] - k[None, :] * h, w)
        return base - m, (r[:, :-2] - 2.0 * r[:, 1:-1] + r[:, 2:]) / h

    def _source_sum(self, tab, li, centre, width, yi=None, chunk=2_000_000):
        """Gaussian sources summed over ``tab``'s source positions (axis 1), the table interpolated
        linearly in wavelength (index ``li``, axis 0) and, for an image table, in detector position
        (index ``yi``, axis 2); zero off the table, as its rows are."""
        n = li.size
        out = np.zeros(n)
        l0 = np.clip(np.floor(li).astype(np.int64), 0, tab.shape[0] - 2)
        tl = li - l0
        if yi is not None:
            on = (yi >= 0) & (yi <= tab.shape[2] - 1)
            y0 = np.clip(np.floor(yi).astype(np.int64), 0, tab.shape[2] - 2)
            ty = np.clip(yi - y0, 0.0, 1.0)
            # an image: the same sum in a compiled loop, each source over its own SOURCE_SIGMAS widths
            # (a fit of a source narrower than the source table's GRID_W_MIN evaluates every shape here)
            _image_sum(tab, l0, tl, y0, ty, on, np.ascontiguousarray(centre, float),
                       np.ascontiguousarray(width, float), float(C[0]), float(C[1] - C[0]), SOURCE_SIGMAS, out)
            return out
        rows = 2 * int(np.ceil(SOURCE_SIGMAS * float(np.max(width)) / (C[1] - C[0]))) + 4
        step = max(1, chunk // rows)
        for a in range(0, n, step):
            sl = slice(a, min(a + step, n))
            first, wt = self._source_weights(centre[sl], width[sl])
            J = first[:, None] + np.arange(wt.shape[1])[None, :]
            wt = np.where((J >= 0) & (J < C.size), wt, 0.0)
            J = np.clip(J, 0, C.size - 1)
            L = l0[sl][:, None]
            v = (1.0 - tl[sl])[:, None] * tab[L, J] + tl[sl][:, None] * tab[L + 1, J]
            out[sl] = np.sum(wt * v, axis=1)
        return out

    def image(self, mask, y, lam, centre, width, table=False):
        """Light per DY_ROW-high detector row at slit positions ``y`` (wavelengths ``lam``) of a
        Gaussian source of the given centre and width (arrays broadcast per pixel), unit total
        flux entering the telescope. The sum is over every table row within ``SOURCE_SIGMAS``
        widths of the source. ``table``: read the table of this sum instead (``source_grid``),
        as the extraction's models do, and sum only the pixels it does not serve."""
        arrs = np.broadcast_arrays(np.asarray(y, float), np.asarray(lam, float), np.asarray(centre, float),
                                   np.asarray(width, float))
        shape = arrs[0].shape
        y, lam, centre, width = (a.ravel() for a in arrs)
        if width.size == 0:
            return np.zeros(shape)
        if not table:
            return self._source_sum(self.image_table(mask), self._li(lam), centre, width,
                                    yi=(y - Y[0]) / (Y[1] - Y[0])).reshape(shape)
        out, served = self.source_grid(mask, y, lam).image(centre, width)
        if not served.all():
            m = ~served
            out[m] = self.image(mask, y[m], lam[m], centre[m], width[m])
        return out.reshape(shape)

    def image_profile(self, mask, y, lam, centres, weights):
        """Light per DY_ROW-high detector row at slit positions ``y`` (wavelengths ``lam``, one per
        pixel) of a source made of points: point n at slit position ``centres[n]`` carrying
        ``weights[n]`` of the light (both (n_points, n_pixels), so a point's position and weight
        may change with each pixel's wavelength). A Gaussian source through ``image`` is the
        case of Gaussian weights; ``forward.project`` builds any other profile this way."""
        tab = self.image_table(mask)
        y, lam = np.asarray(y, float).ravel(), np.asarray(lam, float).ravel()
        centres = np.atleast_2d(np.asarray(centres, float))
        weights = np.atleast_2d(np.asarray(weights, float))
        li = self._li(lam)
        yi = (y - Y[0]) / (Y[1] - Y[0])
        out = np.zeros(y.size)
        for c, w in zip(centres, weights):
            if not np.any(w):
                continue
            out += w * map_coordinates(tab, np.vstack([li, self._ci(c), yi]), order=1, mode='constant', cval=0.0)
        return out

    def image_kernel(self, mask, y, lam, chunk=256):
        """(len(C), n_pixels) float32: the point-source table at every source position of ``C``,
        interpolated to each pixel's wavelength and slit position. It depends on the pixels alone, so
        one built per set of pixels serves every source placed on them (``profile_from_kernel``):
        the interpolation is linear in each axis, so the table at a source position between two of
        ``C`` is the two rows' linear blend, which is what ``image_profile`` interpolates."""
        tab = self.image_table(mask)
        y, lam = np.asarray(y, float).ravel(), np.asarray(lam, float).ravel()
        li, yi = self._li(lam), (y - Y[0]) / (Y[1] - Y[0])
        K = np.zeros((C.size, y.size), np.float32)
        for a in range(0, C.size, chunk):
            b = min(a + chunk, C.size)
            n = b - a
            coords = np.vstack([np.tile(li, n), np.repeat(np.arange(a, b, dtype=float), y.size), np.tile(yi, n)])
            K[a:b] = map_coordinates(tab, coords, order=1, mode='constant', cval=0.0).reshape(n, y.size)
        return K

    @staticmethod
    def profile_from_kernel(K, centres, weights, chunk=128):
        """``image_profile`` from a pixel set's ``image_kernel``: the same light per DY_ROW-high row
        of points at ``centres`` carrying ``weights`` (both (n_points, n_pixels))."""
        centres = np.atleast_2d(np.asarray(centres, float))
        weights = np.atleast_2d(np.asarray(weights, float))
        m, npx = K.shape
        flat = K.ravel()
        cols = np.arange(npx)[None, :]
        out = np.zeros(npx)
        for a in range(0, centres.shape[0], chunk):
            ci = (centres[a:a + chunk] - C[0]) / (C[1] - C[0])
            inside = (ci >= 0) & (ci <= m - 1)          # map_coordinates' 'constant' mode: 0 off the table
            ci = np.clip(ci, 0, m - 1)
            j0 = np.minimum(ci.astype(np.int64), m - 2)
            t = ci - j0
            i0 = j0 * npx + cols
            v = (1.0 - t) * np.take(flat, i0) + t * np.take(flat, i0 + npx)
            out += np.sum(np.where(inside, weights[a:a + chunk] * v, 0.0), axis=0)
        return out

    def _source_table(self, mask):
        tab = np.asarray(self.image_table(mask), np.float32)
        h = C[1] - C[0]
        layout = source_layout()
        flat = np.empty(LAM.size * Y.size * sum(n for _, _, _, n in layout), np.float32)
        at = 0
        for w, c0, step, n in layout:
            cg = c0 + step * np.arange(n)
            j0 = max(0, int(np.floor((cg[0] - SOURCE_SIGMAS * w - C[0]) / h)) - 1)
            j1 = min(C.size, int(np.ceil((cg[-1] + SOURCE_SIGMAS * w - C[0]) / h)) + 2)
            u = cg[:, None] - C[None, j0:j1]
            wt = ((_gauss_ramp(u + h, w) - 2.0 * _gauss_ramp(u, w) + _gauss_ramp(u - h, w)) / h).astype(np.float32)
            lev = np.matmul(wt[None], tab[:, j0:j1, :])                   # (LAM, centres, Y)
            flat[at:at + lev.size] = np.swapaxes(lev, 1, 2).ravel()        # (LAM, Y, centres)
            at += lev.size
        return flat

    def source_table(self, mask):
        """(flat float32 table, (widths, 4) of each width's (offset in it, first centre, centre step,
        centres)): ``image`` of Gaussian sources on a grid of width x centre (``source_layout``), each
        width laid out (LAM, Y, centres). Every tabulated image is the sum ``image`` makes
        (``_source_weights``'s weights on ``image_table``). Built on first use (seconds) and cached
        beside the image table, memory-mapped, so parallel workers share it."""
        mask = self._mask(mask)
        if mask not in self._src:
            grid = [SOURCE_SIGMAS, GRID_W_MIN, GRID_W_MAX, GRID_C_MAX, GRID_DLNW, GRID_PER_SCALE, GRID_SCALE_FLOOR]
            flat = _cached(self._path('src', mask, True, grid=grid), lambda: self._source_table(mask))
            meta, at = [], 0
            for _, c0, step, n in source_layout():
                meta.append((at, c0, step, n))
                at += LAM.size * Y.size * n
            self._src[mask] = (flat, np.array(meta, float))
        return self._src[mask]

    def source_grid(self, mask, y, lam):
        """The ``SourceGrid`` of pixels at slit positions ``y`` and wavelengths ``lam``."""
        return SourceGrid(*self.source_table(mask), y, lam)

    def x_pass(self, lam, x):
        """(len(lam), len(x)) the light of a point source at ``x`` (arcsec from the shutter centre
        along the dispersion, the convention of ``x_transmission_table``) one shutter passes, at
        wavelengths ``lam``: the table interpolated linearly in ln(lambda) and in x."""
        tab = self.x_transmission_table()
        lam, x = np.atleast_1d(np.asarray(lam, float)), np.atleast_1d(np.asarray(x, float))
        li = np.repeat(self._li(lam), x.size)
        xi = np.tile((x - XC[0]) / (XC[1] - XC[0]), lam.size)
        return map_coordinates(np.asarray(tab, float), np.vstack([li, xi]), order=1, mode='nearest').reshape(
            lam.size, x.size)

    def transmission(self, mask, lam, centre, width):
        """The light of a Gaussian source the open shutters ``mask`` pass."""
        tab = self.transmission_table(mask)
        lam, centre, width = (np.asarray(a, float) for a in np.broadcast_arrays(lam, centre, width))
        shape = lam.shape
        lam, centre, width = lam.ravel(), centre.ravel(), width.ravel()
        if width.size == 0:
            return np.zeros(shape)
        return self._source_sum(np.asarray(tab), self._li(lam), centre, width).reshape(shape)


def _gauss_ramp(x, w):
    """R(x) = x Phi(x / w) + w phi(x / w): the integral of a Gaussian's cumulative distribution."""
    z = x / w
    return x * ndtr(z) + w * np.exp(-0.5 * z * z) / np.sqrt(2.0 * np.pi)


@njit(cache=True)
def _ramp(x, w):
    """``_gauss_ramp`` for scalars."""
    z = x / w
    return x * 0.5 * math.erfc(-z * 0.7071067811865476) + w * math.exp(-0.5 * z * z) * 0.3989422804014327


@njit(cache=True)
def _image_sum(tab, l0, tl, y0, ty, on, centre, width, c0, h, sigmas, out):
    """``Optics._source_sum`` on an image table (LAM, C, Y), per pixel: ``_source_weights``'s weights
    on the table's rows within ``sigmas`` widths of the source, each row read linearly in wavelength
    and detector position; zero off the table."""
    nc = tab.shape[1]
    for p in range(centre.size):
        out[p] = 0.0
        if not on[p]:
            continue
        w = max(width[p], 1e-6)
        base = int(math.floor((centre[p] - c0) / h))
        m = int(math.ceil(sigmas * w / h)) + 1
        x0 = centre[p] - c0 - base * h
        a, b, c = tl[p], ty[p], 0.0
        L, Yi = l0[p], y0[p]
        ra, rb = _ramp(x0 + (m + 1) * h, w), _ramp(x0 + m * h, w)
        for k in range(-m, m + 2):
            rc = _ramp(x0 - (k + 1) * h, w)
            j = base + k
            if 0 <= j < nc:
                v = ((1.0 - a) * ((1.0 - b) * tab[L, j, Yi] + b * tab[L, j, Yi + 1])
                     + a * ((1.0 - b) * tab[L + 1, j, Yi] + b * tab[L + 1, j, Yi + 1]))
                c += (ra - 2.0 * rb + rc) / h * v
            ra, rb = rb, rc
        out[p] = c


def _cubic(f0, f1, f2, f3, t):
    """Catmull-Rom: the cubic through f1 (t = 0) and f2 (t = 1) with the neighbours' slopes."""
    return f1 + 0.5 * t * (f2 - f0 + t * (2.0 * f0 - 5.0 * f1 + 4.0 * f2 - f3 + t * (3.0 * (f1 - f2) + f3 - f0)))


# ---------------------------------------------------------------------------
# A Gaussian source, tabulated
# ---------------------------------------------------------------------------
def source_layout():
    """[(width, first centre, centre step, centres)] of the source table's widths: from one step
    below ``GRID_W_MIN`` to two above ``GRID_W_MAX`` in steps of ``GRID_DLNW`` in ln(width), and at
    each, centres from one step below -``GRID_C_MAX`` to two above +``GRID_C_MAX`` (the extra ones
    are the cubic's), sqrt(width^2 + GRID_SCALE_FLOOR^2) / GRID_PER_SCALE apart (a wide source's
    image changes slowly with its position), never finer than the tables' own."""
    n = int(np.ceil(np.log(GRID_W_MAX / GRID_W_MIN) / GRID_DLNW)) + 3
    out = []
    for k in range(n):
        w = GRID_W_MIN * np.exp((k - 1) * GRID_DLNW)
        step = max(C[1] - C[0], np.hypot(w, GRID_SCALE_FLOOR) / GRID_PER_SCALE)
        out.append((w, -GRID_C_MAX - step, step, int(np.ceil(2.0 * GRID_C_MAX / step)) + 4))
    return out


@njit(cache=True)
def _source_lookup(flat, meta, l0, tl, y0, ty, use, centre, width, w_min, dlnw, ny, out):
    """``SourceGrid.image``'s loop: per pixel, the table's four corners in (wavelength, detector
    position), each a Catmull-Rom cubic along the centres (adjacent in ``flat``), blended linearly,
    at four widths; then the cubic in ln(width)."""
    nlev = meta.shape[0]
    f = np.zeros(4)
    for p in range(centre.size):
        if not use[p]:
            continue
        x = np.log(width[p] / w_min) / dlnw + 1.0
        k = min(max(int(np.floor(x)), 1), nlev - 3)
        t = x - k
        for q in range(4):
            lev = k - 1 + q
            nc = int(meta[lev, 3])
            xc = (centre[p] - meta[lev, 1]) / meta[lev, 2]
            i = min(max(int(np.floor(xc)), 1), nc - 3)
            s = xc - i
            acc = 0.0
            for dl in range(2):
                wl = tl[p] if dl else 1.0 - tl[p]
                for dy in range(2):
                    wy = ty[p] if dy else 1.0 - ty[p]
                    b = int(meta[lev, 0]) + ((l0[p] + dl) * ny + (y0[p] + dy)) * nc + i - 1
                    a0, a1, a2, a3 = flat[b], flat[b + 1], flat[b + 2], flat[b + 3]
                    acc += wl * wy * (a1 + 0.5 * s * (a2 - a0 + s * (2.0 * a0 - 5.0 * a1 + 4.0 * a2 - a3
                                                                  + s * (3.0 * (a1 - a2) + a3 - a0))))
            f[q] = acc
        out[p] = f[1] + 0.5 * t * (f[2] - f[0] + t * (2.0 * f[0] - 5.0 * f[1] + 4.0 * f[2] - f[3]
                                                      + t * (3.0 * (f[1] - f[2]) + f[3] - f[0])))


class SourceGrid:
    """``Optics.image`` of one set of pixels, read from the source table (``Optics.source_table``).

    A shape fit evaluates thousands of shapes on the same pixels, and at each pixel the image
    depends on two numbers only, the source's centre and width at that pixel's wavelength. The
    direct sum costs one table lookup per table row within ``SOURCE_SIGMAS`` widths of the source
    (160 rows at width 0.2, 1200 at 1.5); a read of the source table costs 64 values per pixel at
    any width, in a compiled loop (``_source_lookup``). Each tabulated image is the direct sum
    itself, so the table adds the interpolation error alone: under 1e-4 of the peak at these
    spacings (``GRID_DLNW``, ``GRID_PER_SCALE``; checked in the tests). This object holds what is
    fixed for the pixels: where each sits in the table's wavelengths and detector positions."""

    def __init__(self, flat, meta, y, lam):
        self.flat, self.meta = flat, meta
        li = Optics._li(np.asarray(lam, float).ravel())
        yi = (np.asarray(y, float).ravel() - Y[0]) / (Y[1] - Y[0])
        self.l0 = np.clip(np.floor(li).astype(np.int64), 0, LAM.size - 2)
        self.tl = li - self.l0
        self.y0 = np.clip(np.floor(yi).astype(np.int64), 0, Y.size - 2)
        self.ty = np.clip(yi - self.y0, 0.0, 1.0)
        self.on = (yi >= 0) & (yi <= Y.size - 1)          # off the tables the image is zero, as the direct sum's

    def image(self, centre, width):
        """(light per DY_ROW-high row of each pixel, as ``Optics.image``; which pixels were served):
        ``centre`` and ``width`` one per pixel, in the pixels' order. A pixel whose centre or width
        is outside the table is not served (its value is 0): the caller sums those directly."""
        centre = np.ascontiguousarray(centre, float).ravel()
        width = np.ascontiguousarray(width, float).ravel()
        served = (np.abs(centre) <= GRID_C_MAX) & (width >= GRID_W_MIN) & (width <= GRID_W_MAX)
        out = np.zeros(centre.size)
        _source_lookup(self.flat, self.meta, self.l0, self.tl, self.y0, self.ty, served & self.on, centre, width,
                       GRID_W_MIN, GRID_DLNW, Y.size, out)
        return out, served


# ---------------------------------------------------------------------------
# The calibrated models
# ---------------------------------------------------------------------------
_MODELS = {}


def load_optics(path=OPTICS_FILE):
    """{'version': str, detector: Optics} from the model file (layout: 'meta' with 'version',
    'diffraction' (rho, s0, s1, alpha), a kernel per detector and, optionally, 'x_loss' and
    'shutter' (lower, upper: the openings' edges against the symmetric opening, slit units))."""
    with open(path) as fh:
        raw = json.load(fh)
    d = raw['diffraction']
    sh = raw.get('shutter') or {}
    edges = (float(sh.get('lower', 0.0)), float(sh.get('upper', 0.0)))
    out = {'version': str(raw.get('meta', {}).get('version', '?'))}
    for det in ('NRS1', 'NRS2'):
        out[det] = Optics(d['rho'], d['s0'], d['s1'], d['alpha'], raw[det], x_loss=raw.get('x_loss'), edges=edges)
    return out


def models():
    """The shipped model, or the file ``CAMPFIRE_NIRSPEC_OPTICS`` names (for testing a candidate calibration across
    worker processes; products record which through OPTICVER, the file's version)."""
    if 'default' not in _MODELS:
        _MODELS['default'] = load_optics(os.environ.get('CAMPFIRE_NIRSPEC_OPTICS') or OPTICS_FILE)
    return _MODELS['default']


def optics_for(detector):
    """The shipped model of an exposure's detector ('NRS1' / 'NRS2')."""
    return models()[str(detector).upper()]


ALL_OPEN = tuple(range(-K_MAX, K_MAX + 1))     # every shutter of the tables' range, for ``Optics.without_msa``

def version():
    return models()['version']
