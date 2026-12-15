"""Field-level tie of NIRCam visits: one frame for a whole field.

The ``align`` step fits each visit to a reference catalog on its own, so two
visits agree only as well as the catalog allows over the sky they share. An
absolute catalog (Legacy Surveys galaxies at ~50 mas per source, a few dozen
Gaia stars) leaves visit-to-visit offsets of several mas to tens of mas, which
is what limits epoch-to-epoch astrometry. The JWST detections themselves are
good to a few mas each and every pair of overlapping visits shares hundreds to
thousands of them. This module uses them.

**The solve.** For the whole field at once, with x and y independent:

``unknowns``
    one linear map per *unit* (shift + 2x2 matrix about the unit's centre; a
    unit is one visit in one filter, so no geometry is shared between filters
    or assumed for the instrument), one sky position per source and, when
    several filters are tied, one position per (source, filter).
``ties``
    every (source, unit) mean position, moved by its unit's map, equals the
    source's position in that filter.
``chromatic term``
    a source's position in each filter equals its position within
    ``sig_chromatic`` (a galaxy's centroid moves with wavelength); ties within
    one filter are therefore stronger than ties across filters.
``stars``
    a detection of a catalog star with a proper motion, moved by its unit's
    map, equals the star's catalog position **propagated to that unit's
    epoch**, plus the star's own proper-motion error times the time since the
    catalog epoch. That error is one unknown per star, held to zero within the
    catalog's quoted proper-motion error, so a star seen by ten visits is not
    counted as ten independent measurements of the frame. Stars are not sources
    of the solve: they move between visits. Only an unsaturated star can be
    used (a saturated core is masked and its fragments sit ~0.2 arcsec off),
    which ``star_radius`` and the clipping select; on a long-wavelength field
    that leaves the faint end of Gaia, a few tens of stars.
``galaxies``
    a source with a stationary catalog counterpart equals the catalog position
    within ``sig_catalog``. Weak per source; it places the field where there
    are no stars.
``prior``
    the four matrix terms of each unit are zero within ``sig_linear``, so a
    unit with few ties stays sane.
``detector shifts``
    with ``detector_shift``, each detector of a unit takes a shift of its own
    on top of the unit's map, zero within ``sig_detector``. One map per visit
    cannot express an offset between the eight short-wavelength detectors, and
    the distortion references leave such offsets: on Abell 2744 a pattern fixed
    to the detectors of up to 9 mas in F162M, 7 in F070W and 4 in F090W, plus
    changes from visit to visit of 1 to 4 mas. The shifts are solved from the
    sources the detectors share with other visits and with each other, not
    against the catalog per visit (per-detector fits to the catalog alone did
    not help: too few rows per detector, at other wavelengths). A source's
    mean position is then taken per detector.

No visit is a reference. The catalog fixes where the field sits and the
low-order shape of the mosaic; the JWST ties fix how visits sit against each
other. A unit that shares few or no sources with other units is still solved:
it is held by its stars, its catalog galaxies and the prior, and is reported as
weakly tied (``weak`` in the unit table).

**Outputs.** The solved source positions as a reference catalog (the
*consensus* catalog, ``campfire-refcat-v1``), which the ``align`` step then
uses for every filter of the field; and one row per unit with its map, its
formal errors and what tied it.

Measured on Abell 2744 (2026-11, 27 F444W visits over 3 years): epoch-pair
offsets of the mosaics in 12 arcsec cells 3.1 mas at the 90th percentile,
against 15 mas when every visit is fitted to Legacy Surveys DR10 on its own.

This module does no pipeline I/O beyond reading ``ALGNCAT`` tables: the
orchestration layer (``orchestrate.run_align``) chooses the exposures, loads the
catalog and writes the results.
"""

import os
from dataclasses import dataclass, field as _dc_field

import numpy as np

from campfire_pipeline.common.io import log

#: Defaults of ``[nircam.align.tie]`` (the config file is the authority; these
#: serve direct callers and tests).
DEFAULTS = dict(
    unit='visit',          # 'visit' | 'module': what gets its own map, per filter
    snr_min=50.0,          # detections used
    link_radius=0.10,      # arcsec: detections closer than this are one source
    star_radius=0.08,      # arcsec: detection to catalog star at the unit epoch
    min_detections=2,      # exposures of a unit that must see a source (units of 2+ exposures)
    anchor_radius=0.20,    # arcsec: source to stationary catalog row
    sig_detection=8.0,     # mas per detection
    sig_floor=2.0,         # mas, floor of a (source, unit) mean
    sig_catalog=60.0,      # mas per stationary catalog row without a 'pos_err'
    sig_star=5.0,          # mas floor per star detection (saturation, crowding)
    sig_pm_floor=0.1,      # mas/yr added to the catalog's proper-motion error
    sig_linear=5.0,        # mas per arcmin, prior on a unit's matrix terms
    sig_chromatic=3.0,     # mas, a source's position from filter to filter
    min_shared=30,         # shared sources below which a unit is 'weak'
    min_detector_ties=15,  # ties on shared sources below which a detector takes no shift
    detector_shift='sw',   # 'none' | 'sw' | 'all': detectors with a shift of their own
    sig_detector=5.0,      # mas, prior on a detector's shift about its unit's map
)

_MAS = 3.6e6 * 180.0 / np.pi     # radians -> mas
_SAME_OBJECT_MAS = 20.0          # detections of one exposure this close are one object


def _mad(x):
    x = np.asarray(x, float)
    if x.size == 0:
        return np.nan
    return 1.4826 * np.nanmedian(np.abs(x - np.nanmedian(x)))


# --- tangent plane ------------------------------------------------------------

def _project(ra, dec, ra0, dec0):
    """Gnomonic projection about (ra0, dec0); returns (xi, eta) in mas.

    A real tangent plane, not ``(ra - ra0) cos(dec0)``: over a 5 arcmin visit
    the latter departs from a plane by tens of mas, which a linear map cannot
    absorb.
    """
    a, d = np.radians(ra), np.radians(dec)
    a0, d0 = np.radians(ra0), np.radians(dec0)
    cosc = np.sin(d0) * np.sin(d) + np.cos(d0) * np.cos(d) * np.cos(a - a0)
    xi = np.cos(d) * np.sin(a - a0) / cosc
    eta = (np.cos(d0) * np.sin(d) - np.sin(d0) * np.cos(d) * np.cos(a - a0)) / cosc
    return xi * _MAS, eta * _MAS


