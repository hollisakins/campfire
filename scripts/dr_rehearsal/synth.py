"""LOCAL ONLY: small synthetic files that stand in for a seed release's members.

The seed registers rows, not bytes. The rehearsal (rehearse.py) puts a small,
well-formed file behind every member so the real byte pass, export, bundle and
verification have something to hash, stamp and read. Every file is a function
of its key alone, so two runs make the same bytes. None of it is data.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import re

import numpy as np
from astropy.io import fits

SCIENCE_HASHED = ('nirspec_spec', 'nirspec_lines')


def _rng(text: str):
    return np.random.default_rng(int(hashlib.sha256(text.encode()).hexdigest()[:8], 16))


def _fits(hdus) -> bytes:
    out = io.BytesIO()
    fits.HDUList(hdus).writeto(out)
    return out.getvalue()


def _json(body) -> bytes:
    return (json.dumps(body) + '\n').encode()


def _rounded(values) -> list[float]:
    return [round(float(x), 5) for x in values]


def star_field(seed: str, width: int, height: int, label: str | None = None) -> bytes:
    """A PNG of a few blobs on noise (plots, thumbnails, map tiles)."""
    from PIL import Image, ImageDraw
    r = _rng(seed)
    img = np.clip(r.normal(20, 5, (height, width, 3)), 0, 255)
    yy, xx = np.mgrid[0:height, 0:width]
    for _ in range(16):
        cx, cy, amp, sig = r.uniform(0, width), r.uniform(0, height), r.uniform(50, 230), r.uniform(2, 12)
        img += (amp * np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * sig * sig)))[..., None] * r.uniform(0.5, 1.0, 3)
    im = Image.fromarray(np.clip(img, 0, 255).astype('uint8'), 'RGB')
    if label:
        ImageDraw.Draw(im).text((8, 8), label[:60], fill=(230, 230, 230))
    buf = io.BytesIO()
    im.save(buf, 'PNG')
    return buf.getvalue()


def mosaic_manifest(name: str) -> bytes:
    """A schema-2 mosaic manifest for `mosaic_<inst>_<filter>_<field>_<scale>_<tile>[_<epoch>]_manifest.json`:
    six exposures over two visits, which is what `mosaic_inputs` is read from."""
    _, inst, filt, field, scale, tile, *rest = name[:-len('_manifest.json')].split('_')
    detector = 'mirimage' if inst == 'miri' else 'nrcalong'
    inputs = [{'filename': f'jw0256100{v}001_02101_0000{i}_{detector}_crf.fits', 'visit': f'jw0256100{v}001',
               'detector': detector, 'date_obs': f'2022-11-0{v}', 'program': '02561', 'cal_ver': '1.20.2',
               'crds_ctx': 'jwst_1413.pmap', 'file_hash': 'sha256:' + hashlib.sha256(f'{name}{v}{i}'.encode()).hexdigest(),
               'size': 1, 'mtime_ns': 1}
              for v in (1, 2) for i in (1, 2, 3)]
    return _json({'schema': 2, 'instrument': inst, 'field': field, 'filter': filt, 'tile': tile, 'pixel_scale': scale,
                  'epoch': rest[0] if rest else '', 'pipeline_version': '1.0.5', 'inputs': inputs})


def _sidecar(stem: str, kind: str) -> bytes:
    """What the portal's spectrum viewer reads for a NIRSpec spectrum: a small, valid payload."""
    r = _rng(stem)
    z = float(r.uniform(1.5, 6.0))
    wave = np.linspace(0.6, 5.3, 240)
    cont = 0.4 + 0.15 * wave

    def line(rest, amp):
        return amp * np.exp(-0.5 * ((wave - rest * (1 + z)) / 0.012) ** 2)

    model = cont + line(0.6565, 6.0) + line(0.5008, 4.0) + line(0.4863, 1.5)
    err = np.full(wave.size, 0.12)
    fnu = model + r.normal(0, 0.12, wave.size)
    if kind in ('spec', 'spec_1d'):
        pix = np.arange(-7, 8)
        prof = np.exp(-0.5 * (pix / 1.6) ** 2)
        body = {'wave': _rounded(wave), 'fnu': _rounded(fnu), 'fnu_err': _rounded(err), 'n_spatial': int(pix.size),
                'n_wave': int(wave.size), 'profile': _rounded(prof / prof.max()), 'profile_fit': _rounded(prof / prof.sum()),
                'profile_pix': _rounded(pix)}
        if kind == 'spec':
            body['snr_2d'] = [_rounded(row) for row in np.outer(prof, fnu / err)]
    elif kind == 'zfit':
        grid = np.linspace(0.0, 10.0, 160)
        chi2 = 400 + 90 * np.minimum((grid - z) ** 2, 9.0)
        body = {'redshift': round(z, 5), 'chi2_min': round(float(chi2.min()), 3), 'confidence': 95.0, 'z_grid': _rounded(grid),
                'chi2_grid': _rounded(chi2), 'model_wave': _rounded(wave), 'model_fnu': _rounded(model)}
    else:
        body = {'fit_version': 'rehearsal', 'z_used': round(z, 5), 'z_source': 'auto', 'z_quality': 0, 'object_id': None,
                'object_version': None, 'spectrum_hash': None, 'fitted_at': None, 'z_fit': round(z, 5), 'dv': 0.0,
                'sigma_v': 150.0, 'chi2': 230.0, 'dof': 230, 'n_lines': 3, 'n_detected': 3, 'wave': _rounded(wave),
                'model_fnu': _rounded(model), 'cont_fnu': _rounded(cont), 'lines': []}
    return _json(body)


