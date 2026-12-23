"""Which sources of an MSA observation are reduced (#806).

``source_ids`` / ``exclude_source_ids`` in ``observations.toml`` become
``Observation.sources``, which every stage applies; ``--source-ids`` only picks
among them. Synthetic tables and header-only files.
"""

from types import SimpleNamespace

import pytest
import toml
from astropy.io import fits
from astropy.table import Table
from click.testing import CliRunner

from campfire_pipeline.metadata.summary import generate_observation_summary
from campfire_pipeline.nirspec import cli as ncli
from campfire_pipeline.nirspec import linefit_stage, redshift_fitting, stage2
from campfire_pipeline.nirspec.metafile import MetaFile
from campfire_pipeline.nirspec.observation import Observation
from campfire_pipeline.nirspec.source_selection import SourceSelection

IDS = [0, 5, 7, 99000, 99001]
EXPOSURE = 'jw01234001001_03101_00001_nrs1'
OBS = """
[o]
field = 'egs'
program = 'p'
data_subdir = '1234'
files = 'jw01234001001*'
"""


def _selection(text):
    return SourceSelection.from_config('o', toml.loads(text))


# --- the keys ----------------------------------------------------------------

@pytest.mark.parametrize('text, kept', [
    ('', IDS),
    ('source_ids = [7, 5, 12]', [5, 7]),
    ('source_ids = 0', [0]),
    ('source_ids = { max = 98999 }', [0, 5, 7]),
    ('exclude_source_ids = []', IDS),
    ('exclude_source_ids = [5, 99001]', [0, 7, 99000]),
    ('exclude_source_ids = { min = 99000 }', [0, 5, 7]),
    ('exclude_source_ids = [{ max = 5 }, { min = 99001, max = 99002 }]', [7, 99000]),
    ('source_ids = [5, 99000]\nexclude_source_ids = { min = 99000 }', [5]),
    # what `campfire config pull` writes for the inline forms
    ('[exclude_source_ids]\nmin = 99000', [0, 5, 7]),
    ('[[exclude_source_ids]]\nmin = 99000\n[[exclude_source_ids]]\nmax = 0', [5, 7]),
])
def test_the_sources_that_are_kept(text, kept):
    selection = _selection(text)
    assert [s for s in IDS if s in selection] == kept
    assert [s for s, k in zip(IDS, selection.mask(IDS)) if k] == kept
    assert bool(selection) == (kept != IDS)


@pytest.mark.parametrize('text, message', [
    ('source_ids = []', 'the list is empty'),
    ("source_ids = 'all'", "'all' is neither"),
    ("exclude_source_ids = ['99*']", "'99\\*' is neither"),
    ('exclude_source_ids = [true]', 'True is neither'),
    ('exclude_source_ids = { above = 99000 }', 'not above'),
    ('exclude_source_ids = { min = 1.5 }', 'must be integers'),
    ('exclude_source_ids = { min = 2, max = 1 }', 'min 2 is above max 1'),
])
def test_a_value_that_is_not_understood_is_refused(text, message):
    with pytest.raises(ValueError, match=message):
        _selection(text)


def test_the_selection_in_words():
    assert str(_selection('source_ids = [1, 2, 3, 4, 5, 6, 7]')) == 'only 1, 2, 3, 4, 5 and 2 more'
    assert str(_selection('exclude_source_ids = [{ min = 99000 }, { max = 4 }, { min = 7, max = 9 }]')
               ) == 'not 99000 and up, up to 4, 7 to 9'


# --- the mask's sources --------------------------------------------------------

def _metafile(selection, offset_8=0.15):
    """7 and 8 in one shutter, 8 its APT primary, and 9 in a slitlet of its own."""
    def row(sid, slit, primary, x):
        return dict(slitlet_id=slit, msa_metadata_id=1, shutter_quadrant=3, shutter_row=270,
                    shutter_column=40 + 10 * slit, source_id=sid, background='N',
                    shutter_state='OPEN', estimated_source_in_shutter_x=x,
                    estimated_source_in_shutter_y=0.5, dither_point_index=1,
                    primary_source=primary, fixed_slit='NONE')
    shutters = Table(rows=[row(7, 1, 'N', 0.1), row(8, 1, 'Y', 0.5), row(9, 2, 'Y', 0.5)])
    sources = Table(rows=[dict(source_id=s, ra=34.0, dec=-5.0 + d / 3600)
                          for s, d in ((7, 0), (8, offset_8), (9, 9))])
    return MetaFile(None, 'x_msa.fits', 1, shutter_table=shutters, source_table=sources,
                    sources=_selection(selection))