def _deproject(xi, eta, ra0, dec0):
    """Inverse of :func:`_project`; returns (ra, dec) in degrees."""
    x, y = np.asarray(xi, float) / _MAS, np.asarray(eta, float) / _MAS
    a0, d0 = np.radians(ra0), np.radians(dec0)
    rho = np.hypot(x, y)
    c = np.arctan(rho)
    with np.errstate(invalid='ignore', divide='ignore'):
        dec = np.arcsin(np.cos(c) * np.sin(d0)
                        + np.where(rho > 0, y * np.sin(c) * np.cos(d0) / rho, 0.0))
        ra = a0 + np.arctan2(x * np.sin(c),
                             rho * np.cos(d0) * np.cos(c) - y * np.sin(d0) * np.sin(c))
    ra = np.where(rho > 0, ra, a0)
    return np.degrees(ra) % 360.0, np.degrees(dec)


# --- reading exposures --------------------------------------------------------

def read_exposure(path, snr_min=50.0, untie=False):
    """Detections of one aligned exposure from its ``ALGNCAT`` table.

    Returns ``None`` when the file has no ``ALGNCAT`` (not aligned) or carries
    ``CFP_ALGN = NOT_ALIGNED``. Sky positions are the ones ``align`` wrote,
    under the exposure's accepted WCS. ``tie_map`` is the visit-tie map the
    exposure carries, or ``None``.

    With *untie* the positions are taken back through that map, to where the
    exposure's own per-visit fit put them: what the align phase ties from, so
    that a tie does not depend on the ties before it (``align/tiemap.py``).
    """
    from astropy.io import fits
    name = os.path.basename(path)
    name = name[:-5] if name.endswith('.fits') else name
    with fits.open(path, memmap=False) as h:
        if 'ALGNCAT' not in h:
            return None
        hdr = h[0].header
        if str(hdr.get('CFP_ALGN', '')).upper().startswith('NOT_ALIGNED'):
            return None
        c = h['ALGNCAT'].data
        snr = np.asarray(c['snr'], float)
        ra, dec = np.asarray(c['ra'], float), np.asarray(c['dec'], float)
        k = (snr > snr_min) & np.isfinite(ra) & np.isfinite(dec)
        mag = (np.asarray(c['mag'], float)[k] if 'mag' in c.names
               else np.full(k.sum(), np.nan))
        mjd = None
        for card in ('EXPMID', 'MJD-AVG'):
            if hdr.get(card) is not None:
                mjd = float(hdr[card])
                break
        if mjd is None and hdr.get('EXPSTART') is not None and hdr.get('EXPEND') is not None:
            mjd = 0.5 * (float(hdr['EXPSTART']) + float(hdr['EXPEND']))
        filt = str(hdr.get('FILTER', '') or '').lower()
        from campfire_pipeline.imaging.align import tiemap
        tie_map = tiemap.map_from_header(hdr)
    ra, dec, snr, mag = ra[k], dec[k], snr[k], mag
    # One object, one detection. A saturated star is deblended into many
    # objects whose windowed centroids all converge on the same peak (eleven
    # identical positions for one star on Abell 2744 F210M); counted
    # separately they are eleven ties to wherever that peak is.
    if len(ra) > 1:
        from scipy.spatial import cKDTree
        cosd = np.cos(np.radians(np.median(dec)))
        pts = np.c_[(ra - ra[0]) * cosd, dec - dec[0]] * 3.6e6
        order = np.argsort(-snr, kind='stable')
        keep = np.ones(len(ra), bool)
        tree = cKDTree(pts)
        for i in order:
            if keep[i]:
                near = tree.query_ball_point(pts[i], _SAME_OBJECT_MAS)
                keep[[j for j in near if j != i]] = False
        ra, dec, snr, mag = ra[keep], dec[keep], snr[keep], mag[keep]
    if untie and tie_map is not None and len(ra):
        ra, dec = tiemap.invert_on_sky(ra, dec, tie_map)
    if not filt:
        filt = os.path.basename(os.path.dirname(path)).lower()
    # jwPPPPPOOOVVV_GGSAA_EEEEE_<detector>
    parts = name.split('_')
    detector = parts[-1].lower() if len(parts) > 1 else ''
    module = detector[3:4] if detector.startswith('nrc') else ''
    return dict(name=name, visit=parts[0], exposure='_'.join(parts[:3]),
                module=module, detector=detector, filt=filt, mjd=mjd,
                ra=ra, dec=dec, mag=mag, snr=snr, tie_map=tie_map)


def unit_key_of(exposure, by_module=False):
    """The unit an exposure (as :func:`read_exposure` returns it) belongs to:
    its visit in its filter, per module with ``unit = "module"``."""
    base = exposure['visit'] + (exposure['module'] if by_module else '')
    return f"{base}:{exposure['filt']}"


def has_detector_shift(exposure, mode):
    """Whether *exposure*'s detector takes its own shift under
    ``detector_shift = mode``. Decided by the detector, not the filter name:
    the long-wavelength detectors are ``nrcalong`` / ``nrcblong``."""
    mode = str(mode).lower()
    det = str(exposure.get('detector') or '')
    if mode in ('none', 'false', '') or not det:
        return False
    if mode == 'all':
        return True
    if mode == 'sw':
        return not det.endswith('long')
    raise ValueError(f"tie: detector_shift must be 'none', 'sw' or 'all', not {mode!r}")


def detector_key_of(exposure, by_module=False):
    """Key of an exposure's detector within its unit (see
    ``tiemap.unit_maps``)."""
    return f"{unit_key_of(exposure, by_module)}/{exposure.get('detector') or ''}"


