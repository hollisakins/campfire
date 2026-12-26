"""The golden releases (tests/golden.py): the checked-in trees are what the
builder makes today, and they hold together as a reader would use them."""
import hashlib
import math

import numpy as np
import pytest

from campfire.exposure_wcs import to_wcs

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
    assert len(set(files['path'])) == len(files)
    if model == 'spectroscopy':
        from campfire import model as M
        assert set(read) == set(M.release_tables('spectroscopy'))
        # a release carries no photometry: no cross-match or band table, no photometry column
        assert not [t for t in read if 'photometry' in t or t == 'catalog_matches']
        assert not {'photo_z', 'photo_z_err_lo', 'photo_z_err_hi', 'has_photometry'} & set(read['objects'].colnames)
        # lines carry the object of their spectrum
        object_of = dict(zip(read['spectra']['spectrum_id'], read['spectra']['object_id']))
        assert all(object_of[s] == o for s, o in zip(read['lines']['spectrum_id'], read['lines']['object_id']))
        # shutters are the release's targets' only
        assert set(read['shutters']['target_name']) == set(read['spectra']['target_name'])
        # every program and observation a spectrum names has its row
        assert set(read['spectra']['program_slug']) == set(read['programs']['program_slug'])
        assert set(read['spectra']['observation']) == set(read['observations']['observation'])
        assert set(read['observations']['program_slug']) <= set(read['programs']['program_slug'])
        assert set(read['pointings']['observation']) <= set(read['observations']['observation'])
        objects, spectra = read['objects'], read['spectra']
        assert (len(objects), len(spectra), len(read['line_fits'])) == (3, 4, 3)
        # the joins a reader makes hold: spectra -> objects, fits and lines -> spectra, files -> spectra
        assert set(spectra['object_id']) <= set(objects['object_id'])
        assert set(read['line_fits']['spectrum_id']) <= set(spectra['spectrum_id'])
        assert set(read['lines']['spectrum_id']) == set(read['line_fits']['spectrum_id'])
        assert set(files['spectrum_name']) == set(spectra['spectrum_name'])
        assert sum(files['stamped']) == len(spectra)          # each spectrum's FITS carries the release stamp
    else:
        assert set(read) == {'files', 'mosaics', 'mosaic_inputs', 'fields'}
        mosaics, inputs = read['mosaics'], read['mosaic_inputs']
        # the field, as frozen with the release: its mosaics join to it
        assert list(read['fields']['field']) == ['a2744'] and set(mosaics['field']) == {'a2744'}
        key = ['instrument', 'field', 'tile', 'filter', 'pixel_scale', 'epoch']
        # two instruments of one field in one release, each mosaic and file under its own
        assert set(mosaics['instrument']) == {'nircam', 'miri'} == set(inputs['instrument'])
        assert set(mosaics['telescope']) == {'JWST'}
        assert {str(i) for i in files['instrument']} == {'nircam', 'miri'}
        assert all(str(p).startswith(f'{i}/') for p, i in zip(files['path'], files['instrument']))
        assert len(mosaics) == 4 and set(mosaics['sci_path']) <= set(files['path'])
        assert len({tuple(str(v) for v in r) for r in mosaics[key]}) == len(mosaics)      # the key is a key
        # an epoch that is the full mosaic under another name: its own row, the same files,
        # and the exposures of that epoch from its own manifest
        alias = [r for r in mosaics if str(r['epoch']) == '2022nov']
        full = [r for r in mosaics if r['instrument'] == 'nircam' and r['filter'] == 'f200w' and str(r['epoch']) != '2022nov']
        assert len(alias) == 1 and len(full) == 1 and alias[0]['sci_path'] == full[0]['sci_path']
        assert sum(str(e) == '2022nov' for e in inputs['epoch']) == 3
        assert {tuple(str(v) for v in r) for r in inputs[key]} == {tuple(str(v) for v in r) for r in mosaics[key]}
        assert set(inputs['manifest_path']) <= set(files['path'])
        assert {'program_id', 'calibration_context', 'calibration_software_version'} <= set(inputs.colnames)
        # the WCS each exposure was drizzled with, where it is recorded
        with_wcs = [r for r in inputs if not np.ma.is_masked(r['crpix1'])]
        assert {str(r['filter']) for r in with_wcs} == {'f277w'} and len(with_wcs) == 2
        assert to_wcs(with_wcs[1]).all_pix2world(1023.5, 1023.5, 0)[0] == pytest.approx(3.51)
