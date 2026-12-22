"""The final file of an IFU target: ``{obs}_{grating}_{filter}_{id}_spec.fits``.

An IFU spectrum file is the target's 1D spectrum and the cube it came from:
a feature in the spectrum is checked in the cube, so they travel together.
With several targets in one observation each file carries its own copy of
the cube.

It shares the MSA spectrum file's name, primary header and ``SPEC1D``
(columns and units), so zfit, linefit and the summary read either. The rest
is the cube, not a 2D slit spectrum. Readers tell the two apart by
``EXP_TYPE = 'NRS_IFU'`` in the primary header, or by ``SCI`` being 3D.

====  ===========  ==========================================================
 0    PRIMARY      the cube's primary header; the target (``CFTARGID``,
                   ``SRCRA``/``SRCDEC``), its aperture (``CFAP*``) and
                   the slices' position angle (``CFSLCPA``)
 1    SPEC1D       wave (um), fnu, fnu_err (uJy), flam, flam_err
                   (erg/s/cm2/A), coverage (``extract.py``); apcorr, the
                   point-source aperture correction (``apcorr.py``). The
                   fluxes and errors include it if ``CFAPCORR`` is true (a
                   target with ``point_source = true``); if not, multiply
                   by it for a point source
 2    SCI          the cube (nwave, ny, nx), MJy/sr, background-subtracted,
                   with its 3D WCS
 3    ERR          its error
 4    DQ
 5    WMAP         cube_build's weight map
 6    BKG          the background subtracted from SCI
 7    SRCMASK      the source mask on the spaxels (1 = source, 255 = outside
                   the footprint)
 8    APERTURE     the aperture's weights on the spaxels
 9    P2D_SCI      the cube along a pseudo-slit through the target, along
                   the slices and as wide as the aperture: (npos, nwave),
                   uJy per position bin; wavelengths are SPEC1D's
 10   P2D_ERR      its error
 11   P2D_PROF     per position bin: ``pos`` along the slit (arcsec, 0 at
                   the target, positive toward ``CFP2DPA``) and the area of
                   the aperture in the bin (spaxels)
 12   ERRRATIO     per channel, sky scatter over ERR before any rescaling
 13   EXPOSURES    one row per exposure and detector
 14   WCS-TABLE    the wavelength of each channel, which the prism's
                   SCI header refers to (``CTYPE3 = 'WAVE-TAB'``)
====  ===========  ==========================================================

The pseudo-slit is a 2D spectrum of the cube for a quick look, made like the
aperture spectrum (``extract.pseudo_slit_spectrum``); it is absent from a
file whose cube has no ``CFSLCPA``.

``SPEC1D`` stays at index 1, where zfit and the client read it. Other HDUs
are found by name. The cube and the pseudo-slit are never corrected.
"""

import os

import numpy as np
from astropy.io import fits
from astropy.table import Table
from astropy.wcs import WCS

from campfire_pipeline.nirspec.ifu import apcorr, extract
from campfire_pipeline.nirspec.ifu.geometry import cube_celestial, cube_wave

CUBE_HDUS = ('SCI', 'ERR', 'DQ', 'WMAP', 'BKG', 'SRCMASK')


def spectrum_path(cube_file, target_id):
    """``<obs>_<grating>_<filter>_<id>_spec.fits`` beside ``..._s3d.fits``."""
    return cube_file.replace('_s3d.fits', f'_{int(target_id)}_spec.fits')


def exposures_table(hdrtab, ra, dec):
    """EXPOSURES rows, one per exposure and detector, in the MSA columns
    that apply to an IFU exposure."""
    n = len(hdrtab)
    col = lambda name, fill: (np.asarray(hdrtab[name]) if name in hdrtab.columns.names
                              else np.full(n, fill))
    return Table({
        'filename': [str(f).replace('_cal.fits', '') for f in col('FILENAME', '')],
        'detector': [str(d) for d in col('DETECTOR', '')],
        'dither_type': [str(p) for p in col('PATTTYPE', '')],
        'nod_type': np.full(n, 'IFU'),
        'dither_number': col('PATT_NUM', -1).astype(int),
        'exptime': col('EFFEXPTM', np.nan).astype(float),
        'source_ra': np.full(n, ra), 'source_dec': np.full(n, dec),
        'v3pa': col('PA_V3', np.nan).astype(float),
        'fixed_slit': np.zeros(n, bool), 'slit_name': np.full(n, 'IFU'),
    })