def _link(x, y, group, radius_mas):
    """Group points into sources: greedy, group by group.

    *group* labels the points (an exposure, or a unit); within one group a
    source is taken by at most one point. The groups are visited largest first;
    each point joins the nearest existing source within *radius_mas* if it is
    also that source's nearest point of the group, else it starts a source.
    Returns the source index of every point and the number of sources.
    """
    from scipy.spatial import cKDTree
    x, y = np.asarray(x, float), np.asarray(y, float)
    src = -np.ones(len(x), int)
    sx, sy, sn = np.empty(0), np.empty(0), np.empty(0)
    labels, counts = np.unique(group, return_counts=True)
    for g in labels[np.argsort(-counts, kind='stable')]:
        idx = np.where(group == g)[0]
        # only the sources near the group can take its points: a group is one
        # exposure or one unit, a small part of a large field, and searching
        # every source of the field for each group made the link quadratic
        mx, my = sx / np.maximum(sn, 1.0), sy / np.maximum(sn, 1.0)
        near = np.where((mx > x[idx].min() - radius_mas)
                        & (mx < x[idx].max() + radius_mas)
                        & (my > y[idx].min() - radius_mas)
                        & (my < y[idx].max() + radius_mas))[0] if len(sx) else []
        if len(near):
            d, j = cKDTree(np.c_[mx[near], my[near]]).query(
                np.c_[x[idx], y[idx]])
            j = near[j]
            ok = d < radius_mas
            # one point per source within a group: the nearest takes it
            order = np.argsort(d, kind='stable')
            order = order[ok[order]]
            _, first = np.unique(j[order], return_index=True)
            win = np.zeros(len(idx), bool)
            win[order[first]] = True
            src[idx[win]] = j[win]
            np.add.at(sx, j[win], x[idx[win]])
            np.add.at(sy, j[win], y[idx[win]])
            np.add.at(sn, j[win], 1.0)
            new = idx[~win]
        else:
            new = idx
        if len(new):
            src[new] = len(sx) + np.arange(len(new))
            sx = np.r_[sx, x[new]]
            sy = np.r_[sy, y[new]]
            sn = np.r_[sn, np.ones(len(new))]
    return src, len(sx)


# --- the solve ----------------------------------------------------------------

@dataclass
class _Problem:
    """Rows of the least-squares problem (one axis shares everything but the
    measured values)."""
    nu: int
    ns: int
    # ties: (source, unit) means
    t_unit: np.ndarray
    t_src: np.ndarray
    t_band: np.ndarray           # index into (source, band) positions, or -1
    t_xp: np.ndarray             # arcmin from the unit centre
    t_yp: np.ndarray
    t_sig: np.ndarray            # mas
    t_x: np.ndarray              # mas, measured
    t_y: np.ndarray
    # (source, band) positions
    q_src: np.ndarray
    q_band: np.ndarray
    # stars: detections of catalog stars at the unit epoch
    s_unit: np.ndarray
    s_xp: np.ndarray
    s_yp: np.ndarray
    s_sig: np.ndarray
    s_dx: np.ndarray             # mas, measured minus catalog at epoch
    s_dy: np.ndarray
    s_star: np.ndarray           # index of the star
    s_dt: np.ndarray             # years since the catalog epoch
    pm_sig: np.ndarray           # mas/yr per star and axis: prior on its PM error
    # galaxies: stationary catalog rows on sources
    c_src: np.ndarray
    c_x: np.ndarray
    c_y: np.ndarray
    c_sig: np.ndarray            # mas per row
    sig_linear: float = 5.0
    sig_chromatic: float = 3.0
    # detector shifts: index of the (unit, detector) of each tie / star row, -1 for none
    nd: int = 0
    t_det: np.ndarray = None
    s_det: np.ndarray = None
    sig_detector: float = 5.0


def _solve_axis(p, meas, star, cat, wt, ws, wc, want_errors=False):
    """Solve one axis. Returns ``(unit params (nu, 3), source positions (ns,),
    band positions (nq,), formal errors of the unit params or None)``.

    A unit's map is ``corrected = measured + t + a * xp + b * yp``, plus the
    shift of the row's detector where there is one.
    """
    from scipy.sparse import coo_matrix

    nu, ns, nq, nstar = p.nu, p.ns, len(p.q_src), len(p.pm_sig)
    nd = p.nd
    cd = 3 * nu + ns + nq + nstar            # first detector-shift column
    n_unk = cd + nd
    rows, cols, vals, rhs = [], [], [], []
    r0 = 0

    def add(col_blocks, b):
        nonlocal r0
        n = len(b)
        r = r0 + np.arange(n)
        for c, v in col_blocks:
            rows.append(r)
            cols.append(c)
            vals.append(np.broadcast_to(v, (n,)))
        rhs.append(b)
        r0 += n

    # ties:  w (t + a xp + b yp - pos) = -w meas
    w = wt / p.t_sig
    pos_col = np.where(p.t_band >= 0, 3 * nu + ns + p.t_band, 3 * nu + p.t_src)
    blocks = [(3 * p.t_unit, w), (3 * p.t_unit + 1, w * p.t_xp),
              (3 * p.t_unit + 2, w * p.t_yp), (pos_col, -w)]
    if nd:
        has = p.t_det >= 0
        blocks.append((cd + np.where(has, p.t_det, 0), w * has))
    add(blocks, -w * meas)
    # chromatic term:  (q - p) / sig = 0
    if nq:
        wq = np.full(nq, 1.0 / p.sig_chromatic)
        add([(3 * nu + ns + np.arange(nq), wq), (3 * nu + p.q_src, -wq)],
            np.zeros(nq))
    # stars:  w (t + a xp + b yp - mu dt) = -w (meas - catalog at epoch)
    if len(p.s_unit):
        w = ws / p.s_sig
        blocks = [(3 * p.s_unit, w), (3 * p.s_unit + 1, w * p.s_xp),
                  (3 * p.s_unit + 2, w * p.s_yp),
                  (3 * nu + ns + nq + p.s_star, -w * p.s_dt)]
        if nd:
            has = p.s_det >= 0
            blocks.append((cd + np.where(has, p.s_det, 0), w * has))
        add(blocks, -w * star)
        add([(3 * nu + ns + nq + np.arange(nstar), 1.0 / p.pm_sig)],
            np.zeros(nstar))
    # galaxies:  pos / sig = catalog / sig
    if len(p.c_src):
        w = wc / p.c_sig
        add([(3 * nu + p.c_src, w)], w * cat)
    # prior on the matrix terms
    wl = np.full(nu, 1.0 / p.sig_linear)
    add([(3 * np.arange(nu) + 1, wl)], np.zeros(nu))
    add([(3 * np.arange(nu) + 2, wl)], np.zeros(nu))
    # prior on the detector shifts; it also settles what the unit's own shift
    # is (the detectors' shifts sum to about zero)
    if nd:
        add([(cd + np.arange(nd), np.full(nd, 1.0 / p.sig_detector))], np.zeros(nd))

    A = coo_matrix((np.concatenate(vals),
                    (np.concatenate(rows), np.concatenate(cols))),
                   shape=(r0, n_unk)).tocsr()
    b = np.concatenate(rhs)
    N = (A.T @ A).tocsc()
    # A unit, source or band position that nothing constrains keeps its start
    # value (zero correction; an unconstrained position is dropped later).
    N.setdiag(N.diagonal() + 1e-9)
    # Source positions and star proper-motion errors: unknowns that, within one
    # filter, share no row with another of their kind
    elim = np.r_[np.arange(3 * nu, 3 * nu + ns), np.arange(3 * nu + ns + nq, cd)]
    sol, err = _solve_normal(N, A.T @ b, elim if not nq else None, 3 * nu,
                             want_errors)
    if err is not None:
        err = err.reshape(nu, 3)
    return (sol[:3 * nu].reshape(nu, 3), sol[3 * nu:3 * nu + ns],
            sol[3 * nu + ns:3 * nu + ns + nq], err, sol[3 * nu + ns + nq:cd],
            sol[cd:])


