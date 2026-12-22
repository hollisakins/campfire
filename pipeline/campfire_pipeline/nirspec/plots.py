"""
NIRSpec QA plotting.

All matplotlib usage in the NIRSpec pipeline is centralised here so that
(a) stage modules never import matplotlib at module level, avoiding
interactive-backend errors on headless Linux, and (b) visual style is
consistent across every diagnostic plot.
"""

import os
import warnings
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec
from astropy.io import fits
from astropy.visualization import ImageNormalize, ZScaleInterval

from campfire_pipeline.common.io import log, files_to_glob

if plt.rcParams['text.usetex']: # if usetex is enabled in a users matplotlibrc, plotting is very slow. Disable this when running the pipeline. 
    plt.rcParams['text.usetex']=False
    plt.rcParams['font.serif']='DejaVu Serif'


# ---------------------------------------------------------------------------
# Shared style helpers
# ---------------------------------------------------------------------------

_STYLE = dict(
    dpi=300,
    fontname='monospace',
    suptitle_fontsize=8,
    grid_alpha=0.15,
    grid_linewidth=0.5,
    tick_direction='in',
)


def _style_axes(*axes):
    """Apply standard tick/grid styling to one or more axes."""
    for ax in axes:
        ax.minorticks_on()
        ax.tick_params(direction=_STYLE['tick_direction'], which='both')
        ax.grid(True, alpha=_STYLE['grid_alpha'],
                linewidth=_STYLE['grid_linewidth'], zorder=-1000)


def _zscale_norm(data_arrays, mask_arrays=None, sigma=10):
    """Compute an ImageNormalize with ZScaleInterval after MAD sigma clipping.

    Parameters
    ----------
    data_arrays : list of ndarray
        Image arrays to combine for normalization.
    mask_arrays : list of ndarray or None, optional
        Boolean good-pixel masks (True = good).  If *None*, finite pixels
        are used.
    sigma : float
        Number of MAD-sigma for outlier rejection before ZScale.

    Returns
    -------
    ImageNormalize or None
        *None* when no valid pixels remain.
    """
    pieces = []
    if mask_arrays is None:
        mask_arrays = [None] * len(data_arrays)
    for d, m in zip(data_arrays, mask_arrays):
        if m is None:
            m = np.isfinite(d)
        pieces.append(d[m])
    if not pieces:
        return None
    data_concat = np.concatenate(pieces)
    if len(data_concat) == 0:
        return None
    med = np.median(data_concat)
    mad = np.median(np.abs(data_concat - med))
    sig = mad * 1.4826
    data_concat = data_concat[np.abs(data_concat - med) < sigma * sig]
    return ImageNormalize(data_concat, interval=ZScaleInterval())


# ---------------------------------------------------------------------------
# Redshift fitting QA plot
# ---------------------------------------------------------------------------

# Rest-frame emission line positions (microns) and labels for annotation
_ZFIT_LINES = [
    (0.121567, r'Ly$\alpha$'),
    (0.154948, 'CIV'),
    (0.190873, 'CIII]'),
    (0.372742, '[OII]'),
    (0.486133, r'H$\beta$'),
    (0.500684, '[OIII]'),
    (0.656282, r'H$\alpha$'),
    (0.658346, '[NII]'),
]


def plot_zfit_results(zfit_file, spec_file=None):
    """Generate a QA plot for redshift fitting results.

    Two panels:
      Top: 1D spectrum (f_nu) with best-fit model overlay and emission line markers
      Bottom: chi-squared vs redshift with best-fit marked

    Parameters
    ----------
    zfit_file : str
        Path to the *_zfit.fits file
    spec_file : str, optional
        Path to the *_spec.fits file (for observed data). If None, inferred
        from zfit_file by replacing '_zfit' with '_spec'.
    """
    if spec_file is None:
        spec_file = zfit_file.replace('_zfit.fits', '_spec.fits')

    # Load zfit results
    hdul = fits.open(zfit_file)
    zbest = hdul[0].header['ZBEST']
    chi2_min = hdul[0].header.get('CHI2MIN', 0)
    confidence = hdul[0].header.get('ZCONF', 0)
    model_wav = hdul['MODEL'].data['wav']
    model_fnu = hdul['MODEL'].data['fnu']
    zgrid = hdul['CHI2'].data['z']
    chi2 = hdul['CHI2'].data['chi2']
    hdul.close()

    # Load observed spectrum
    from astropy import table
    tab = table.Table.read(spec_file, hdu=1)
    wav = np.asarray(tab['wave'].value, dtype='float64')
    fnu = np.asarray(tab['fnu'].value, dtype='float64')
    fnu_err = np.asarray(tab['fnu_err'].value, dtype='float64')
    valid = np.isfinite(fnu) & np.isfinite(fnu_err) & (fnu_err > 0)

    base_name = os.path.basename(zfit_file).replace('_zfit.fits', '')

    fig = plt.figure(figsize=(8, 5), constrained_layout=True, dpi=200)
    gs = gridspec.GridSpec(2, 1, height_ratios=[3, 1.5], figure=fig)
    ax_spec = fig.add_subplot(gs[0])
    ax_chi2 = fig.add_subplot(gs[1])

    # --- Top panel: spectrum + model ---
    ax_spec.step(wav[valid], fnu[valid], where='mid', color='0.4',
                 linewidth=0.7, label='Data', zorder=2)
    ax_spec.fill_between(wav[valid], (fnu - fnu_err)[valid], (fnu + fnu_err)[valid],
                         alpha=0.15, color='0.4', edgecolor='none', step='mid', zorder=1)
    ax_spec.step(model_wav, model_fnu, where='mid', color='C3',
                 linewidth=1.0, label='Model', zorder=3)

    # Emission line markers
    ymax_spec = np.nanpercentile(fnu[valid], 97) * 1.3
    for lam_rest, label in _ZFIT_LINES:
        lam_obs = lam_rest * (1 + zbest)
        if wav[valid].min() < lam_obs < wav[valid].max():
            ax_spec.axvline(lam_obs, color='C0', alpha=0.3, linewidth=0.7, zorder=0)
            ax_spec.text(lam_obs, ymax_spec * 0.95, label, fontsize=5,
                         ha='center', va='top', color='C0', alpha=0.7, rotation=90)

    ax_spec.set_xlim(wav[valid].min(), wav[valid].max())
    ax_spec.set_ylim(-0.1 * ymax_spec, ymax_spec)
    ax_spec.set_ylabel(r'$f_{\nu}$ [$\mu$Jy]')
    ax_spec.legend(loc='upper right', fontsize=7, framealpha=0.8)
    ax_spec.grid(True, alpha=0.15, linewidth=0.5, zorder=-1000)
    ax_spec.minorticks_on()
    ax_spec.tick_params(direction='in', which='both', labelbottom=False)

    # --- Bottom panel: chi2 vs z ---
    ax_chi2.plot(zgrid, chi2, color='k', linewidth=0.7)
    ax_chi2.axvline(zbest, color='C3', linewidth=1.0, alpha=0.8, linestyle='--')

    # Mark zbest
    ax_chi2.annotate(f'z = {zbest:.4f}', xy=(zbest, chi2_min),
                     xytext=(0.97, 0.92), textcoords='axes fraction',
                     fontsize=7, ha='right', va='top', color='C3',
                     arrowprops=dict(arrowstyle='->', color='C3', lw=0.8))

    # Reasonable y-limits: clip extreme chi2 outliers
    chi2_98 = np.nanpercentile(chi2, 98)
    ax_chi2.set_ylim(chi2_min * 0.95, min(chi2_98, chi2_min * 3))
    ax_chi2.set_xlim(zgrid.min(), zgrid.max())
    ax_chi2.set_xlabel('Redshift')
    ax_chi2.set_ylabel(r'$\chi^2$')
    ax_chi2.grid(True, alpha=0.15, linewidth=0.5, zorder=-1000)
    ax_chi2.minorticks_on()
    ax_chi2.tick_params(direction='in', which='both')

    fig.suptitle(f'{base_name}   z={zbest:.4f}  conf={confidence:.1f}%',
                 fontname='monospace', fontsize=8)

    plot_file = zfit_file.replace('_zfit.fits', '_zfit.pdf')
    plt.savefig(plot_file)
    plt.close()
    return plot_file