def test_an_excluded_source_is_not_extracted():
    assert list(_metafile('').unique_source_ids) == [8, 9]
    assert list(_metafile('exclude_source_ids = [9]').unique_source_ids) == [8]


@pytest.mark.parametrize('offset_8, dropped, excluded', [
    (0.15, 7, 8),       # two sources in one shutter
    (0.05, 8, 7),       # one source under two IDs
])
def test_a_target_is_not_dropped_for_an_excluded_source(offset_8, dropped, excluded):
    assert list(_metafile('', offset_8).duplicate_sources) == [dropped]
    for text in (f'exclude_source_ids = [{excluded}]', f'source_ids = [{dropped}, 9]'):
        mf = _metafile(text, offset_8)
        assert mf.duplicate_sources == {}
        assert list(mf.unique_source_ids) == [dropped, 9]


# --- the stages ------------------------------------------------------------------

@pytest.fixture
def root(tmp_path, monkeypatch):
    """A data root whose observation `o` excludes 99000 and up, with files of
    sources 5, 7 and 99001 from before it did."""
    (tmp_path / 'config').mkdir()
    (tmp_path / 'config/observations.toml').write_text(
        OBS + 'exclude_source_ids = { min = 99000 }\n')
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    workspace = tmp_path / 'products/nirspec/o'
    workspace.mkdir(parents=True)
    header = fits.Header(dict(
        GRATING='PRISM', FILTER='CLEAR', EXP_TYPE='NRS_MSASPEC', PATTTYPE='NONE', PATT_NUM=1,
        NUMDTHPT=1, NOD_TYPE='3-SHUTTER-SLITLET', PRIDTPTS=1, SUBPXPTS=1))
    fits.PrimaryHDU(header=header).writeto(workspace / f'{EXPOSURE}_rate.fits')
    for sid in (5, 7, 99001):
        slit = fits.ImageHDU(name='SCI', header=fits.Header(dict(SHUTTRID=1)))
        fits.HDUList([fits.PrimaryHDU(header=header), slit]).writeto(
            workspace / f'{EXPOSURE}_{sid}.fits')
        spectrum = Table(dict(wave=[1.0, 2.0], fnu=[1.0, 1.0], fnu_err=[0.1, 0.1]))
        fits.HDUList([fits.PrimaryHDU(header=header),
                      fits.BinTableHDU(spectrum, name='SPEC1D')]).writeto(
            workspace / f'o_prism_clear_{sid}_spec.fits')
    return tmp_path


def _ids(table):
    return sorted(int(s) for s in table['source_id'])


def _load(root):
    obs = Observation.load('o')
    obs.setup_workspace_directory(str(root / 'raw'), str(root / 'products'))
    return obs


def test_the_file_table_leaves_excluded_sources_out(root):
    obs = _load(root)
    assert sorted(obs.discover_files()['source_id']) == [5, 7]
    assert list(obs.discover_files(source_ids=[7, 99001])['source_id']) == [7]
    assert len(obs.discover_files(source_ids=[99001])) == 0


def test_stage2a_hands_the_selection_to_the_mask(root, monkeypatch):
    pytest.importorskip('jwst')
    seen = []

    def load(rate_file, sources):
        seen.append(sources)
        raise RuntimeError('stop here')
    monkeypatch.setattr(MetaFile, 'load_for_rate_file', staticmethod(load))
    monkeypatch.chdir(root)
    obs = _load(root)
    with fits.open(obs.rate_files[0], mode='update') as hdul:
        hdul[0].header['MSAMETFL'] = 'x_msa.fits'
    with pytest.raises(RuntimeError, match='stop here'):
        stage2.run_stage2a_single_rate(obs.rate_files[0], obs)
    assert seen == [obs.sources]