def _solve_normal(N, rhs, elim=None, n_err=0, want_errors=False):
    """Solve the normal equations ``N x = rhs``; with *want_errors*, also the
    formal errors of the first *n_err* unknowns (square roots of the diagonal
    of ``N^-1``).

    *elim* names unknowns whose block of ``N`` is diagonal (in one filter: the
    source positions and the stars' proper-motion errors, which share no row
    with another of their kind). They are eliminated exactly first, and the
    rest (the units' maps and the detectors' shifts) solved from the much
    smaller Schur complement, which is what keeps the tie of thousands of
    exposures to minutes: the full factorization grows much faster than the
    number of exposures (a 4,000-exposure tie spent 80 % of 7.5 minutes in
    it). The block of ``N^-1`` of the kept unknowns is the inverse of the
    complement, so the errors come from it too. Without *elim*, or when that
    block is not diagonal, ``N`` is factorized whole.
    """
    from scipy.sparse import diags
    from scipy.sparse.linalg import splu

    n = N.shape[0]
    if elim is not None and len(elim):
        keep = np.setdiff1d(np.arange(n), elim)
        N = N.tocsr()
        Nee = N[elim][:, elim]
        d = Nee.diagonal()
        if (Nee - diags(d)).count_nonzero() == 0 and np.all(d > 0) and \
                np.all(keep[:n_err] == np.arange(n_err)):
            dinv = 1.0 / d
            Nke = N[keep][:, elim]
            S = (N[keep][:, keep] - Nke @ diags(dinv) @ Nke.T).tocsc()
            lu = splu(S)
            xk = lu.solve(rhs[keep] - Nke @ (dinv * rhs[elim]))
            sol = np.empty(n)
            sol[keep] = xk
            sol[elim] = dinv * (rhs[elim] - Nke.T @ xk)
            err = None
            if want_errors and n_err:
                eye = np.zeros((len(keep), n_err))
                eye[np.arange(n_err), np.arange(n_err)] = 1.0
                err = np.sqrt(np.maximum(np.diagonal(lu.solve(eye)), 0.0))
            return sol, err
    lu = splu(N.tocsc())
    sol = lu.solve(rhs)
    err = None
    if want_errors and n_err:
        err = np.empty(n_err)
        for i in range(n_err):
            e = np.zeros(n)
            e[i] = 1.0
            err[i] = np.sqrt(max(lu.solve(e)[i], 0.0))
    return sol, err


def _solve(p, use_src=None, want_errors=False, label='tie', min_detector_ties=15):
    """Both axes with outlier clipping. *use_src* masks the sources whose ties
    and catalog rows enter. Returns a dict with the maps, positions, residuals
    and the kept-row masks.

    With detector shifts the solve is staged, because a shift fitted to a few
    tens of ties can be captured by junk (a single-exposure visit cannot reject
    cosmic rays; a row of spike fragments 90 mas off pulled one detector 26 mas
    on Abell 2744 F210M, after which the clipping threw out its real sources):

    1. solve and clip without detector shifts;
    2. solve with them, starting from the ties within three times the clipping
       distance of that first solution (wide enough for any real detector
       offset, too narrow for junk), then clip as usual;
    3. a detector left with fewer than *min_detector_ties* kept ties on sources
       that something else also saw takes no shift (its unit's map alone).
    """
    from dataclasses import replace
    if not p.nd:
        return _solve_clipped(p, use_src, want_errors, label)
    base = _solve_clipped(replace(p, nd=0), use_src, False, None)
    gate = np.hypot(base['rx'], base['ry']) < 3.0 * base['cut']
    init = (gate, base['ws'], base['wc'])
    out = _solve_clipped(p, use_src, False, None, init=init)
    for _ in range(3):
        kept = out['wt']
        multi = np.bincount(p.t_src[kept], minlength=p.ns)[p.t_src] >= 2
        n = np.bincount(p.t_det[kept & multi & (p.t_det >= 0)], minlength=p.nd)
        live = np.bincount(p.t_det[p.t_det >= 0], minlength=p.nd) > 0
        bad = live & (n < int(min_detector_ties))
        if not bad.any():
            break
        p = replace(p, t_det=np.where((p.t_det >= 0) & bad[np.maximum(p.t_det, 0)], -1, p.t_det),
                    s_det=(np.where((p.s_det >= 0) & bad[np.maximum(p.s_det, 0)], -1, p.s_det)
                           if len(p.s_det) else p.s_det))
        out = _solve_clipped(p, use_src, False, None, init=init)
    out = _solve_clipped(p, use_src, want_errors, label, init=init)
    out['t_det'] = p.t_det
    return out