def _annotate_stuck_shutters(ax, n_rows, shutsta, stuck_list, stkshtrs='N/A'):
    """Draw shutter boundary lines and ordinal labels on an s2d image axis.

    Handles both pre-reprocessing (stuck shutters still in SHUTSTA as '0')
    and post-reprocessing (stuck shutters removed from metafile) geometry.

    Parameters
    ----------
    ax : matplotlib Axes
        The s2d image axis to annotate.
    n_rows : int
        Number of spatial pixels in the s2d image.
    shutsta : str
        SHUTSTA header string from the s2d file.
    stuck_list : list of int
        1-indexed shutter ordinals flagged as stuck (from TOML).
    stkshtrs : str
        STKSHTRS header from the s2d PRIMARY extension.  ``'N/A'``
        means no stuck shutters were removed (pre-reprocessing);
        any other value means the file was reprocessed with stuck
        shutters removed from the metafile.
    """
    from campfire_pipeline.nirspec.stuck_shutters import _compute_shutter_regions

    n_current = len(shutsta)
    if n_current < 1:
        return

    # Use the STKSHTRS header to distinguish pre- vs post-reprocessing.
    # The old heuristic ('0' in shutsta) fails when the source is nodded
    # onto the stuck shutter, making it appear as 'x' instead of '0'.
    reprocessed = (stkshtrs != 'N/A')

    if not reprocessed:
        # Pre-reprocessing: all original shutters still in s2d
        n_effective = n_current
        # Region 0 (bottom) = shutter N, region N-1 (top) = shutter 1
        ordinals = [n_current - k for k in range(n_current)]
    else:
        # Post-reprocessing: stuck shutters removed from metafile
        n_original = n_current + len(stuck_list)
        remaining = sorted(set(range(1, n_original + 1)) - set(stuck_list))
        if not remaining:
            return
        min_remain = min(remaining)
        max_remain = max(remaining)
        # s2d spans from min_remain to max_remain (interior stuck visible as dark bands)
        n_effective = max_remain - min_remain + 1
        ordinals = [max_remain - k for k in range(n_effective)]

    regions = _compute_shutter_regions(n_effective, n_rows)

    # Boundary lines between adjacent shutter regions
    for k in range(1, len(regions)):
        boundary = regions[k][0] - 0.5
        ax.axhline(boundary, color='gray', linestyle='--', linewidth=0.4, alpha=0.6)

    # Ordinal labels at shutter midpoints
    for k, (row_start, row_end) in enumerate(regions):
        ordinal = ordinals[k]
        y_mid = (row_start + row_end) / 2 - 0.5

        if ordinal in stuck_list:
            color = 'red'
            label = f'{ordinal}*'
            fontweight = 'bold'
        else:
            color = '0.5'
            label = str(ordinal)
            fontweight = 'normal'

        ax.text(0.98, y_mid, label,
                transform=ax.get_yaxis_transform(),
                ha='right', va='center', fontsize=5, color=color,
                fontweight=fontweight)


def _has_extension(path, name):
    """True if FITS ``path`` carries an extension named ``name``."""
    try:
        with fits.open(path, memmap=False) as hdul:
            return any((h.name or '').upper() == name.upper() for h in hdul)
    except (FileNotFoundError, OSError):
        return False


