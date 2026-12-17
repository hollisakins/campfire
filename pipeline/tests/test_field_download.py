"""``cfpipe <instrument> download --field`` (``imaging/download.py``)."""

import textwrap

import pytest
from click.testing import CliRunner

from campfire_pipeline import cli as top_cli
from campfire_pipeline.imaging import download
from campfire_pipeline.miri import cli as miri_cli
from campfire_pipeline.nircam import cli as nircam_cli
from campfire_pipeline.nircam.field import Field
from campfire_pipeline.roman import cli as roman_cli

_FIELDS = '''
config_version = 2

[cosmos.tiling.mosaic]
tangent_point = [150.1163, 2.201]

[cosmos.tiling.mosaic.30mas]
crpix = [2000.5, 2000.5]
naxis = [4000, 4000]

[cosmos.nircam]
filters = ["f444w", "f277w"]
files = ["jw01727*", "jw01837001*", "jw01837002*"]
skip = ["jw01727043*"]

[cosmos.miri]
filters = ["f770w"]
files = ["jw01727*"]
'''


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = tmp_path / 'root'
    (root / 'config').mkdir(parents=True)
    (root / 'config' / 'fields.toml').write_text(textwrap.dedent(_FIELDS))
    monkeypatch.setenv('CAMPFIRE_ROOT', str(root))
    monkeypatch.delenv('MAST_API_TOKEN', raising=False)
    return root


def _field(root):
    f = Field.load('cosmos', fields_file=str(root / 'config' / 'fields.toml'))
    f.setup_workspace(str(root))
    return f


def test_each_program_is_asked_for_what_the_field_selects(root):
    f = _field(root)
    calls = []
    download.download_field(f, dry_run=True, token='t', workers=2,
                            fetch=lambda **kw: calls.append(kw))
    assert [(c['program_id'], c['obs_ids']) for c in calls] == [
        (1727, None),          # the whole program
        (1837, [1, 2]),        # the observations its globs name
    ]
    first = calls[0]
    assert first['instrument'] == 'NIRCAM' and first['filters'] == [
        'f444w', 'f277w']
    assert first['download_dir'] == str(root / 'raw')
    assert (first['dry_run'], first['token'], first['workers']) == (
        True, 't', 2)
    # the files found are narrowed to `files` less `skip`
    keep = first['keep']
    assert keep({'filename': 'jw01727001001_02101_00001_nrcalong_uncal.fits'})
    assert not keep({'filename': 'jw01727043001_02101_00001_nrcalong_uncal.fits'})
    assert not keep({'filename': 'jw01837003001_02101_00001_nrcalong_uncal.fits'})
    assert keep({'filename': 'jw01837002001_02101_00001_nrcalong_uncal.fits'})
    # --filters narrows
    calls.clear()
    download.download_field(f, filters=['F277W'],
                            fetch=lambda **kw: calls.append(kw))
    assert calls[0]['filters'] == ['f277w']


def test_a_program_download_keeps_only_what_it_is_told_to(root, monkeypatch,
                                                         capsys):
    from campfire_pipeline.common import query

    def found(program_id, instrument, exp_type, obs_ids=None):
        return [{'filename': f'jw0172700{n}001_02101_00001_nrcalong_uncal.fits',
                 'uri': 'mast:x', 'size': 10, 'exp_type': 'NRC_IMAGE',
                 'filter': 'F444W', '_fileset': {}} for n in (1, 2)], []
    monkeypatch.setattr(query, 'search_products_tap', found)
    query.download_jwst_data(
        1727, instrument='NIRCAM', download_dir=str(root / 'raw'),
        dry_run=True, filters=['f444w'],
        keep=lambda f: f['filename'].startswith('jw01727001'))
    out = capsys.readouterr().out
    assert '1 uncal file(s) are not selected by the field' in out
    assert 'Selected 1 uncal files' in out
    assert 'jw01727001001' in out and 'jw01727002001' not in out


def test_the_command_is_under_each_instrument(root, monkeypatch):
    calls = []
    monkeypatch.setattr(miri_cli, 'download_field',
                        lambda field, **kw: calls.append((field, kw)))
    result = CliRunner().invoke(miri_cli.main, [
        'download', '--field', 'cosmos', '--dry-run', '-p', '2'])
    assert result.exit_code == 0, result.output
    (field, kw), = calls
    assert field.instrument == 'miri'
    assert kw == {'filters': None, 'dry_run': True, 'token': None,
                  'workers': 2}
    for cli in (nircam_cli, miri_cli, roman_cli):
        assert 'download' in cli.main.commands
        assert callable(cli.download_field)
    # a field whose globs name no program has nothing to look up
    f = _field(root)
    f.files = ['*']
    with pytest.raises(ValueError, match='no `files` glob names a program'):
        download.download_field(f, fetch=lambda **kw: None)


def test_the_top_level_download_is_by_program_only():
    params = {p.name for p in top_cli.download.params}
    assert 'program' in params
    assert not params & {'field_name', 'discover', 'download_discovered'}
    result = CliRunner().invoke(top_cli.main, ['download', '--field', 'x'])
    assert result.exit_code == 2 and 'No such option' in result.output
