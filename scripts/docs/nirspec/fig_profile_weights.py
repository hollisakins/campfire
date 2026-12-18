"""Extraction weights next to a brighter neighbor: measured from the stacked data, or the model at the target.

The optimal extraction (``fnu_opt``) takes its weights from the 2-D spectrum collapsed along wavelength, so where
another source's trace is the brightest thing on the cutout the weights follow that trace. The model's weights
(``PROF2D``, which give ``fnu``) are the source's own image at its position at every wavelength.

Top: the combined 2-D spectrum, and along the slit the collapsed data with the two sets of weights. Bottom:
``fnu_opt`` and ``fnu``; where the source has a PRISM spectrum too (another disperser, so the neighbor's light
lands elsewhere), it is drawn as a check.

    python scripts/docs/nirspec/fig_profile_weights.py --root <root> --obs <obs> --grating g395m_f290lp \
        --source 632334 [--prism prism_clear]
"""
import common as C

p = C.parser(__doc__.splitlines()[0])
p.add_argument('--grating', default='g395m_f290lp')
p.add_argument('--source', required=True)
p.add_argument('--prism', default='prism_clear', help='grating tag of the comparison spectrum ("" for none)')
p.add_argument('--smooth', type=int, default=5, help='running median over this many pixels for the 1-D plot')
args = p.parse_args()
root = C.setup_root(args.root)

import os                                                             # noqa: E402

import numpy as np                                                    # noqa: E402
from astropy.io import fits                                           # noqa: E402
from matplotlib.colors import AsinhNorm                               # noqa: E402
from scipy.ndimage import median_filter                               # noqa: E402

ws = C.workspace(root, args.obs)
with fits.open(C.spec_file(ws, args.obs, args.grating, args.source)) as h:
    sci = np.asarray(h['SCI'].data, float)
    err = np.asarray(h['ERR'].data, float)
    wav = np.asarray(h['WAVELENGTH'].data, float)
    prof = np.asarray(h['PROF2D'].data, float)
    w_opt = np.asarray(h['PROF1D'].data['opt'], float)
    t = h['SPEC1D'].data
    lam1 = np.asarray(t['wave'], float)
    fopt = np.asarray(t['fnu_opt'], float)
    fmod = np.asarray(t['fnu'], float)
ok = np.isfinite(sci) & np.isfinite(err) & (err > 0)
data = np.where(ok, sci, np.nan)
rows = np.arange(data.shape[0])
keep = np.isfinite(data).any(axis=1)
with np.errstate(all='ignore'):
    stack = np.nanmedian(data, axis=1)
    w_mod = np.nanmedian(np.where(ok, prof, np.nan), axis=1)
peak = lambda y: y / np.nanmax(np.abs(y))                             # noqa: E731

plt = C.style()
fig = plt.figure(figsize=(14, 7.6), constrained_layout=True)
gs = fig.add_gridspec(2, 2, height_ratios=[1.0, 1.15], width_ratios=[3.2, 1.0])
ax = fig.add_subplot(gs[0, 0])
v = float(np.nanpercentile(np.abs(data), 99.5))
ax.imshow(data, aspect='auto', cmap='RdBu_r', norm=AsinhNorm(linear_width=0.05 * v, vmin=-v, vmax=v),
          origin='lower', extent=(-0.5, data.shape[1] - 0.5, -0.5, data.shape[0] - 0.5))
lam = np.nanmedian(wav, axis=0)
good = np.isfinite(lam)
cols = np.arange(lam.size)
ticks = [x for x in (1, 2, 3, 3.5, 4, 4.5, 5) if lam[good].min() <= x <= lam[good].max()]
ax.set_xticks(np.interp(ticks, lam[good], cols[good]))
ax.set_xticklabels([f'{x:g}' for x in ticks])
ax.set_xlabel('wavelength (µm)')
ax.set_ylabel('row')
ax.set_title('data', fontsize=11)
ylim = (rows[keep].min() - 0.5, rows[keep].max() + 0.5)
ax.set_ylim(*ylim)

ay = fig.add_subplot(gs[0, 1], sharey=ax)
ay.fill_betweenx(rows, 0, peak(np.nan_to_num(stack)), step='mid', color='#cccccc', lw=0, label='collapsed data')
ay.step(peak(w_opt), rows, where='mid', color='#555555', lw=1.6, label='weights from the data (fnu_opt)')
ay.step(peak(np.nan_to_num(w_mod)), rows, where='mid', color=C.PALETTE[0], lw=1.8, label='model weights (fnu)')
ay.axvline(0, color=C.MUTED, lw=0.7)
ay.set_xlabel('relative to peak')
ay.set_title('along the slit', fontsize=11)
ay.tick_params(labelleft=False)
ay.legend(loc='lower right', fontsize=8)

ax = fig.add_subplot(gs[1, :])
sm = lambda y: median_filter(np.nan_to_num(y), args.smooth, mode='nearest')   # noqa: E731
okl = np.isfinite(fmod)
ax.plot(lam1[okl], sm(fopt)[okl], color='#555555', lw=1.3, label='weights from the data (fnu_opt)')
ax.plot(lam1[okl], sm(fmod)[okl], color=C.PALETTE[0], lw=1.8, label='model weights (fnu)')
if args.prism:
    pp = C.spec_file(ws, args.obs, args.prism, args.source)
    if os.path.exists(pp):
        with fits.open(pp) as h:
            tp = h['SPEC1D'].data
            lp, fp = np.asarray(tp['wave'], float), np.asarray(tp['fnu'], float)
        sel = (lp >= np.nanmin(lam1)) & (lp <= np.nanmax(lam1)) & np.isfinite(fp)
        ax.plot(lp[sel], fp[sel], color=C.INK, ls='--', lw=1.4, label='PRISM spectrum')
ax.axhline(0, color=C.MUTED, lw=0.7)
ax.set_xlim(np.nanmin(lam1[okl]), np.nanmax(lam1[okl]))
ax.set_xlabel('wavelength (µm)')
ax.set_ylabel('flux density (µJy)')
ax.legend(loc='upper left', fontsize=9)
fig.suptitle(f'{args.obs} {args.grating.split("_")[0].upper()}, source {args.source}', x=0.01, ha='left',
             fontsize=10, color=C.MUTED)
C.save(fig, args, f'profile_weights_{args.grating.split("_")[0]}.png')