def plot_stage2a_results(files, plot_suffix='nods', stuck_shutters=None):
    """
    Plot rectified s2d cutouts for visual inspection of a single source.
    Groups by root, combining multiple exp_groups (subpixel dither groups)
    into one plot with labeled rows.

    Issue #212: the rectified views are cached as ``S2D_*`` (calibrated) and
    ``S2D_BKGSUB_*`` (background-subtracted) HDUs on the bare canonical file,
    selected by ``plot_suffix`` ('nods' vs 'bkgsub'); previously they were
    standalone ``_s2d.fits`` / ``_s2d_bkgsub.fits`` files.
    """

    assert len(np.unique(files['source_id']))==1, "Can't plot multiple sources at the same time!"
    source_id = files['source_id'][0]
    workspace_dir = os.path.dirname(files['path'][0])

    s2d_prefix = 'S2D_BKGSUB' if plot_suffix == 'bkgsub' else 'S2D'
    sci_ext, dq_ext = f'{s2d_prefix}_SCI', f'{s2d_prefix}_DQ'

    for root in np.unique(files['root']):
        root_files = files[files['root'] == root]
        detectors = sorted(np.unique(root_files['detector']))
        has_both = 'nrs1' in detectors and 'nrs2' in detectors
        exp_groups = sorted(np.unique(root_files['exp_group']))
        multi_eg = len(exp_groups) > 1

        # Build ordered list of (label, nrs1_canon, nrs2_canon) rows, sorted by
        # exp_group then nod. Each entry is the canonical path that carries the
        # rectified view HDU (or None if it isn't cached).
        plot_rows = []
        for eg_idx, eg in enumerate(exp_groups):
            eg_files = root_files[root_files['exp_group'] == eg]
            for nod in sorted(np.unique(eg_files['nod'])):
                nod_files = eg_files[eg_files['nod'] == nod]
                nrs1_s2d = nrs2_s2d = None
                for f in nod_files:
                    cano = f['path']
                    if _has_extension(cano, sci_ext):
                        if f['detector'] == 'nrs1':
                            nrs1_s2d = cano
                        else:
                            nrs2_s2d = cano
                label = f"d{eg_idx+1}:{nod}" if multi_eg else nod
                plot_rows.append((label, nrs1_s2d, nrs2_s2d))

        Nnods = len(plot_rows)
        if Nnods == 0:
            continue

        # Look up stuck shutters for this root/source
        stuck_list = []
        shutsta = ''
        stkshtrs = 'N/A'
        if stuck_shutters:
            stuck_list = stuck_shutters.get(root, {}).get(int(source_id), [])
        if stuck_list:
            for _, n1, n2 in plot_rows:
                s2d = n1 or n2
                if s2d:
                    shutsta = fits.getheader(s2d, extname='SCI').get('SHUTSTA', '')
                    stkshtrs = fits.getheader(s2d, ext=0).get('STKSHTRS', 'N/A')
                    break

        # Shared ZScale normalization across all nods,
        # masking DQ>0 pixels and >10-sigma outliers
        data_all = []
        for _, n1, n2 in plot_rows:
            for s2d_file in [n1, n2]:
                if s2d_file:
                    d = fits.getdata(s2d_file, extname=sci_ext)
                    try:
                        dq = fits.getdata(s2d_file, extname=dq_ext)
                        good = np.isfinite(d) & (dq == 0)
                    except KeyError:
                        good = np.isfinite(d)
                    data_all.append(d[good])
        if not data_all:
            continue
        data_concat = np.concatenate(data_all)
        med = np.median(data_concat)
        mad = np.median(np.abs(data_concat - med))
        sigma = mad * 1.4826  # MAD -> Gaussian sigma
        data_concat = data_concat[np.abs(data_concat - med) < 10 * sigma]
        norm = ImageNormalize(data_concat, interval=ZScaleInterval())

        title = files_to_glob(list(root_files['name']))
        log(f'Plotting {root}_{source_id}')

        if has_both:
            # Determine width ratios from first available shapes
            nrs1_shape = nrs2_shape = None
            for _, n1, n2 in plot_rows:
                if n1 and nrs1_shape is None:
                    nrs1_shape = np.shape(fits.getdata(n1, extname=sci_ext))
                if n2 and nrs2_shape is None:
                    nrs2_shape = np.shape(fits.getdata(n2, extname=sci_ext))
                if nrs1_shape and nrs2_shape:
                    break

            nrs1_ratio = nrs1_shape[1]/(nrs1_shape[1]+nrs2_shape[1]) * 6
            nrs2_ratio = 6 - nrs1_ratio

            fig, ax = plt.subplots(Nnods, 4,
                figsize=(7*1.5, Nnods*1.5),
                width_ratios=[nrs1_ratio, 0.5, nrs2_ratio, 0.5],
                constrained_layout=True)
            if Nnods == 1:
                ax = ax.reshape(1, -1)

            fig.suptitle(title, fontname='monospace', fontsize=8)

            for i, (label, nrs1_s2d, nrs2_s2d) in enumerate(plot_rows):
                if nrs1_s2d:
                    nrs1 = fits.getdata(nrs1_s2d, extname=sci_ext)
                    ax[i,0].imshow(nrs1, norm=norm, origin='lower', aspect='auto', interpolation='nearest')
                    if stuck_list and shutsta:
                        _annotate_stuck_shutters(ax[i,0], nrs1.shape[0], shutsta, stuck_list, stkshtrs)
                    with warnings.catch_warnings():
                        warnings.simplefilter('ignore')
                        prof = np.nanmedian(nrs1, axis=1)
                    ax[i,1].step(prof, np.arange(nrs1.shape[0])-0.5, where='pre', linewidth=1, color='k')

                if nrs2_s2d:
                    nrs2 = fits.getdata(nrs2_s2d, extname=sci_ext)
                    ax[i,2].imshow(nrs2, norm=norm, origin='lower', aspect='auto', interpolation='nearest')
                    if stuck_list and shutsta:
                        _annotate_stuck_shutters(ax[i,2], nrs2.shape[0], shutsta, stuck_list, stkshtrs)
                    with warnings.catch_warnings():
                        warnings.simplefilter('ignore')
                        prof = np.nanmedian(nrs2, axis=1)
                    ax[i,3].step(prof, np.arange(nrs2.shape[0])-0.5, where='pre', linewidth=1, color='k')

                ax[i,1].tick_params(labelleft=False)
                ax[i,2].tick_params(labelleft=False)
                ax[i,3].tick_params(labelleft=False)
                ax[i,1].set_ylim(*ax[i,0].get_ylim())
                ax[i,2].set_ylim(*ax[i,0].get_ylim())
                ax[i,3].set_ylim(*ax[i,0].get_ylim())
                if i==0:
                    ax[i,0].set_title('nrs1', fontname='monospace')
                    ax[i,2].set_title('nrs2', fontname='monospace')
                ax[i,3].set_ylabel(label, fontname='monospace')
                ax[i,3].yaxis.set_label_position("right")

            for i in range(Nnods-1):
                for j in range(4):
                    ax[i,j].tick_params(labelbottom=False)

            for col in [1, 3]:
                xmins = [ax[i,col].get_xlim()[0] for i in range(Nnods)]
                xmaxs = [ax[i,col].get_xlim()[1] for i in range(Nnods)]
                for i in range(Nnods):
                    ax[i,col].set_xlim(min(xmins), max(xmaxs))

            plt.savefig(os.path.join(workspace_dir, f'{root}_{source_id}_{plot_suffix}.pdf'), dpi=300)
            plt.close()

        else:
            det = detectors[0]

            fig, ax = plt.subplots(Nnods, 2,
                figsize=(7*1.5, Nnods*1.5),
                width_ratios=[6, 1],
                constrained_layout=True)
            if Nnods == 1:
                ax = ax.reshape(1, -1)

            fig.suptitle(title, fontname='monospace', fontsize=8)

            for i, (label, nrs1_s2d, nrs2_s2d) in enumerate(plot_rows):
                s2d_file = nrs1_s2d if det == 'nrs1' else nrs2_s2d
                if s2d_file:
                    data = fits.getdata(s2d_file, extname=sci_ext)
                    ax[i,0].imshow(data, norm=norm, origin='lower', aspect='auto', interpolation='nearest')
                    if stuck_list and shutsta:
                        _annotate_stuck_shutters(ax[i,0], data.shape[0], shutsta, stuck_list, stkshtrs)
                    with warnings.catch_warnings():
                        warnings.simplefilter('ignore')
                        prof = np.nanmedian(data, axis=1)
                    ax[i,1].step(prof, np.arange(data.shape[0])-0.5, where='pre', linewidth=1, color='k')

                ax[i,1].tick_params(labelleft=False)
                ax[i,1].set_ylim(*ax[i,0].get_ylim())
                ax[i,1].set_ylabel(label, fontname='monospace')
                ax[i,1].yaxis.set_label_position("right")

            for i in range(Nnods-1):
                ax[i,0].tick_params(labelbottom=False)
                ax[i,1].tick_params(labelbottom=False)

            xmins = [ax[i,1].get_xlim()[0] for i in range(Nnods)]
            xmaxs = [ax[i,1].get_xlim()[1] for i in range(Nnods)]
            for i in range(Nnods):
                ax[i,1].set_xlim(min(xmins), max(xmaxs))

            plt.savefig(os.path.join(workspace_dir, f'{root}_{source_id}_{plot_suffix}.pdf'), dpi=300)
            plt.close()


# ---------------------------------------------------------------------------
# Background subtraction diagnostic (from stage1)
# ---------------------------------------------------------------------------

def plot_bkg_subtraction(rate_file, image_data, mask, *,
                         pictureframe_model=None, pedestal_model=None,
                         bkg2d_model=None, col_model=None, row_model=None):
    """Multi-column diagnostic showing background subtraction stages.

    Top row: each background component.  Bottom row: cumulative residual
    after subtracting each component in sequence.

    Parameters
    ----------
    rate_file : str
        Path to the rate file (used to derive the output PDF path).
    image_data : ndarray
        Raw rate image (2D).
    mask : ndarray
        Boolean slit mask (True = valid pixel).
    pictureframe_model, pedestal_model, bkg2d_model : ndarray or None
        Optional background component arrays.
    col_model, row_model : ndarray or None
        Column and row 1/f noise models.
    """
    norm = ImageNormalize(image_data[mask], interval=ZScaleInterval())

    columns = []

    # Column 0: raw + mask
    columns.append({
        'top_title': 'Raw rate file',
        'top_data': image_data,
        'top_norm': norm,
        'bottom_title': 'Slit mask (white=valid)',
        'bottom_data': mask,
        'bottom_norm': None,
        'bottom_cmap': 'gray',
        'bottom_vmin': 0,
        'bottom_vmax': 1,
    })

    bkg_cumulative = np.zeros_like(image_data)

    if pictureframe_model is not None:
        bkg_cumulative = bkg_cumulative + pictureframe_model
        columns.append({
            'top_title': 'Picture frame',
            'top_data': pictureframe_model,
            'top_norm': norm,
            'bottom_title': 'Raw - picture frame',
            'bottom_data': image_data - bkg_cumulative,
            'bottom_norm': norm,
        })

    if pedestal_model is not None:
        bkg_cumulative = bkg_cumulative + pedestal_model
        columns.append({
            'top_title': 'Pedestal quarters',
            'top_data': pedestal_model,
            'top_norm': norm,
            'bottom_title': 'Raw - picture frame - pedestal',
            'bottom_data': image_data - bkg_cumulative,
            'bottom_norm': norm,
        })

    if bkg2d_model is not None:
        bkg_cumulative = bkg_cumulative + bkg2d_model
        bottom_title = 'Raw'
        if pictureframe_model is not None:
            bottom_title += ' - picture frame'
        if pedestal_model is not None:
            bottom_title += ' - pedestal'
        bottom_title += ' - 2D'
        columns.append({
            'top_title': '2D background',
            'top_data': bkg2d_model,
            'top_norm': norm,
            'bottom_title': bottom_title,
            'bottom_data': image_data - bkg_cumulative,
            'bottom_norm': norm,
        })

    if col_model is not None:
        bkg_cumulative = bkg_cumulative + col_model
        bottom_title = 'Raw'
        if pictureframe_model is not None:
            bottom_title += ' - picture frame'
        if pedestal_model is not None:
            bottom_title += ' - pedestal'
        if bkg2d_model is not None:
            bottom_title += ' - 2D'
        bottom_title += ' - col'
        columns.append({
            'top_title': 'Column 1/f',
            'top_data': np.zeros_like(image_data) + col_model,
            'top_norm': norm,
            'bottom_title': bottom_title,
            'bottom_data': image_data - bkg_cumulative,
            'bottom_norm': norm,
        })

    if row_model is not None:
        bkg_cumulative = bkg_cumulative + row_model
        bottom_title = 'Raw'
        if pictureframe_model is not None:
            bottom_title += ' - picture frame'
        if pedestal_model is not None:
            bottom_title += ' - pedestal'
        if bkg2d_model is not None:
            bottom_title += ' - 2D'
        if col_model is not None:
            bottom_title += ' - col'
        bottom_title += ' - row'
        columns.append({
            'top_title': 'Row 1/f',
            'top_data': np.zeros_like(image_data) + row_model,
            'top_norm': norm,
            'bottom_title': bottom_title,
            'bottom_data': image_data - bkg_cumulative,
            'bottom_norm': norm,
        })

    n_cols = len(columns)
    fig, ax = plt.subplots(2, n_cols, figsize=(4 * n_cols, 8),
                           sharex=True, sharey=True)
    if n_cols == 1:
        ax = ax.reshape(2, 1)

    for i, col in enumerate(columns):
        ax[0, i].imshow(col['top_data'], norm=col['top_norm'])
        ax[0, i].set_title(col['top_title'])

        if col.get('bottom_cmap') is not None:
            ax[1, i].imshow(col['bottom_data'],
                            cmap=col['bottom_cmap'],
                            vmin=col.get('bottom_vmin'),
                            vmax=col.get('bottom_vmax'))
        else:
            ax[1, i].imshow(col['bottom_data'],
                            norm=col.get('bottom_norm', norm))
        ax[1, i].set_title(col['bottom_title'])

    plt.tight_layout()
    plot_file = rate_file.replace('_rate.fits', '_bkg.pdf')
    log(f'Saving to {plot_file}')
    plt.savefig(plot_file, dpi=_STYLE['dpi'])
    plt.close()