def exposure_time(hdrtab):
    """Seconds on source: each exposure once, though both detectors of a
    grating exposure are inputs to the cube (``cube_build`` adds them)."""
    names = [str(f) for f in hdrtab['FILENAME']]
    seen = {}
    for name, t in zip(names, hdrtab['EFFEXPTM']):
        seen[name.replace('_nrs1', '').replace('_nrs2', '')] = float(t)
    return sum(seen.values())


def write_target_spectrum(cube_file, target, settings, out_path=None):
    """Extract *target* from *cube_file* and write its spectrum file.

    *settings* is ``[nirspec.ifu.stage3.extract]``. Returns the path and
    the extracted spectrum (dict from ``extract.extract_spectrum``).
    """
    out_path = out_path or spectrum_path(cube_file, target['id'])
    with fits.open(cube_file) as cube:
        sci, err = cube['SCI'].data, cube['ERR'].data
        sh = cube['SCI'].header
        wcs = cube_celestial(cube)
        wave = cube_wave(cube)
        a, b, pa = extract.aperture(target, settings['radius'])
        weights = extract.aperture_weights(wcs, sci.shape[1:], target['ra'], target['dec'],
                                           a, b, pa, oversample=settings['oversample'])
        spaxel_sr = float(sh.get('PIXAR_SR') or
                          (abs(wcs.proj_plane_pixel_scales()[0].value) * np.pi / 180) ** 2)
        spec = extract.extract_spectrum(sci, err, wave, weights, spaxel_sr,
                                        min_coverage=settings['min_coverage'])
        spec['apcorr'] = apcorr.aperture_correction(wave, a, b)
        point_source = bool(target.get('point_source', False))
        if point_source:
            if not apcorr.supported(a, b):
                raise ValueError(f"target {target['id']}: point_source needs {apcorr.SUPPORTED}")
            for c in ('fnu', 'fnu_err', 'flam', 'flam_err'):
                spec[c] = spec[c] * spec['apcorr']
        primary = cube[0].header.copy()
        primary['FILENAME'] = (os.path.basename(out_path), 'Name of the file')
        primary['EFFEXPTM'] = (exposure_time(cube['HDRTAB'].data),
                               '[s] on source, each exposure counted once')
        primary['CFTARGID'] = (int(target['id']), 'target id in the observation')
        if target.get('name'):
            primary['CFTARGNM'] = (str(target['name']), 'target name')
        primary['SRCRA'] = (target['ra'], '[deg] target position (imaging frame)')
        primary['SRCDEC'] = (target['dec'], '[deg] target position (imaging frame)')
        primary['CFAPA'] = (a, '[arcsec] aperture semi-axis a')
        primary['CFAPB'] = (b, '[arcsec] aperture semi-axis b')
        primary['CFAPPA'] = (pa, '[deg] position angle of a, east of north')
        primary['CFAPCORR'] = (point_source, 'aperture correction (apcorr) applied to fluxes')
        primary['CFAPCREF'] = (apcorr.REFERENCE_RADIUS, '[arcsec] radius apcorr corrects to')
        primary['CFCUBE'] = (os.path.basename(cube_file), 'cube the spectrum was extracted from')

        t = Table(spec)
        for c, u in (('wave', 'um'), ('fnu', 'uJy'), ('fnu_err', 'uJy'),
                     ('flam', 'erg Angstrom-1 s-1 cm-2'), ('flam_err', 'erg Angstrom-1 s-1 cm-2')):
            t[c].unit = u
        spec1d = fits.BinTableHDU(t, name='SPEC1D')

        hdus = [fits.PrimaryHDU(header=primary), spec1d]
        for name in CUBE_HDUS:
            if name in cube:
                hdus.append(fits.ImageHDU(cube[name].data, header=cube[name].header, name=name))
        hdus.append(fits.ImageHDU(weights.astype(np.float32), header=wcs.to_header(), name='APERTURE'))
        if 'CFSLCPA' in primary:
            hdus.extend(pseudo_slit_hdus(sci, err, wcs, target, (a, b, pa),
                                         float(primary['CFSLCPA']), spaxel_sr, settings))
        if 'ERRRATIO' in cube:
            hdus.append(fits.ImageHDU(cube['ERRRATIO'].data, header=cube['ERRRATIO'].header,
                                      name='ERRRATIO'))
        hdus.append(fits.BinTableHDU(exposures_table(cube['HDRTAB'].data, target['ra'], target['dec']),
                                     name='EXPOSURES'))
        if 'WCS-TABLE' in cube:
            hdus.append(fits.BinTableHDU(cube['WCS-TABLE'].data, header=cube['WCS-TABLE'].header,
                                         name='WCS-TABLE'))
        tmp = out_path + '.tmp'
        fits.HDUList(hdus).writeto(tmp, overwrite=True)
        os.replace(tmp, out_path)
    return out_path, spec