def _solve_clipped(p, use_src=None, want_errors=False, label='tie', init=None):
    """One clipped solve (see :func:`_solve`). *init* gives the rows the first
    iteration uses, ``(ties, stars, catalog rows)``; *label* ``None`` is quiet."""
    kt = np.ones(len(p.t_src), bool) if use_src is None else use_src[p.t_src]
    kc = np.ones(len(p.c_src), bool) if use_src is None else use_src[p.c_src]
    wt, ws, wc = kt.astype(float), np.ones(len(p.s_unit)), kc.astype(float)
    if init is not None:
        wt, ws, wc = ((kt & init[0]).astype(float), np.asarray(init[1], float),
                      (kc & init[2]).astype(float))
    out = None
    cut = 12.0
    for it in range(6):
        last = it == 5
        Px, Sx, Qx, Ex, Mx, Dx = _solve_axis(p, p.t_x, p.s_dx, p.c_x, wt, ws, wc, want_errors)
        Py, Sy, Qy, Ey, My, Dy = _solve_axis(p, p.t_y, p.s_dy, p.c_y, wt, ws, wc, want_errors)

        def corr(P, unit, xp, yp, D=None, det=None):
            c = P[unit, 0] + P[unit, 1] * xp + P[unit, 2] * yp
            if p.nd and det is not None and len(det):
                c = c + np.where(det >= 0, D[np.maximum(det, 0)], 0.0)
            return c

        posx = np.where(p.t_band >= 0, Qx[np.maximum(p.t_band, 0)] if len(Qx) else 0.0,
                        Sx[p.t_src])
        posy = np.where(p.t_band >= 0, Qy[np.maximum(p.t_band, 0)] if len(Qy) else 0.0,
                        Sy[p.t_src])
        rx = p.t_x + corr(Px, p.t_unit, p.t_xp, p.t_yp, Dx, p.t_det) - posx
        ry = p.t_y + corr(Py, p.t_unit, p.t_xp, p.t_yp, Dy, p.t_det) - posy
        if len(p.s_unit):
            sx = p.s_dx + corr(Px, p.s_unit, p.s_xp, p.s_yp, Dx, p.s_det) - Mx[p.s_star] * p.s_dt
            sy = p.s_dy + corr(Py, p.s_unit, p.s_xp, p.s_yp, Dy, p.s_det) - My[p.s_star] * p.s_dt
        else:
            sx, sy = np.empty(0), np.empty(0)
        cx, cy = Sx[p.c_src] - p.c_x, Sy[p.c_src] - p.c_y
        out = dict(Px=Px, Py=Py, Sx=Sx, Sy=Sy, Ex=Ex, Ey=Ey, Mx=Mx, My=My, Dx=Dx, Dy=Dy,
                   rx=rx, ry=ry,
                   sx=sx, sy=sy, cx=cx, cy=cy, wt=wt > 0, ws=ws > 0, wc=wc > 0)
        good = wt > 0
        cut = max(4.0 * _mad(np.r_[rx[good], ry[good]]), 12.0) if good.any() else 12.0
        out['cut'] = cut
        if last:
            break
        nwt = kt & (np.hypot(rx, ry) < cut)
        if len(sx):
            scut = np.maximum(4.0 * p.s_sig, 20.0)
            nws = np.hypot(sx, sy) < scut
        else:
            nws = ws > 0
        # A catalog row is dropped when it is off by more than its quoted
        # error allows, or, where the rows scatter by more than they quote (a
        # catalog built in other bands: the centroids differ), by more than
        # that scatter allows. The quoted error then sets the weight of the
        # rows without also deciding how many of them are used.
        gc = wc > 0
        ccut = 4.0 * _mad(np.r_[cx[gc], cy[gc]]) if gc.sum() >= 20 else 0.0
        nwc = kc & (np.hypot(cx, cy) < np.maximum(2.5 * p.c_sig, ccut))
        same = ((nwt == (wt > 0)).all() and (nws == (ws > 0)).all()
                and (nwc == (wc > 0)).all())
        wt, ws, wc = nwt.astype(float), nws.astype(float), nwc.astype(float)
        if same:
            break
    good = out['wt']
    if label is None:
        return out
    log(f"{label}: {int(kt.sum())} ties ({int((kt & ~good).sum())} clipped), "
        f"{len(p.s_unit)} star detections ({int((~out['ws']).sum())} clipped), "
        f"{int(kc.sum())} catalog rows ({int((kc & ~out['wc']).sum())} clipped); "
        f"{len(p.pm_sig)} stars")
    return out


@dataclass
class TieResult:
    """What :func:`tie_field` returns."""
    consensus: object                 # astropy Table: RA, DEC, mag, mag_err, n_units
    units: object                     # astropy Table, one row per unit
    detectors: object = None          # astropy Table, one row per (unit, detector)
                                      #   with a shift of its own; None without
    stats: dict = _dc_field(default_factory=dict)