# ---------------------------------------------------------------------------
# Extraction profile comparison (from stage3)
# ---------------------------------------------------------------------------

def plot_extraction_profiles(out_path, collapsed, profiles, x1d_start, x1d_stop, cen):
    """4-panel plot comparing extraction profiles against the collapsed spatial profile.

    Parameters
    ----------
    out_path : str
        Output PDF path.
    collapsed : ndarray
        1D collapsed spatial profile (median across wavelength).
    profiles : dict
        ``{label: profile_array}`` for each extraction method.
    x1d_start, x1d_stop : float
        Extraction aperture bounds (pixels).
    cen : float
        Extraction centre pixel.
    """
    n = len(profiles)
    fig, axes = plt.subplots(1, n, figsize=(2.5 * n, 2))
    if n == 1:
        axes = [axes]
    for ax, (label, prof) in zip(axes, profiles.items()):
        ax.stairs(collapsed / np.nanmax(collapsed),
                  np.arange(len(collapsed) + 1), color='k', zorder=1000)
        ax.set_ylim(*ax.get_ylim())
        ax.stairs(prof / np.nanmax(prof),
                  np.arange(len(collapsed) + 1), color='tab:red')
        ax.stairs(prof / np.nanmax(prof),
                  np.arange(len(collapsed) + 1), color='tab:red',
                  fill=True, alpha=0.2)
        ax.axhline(0, color='0.3', linewidth=0.5, linestyle='--')
        ax.axvline(x1d_start, linewidth=0.5, color='b', linestyle=':')
        ax.axvline(x1d_stop, linewidth=0.5, color='b', linestyle=':')
        ax.axvline(cen, linewidth=0.5, color='b', linestyle=':')
        ax.set_title(label)

    plt.savefig(out_path, dpi=_STYLE['dpi'])
    plt.close()


# ---------------------------------------------------------------------------
# Spectrum QA plot (from stage3)
# ---------------------------------------------------------------------------

def plot_spectrum_qa(out_path, wave, fnu, fnu_err, flam, flam_err,
                     sci_2d, err_2d, profile_ypos, profile_opt, cen,
                     product_name, subtitle=None):
    """3-row diagnostic: 2D S/N image, f_nu spectrum, f_lambda spectrum.

    Parameters
    ----------
    out_path : str
        Output PDF path.
    wave : ndarray
        Wavelength array (microns).
    fnu, fnu_err : ndarray
        Flux density and error in micro-Jansky.
    flam, flam_err : ndarray
        Flux density and error in erg/s/cm2/Angstrom.
    sci_2d, err_2d : ndarray
        2D science and error arrays from the s2d file.
    profile_ypos : ndarray
        Spatial pixel positions for the extraction profile.
    profile_opt : ndarray
        Optimal extraction profile.
    cen : float
        Extraction centre pixel.
    product_name : str
        Product name for the suptitle.
    subtitle : str, optional
        Extra text appended to suptitle (e.g. ``"(1D combine)"``).
    """
    from astropy.stats import sigma_clipped_stats
    from astropy.utils.exceptions import AstropyWarning

    fig = plt.figure(figsize=(8, 6), constrained_layout=True, dpi=_STYLE['dpi'])
    gs = gridspec.GridSpec(nrows=3, ncols=2, width_ratios=[9, 1],
                           height_ratios=[1, 2.5, 2.5], figure=fig)

    ax_2d = fig.add_subplot(gs[0, 0])
    ax_1d_fnu = fig.add_subplot(gs[1, 0])
    ax_1d_flam = fig.add_subplot(gs[2, 0])
    ax_prof = fig.add_subplot(gs[0, 1])

    # 2D S/N
    nsci = sci_2d / err_2d
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=AstropyWarning)
        std = sigma_clipped_stats(nsci, sigma=3)[2]
    snr_2d = nsci / std

    vmin, vmax = -3, 8
    cmap = plt.colormaps['viridis']
    cmap.set_bad('0.8')

    ax_2d.pcolormesh(wave, profile_ypos - cen, snr_2d,
                     vmin=vmin, vmax=vmax, cmap=cmap, rasterized=True)
    ax_2d.set_ylabel('$y$ [pix]')
    ax_2d.set_ylim(-10, 10)
    ax_2d.minorticks_on()
    ax_2d.tick_params(direction='in', which='both', axis='y')

    # f_nu
    ax_1d_fnu.step(wave, fnu, where='mid', color='k', linewidth=1)
    ax_1d_fnu.fill_between(wave, fnu - fnu_err, fnu + fnu_err,
                           alpha=0.15, facecolor='k', edgecolor='none', step='mid')
    ax_1d_fnu.set_ylabel(r'$f_{\nu}$ [$\mu$Jy]')

    # f_lambda
    ax_1d_flam.step(wave, flam, where='mid', color='k', linewidth=1)
    ax_1d_flam.fill_between(wave, flam - flam_err, flam + flam_err,
                            alpha=0.15, facecolor='k', edgecolor='none', step='mid')
    ax_1d_flam.set_ylabel(r'$f_{\lambda}$ [erg s$^{-1}$ cm$^{-2}$ Å$^{-1}$]')
    ax_1d_flam.set_xlabel(r'Observed Wavelength [$\mu$m]')

    _style_axes(ax_1d_fnu, ax_1d_flam)

    # Spatial profile
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', category=RuntimeWarning)
        p = np.nanmedian(sci_2d, axis=1)
        p /= np.nanmax(p[profile_opt != 0])
    ax_prof.step(p, profile_ypos - cen, where='post', color='k')
    ax_prof.fill_betweenx(profile_ypos - cen, np.zeros_like(profile_ypos),
                          profile_opt / np.nanmax(profile_opt),
                          facecolor='r', alpha=0.3, edgecolor='none', step='pre')
    ax_prof.axvline(0, color='k', linewidth=1, zorder=-1000, alpha=0.2)
    ax_prof.minorticks_on()
    ax_prof.set_xlim(-0.3, 1.2)
    ax_prof.set_ylim(-10, 10)
    ax_prof.tick_params(labelbottom=False, bottom=False, labelleft=False,
                        direction='in', which='both')

    # Axis limits
    xmin, xmax = wave.min(), wave.max()
    ax_2d.set_xlim(xmin, xmax)
    ax_1d_fnu.set_xlim(xmin, xmax)
    ax_1d_flam.set_xlim(xmin, xmax)

    with warnings.catch_warnings():
        warnings.simplefilter('ignore', category=RuntimeWarning)
        ymax = np.nanpercentile(fnu + fnu_err, 97) * 1.2
        if np.isfinite(ymax):
            ax_1d_fnu.set_ylim(-0.1 * ymax, ymax)
        ymax = np.nanpercentile(flam + flam_err, 97) * 1.2
        if np.isfinite(ymax):
            ax_1d_flam.set_ylim(-0.1 * ymax, ymax)

    title = product_name + '_spec'
    if subtitle:
        title += f' {subtitle}'
    fig.suptitle(title, fontname=_STYLE['fontname'],
                 fontsize=_STYLE['suptitle_fontsize'])

    plt.savefig(out_path)
    plt.close()