def pseudo_slit_hdus(sci, err, wcs, target, aperture, slit_pa, spaxel_sr, settings):
    """``P2D_SCI``, ``P2D_ERR`` and ``P2D_PROF``: the cube along a pseudo-slit
    through the target, along the slices (*slit_pa*), as wide as the aperture
    (``extract.pseudo_slit_weights``)."""
    a, b, pa = aperture
    half = extract.slit_half_width(a, b, pa, slit_pa)
    pos, slit_w = extract.pseudo_slit_weights(wcs, sci.shape[1:], target['ra'], target['dec'],
                                              slit_pa, half, oversample=settings['oversample'])
    fnu, fnu_err = extract.pseudo_slit_spectrum(sci, err, slit_w, spaxel_sr,
                                                min_coverage=settings['min_coverage'])
    ap_w = extract.aperture_weights(wcs, sci.shape[1:], target['ra'], target['dec'], a, b, pa,
                                    oversample=settings['oversample'])
    h = fits.Header()
    h['BUNIT'] = ('uJy', 'per position bin')
    h['CFP2DPA'] = (slit_pa, '[deg] PA of the pseudo-slit (the slices), E of N')
    h['CFP2DHW'] = (half, '[arcsec] half width of the pseudo-slit')
    h['CFP2DBIN'] = (float(pos[1] - pos[0]) if pos.size > 1 else 0.0,
                     '[arcsec] length of a position bin')
    prof = Table({'pos': pos, 'aperture': (slit_w * ap_w[None]).sum(axis=(1, 2))})
    prof['pos'].unit = 'arcsec'
    return [fits.ImageHDU(fnu.astype(np.float32), header=h, name='P2D_SCI'),
            fits.ImageHDU(fnu_err.astype(np.float32), header=h, name='P2D_ERR'),
            fits.BinTableHDU(prof, name='P2D_PROF')]


def sky_apertures(spec_file):
    """The apertures of an IFU spectrum file on the sky, as rows of the
    observation's shutters table (``metadata/shutters.py``).

    Two rows: the target's extraction aperture (``aperture_name = 'IFU'``,
    ``shutter_state = 'source'``, ``shape = 'ellipse'``; height is the
    diameter along ``position_angle``) and the cube's field
    (``'IFU_FOV'``, ``'field'``, ``'rect'``): the smallest rectangle aligned
    with the slices (``CFSLCPA``) that holds every spaxel of the cube's
    footprint. A file without ``CFSLCPA`` gets no field row.
    """
    with fits.open(spec_file) as hdul:
        h = hdul[0].header
        ra, dec = float(h['SRCRA']), float(h['SRCDEC'])
        v3pa = float(hdul['SCI'].header.get('PA_V3', 0.0))
        rows = [dict(center_ra=ra, center_dec=dec, position_angle=float(h['CFAPPA']),
                     shutter_idx=0, shutter_state='source', v3pa=v3pa,
                     aperture_name='IFU', shape='ellipse',
                     aperture_width_arcsec=2 * float(h['CFAPB']),
                     aperture_height_arcsec=2 * float(h['CFAPA']))]
        if 'CFSLCPA' not in h:
            return rows
        pa = float(h['CFSLCPA'])
        mask = hdul['SRCMASK']
        wcs = WCS(mask.header)
        yy, xx = np.nonzero(mask.data != 255)
        pra, pdec = wcs.pixel_to_world_values(xx, yy)
        scale = float(np.mean([s.to_value('deg') for s in wcs.proj_plane_pixel_scales()])) * 3600
    cosd = np.cos(np.deg2rad(dec))
    east = ((pra - ra + 180) % 360 - 180) * cosd * 3600
    north = (pdec - dec) * 3600
    t = np.deg2rad(pa)
    along = east * np.sin(t) + north * np.cos(t)
    across = east * np.cos(t) - north * np.sin(t)
    a0, a1 = along.min() - scale / 2, along.max() + scale / 2
    c0, c1 = across.min() - scale / 2, across.max() + scale / 2
    ma, mc = (a0 + a1) / 2, (c0 + c1) / 2
    ce = ma * np.sin(t) + mc * np.cos(t)
    cn = ma * np.cos(t) - mc * np.sin(t)
    rows.append(dict(center_ra=ra + ce / 3600 / cosd, center_dec=dec + cn / 3600,
                     position_angle=pa, shutter_idx=1, shutter_state='field', v3pa=v3pa,
                     aperture_name='IFU_FOV', shape='rect',
                     aperture_width_arcsec=float(c1 - c0),
                     aperture_height_arcsec=float(a1 - a0)))
    return rows