def test_a_fixed_slit_exposure_is_source_1(root):
    obs = _load(root)
    obs.sources = _selection('source_ids = [5]')
    fits.setval(obs.rate_files[0], 'EXP_TYPE', value='NRS_FIXEDSLIT')
    assert stage2.run_stage2a_single_rate(obs.rate_files[0], obs) == []


def test_linefit_leaves_excluded_sources_out(root):
    # no inspected redshifts here: every spectrum it considers is counted as skipped
    def considered(**kw):
        return linefit_stage.run_linefit(_load(root), {}, **kw)['skipped_no_z']
    assert considered() == 2
    assert considered(source_ids=[7, 99001]) == 1
    assert considered(source_ids=[]) == 0


def test_zfit_needs_no_template_grid_for_excluded_sources(root, monkeypatch):
    import campfire_pipeline.config as config
    calls = []
    monkeypatch.setattr(config, 'get_r_curve_path', lambda g: calls.append(g) or '/fake')
    monkeypatch.setattr(config, 'resolve_template_grid_paths', lambda cfg: {})
    workspace = str(root / 'products/nirspec/o')
    everything_out = _selection('source_ids = [6]')
    assert redshift_fitting.fit_redshifts('o', {}, workspace_dir=workspace,
                                          sources=everything_out) == 0
    assert calls == []
    redshift_fitting.fit_redshifts('o', {}, workspace_dir=workspace, sources=_load(root).sources)
    assert calls == ['prism']


def test_the_summary_leaves_excluded_sources_out(root):
    workspace = root / 'products/nirspec/o'
    summary = generate_observation_summary('o', workspace, sources=_load(root).sources)
    assert _ids(summary) == [5, 7]
    assert _ids(generate_observation_summary('o', workspace)) == [5, 7, 99001]


# --- publishing (the campfire client) -----------------------------------------------

@pytest.fixture
def published(root):
    """`root` with a summary, shutters and line fits from before the exclusion,
    and the client's readers of them."""
    pytest.importorskip('supabase.client')
    pytest.importorskip('campfire')
    from campfire.deploy import deploy, discover, lines, push, summary
    workspace = root / 'products/nirspec/o'
    generate_observation_summary('o', workspace).write(workspace / 'o_summary.ecsv')
    Table(rows=[dict(
        object_id=f'o_{sid}', source_id=sid, observation='o', field='egs', grating='PRISM',
        center_ra=34.0 + sid / 100, center_dec=-5.0, position_angle=0.0, shutter_idx=0,
        shutter_state='source', v3pa=0.0) for sid in (5, 7, 99001)
    ]).write(workspace / 'o_shutters.ecsv')
    for sid in (5, 7, 99001):
        (workspace / f'o_prism_clear_{sid}_lines.fits').touch()
    (root / 'config/programs.toml').write_text("[p]\nprogram_name = 'P'\n")
    return SimpleNamespace(workspace=workspace, deploy=deploy, discover=discover, lines=lines,
                           push=push, summary=summary)


def _sources_in(paths, field):
    return sorted(int(str(p).removesuffix('.fits').split('_')[field]) for p in paths)


def test_the_client_leaves_excluded_sources_out_whatever_is_on_disk(published, capsys):
    ws = published.workspace
    assert _ids(published.summary.load_summary(ws, 'o')) == [5, 7]
    assert 'Leaving out 1 spectra in o_summary.ecsv' in capsys.readouterr().out
    assert _ids(Table(published.discover.load_shutters_ecsv(ws / 'o_shutters.ecsv'))) == [5, 7]
    assert _sources_in(published.lines.find_lines_paths(ws, 'o'), -2) == [5, 7]
    assert published.lines.find_lines_paths(ws, 'o', [99001]) == []
    exposures = published.discover.discover_spectrum_exposures(ws)
    assert _sources_in(exposures, -1) == [5, 7, 99001]
    assert _sources_in(published.deploy.select_exposures(exposures, 'o'), -1) == [5, 7]
    assert _sources_in(published.deploy.select_exposures(exposures, 'o', [7, 99001]), -1) == [7]