# ---------------------------------------------------------------------------
# Stuck shutter diagnostic (from stuck_shutters)
# ---------------------------------------------------------------------------

def _add_shutter_overlays(ax_img, ax_prof, n_rows, n_shutters,
                          stuck_shutters_list, data, var_rnoise=None):
    """Add shutter boundary lines and stuck-shutter highlights.

    Spatial axis is inverted: region 0 (bottom) = shutter N,
    region N-1 (top) = shutter 1.
    """
    from campfire_pipeline.nirspec.stuck_shutters import _compute_shutter_regions

    regions = _compute_shutter_regions(n_shutters, n_rows)

    for k in range(1, n_shutters):
        boundary = regions[k][0] - 0.5
        ax_img.axhline(boundary, color='gray', linestyle='--',
                       linewidth=0.5, alpha=0.7)
        ax_prof.axhline(boundary, color='gray', linestyle='--',
                        linewidth=0.5, alpha=0.7)

    for s in stuck_shutters_list:
        k = n_shutters - s
        row_start, row_end = regions[k]
        y_lo = row_start - 0.5
        y_hi = row_end - 0.5
        ax_img.axhspan(y_lo, y_hi, color='red', alpha=0.15)
        ax_prof.axhspan(y_lo, y_hi, color='red', alpha=0.15)
        y_mid = (y_lo + y_hi) / 2
        ax_prof.text(0.95, y_mid, f'STUCK (s{s})',
                     transform=ax_prof.get_yaxis_transform(),
                     ha='right', va='center', fontsize=5, color='red',
                     fontweight='bold')

    if var_rnoise is not None:
        good_mask = (np.isfinite(data) & np.isfinite(var_rnoise)
                     & (var_rnoise > 0))
        for k, (row_start, row_end) in enumerate(regions):
            region_data = data[row_start:row_end, :]
            region_var = var_rnoise[row_start:row_end, :]
            region_good = good_mask[row_start:row_end, :]
            d = region_data[region_good]
            rn_sigma = np.sqrt(region_var[region_good])
            if len(d) > 0:
                low_frac = np.sum(d < 2 * rn_sigma) / len(d)
            else:
                low_frac = 1.0
            shutter_ordinal = n_shutters - k

            y_mid = (row_start + row_end) / 2 - 0.5
            ax_img.text(0.02, y_mid,
                        f's{shutter_ordinal} lf={low_frac:.2f}',
                        transform=ax_img.get_yaxis_transform(),
                        fontsize=4, color='white', va='center',
                        fontweight='bold',
                        bbox=dict(boxstyle='round,pad=0.2',
                                  facecolor='black', alpha=0.5))