def tie_field(exposures, refcat, *, field_name='', config=None):
    """Tie the units of a field; return a :class:`TieResult`.

    Parameters
    ----------
    exposures : list of dict
        One per aligned exposure, as :func:`read_exposure` returns them.
    refcat : astropy Table
        The absolute catalog (``campfire-refcat-v1``): stationary rows anchor
        the field weakly; rows with ``pmra`` / ``pmdec`` / ``ref_epoch`` are
        stars and are used at each unit's epoch.
    config : dict, optional
        ``[nircam.align.tie]``; see :data:`DEFAULTS`.
    """
    from astropy.table import Table
    from scipy.spatial import cKDTree
    from campfire_pipeline.imaging.refcat.io import has_proper_motion
    from campfire_pipeline.imaging.refcat.motion import propagate_to_epoch

    cfg = {**DEFAULTS, **(config or {})}
    exposures = [e for e in exposures if e is not None and len(e['ra'])]
    if not exposures:
        raise ValueError("tie: no aligned exposures with detections")
    by_module = str(cfg['unit']).lower() == 'module'

    def unit_key(e):
        return unit_key_of(e, by_module)

    ra0 = float(np.median(np.concatenate([e['ra'] for e in exposures])))
    dec0 = float(np.median(np.concatenate([e['dec'] for e in exposures])))
    bands = sorted({e['filt'] for e in exposures})
    multi_band = len(bands) > 1
    keys = sorted({unit_key(e) for e in exposures})
    uidx = {k: i for i, k in enumerate(keys)}
    nu = len(keys)

    # --- (source, unit) means: detections of a unit's exposures, linked -------
    # With detector shifts the means are taken per detector of the unit (a
    # *group*); otherwise the unit is one group.
    det_mode = cfg['detector_shift']
    U = dict(unit=[], x=[], y=[], n=[], mag=[], det=[], grp=[])
    unit_info = []
    det_info = []                    # (unit index, detector name)
    n_grp = 0
    for k in keys:
        unit_mem = [e for e in exposures if unit_key(e) == k]
        dets = sorted({e.get('detector') or '' for e in unit_mem
                       if has_detector_shift(e, det_mode)})
        groups = [(d, [e for e in unit_mem if has_detector_shift(e, det_mode)
                       and (e.get('detector') or '') == d]) for d in dets]
        rest = [e for e in unit_mem if not has_detector_shift(e, det_mode)]
        if rest:
            groups.append((None, rest))
        ux, uy, ax, ay = [], [], [], []
        for d, mem in groups:
            x, y = _project(np.concatenate([e['ra'] for e in mem]),
                            np.concatenate([e['dec'] for e in mem]), ra0, dec0)
            mag = np.concatenate([e['mag'] for e in mem])
            grp = np.concatenate([np.full(len(e['ra']), i) for i, e in enumerate(mem)])
            src, n = _link(x, y, grp, cfg['link_radius'] * 1e3)
            cnt = np.bincount(src, minlength=n).astype(float)
            mx = np.bincount(src, weights=x, minlength=n) / cnt
            my = np.bincount(src, weights=y, minlength=n) / cnt
            # A source one exposure alone saw, where several exposures of the
            # same detector could have seen it, is as often a cosmic ray or a
            # spike fragment as a source. Where each detector was exposed once
            # (a visit without dithers: eight short-wavelength exposures, or
            # one per module) nothing can be seen twice and every detection
            # counts; requiring two there left such visits with no ties at all.
            per_det = {}
            for e in mem:
                d_ = e.get('detector') or ''
                per_det[d_] = per_det.get(d_, 0) + 1
            repeated = max(per_det.values()) > 1
            seen = cnt >= (int(cfg['min_detections']) if repeated else 1)
            fin = np.isfinite(mag)
            nm = np.bincount(src, weights=fin.astype(float), minlength=n)
            mm = np.where(nm > 0, np.bincount(src, weights=np.where(fin, mag, 0.0),
                                              minlength=n) / np.maximum(nm, 1), np.nan)
            ns_ = int(seen.sum())
            if d is None:
                di = -1
            else:
                di = len(det_info)
                det_info.append((uidx[k], d))
            U['unit'].append(np.full(ns_, uidx[k]))
            U['det'].append(np.full(ns_, di))
            U['grp'].append(np.full(ns_, n_grp))
            n_grp += 1
            U['x'].append(mx[seen])
            U['y'].append(my[seen])
            U['n'].append(cnt[seen])
            U['mag'].append(mm[seen])
            ux.append(mx[seen]); uy.append(my[seen]); ax.append(x); ay.append(y)
        mem = unit_mem
        mx, my = np.concatenate(ux), np.concatenate(uy)
        if not len(mx):
            # no source seen by enough of its exposures: the unit has no ties
            # and keeps its position, but its map still needs a centre
            mx, my = np.concatenate(ax), np.concatenate(ay)
        mjds = [e['mjd'] for e in mem if e['mjd'] is not None]
        unit_info.append(dict(key=k, visit=mem[0]['visit'], filt=mem[0]['filt'],
                              module=mem[0]['module'] if by_module else '',
                              n_exposures=len({e['exposure'] for e in mem}),
                              mjd=float(np.mean(mjds)) if mjds else np.nan,
                              x0=float(np.median(mx)), y0=float(np.median(my))))
    U = {k: np.concatenate(v) for k, v in U.items()}
    for name in ('unit', 'det', 'grp'):
        U[name] = U[name].astype(int)
    nd = len(det_info)
    x0 = np.array([u['x0'] for u in unit_info])
    y0 = np.array([u['y0'] for u in unit_info])
    xp = (U['x'] - x0[U['unit']]) / 6.0e4          # arcmin from the unit centre
    yp = (U['y'] - y0[U['unit']]) / 6.0e4
    sig = np.sqrt(cfg['sig_detection'] ** 2 / U['n'] + cfg['sig_floor'] ** 2)

    # --- stars: catalog rows with a proper motion, at each unit's epoch ------
    is_star_obs = np.zeros(len(U['x']), bool)
    S = dict(unit=[], xp=[], yp=[], sig=[], dx=[], dy=[], star=[], dt=[], det=[])
    pm_sig = np.empty(0)
    n_stars_cat = 0
    if has_proper_motion(refcat):
        pmra = np.asarray(np.ma.filled(refcat['pmra'], np.nan), float)
        pmdec = np.asarray(np.ma.filled(refcat['pmdec'], np.nan), float)
        epoch = np.asarray(np.ma.filled(refcat['ref_epoch'], np.nan), float)
        star = np.isfinite(pmra) & np.isfinite(pmdec) & np.isfinite(epoch)
        n_stars_cat = int(star.sum())
        stars = refcat[star]

        def perr(name):
            if name in stars.colnames:
                return np.nan_to_num(np.asarray(np.ma.filled(stars[name], np.nan), float))
            return np.zeros(len(stars))
        pm_sig = (np.hypot(perr('pmra_err'), perr('pmdec_err')) / np.sqrt(2.0)
                  + float(cfg['sig_pm_floor']))
        from astropy.time import Time
        # Only the stars that can reach a unit are moved to its epoch: those
        # within its sources' bounds, padded by the largest proper motion
        # times the largest time from the catalog epoch (moving every star of
        # a large field to every unit's epoch grew as units x stars).
        sx0, sy0 = _project(np.asarray(stars['RA'], float),
                            np.asarray(stars['DEC'], float), ra0, dec0)
        pm_tot = np.hypot(pmra[star], pmdec[star])
        mjds = np.array([u['mjd'] for u in unit_info], float)
        span = 0.0
        if np.isfinite(mjds).any() and len(stars):
            years = Time(mjds[np.isfinite(mjds)], format='mjd').jyear
            span = max(abs(years.max() - epoch[star].min()),
                       abs(years.min() - epoch[star].max()))
        pad = (float(np.max(pm_tot)) * span if len(stars) else 0.0) \
            + 2.0 * cfg['star_radius'] * 1e3
        for i, u in enumerate(unit_info):
            if not np.isfinite(u['mjd']) or not len(stars):
                continue
            mine = np.where(U['unit'] == i)[0]
            if not len(mine):
                continue
            ux, uy = U['x'][mine], U['y'][mine]
            cand = np.where((sx0 > ux.min() - pad) & (sx0 < ux.max() + pad)
                            & (sy0 > uy.min() - pad) & (sy0 < uy.max() + pad))[0]
            if not len(cand):
                continue
            at = propagate_to_epoch(stars[cand], u['mjd'])
            gx, gy = _project(np.asarray(at['RA'], float), np.asarray(at['DEC'], float),
                              ra0, dec0)
            d, jl = cKDTree(np.c_[gx, gy]).query(np.c_[ux, uy])
            j = cand[jl]
            ok = d < cfg['star_radius'] * 1e3
            m = mine[ok]
            is_star_obs[m] = True
            dt = Time(u['mjd'], format='mjd').jyear - epoch[star][j[ok]]
            S['unit'].append(np.full(len(m), i))
            S['det'].append(U['det'][m])
            S['xp'].append(xp[m])
            S['yp'].append(yp[m])
            S['sig'].append(np.sqrt(cfg['sig_star'] ** 2
                                    + cfg['sig_detection'] ** 2 / U['n'][m]))
            S['star'].append(j[ok])
            S['dt'].append(dt)
            S['dx'].append(U['x'][m] - gx[jl[ok]])
            S['dy'].append(U['y'][m] - gy[jl[ok]])
        stationary = refcat[~star]
    else:
        stationary = refcat
    S = {k: (np.concatenate(v) if v else np.empty(0)) for k, v in S.items()}
    S['unit'] = S['unit'].astype(int)
    S['star'] = S['star'].astype(int)
    S['det'] = S['det'].astype(int)

    # --- sources: (source, unit) means linked across units --------------------
    t = np.where(~is_star_obs)[0]
    src, ns = _link(U['x'][t], U['y'][t], U['grp'][t], cfg['link_radius'] * 1e3)
    band_idx = np.array([bands.index(u['filt']) for u in unit_info])
    t_bandid = band_idx[U['unit'][t]]
    if multi_band:
        qkey = src * len(bands) + t_bandid
        uq, t_band = np.unique(qkey, return_inverse=True)
        q_src, q_band = uq // len(bands), uq % len(bands)
    else:
        t_band = -np.ones(len(t), int)
        q_src, q_band = np.empty(0, int), np.empty(0, int)

    # stationary catalog rows on sources (at the mean measured position)
    cnt = np.bincount(src, minlength=ns).astype(float)
    mx = np.bincount(src, weights=U['x'][t], minlength=ns) / cnt
    my = np.bincount(src, weights=U['y'][t], minlength=ns) / cnt
    c_src, c_x, c_y, c_sig = np.empty(0, int), np.empty(0), np.empty(0), np.empty(0)
    if len(stationary):
        cxx, cyy = _project(np.asarray(stationary['RA'], float),
                            np.asarray(stationary['DEC'], float), ra0, dec0)
        d, j = cKDTree(np.c_[mx, my]).query(np.c_[cxx, cyy])
        d2, i2 = cKDTree(np.c_[cxx, cyy]).query(np.c_[mx, my])
        ok = (d < cfg['anchor_radius'] * 1e3) & (i2[j] == np.arange(len(cxx)))
        c_src, c_x, c_y = j[ok], cxx[ok], cyy[ok]
        # per-row position error where the catalog has one (a built reference
        # catalog: its JWST rows and its absolute rows differ), else the
        # configured value for the whole catalog
        c_sig = np.full(len(cxx), float(cfg['sig_catalog']))
        if 'pos_err' in stationary.colnames:
            pe = np.asarray(np.ma.filled(stationary['pos_err'], np.nan), float)
            c_sig = np.where(np.isfinite(pe) & (pe > 0), pe, c_sig)
        c_sig = c_sig[ok]

    # Solve for small numbers: every position is taken relative to the source's
    # mean measured position (mx, my), added back at the end. With raw
    # tangent-plane coordinates (1e6 mas) the normal equations lose the mas.
    p = _Problem(nu=nu, ns=ns, t_unit=U['unit'][t], t_src=src, t_band=t_band,
                 t_xp=xp[t], t_yp=yp[t], t_sig=sig[t],
                 t_x=U['x'][t] - mx[src], t_y=U['y'][t] - my[src],
                 q_src=q_src, q_band=q_band, s_unit=S['unit'], s_xp=S['xp'], s_yp=S['yp'],
                 s_sig=S['sig'], s_dx=S['dx'], s_dy=S['dy'],
                 s_star=S['star'], s_dt=S['dt'], pm_sig=pm_sig,
                 c_src=c_src, c_x=c_x - mx[c_src], c_y=c_y - my[c_src],
                 c_sig=c_sig,
                 sig_linear=float(cfg['sig_linear']),
                 sig_chromatic=float(cfg['sig_chromatic']),
                 nd=nd, t_det=U['det'][t], s_det=S['det'],
                 sig_detector=float(cfg['sig_detector']))

    # units a source is seen by (two detectors of one unit count once)
    n_units_src = np.bincount(
        np.unique(src * nu + U['unit'][t]) // nu, minlength=ns)
    shared = n_units_src >= 2
    log(f"tie[{field_name}]: {len(exposures)} exposures, {nu} units "
        f"({', '.join(bands)}), {ns} sources ({int(shared.sum())} seen by 2+ units), "
        f"{len(S['unit'])} detections of {len(np.unique(S['star']))} of "
        f"{n_stars_cat} catalog stars, "
        f"{len(c_src)} sources with a stationary catalog row")

    stats = dict(n_exposures=len(exposures), n_units=nu, filters=bands,
                 n_sources=int(ns), n_shared=int(shared.sum()),
                 n_star_detections=int(len(S['unit'])), n_catalog_rows=int(len(c_src)))

    sol = _solve(p, want_errors=True, label=f"tie[{field_name}]",
                 min_detector_ties=int(cfg['min_detector_ties']))

    # --- unit table --------------------------------------------------------------
    kept = sol['wt']
    n_ties = np.bincount(p.t_unit[kept], minlength=nu)
    n_shared_u = np.bincount(p.t_unit[kept & shared[p.t_src]], minlength=nu)
    n_star_u = (np.bincount(p.s_unit[sol['ws']], minlength=nu)
                if len(p.s_unit) else np.zeros(nu, int))
    n_cat_u = np.zeros(nu, int)
    if len(c_src):
        has_cat = np.zeros(ns, bool)
        has_cat[c_src[sol['wc']]] = True
        n_cat_u = np.bincount(p.t_unit[kept & has_cat[p.t_src]], minlength=nu)
    star_res = np.full((nu, 2), np.nan)
    for i in range(nu):
        m = (p.s_unit == i) & sol['ws'] if len(p.s_unit) else np.zeros(0, bool)
        if m.sum() >= 3:
            star_res[i] = np.median(sol['sx'][m]), np.median(sol['sy'][m])
    Ex, Ey = sol['Ex'], sol['Ey']
    # the largest displacement each unit's map gives any of its sources: what
    # decides whether the unit's exposures have to be rewritten
    cdx = sol['Px'][p.t_unit, 0] + sol['Px'][p.t_unit, 1] * p.t_xp + sol['Px'][p.t_unit, 2] * p.t_yp
    cdy = sol['Py'][p.t_unit, 0] + sol['Py'][p.t_unit, 1] * p.t_xp + sol['Py'][p.t_unit, 2] * p.t_yp
    if nd:
        hd = p.t_det >= 0
        cdx = cdx + np.where(hd, sol['Dx'][np.maximum(p.t_det, 0)], 0.0)
        cdy = cdy + np.where(hd, sol['Dy'][np.maximum(p.t_det, 0)], 0.0)
    max_shift = np.zeros(nu)
    np.maximum.at(max_shift, p.t_unit, np.hypot(cdx, cdy))
    uc_ra, uc_dec = _deproject(x0, y0, ra0, dec0)     # where each map is centred
    units = Table(dict(
        unit=[u['key'] for u in unit_info],
        visit=[u['visit'] for u in unit_info],
        filter=[u['filt'] for u in unit_info],
        module=[u['module'] for u in unit_info],
        mjd=[u['mjd'] for u in unit_info],
        ra_center=uc_ra, dec_center=uc_dec,
        n_exposures=[u['n_exposures'] for u in unit_info],
        n_ties=n_ties, n_shared=n_shared_u, n_stars=n_star_u, n_catalog=n_cat_u,
        weak=(n_shared_u < int(cfg['min_shared'])),
        dx_mas=sol['Px'][:, 0], dy_mas=sol['Py'][:, 0],
        dx_err_mas=Ex[:, 0], dy_err_mas=Ey[:, 0],
        xx=sol['Px'][:, 1], xy=sol['Px'][:, 2], yx=sol['Py'][:, 1], yy=sol['Py'][:, 2],
        max_shift_mas=max_shift,
        lin_err=np.sqrt(0.25 * (Ex[:, 1] ** 2 + Ex[:, 2] ** 2 + Ey[:, 1] ** 2 + Ey[:, 2] ** 2)),
        star_dx_mas=star_res[:, 0], star_dy_mas=star_res[:, 1]))
    units.meta.update(field=field_name, ra0=ra0, dec0=dec0,
                      note='corrected = measured + (dx, dy) + [[xx, xy], [yx, yy]] . '
                           '(offset from (ra_center, dec_center) in arcmin, in the '
                           'tangent plane about (ra0, dec0)); mas, mas/arcmin')
    detectors = None
    if nd:
        du = np.array([i for i, _ in det_info])
        detectors = Table(dict(
            unit=[unit_info[i]['key'] for i in du],
            detector=[d for _, d in det_info],
            dx_mas=sol['Dx'], dy_mas=sol['Dy'],
            solved=np.bincount(sol['t_det'][sol['t_det'] >= 0], minlength=nd) > 0,
            n_ties=np.bincount(p.t_det[kept & (p.t_det >= 0)], minlength=nd),
            n_shared=np.bincount(p.t_det[kept & shared[p.t_src] & (p.t_det >= 0)],
                                 minlength=nd)))
        detectors.meta.update(field=field_name,
                              note='shift of a detector on top of its unit\'s map, mas, '
                                   'in the tangent plane of the unit table')
        dh = np.hypot(sol['Dx'], sol['Dy'])
        stats.update(n_detector_shifts=int(nd),
                     detector_shift_rms_mas=float(np.sqrt(np.mean(dh ** 2) / 2)),
                     detector_shift_max_mas=float(dh.max()))
        log(f"tie[{field_name}]: {int(detectors['solved'].sum())} of {nd} detectors "
            f"take a shift: rms "
            f"{stats['detector_shift_rms_mas']:.2f} mas per axis, largest "
            f"{stats['detector_shift_max_mas']:.1f} mas")
    weak = [u for u, w in zip(units['unit'], units['weak']) if w]
    if weak:
        log(f"tie[{field_name}]: {len(weak)} unit(s) share fewer than "
            f"{int(cfg['min_shared'])} sources with other units and rest on the "
            f"catalog: {', '.join(weak[:8])}{' ...' if len(weak) > 8 else ''}")
    if len(p.s_unit):
        g = sol['ws']
        stats.update(star_residual_mas=float(_mad(np.r_[sol['sx'][g], sol['sy'][g]])),
                     star_median_mas=(float(np.median(sol['sx'][g])),
                                      float(np.median(sol['sy'][g]))))
        log(f"tie[{field_name}]: stars at epoch after the tie: median "
            f"({np.median(sol['sx'][g]):+.2f}, {np.median(sol['sy'][g]):+.2f}) mas, "
            f"scatter {stats['star_residual_mas']:.1f} mas per axis")
    ks = kept & shared[p.t_src]
    stats['tie_residual_mas'] = float(_mad(np.r_[sol['rx'][ks], sol['ry'][ks]]))
    log(f"tie[{field_name}]: residual of shared sources {stats['tie_residual_mas']:.2f} mas per axis")
    stats['n_weak'] = len(weak)

    # --- consensus catalog -------------------------------------------------------
    # every source with at least one kept tie; a source only one unit saw is its
    # corrected position in that unit.
    n_kept = np.bincount(p.t_src[kept], minlength=ns)
    ok = n_kept >= 1
    ra, dec = _deproject(mx[ok] + sol['Sx'][ok], my[ok] + sol['Sy'][ok], ra0, dec0)
    with np.errstate(invalid='ignore'):
        magsum = np.bincount(src, weights=np.nan_to_num(U['mag'][t]), minlength=ns)
        magn = np.bincount(src, weights=np.isfinite(U['mag'][t]).astype(float), minlength=ns)
        mag = np.where(magn > 0, magsum / np.maximum(magn, 1), np.nan)
    consensus = Table(dict(RA=ra, DEC=dec, mag=mag[ok].astype('float32'),
                           mag_err=np.full(int(ok.sum()), np.nan, 'float32'),
                           n_units=n_kept[ok].astype('int32')))
    stats['n_consensus'] = int(ok.sum())
    return TieResult(consensus=consensus, units=units, stats=stats,
                     detectors=detectors)