def test_a_summary_with_only_excluded_sources_is_empty(published, root):
    (root / 'config/observations.toml').write_text(OBS + 'source_ids = [6]\n')
    assert len(published.summary.load_summary(published.workspace, 'o')) == 0


def test_the_client_publishes_every_source_without_the_keys(published, root):
    (root / 'config/observations.toml').write_text(OBS)
    assert _ids(published.summary.load_summary(published.workspace, 'o')) == [5, 7, 99001]


def test_a_deploy_before_stage3_and_a_push_leave_excluded_sources_out(published, capsys, monkeypatch):
    planned = []

    def plan(client, store, tasks, **kw):
        planned.extend(t.local_path for t in tasks)
        raise RuntimeError('stop here')
    monkeypatch.setattr(published.push, 'plan_remote_push', plan)
    monkeypatch.setattr(published.push, 'open_reducer_store', lambda config: None)
    monkeypatch.setattr('campfire.deploy.supabase.get_supabase_client', lambda config: None)
    with pytest.raises(RuntimeError, match='stop here'):
        published.push.push_observation('o', {}, dry_run=True)
    assert _sources_in([p for p in planned if '_spec' in str(p)], -2) == [5, 7]
    assert _sources_in([p for p in planned if '_nrs1_' in str(p) and '_rate' not in str(p)], -1) == [5, 7]

    (published.workspace / 'o_summary.ecsv').unlink()
    published.deploy.deploy_observation('o', {}, dry_run=True)
    assert 'Would upload 2 canonical spectrum-exposures' in capsys.readouterr().out


# --- the CLI -----------------------------------------------------------------------

def test_the_command_line_only_narrows_the_selection(root, capsys):
    obs = _load(root)
    assert ncli._resolve_source_ids(None, obs) == 'all'
    assert ncli._resolve_source_ids((7, 99001), obs) == [7]
    assert 'excludes source(s) 99001; skipping them' in capsys.readouterr().out
    with pytest.raises(ncli.click.UsageError, match='no --source-ids left'):
        ncli._resolve_source_ids((99001, 99002), obs)


def test_zfit_and_summary_get_the_selection_from_the_command_line(root, monkeypatch):
    monkeypatch.setattr(ncli, 'load_config', lambda path: {})
    monkeypatch.setattr(ncli, 'setup_environment', lambda cfg: None)
    monkeypatch.setattr(ncli, 'resolve_paths', lambda cfg: dict(
        data_dir=str(root / 'raw'), products_dir=str(root / 'products')))
    fitted, drawn = [], []
    monkeypatch.setattr(ncli, '_fit_redshifts', lambda **kw: fitted.append(kw['sources']))
    from campfire_pipeline.metadata import shutters
    monkeypatch.setattr(shutters, 'get_source_pos', lambda f: (34.0, -5.0))
    monkeypatch.setattr(shutters, 'compute_slit_centers', lambda files, corrected_pos: drawn.append(
        files[0].rsplit('_', 2)[-2]) or [])
    for args in (['zfit'], ['run', '--zfit', '--summary']):
        result = CliRunner().invoke(ncli.main, [*args, '--obs', 'o'], catch_exceptions=False)
        assert result.exit_code == 0, result.output
    assert [str(s) for s in fitted] == ['not 99000 and up'] * 2
    assert set(drawn) == {'5', '7'}
    summary = Table.read(root / 'products/nirspec/o/o_summary.ecsv')
    assert _ids(summary) == [5, 7]


def test_an_ifu_observation_has_no_such_keys(root):
    (root / 'config/observations.toml').write_text(OBS + "mode = 'ifu'\nsource_ids = [1]\n")
    with pytest.raises(ValueError, match='are for MSA observations'):
        Observation.load('o')
    (root / 'config/observations.toml').write_text(OBS)
    assert not Observation.load('o').sources


def test_linefit_without_an_observations_file_takes_every_source():
    obs = linefit_stage.LinefitObservation('o', '/w', '/r')
    assert not obs.sources and 99001 in obs.sources
    assert ncli._resolve_source_ids((99001,), SimpleNamespace(name='o', sources=obs.sources)) == [99001]