def plot_stuck_shutter_diagnostics(files, source_id, root, workspace_dir,
                                   n_shutters, stuck_shutters_list, stage_config):
    """Generate a diagnostic QA plot for stuck shutter detection.

    Layout mirrors the nods.pdf plots with shutter boundaries and
    stuck shutter highlights overlaid.

    Parameters
    ----------
    files : Table
        File table for this source (from discover_files + group_files).
    source_id : int
    root : str
    workspace_dir : str
        Output directory (plots go into ``{workspace_dir}/stuck_shutters/``).
    n_shutters : int
    stuck_shutters_list : list of int
        1-indexed shutter numbers flagged as stuck.
    stage_config : dict
        For retrieving threshold values to display.
    """
    root_files = files[(files['root'] == root) & (files['source_id'] == source_id)]
    detectors = sorted(np.unique(root_files['detector']))
    has_both = 'nrs1' in detectors and 'nrs2' in detectors
    exp_groups = sorted(np.unique(root_files['exp_group']))
    multi_eg = len(exp_groups) > 1

    # Un-bkgsub rectified view, cached as S2D_* HDUs on the canonical (issue #212).
    sci_ext, dq_ext, vrn_ext = 'S2D_SCI', 'S2D_DQ', 'S2D_VAR_RNOISE'

    plot_rows = []
    for eg_idx, eg in enumerate(exp_groups):
        eg_files = root_files[root_files['exp_group'] == eg]
        for nod in sorted(np.unique(eg_files['nod'])):
            nod_files = eg_files[eg_files['nod'] == nod]
            nrs1_s2d = nrs2_s2d = None
            for f in nod_files:
                cano = f['path']
                if _has_extension(cano, sci_ext):
                    if f['detector'] == 'nrs1':
                        nrs1_s2d = cano
                    else:
                        nrs2_s2d = cano
            label = f"d{eg_idx+1}:{nod}" if multi_eg else nod
            plot_rows.append((label, nrs1_s2d, nrs2_s2d))

    n_nods = len(plot_rows)
    if n_nods == 0:
        return

    # Shared ZScale normalization
    data_arrays = []
    mask_arrays = []
    for _, n1, n2 in plot_rows:
        for s2d_file in [n1, n2]:
            if s2d_file:
                d = fits.getdata(s2d_file, extname=sci_ext)
                try:
                    dq = fits.getdata(s2d_file, extname=dq_ext)
                    good = np.isfinite(d) & (dq == 0)
                except KeyError:
                    good = np.isfinite(d)
                data_arrays.append(d)
                mask_arrays.append(good)
    norm = _zscale_norm(data_arrays, mask_arrays)
    if norm is None:
        return

    grating = root_files['grating'][0].upper() if len(root_files) > 0 else 'PRISM'
    if grating == 'PRISM':
        low_frac_thresh = stage_config.get('stuck_shutter_low_frac_threshold', 0.5)
    else:
        low_frac_thresh = stage_config.get(
            'stuck_shutter_low_frac_threshold_grating', 0.7)
    stuck_str = ', '.join(str(s) for s in stuck_shutters_list)
    title = (f'{root} | {source_id} | {grating} | Stuck shutters: [{stuck_str}]\n'
             f'low_frac > {low_frac_thresh}')

    out_dir = os.path.join(workspace_dir, 'stuck_shutters')
    os.makedirs(out_dir, exist_ok=True)

    if has_both:
        nrs1_shape = nrs2_shape = None
        for _, n1, n2 in plot_rows:
            if n1 and nrs1_shape is None:
                nrs1_shape = np.shape(fits.getdata(n1, extname=sci_ext))
            if n2 and nrs2_shape is None:
                nrs2_shape = np.shape(fits.getdata(n2, extname=sci_ext))
            if nrs1_shape and nrs2_shape:
                break

        nrs1_ratio = nrs1_shape[1] / (nrs1_shape[1] + nrs2_shape[1]) * 6
        nrs2_ratio = 6 - nrs1_ratio

        fig, ax = plt.subplots(n_nods, 4,
            figsize=(7 * 1.5, n_nods * 1.5),
            width_ratios=[nrs1_ratio, 0.5, nrs2_ratio, 0.5],
            constrained_layout=True)
        if n_nods == 1:
            ax = ax.reshape(1, -1)

        fig.suptitle(title, fontname=_STYLE['fontname'],
                     fontsize=_STYLE['suptitle_fontsize'] - 1)

        for i, (label, nrs1_s2d, nrs2_s2d) in enumerate(plot_rows):
            if nrs1_s2d:
                nrs1 = fits.getdata(nrs1_s2d, extname=sci_ext)
                try:
                    nrs1_vrn = fits.getdata(nrs1_s2d, extname=vrn_ext)
                except KeyError:
                    nrs1_vrn = None
                ax[i, 0].imshow(nrs1, norm=norm, origin='lower', aspect='auto',
                                interpolation='nearest')
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore')
                    prof = np.nanmedian(nrs1, axis=1)
                ax[i, 1].step(prof, np.arange(nrs1.shape[0]) - 0.5, where='pre',
                              linewidth=1, color='k')
                _add_shutter_overlays(ax[i, 0], ax[i, 1], nrs1.shape[0],
                                      n_shutters, stuck_shutters_list, nrs1,
                                      var_rnoise=nrs1_vrn)

            if nrs2_s2d:
                nrs2 = fits.getdata(nrs2_s2d, extname=sci_ext)
                try:
                    nrs2_vrn = fits.getdata(nrs2_s2d, extname=vrn_ext)
                except KeyError:
                    nrs2_vrn = None
                ax[i, 2].imshow(nrs2, norm=norm, origin='lower', aspect='auto',
                                interpolation='nearest')
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore')
                    prof = np.nanmedian(nrs2, axis=1)
                ax[i, 3].step(prof, np.arange(nrs2.shape[0]) - 0.5, where='pre',
                              linewidth=1, color='k')
                _add_shutter_overlays(ax[i, 2], ax[i, 3], nrs2.shape[0],
                                      n_shutters, stuck_shutters_list, nrs2,
                                      var_rnoise=nrs2_vrn)

            ax[i, 1].tick_params(labelleft=False)
            ax[i, 2].tick_params(labelleft=False)
            ax[i, 3].tick_params(labelleft=False)
            ax[i, 1].set_ylim(*ax[i, 0].get_ylim())
            ax[i, 2].set_ylim(*ax[i, 0].get_ylim())
            ax[i, 3].set_ylim(*ax[i, 0].get_ylim())
            if i == 0:
                ax[i, 0].set_title('nrs1', fontname=_STYLE['fontname'])
                ax[i, 2].set_title('nrs2', fontname=_STYLE['fontname'])
            ax[i, 3].set_ylabel(label, fontname=_STYLE['fontname'])
            ax[i, 3].yaxis.set_label_position("right")

        for i in range(n_nods - 1):
            for j in range(4):
                ax[i, j].tick_params(labelbottom=False)

        for col in [1, 3]:
            xmins = [ax[i, col].get_xlim()[0] for i in range(n_nods)]
            xmaxs = [ax[i, col].get_xlim()[1] for i in range(n_nods)]
            for i in range(n_nods):
                ax[i, col].set_xlim(min(xmins), max(xmaxs))

    else:
        det = detectors[0]

        fig, ax = plt.subplots(n_nods, 2,
            figsize=(7 * 1.5, n_nods * 1.5),
            width_ratios=[6, 1],
            constrained_layout=True)
        if n_nods == 1:
            ax = ax.reshape(1, -1)

        fig.suptitle(title, fontname=_STYLE['fontname'],
                     fontsize=_STYLE['suptitle_fontsize'] - 1)

        for i, (label, nrs1_s2d, nrs2_s2d) in enumerate(plot_rows):
            s2d_file = nrs1_s2d if det == 'nrs1' else nrs2_s2d
            if s2d_file:
                data = fits.getdata(s2d_file, extname=sci_ext)
                try:
                    vrn = fits.getdata(s2d_file, extname=vrn_ext)
                except KeyError:
                    vrn = None
                ax[i, 0].imshow(data, norm=norm, origin='lower', aspect='auto',
                                interpolation='nearest')
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore')
                    prof = np.nanmedian(data, axis=1)
                ax[i, 1].step(prof, np.arange(data.shape[0]) - 0.5, where='pre',
                              linewidth=1, color='k')
                _add_shutter_overlays(ax[i, 0], ax[i, 1], data.shape[0],
                                      n_shutters, stuck_shutters_list, data,
                                      var_rnoise=vrn)

            ax[i, 1].tick_params(labelleft=False)
            ax[i, 1].set_ylim(*ax[i, 0].get_ylim())
            ax[i, 1].set_ylabel(label, fontname=_STYLE['fontname'])
            ax[i, 1].yaxis.set_label_position("right")

        for i in range(n_nods - 1):
            ax[i, 0].tick_params(labelbottom=False)
            ax[i, 1].tick_params(labelbottom=False)

        xmins = [ax[i, 1].get_xlim()[0] for i in range(n_nods)]
        xmaxs = [ax[i, 1].get_xlim()[1] for i in range(n_nods)]
        for i in range(n_nods):
            ax[i, 1].set_xlim(min(xmins), max(xmaxs))

    out_path = os.path.join(out_dir, f'{root}_{source_id}_stuck_diagnostic.pdf')
    plt.savefig(out_path, dpi=_STYLE['dpi'])
    plt.close()
    log(f'Saved stuck shutter diagnostic plot: {out_path}')


# ---------------------------------------------------------------------------
# Emission-line fit QA (cfpipe nirspec linefit)
# ---------------------------------------------------------------------------

def plot_linefit_results(lines_file, spec_file=None, output_file=None):
    """QA plot for a ``_lines.fits`` product: one panel per fitted complex.

    Each panel shows the observed f_λ with errors, the fitted model
    (continuum + lines) and the continuum alone, with the measured lines
    labelled by name and S/N. The title carries the redshift used, its source
    and quality, and the global kinematics.
    """
    from campfire_pipeline.nirspec.linefit import C_KMS
    from campfire_pipeline.nirspec.linefit_stage import read_lines_file

    if spec_file is None:
        spec_file = lines_file.replace('_lines.fits', '_spec.fits')
    if output_file is None:
        output_file = lines_file.replace('_lines.fits', '_lines.pdf')

    prod = read_lines_file(lines_file)
    hdr = prod['header']
    lines = prod['lines']
    cxs = prod['complexes']

    from astropy import table
    tab = table.Table.read(spec_file, hdu=1)
    wav = np.asarray(tab['wave'], dtype='float64')
    flam = np.asarray(tab['flam'], dtype='float64')
    flam_err = np.asarray(tab['flam_err'], dtype='float64')
    model = prod['model']['model']
    cont = prod['model']['cont']

    n = max(len(cxs), 1)
    ncol = min(3, n)
    nrow = int(np.ceil(n / ncol))
    fig, axes = plt.subplots(nrow, ncol, figsize=(5.2 * ncol, 3.4 * nrow), squeeze=False)
    axes = axes.ravel()

    z = hdr.get('ZUSED', np.nan)
    for ax, cx in zip(axes, cxs):
        lo, hi = cx['lo_idx'], cx['hi_idx']
        sl = slice(lo, hi)
        w = wav[sl]
        ax.errorbar(w, flam[sl], yerr=flam_err[sl], fmt='.', color='0.3', ms=3, lw=0.6, alpha=0.7)
        ax.step(w, flam[sl], where='mid', color='0.3', lw=0.7, alpha=0.6)
        ax.plot(w, model[sl], color='C3', lw=1.2, label='model')
        ax.plot(w, cont[sl], color='C0', lw=0.9, ls='--', label='continuum')
        ymax = np.nanmax(model[sl]) if np.any(np.isfinite(model[sl])) else np.nanmax(flam[sl])
        for name in cx['lines']:
            rec = lines.get(name)
            if rec is None:
                continue
            x = rec['wave_obs']
            snr = rec.get('snr')
            txt = name if (snr is None or not np.isfinite(snr)) else f"{name}\n{snr:.1f}σ"
            color = 'C2' if (snr is not None and np.isfinite(snr) and snr >= 3) else '0.6'
            ax.axvline(x, color=color, lw=0.6, alpha=0.5)
            ax.text(x, ymax, txt, rotation=90, fontsize=6, va='top', ha='right', color=color)
        tag = ' [anchor]' if cx['anchor'] else ''
        tag += ' [broad]' if cx['broad'] else ''
        ax.set_title(f"complex {cx['index']}  χ²/dof={cx['chi2']:.0f}/{cx['dof']}{tag}", fontsize=8)
        ax.set_xlabel('λ [µm]', fontsize=8)
        ax.set_ylabel('f_λ [erg/s/cm²/Å]', fontsize=8)
        ax.tick_params(labelsize=7)
    for ax in axes[len(cxs):]:
        ax.set_visible(False)
    if cxs:
        axes[0].legend(fontsize=7, loc='upper left')

    base = os.path.basename(lines_file).replace('_lines.fits', '')
    kin = ''
    if 'DVGLOB' in hdr:
        kin = f"  dv={hdr['DVGLOB']:.0f} km/s  σ_v={hdr.get('SIGGLOB', np.nan):.0f} km/s ({hdr.get('KINSRC')})"
    fig.suptitle(f"{base}   z={z:.4f} ({hdr.get('ZSRC')}, q={hdr.get('ZQUAL')})"
                 f"  {hdr.get('NDETECT')}/{hdr.get('NLINES')} lines ≥3σ{kin}", fontsize=9)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    fig.savefig(output_file)
    plt.close(fig)
    return output_file


