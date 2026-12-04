"""The golden releases (tests/golden.py): the checked-in trees are what the
builder makes today, and they hold together as a reader would use them."""
import hashlib
import math

import pytest

from . import golden


@pytest.mark.parametrize('model', sorted(golden.RELEASES))
def test_the_checked_in_tree_is_what_the_builder_makes(model):
    """A difference here is a change to what a release's files hold. If it is
    deliberate: `python -m tests.golden --write` and commit the trees."""
    built = golden.build(model)
    tree = golden.ROOT / model
    on_disk = {p.relative_to(tree).as_posix(): p.read_bytes() for p in tree.rglob('*') if p.is_file()}
    assert sorted(on_disk) == sorted(built)
    changed = [name for name in sorted(built) if on_disk[name] != built[name]]
    assert changed == [], f"golden {model} files differ from the builder's: {changed}"


@pytest.mark.parametrize('model', sorted(golden.RELEASES))
def test_the_tree_verifies_and_reads_like_a_release(model):
    from astropy.table import Table
    tree = golden.ROOT / model
    for line in (tree / 'SHA256SUMS').read_text().splitlines():
        sha, name = line.split('  ', 1)
        assert hashlib.sha256((tree / name).read_bytes()).hexdigest() == sha, name
    read = {p.stem: Table.read(p, format='ascii.ecsv') for p in sorted((tree / 'tables').glob('*.ecsv'))}
    files = read['files']
    assert all(str(u).startswith('https://download.campfire-jwst.org/public/') for u in files['url'])
    assert len(set(files['path'])) == len(files) and not any(files['sha256'].mask) if hasattr(files['sha256'], 'mask') else True
    if model == 'spectroscopy':
        assert set(read) == {'objects', 'spectra', 'line_fits', 'lines', 'photometry', 'photometry_bands', 'photometry_pz', 'programs', 'observations', 'shutters', 'files'}
        # every band with a flux column has its wavelength
        bands = {(r['catalog_name'], r['band']) for r in read['photometry_bands']}
        for row in read['photometry']:
            for c in read['photometry'].colnames:
                if c.endswith('_flux') and not getattr(row[c], 'mask', False) is True and str(row[c]) not in ('--', ''):
                    assert (row['catalog_name'], c[:-len('_flux')]) in bands, c
        # a P(z) row for each match that has one, its lists numbers of equal length
        pz = read['photometry_pz']
        assert set(pz['match_id']) == {m for m, has in zip(read['photometry']['match_id'], read['photometry']['has_pz']) if has}
        for row in pz:
            zs, ps = [float(v) for v in row['z_grid'].split(',')], [float(v) for v in row['pz'].split(',')]
            assert len(zs) == len(ps) <= 256 and zs == sorted(zs) and zs[0] <= row['z_best'] <= zs[-1]
            n = len(row['template_flux'].split(','))
            rest = row['template_wav_min'] / (1 + row['z_best'])
            assert row['template_resolution'] == 300 and rest >= 0.09 and rest * math.exp((n - 1) / 300) <= 10
        # shutters are the release's targets' only
        assert set(read['shutters']['target_name']) == set(read['spectra']['target_name'])
        # every program and observation a spectrum names has its row
        assert set(read['spectra']['program_slug']) == set(read['programs']['program_slug'])
        assert set(read['spectra']['observation']) == set(read['observations']['observation'])
        assert set(read['observations']['program_slug']) <= set(read['programs']['program_slug'])
        objects, spectra = read['objects'], read['spectra']
        assert (len(objects), len(spectra), len(read['line_fits'])) == (3, 4, 3)
        # the joins a reader makes hold: spectra -> objects, fits and lines -> spectra, files -> spectra
        assert set(spectra['object_id']) <= set(objects['object_id'])
        assert set(read['line_fits']['spectrum_id']) <= set(spectra['spectrum_id'])
        assert set(read['lines']['spectrum_id']) == set(read['line_fits']['spectrum_id'])
        assert set(files['spectrum_name']) == set(spectra['spectrum_name'])
        assert set(read['photometry']['object_id']) <= set(objects['object_id'])
        assert sum(files['stamped']) == len(spectra)          # each spectrum's FITS carries the release stamp
    else:
        assert set(read) == {'files', 'mosaics', 'mosaic_inputs'}
        mosaics = read['mosaics']
        assert len(mosaics) == 2 and set(mosaics['sci_path']) <= set(files['path'])
        assert {tuple(r) for r in read['mosaic_inputs']['field', 'tile', 'filter', 'pixel_scale']} == \
               {tuple(r) for r in mosaics['field', 'tile', 'filter', 'pixel_scale']}
        assert set(read['mosaic_inputs']['manifest_path']) <= set(files['path'])