def spectrum_sidecar(key: str) -> bytes:
    """The sidecar file at *key* (`..._spec.json`, `_spec_1d.json`, `_zfit.json` or `_lines.json`)."""
    found = re.search(r'_(spec_1d|spec|zfit|lines)\.json$', key)
    if not found:
        raise ValueError(f'not a spectrum sidecar: {key}')
    return _sidecar(key[:found.start()], found.group(1))


def member_bytes(key: str, product: str, salt: str = '') -> tuple[bytes, bytes]:
    """(bytes as stored, bytes as hashed) of the file for *key*. They differ
    only for a gzipped mosaic, whose frozen hash is of the uncompressed image.
    *salt* makes another file for the same key: a later release froze other
    bytes under it (a re-reduced mosaic)."""
    name = key.rsplit('/', 1)[-1]
    rng = _rng(key + salt)
    if product in SCIENCE_HASHED:
        primary = fits.PrimaryHDU()
        primary.header['SRCKEY'] = name[:60]
        wave = np.linspace(0.6, 5.3, 64)
        table = fits.BinTableHDU.from_columns([
            fits.Column(name='wave', format='D', unit='um', array=wave),
            fits.Column(name='flux', format='D', array=rng.normal(1, 0.1, 64)),
            fits.Column(name='err', format='D', array=np.full(64, 0.1))], name='SPEC1D')
        data = _fits([primary, table])
        return data, data
    if name.endswith('_manifest.json'):
        data = mosaic_manifest(name)
        return data, data
    if name.endswith('.fits.gz'):
        data = _fits([fits.PrimaryHDU(rng.normal(0, 1, (48, 48)).astype('f4'))])
        return gzip.compress(data, mtime=0), data
    if name.endswith('.fits'):
        data = _fits([fits.PrimaryHDU(rng.normal(0, 1, (8, 8)).astype('f4'))])
        return data, data
    if name.endswith('.png'):
        size = (640, 420) if 'expmap' in key or 'layout' in key else (256, 256)
        data = star_field(key + salt, *size, label=name)
        return data, data
    sidecar = re.search(r'_(spec_1d|spec|zfit|lines)\.json$', key)
    if sidecar and '/nirspec/' in key:
        data = _sidecar(key[:sidecar.start()], sidecar.group(1))
        return data, data
    data = _json({'key': key, 'values': [round(float(x), 4) for x in rng.normal(0, 1, 16)]})
    return data, data


def pz_file(match_id: int, photo_z: float | None, catalog_name: str | None) -> bytes:
    """A live P(z) file (curve and template) for a photometry match: the seed has the row, not the file."""
    r = np.random.default_rng(match_id)
    z = float(photo_z or r.uniform(0.5, 8))
    grid = np.linspace(0, 20, 2001)
    pz = np.exp(-0.5 * ((grid - z) / (0.05 * (1 + z))) ** 2) + 0.15 * np.exp(-0.5 * ((grid - z / 4) / 0.08) ** 2)
    wav = np.geomspace(0.01, 100, 6000)
    flux = np.where(wav > 0.1216 * (1 + z), 0.4 * (wav / 2) ** 1.2 / (1 + (wav / 4) ** 2.5), 0.0)
    flux = flux * (1 + 2.5 * np.exp(-0.5 * ((wav - 0.6565 * (1 + z)) / (0.004 * (1 + z))) ** 2))
    return json.dumps({
        'label': catalog_name or 'photo-z', 'color': '#f59e0b', 'z_best': round(z, 4), 'chi2': round(float(r.uniform(5, 40)), 2),
        'z_grid': [round(float(x), 4) for x in grid], 'pz': [round(float(x), 6) for x in pz],
        'template_wav': [round(float(x), 6) for x in wav], 'template_flux_ujy': [round(float(x), 6) for x in flux]}).encode()