# ---------------------------------------------------------------------------
# IFU
# ---------------------------------------------------------------------------

def _ifu_title(fig, title, subtitle=None):
    fig.suptitle(title + (f"\n{subtitle}" if subtitle else ''),
                 fontsize=_STYLE['suptitle_fontsize'], fontname=_STYLE['fontname'])


def _asinh_image(ax, img, scale=None, cmap='gray_r', **kw):
    """Show *img* with an asinh stretch about its clipped rms."""
    finite = np.isfinite(img)
    if scale is None:
        v = img[finite]
        scale = 1.4826 * np.median(np.abs(v - np.median(v))) if v.size else 1.0
        scale = scale or 1.0
    shown = np.arcsinh(np.where(finite, img, np.nan) / (3 * scale))
    lo, hi = (np.nanpercentile(shown, [1, 99.8]) if finite.any() else (0, 1))
    return ax.imshow(shown, origin='lower', cmap=cmap, vmin=lo, vmax=hi,
                     interpolation='nearest', **kw)


def _aperture_outline(ax, wcs, target, default_radius, **kw):
    """Draw a target's aperture (an ellipse on the sky) on an image axis."""
    from campfire_pipeline.nirspec.ifu.extract import aperture
    a, b, pa = aperture(target, default_radius)
    t = np.linspace(0, 2 * np.pi, 120)
    th = np.radians(pa)
    along, across = a * np.cos(t), b * np.sin(t)
    east = along * np.sin(th) + across * np.cos(th)
    north = along * np.cos(th) - across * np.sin(th)
    ra = target['ra'] + east / 3600 / np.cos(np.radians(target['dec']))
    dec = target['dec'] + north / 3600
    x, y = wcs.all_world2pix(ra, dec, 0)
    ax.plot(x, y, **kw)
    cx, cy = wcs.all_world2pix(target['ra'], target['dec'], 0)
    ax.text(float(cx), float(cy) + 1.2 * b / (abs(wcs.proj_plane_pixel_scales()[1].value) * 3600),
            str(target['id']), color=kw.get('color', 'C1'), fontsize=6, ha='center')


def plot_ifu_source_mask(mask_file, out_path, targets=(), title=None):
    """Source mask QA: detection image, mask and footprint; the quick IFU
    image the registration used, with the mask; the WCS correction."""
    from astropy.wcs import WCS

    with fits.open(mask_file) as h:
        mask, det, foot = h['MASK'].data, h['DETECT'].data, h['FOOTPRINT'].data
        white, hdr = h['WHITE'].data, h[0].header
        wcs, wwcs = WCS(h['MASK'].header), WCS(h['WHITE'].header)
    fig, axes = plt.subplots(1, 3, figsize=(10, 3.6))
    if np.isfinite(det).any():
        _asinh_image(axes[0], det, scale=1.0)
        axes[0].set_title('detection image (sigma)', fontsize=7)
    else:
        axes[0].set_title('no imaging', fontsize=7)
    for ax in axes[:1]:
        ax.contour(mask, [0.5], colors='C3', linewidths=0.6)
        ax.contour(foot, [0.5], colors='C0', linewidths=0.6)
    for t in targets:
        _aperture_outline(axes[0], wcs, t, 0.25, color='C1', lw=0.6)
    # the quick IFU image is in the frames' WCS before this correction:
    # put the mask on it there
    ny, nx = white.shape
    yy, xx = np.mgrid[:ny, :nx]
    ra, dec = wwcs.all_pix2world(xx, yy, 0)
    east, north = hdr.get('CFSHFTX', 0.0), hdr.get('CFSHFTY', 0.0)
    mx, my = wcs.all_world2pix(ra - east / 3600 / np.cos(np.radians(dec)), dec - north / 3600, 0)
    on = np.zeros(white.shape, bool)
    ok = (mx >= 0) & (mx < mask.shape[1] - 0.5) & (my >= 0) & (my < mask.shape[0] - 0.5)
    on[ok] = mask[np.rint(my[ok]).astype(int), np.rint(mx[ok]).astype(int)] > 0
    _asinh_image(axes[1], white)
    axes[1].contour(on, [0.5], colors='C3', linewidths=0.6)
    axes[1].set_title('quick IFU image, mask (frames before correction)', fontsize=7)
    axes[2].axis('off')
    lines = [f"mask from: {hdr.get('CFMSKSRC', '?')} {hdr.get('CFMSKFLT', '')}",
             f"masked: {hdr.get('CFMSKFRC', np.nan):.1%} of the footprint",
             f"IFU WCS offset from imaging: {east:+.3f}\" E {north:+.3f}\" N"
             + (' (set by hand)' if hdr.get('CFSHFTMN') else '')]
    if not hdr.get('CFSHFTMN'):
        lines.append(f"correlation: {hdr.get('CFSHFTC0', np.nan):.2f} -> "
                     f"{hdr.get('CFSHFTC1', np.nan):.2f}")
    lines += [f"WCS correction now carried: {hdr.get('CFWCSDX', 0.0):+.3f}\" E "
              f"{hdr.get('CFWCSDY', 0.0):+.3f}\" N",
              '', 'red: mask   blue: footprint   orange: target apertures']
    axes[2].text(0, 0.95, '\n'.join(lines), va='top', fontsize=6.5, fontname=_STYLE['fontname'],
                 transform=axes[2].transAxes)
    for ax in axes[:2]:
        ax.set_xticks([]); ax.set_yticks([])
    _ifu_title(fig, title or os.path.basename(mask_file))
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def plot_ifu_slice_pattern(patterns, rms, out_path, fine=8, title=None):
    """The fixed per-slice background pattern of each disperser and
    detector (slice x column bin, SCI units) and each exposure's block
    offset rms.

    *patterns* is ``{label: {slice: values}}``, *rms* ``{label: [rms per
    exposure]}``.
    """
    labels = list(patterns)
    if not labels:
        return
    fig, axes = plt.subplots(len(labels), 2, figsize=(10, 2.4 * len(labels) + 0.6),
                             gridspec_kw=dict(width_ratios=[4, 1]), squeeze=False)
    for (ax, axr), label in zip(axes, labels):
        pat = patterns[label]
        n = max((len(v) for v in pat.values()), default=0)
        img = np.full((30, n), np.nan)
        for k, v in pat.items():
            if 0 <= k < 30:
                img[k, :len(v)] = v
        v = np.nanpercentile(np.abs(img), 98) if np.isfinite(img).any() else 1
        im = ax.imshow(img, origin='lower', aspect='auto', cmap='RdBu_r', vmin=-v, vmax=v,
                       interpolation='nearest', extent=[0, n * fine, -0.5, 29.5])
        ax.set_ylabel('slice', fontsize=7)
        ax.set_title(f"{label}: fixed pattern", fontsize=7)
        fig.colorbar(im, ax=ax, fraction=0.03, pad=0.01)
        r = rms.get(label, [])
        axr.plot(np.arange(len(r)), r, 'o', ms=3)
        axr.set_title('per-exposure offset rms', fontsize=7)
        axr.set_xlabel('exposure', fontsize=7)
        _style_axes(axr)
    axes[-1][0].set_xlabel('column from the slice start (bluest first)', fontsize=7)
    _ifu_title(fig, title or 'per-slice background')
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def plot_ifu_cube_qa(cube_file, out_path, targets=(), default_radius=0.25, title=None):
    """Cube QA: white-light image with the targets' apertures and the
    source mask; the background subtracted; the median of the sky spaxels
    (stripes or a gradient show here); sky scatter over ERR per channel."""
    from campfire_pipeline.nirspec.ifu.geometry import cube_celestial, cube_wave

    with fits.open(cube_file) as h:
        sci = h['SCI'].data
        bkg = h['BKG'].data if 'BKG' in h else None
        srcmask = h['SRCMASK'].data if 'SRCMASK' in h else None
        ratio = h['ERRRATIO'].data if 'ERRRATIO' in h else None
        ph = h[0].header
        wcs, wave = cube_celestial(h), cube_wave(h)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', RuntimeWarning)
        white = np.nanmedian(sci, axis=0)
        bimg = np.nanmedian(bkg, axis=0) if bkg is not None else None
    sky = (srcmask == 0) if srcmask is not None else np.isfinite(white)
    fig = plt.figure(figsize=(11, 6.5))
    gs = gridspec.GridSpec(2, 3, figure=fig, height_ratios=[1.3, 1])
    ax0 = fig.add_subplot(gs[0, 0])
    _asinh_image(ax0, white)
    if srcmask is not None:
        ax0.contour((srcmask == 1).astype(float), [0.5], colors='C3', linewidths=0.5)
    for t in targets:
        _aperture_outline(ax0, wcs, t, default_radius, color='C1', lw=0.7)
    ax0.set_title('white light (median); red: source mask', fontsize=7)
    ax1 = fig.add_subplot(gs[0, 1])
    if bimg is not None and np.isfinite(bimg).any():
        level = float(np.nanmedian(bimg))
        d = bimg - level
        v = np.nanpercentile(np.abs(d), 99) or 1
        ax1.imshow(d, origin='lower', cmap='RdBu_r', vmin=-v, vmax=v, interpolation='nearest')
        ax1.set_title(f'background (median) minus its level {level:.3g}; +-{v:.2g}', fontsize=7)
    else:
        ax1.set_title('no background subtracted', fontsize=7)
    ax2 = fig.add_subplot(gs[0, 2])
    s = np.where(sky, white, np.nan)
    good = s[np.isfinite(s)]
    v = 3 * 1.4826 * np.median(np.abs(good - np.median(good))) if good.size else 1
    ax2.imshow(s, origin='lower', cmap='RdBu_r', vmin=-v, vmax=v, interpolation='nearest')
    ax2.set_title('sky spaxels after subtraction (median, +-3 rms)', fontsize=7)
    for ax in (ax0, ax1, ax2):
        ax.set_xticks([]); ax.set_yticks([])
    ax3 = fig.add_subplot(gs[1, :])
    if ratio is not None:
        ax3.plot(wave, ratio, lw=0.6, color='k')
        ax3.axhline(1, color='C0', lw=0.6)
        ax3.set_ylim(0, max(2.5, float(np.nanpercentile(ratio, 99)) if np.isfinite(ratio).any() else 2.5))
    ax3.set_xlabel('wavelength [um]', fontsize=7)
    ax3.set_ylabel('sky scatter / ERR', fontsize=7)
    _style_axes(ax3)
    lines = (f"{ph.get('CFNDITH', '?')} dithers; outliers {ph.get('CFOUTFRC', np.nan):.2%} "
             f"(model comparison {'on' if ph.get('CFOUTCMP') else 'off'}); "
             f"{ph.get('CFBKGNSK', '?')} sky spaxels, background order {ph.get('CFBKGORD', '?')}; "
             f"ERR x {ph.get('CFERRSCL', 1.0):.2f}; WCS corrected by "
             f"{ph.get('CFWCSDX', 0.0):+.3f}\" E {ph.get('CFWCSDY', 0.0):+.3f}\" N")
    _ifu_title(fig, title or os.path.basename(cube_file), lines)
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def plot_ifu_spectrum_qa(spec_file, out_path, title=None):
    """Per-target QA: f_nu and f_lambda with errors, the aperture on the
    white-light image, and the coverage of each channel."""
    from campfire_pipeline.nirspec.ifu.geometry import cube_celestial

    with fits.open(spec_file) as h:
        s = h['SPEC1D'].data
        sci = h['SCI'].data
        weights = h['APERTURE'].data
        ph = h[0].header
        wcs = cube_celestial(h)
    target = dict(id=ph.get('CFTARGID', '?'), ra=ph['SRCRA'], dec=ph['SRCDEC'],
                  a=ph.get('CFAPA', 0.25), b=ph.get('CFAPB', 0.25), pa=ph.get('CFAPPA', 0.0))
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', RuntimeWarning)
        white = np.nanmedian(sci, axis=0)
    wave = s['wave']
    fig = plt.figure(figsize=(11, 6.5))
    gs = gridspec.GridSpec(3, 4, figure=fig, height_ratios=[1, 1, 0.45])
    ax_img = fig.add_subplot(gs[0:2, 0])
    _asinh_image(ax_img, white)
    _aperture_outline(ax_img, wcs, target, 0.25, color='C1', lw=0.8)
    ax_img.contour(weights, [0.5], colors='C1', linewidths=0.4, linestyles=':')
    ax_img.set_xticks([]); ax_img.set_yticks([])
    ax_img.set_title('white light, aperture', fontsize=7)
    ax_fnu = fig.add_subplot(gs[0, 1:])
    ax_flam = fig.add_subplot(gs[1, 1:], sharex=ax_fnu)
    ax_cov = fig.add_subplot(gs[2, 1:], sharex=ax_fnu)
    # f_nu is scaled to the continuum (lines may be clipped), f_lambda to
    # everything
    for ax, y, e, lab, top in ((ax_fnu, s['fnu'], s['fnu_err'], 'f_nu [uJy] (continuum)', 90),
                               (ax_flam, s['flam'], s['flam_err'], 'f_lambda [erg/s/cm2/A]', 99.9)):
        ax.fill_between(wave, y - e, y + e, step='mid', color='C0', alpha=0.3, lw=0)
        ax.step(wave, y, where='mid', color='k', lw=0.5)
        ax.set_ylabel(lab, fontsize=7)
        good = np.isfinite(y)
        if good.any():
            lo, hi = np.nanpercentile(y[good], [0.5, top])
            hi = hi * (2.0 if top < 99 else 1.05)
            pad = 0.1 * (hi - lo)
            ax.set_ylim(min(lo, 0) - pad, hi + pad)
        _style_axes(ax)
    ax_cov.plot(wave, s['coverage'], color='k', lw=0.6)
    ax_cov.set_ylim(0, 1.05)
    ax_cov.set_ylabel('coverage', fontsize=7)
    ax_cov.set_xlabel('wavelength [um]', fontsize=7)
    _style_axes(ax_cov)
    sub = (f"target {target['id']} at {target['ra']:.6f} {target['dec']:+.6f}; aperture "
           f"a={target['a']:.2f}\" b={target['b']:.2f}\" pa={target['pa']:.0f}; "
           f"{ph.get('EFFEXPTM', np.nan):.0f} s; "
           f"{'point-source' if ph.get('CFAPCORR') else 'no'} aperture correction")
    _ifu_title(fig, title or os.path.basename(spec_file), sub)
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)
