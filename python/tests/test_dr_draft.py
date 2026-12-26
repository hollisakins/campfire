"""`dr release` drafts the release's written page from the frozen rows."""
from click.testing import CliRunner

import campfire.cli as main_cli
from campfire import dr as D
from campfire import dr_draft, dr_page

from .fakes import FakePostgrest

FIELD = {'tag': 'cosmos-v1.3', 'scope': 'imaging', 'field': 'cosmos', 'version_label': 'v1.3', 'state': 'ready',
         'components': ['nircam/cosmos'],
         'counts': {'by_component': {'nircam/cosmos': {'area_arcmin2': 148.4, 'cfpipe_version': '1.0.3',
                                                      'cal_version': '2.0.1', 'crds_context': 'jwst_1464.pmap'}}}}
NIRSPEC = {'tag': 'nirspec-v1.0', 'scope': 'nirspec', 'field': None, 'version_label': 'v1.0', 'state': 'ready',
           'components': ['nirspec'],
           'counts': {'spectra': 5, 'objects': 4, 'public': {'spectra': 3, 'objects': 2, 'programs': 2}}}


def _client():
    images = [{'tag': 'cosmos-v1.3', 'filter': f, 'tile': 'A1', 'pixel_scale': '30mas', 'extension': e, 'epoch': ''}
              for f in ('f444w', 'f200w') for e in ('sci', 'err')]
    spectra = [{'tag': 'nirspec-v1.0', 'spectrum_id': i + 1, 'spectrum_name': f's{i}', 'program_slug': p, 'observation': o,
                'is_public': p != 'ember', 'grating': g, 'cfpipe_version': '1.0.3', 'cal_version': '2.0.1',
                'crds_context': 'jwst_1464.pmap'}
               for i, (p, o, g) in enumerate([('glass', 'obs1', 'PRISM'), ('glass', 'obs2', 'PRISM'),
                                              ('jades', 'obs3', 'G395M'), ('ember', 'obs4', 'G140M'),
                                              ('ember', 'obs5', 'PRISM')])]
    objects = [{'tag': 'nirspec-v1.0', 'object_id': i + 1, 'object_name': f'o{i}', 'is_public': pub, 'redshift_quality': q}
               for i, (pub, q) in enumerate([(True, 4), (True, 0), (False, 4)])]
    # the records frozen with the release; another release's rows are not read
    observations = [{'tag': 'nirspec-v1.0', 'observation': n, 'jwst_program_id': pid}
                    for n, pid in (('obs1', 1324), ('obs2', 3073), ('obs3', 1210), ('obs4', 7076))]
    observations.append({'tag': 'nirspec-v0.9', 'observation': 'obs1', 'jwst_program_id': 9999})
    programs = [{'tag': 'nirspec-v1.0', 'program_slug': 'glass', 'program_name': 'GLASS'},
                {'tag': 'nirspec-v1.0', 'program_slug': 'jades', 'program_name': 'JADES'}]
    return FakePostgrest(tables={'dr_mosaics': images, 'dr_spectra': spectra, 'dr_objects': objects,
                                 'dr_observations': observations, 'dr_programs': programs})


def test_a_field_draft_says_which_filters_and_tiles_and_how_it_was_reduced():
    text = dr_draft.draft_page(_client(), FIELD, what_changed='Added F200W.', docs=[('reduction', 'NIRCam Pipeline')])
    assert 'instruments=NIRCam field=COSMOS' in text
    assert 'nircam=2 (F200W and F444W) tiles=1 area=148' in text
    assert '| F200W | A1 | 30mas | err, sci |' in text and '| F444W | A1 | 30mas | err, sci |' in text
    assert 'Added F200W.' in text
    assert 'nircam-software=`1.0.3` `2.0.1` `jwst_1464.pmap`' in text
    assert 'docs=[NIRCam Pipeline](docs/reduction)' in text
    assert 'name=COSMOS imaging release v1.3' in text        # named by its label, never the bare tag
    assert '### NIRCam' in text and 'MIRI' not in text       # an instrument the release lacks leaves nothing behind


def test_a_field_draft_has_a_part_for_each_instrument():
    client = _client()
    for row in client.tables['dr_mosaics']:
        row['instrument'] = 'nircam'
    client.tables['dr_mosaics'] += [{'tag': 'cosmos-v1.3', 'instrument': 'miri', 'filter': f, 'tile': 'B2',
                                     'pixel_scale': '60mas', 'extension': 'sci', 'epoch': ''} for f in ('f1000w', 'f770w')]
    both = {**FIELD, 'components': ['miri/cosmos', 'nircam/cosmos'],
            'counts': {'by_component': {**FIELD['counts']['by_component'],
                                        'miri/cosmos': {'area_arcmin2': 40.2, 'cfpipe_version': '1.0.5'}}}}
    text = dr_draft.draft_page(client, both)
    assert text.index('### NIRCam') < text.index('### MIRI')
    assert 'instruments=NIRCam and MIRI field=COSMOS' in text
    assert 'miri=2 (F770W and F1000W) tiles=1 area=40' in text      # by wavelength, in words and in the table
    assert text.index('| F770W | B2 | 60mas | sci |') < text.index('| F1000W | B2 | 60mas | sci |')
    assert 'nircam-software=`1.0.3` `2.0.1` `jwst_1464.pmap`' in text
    values = dr_draft.page_values(client, both)
    assert values['miri_pipeline_version'] == '`1.0.5`' and values['miri_cal_version'] == ''
    assert 'miri-software' not in text                       # a version is missing: the paragraph is left out
    assert '- MIRI: campfire-pipeline `1.0.5`.' in values['software']      # the one-block form says what is known
    # each instrument's reduction page is copied; one without a page yet copies nothing
    assert dr_draft.release_docs('imaging', dr_draft.release_instruments(both)) == (
        ('reduction/nircam.md', '01-reduction-nircam.md'), ('reduction/miri.md', '02-reduction-miri.md'))


def test_the_program_and_observation_tables_hold_the_public_programs_only():
    client = _client()
    quad = [[1.0, 2.0], [1.1, 2.0], [1.1, 2.1], [1.0, 2.1]]
    client.tables['dr_observations'][0].update(field='cosmos', pointings=[
        {'msametid': 1, 'msametfl': 'jw01324001001_01_msa.fits', 'visit_ids': ['01324001001'], 'jwst_program': 1324,
         'jwst_obs_ids': ['001'], 'ra_center': 150.1, 'dec_center': 2.2, 'pa_aper': 251.5, 'gratings': ['PRISM'],
         'filters': ['CLEAR'], 'n_exposures': 3, 'n_dithers': 3, 'exptime_total': 4377.0,
         'date_obs_start': '2023-01-02T03:04:05', 'date_obs_end': '2023-01-02T05:04:05', 'footprint': [quad] * 4},
        {'msametid': 2}])
    client.tables['dr_programs'][0].update(pi_name='T. Treu', cycle=1)
    programs, observations, pointings = dr_draft.program_tables(client, 'nirspec-v1.0')
    # one row per pointing of a public observation, numbered within it; the outline as 32 numbers
    assert [(p['observation'], p['pointing_id'], p['msametid']) for p in pointings] == [('obs1', 1, 1), ('obs1', 2, 2)]
    assert pointings[0]['footprint'] == [1.0, 2.0, 1.1, 2.0, 1.1, 2.1, 1.0, 2.1] * 4 and pointings[0]['exptime_total'] == 4377.0
    assert pointings[1]['footprint'] is None and pointings[1]['visit_ids'] is None      # a record without them
    # the proprietary program (ember) and its observations are in neither table
    assert [p['program_slug'] for p in programs] == ['glass', 'jades']
    assert [o['observation'] for o in observations] == ['obs1', 'obs2', 'obs3']
    assert programs[0] == {'program_slug': 'glass', 'program_name': 'GLASS', 'pi_name': 'T. Treu', 'cycle': 1, 'description': None,
                           'jwst_program_ids': [1324, 3073]}
    assert observations[0] == {'observation': 'obs1', 'program_slug': 'glass', 'field': 'cosmos', 'jwst_program_id': 1324,
                               'n_pointings': 2}
    # a record the config no longer has still gets its row, from what the spectra say
    assert observations[2] == {'observation': 'obs3', 'program_slug': 'jades', 'field': None, 'jwst_program_id': 1210,
                               'n_pointings': None}
    # the rows are the model's tables: every key is read by a column (pointings through their record's keys)
    from campfire import dr_ecsv
    for table, rows in (('programs', programs), ('observations', observations), ('pointings', pointings)):
        columns, values = dr_ecsv.table_values(table, rows)
        assert len(values) == len(rows)
    columns, values = dr_ecsv.table_values('pointings', pointings)
    row = dict(zip([c['name'] for c in columns], values[0]))
    assert (row['msa_metadata_id'], row['ra'], row['exposure_time'], row['jwst_program_id']) == (1, 150.1, 4377.0, 1324)


def test_a_nirspec_draft_counts_the_public_data():
    text = dr_draft.draft_page(_client(), NIRSPEC, docs=[('reduction', 'NIRSpec Pipeline')])
    assert 'spectra=3 objects=2 programs=2 observations=3 gratings=2 PRISM and 1 G395M' in text
    assert 'inspected=1 secure=1 probable=0 tentative=0 impossible=0' in text
    assert 'metadata=/releases/nirspec-v1.0/browse/metadata' in text      # the release's view, not the live page
    # the page is public: nothing of a proprietary program, in words or in numbers
    assert 'ember' not in text and 'obs4' not in text and 'G140M' not in text
    assert 'TODO: what changed since the previous release.' in text
    assert 'software=`1.0.3` `2.0.1` `jwst_1464.pmap`' in text
    assert 'docs=[NIRSpec Pipeline](docs/reduction)' in text
    assert text.startswith('<!-- Draft written by') and 'a test template' not in text


def test_many_software_versions_are_a_range():
    client = _client()
    for row, v in zip(client.tables['dr_spectra'], ('0.5.1', '0.10.0', 'v0.2', '0.6.1.dev12+g46e8959', '9.9')):
        row['cfpipe_version'] = v
        row['is_public'] = True
    client.tables['dr_programs'].append({'tag': 'nirspec-v1.0', 'program_slug': 'ember', 'program_name': 'EMBER'})
    values = dr_draft.page_values(client, NIRSPEC)
    assert values['pipeline_versions'] == '`v0.2` to `9.9` (5 versions)'      # by number: 0.10.0 after 0.6.1
    assert values['cal_versions'] == '`2.0.1`'


def test_the_default_page_is_a_template_and_its_unused_values_are_there_to_use():
    values = dr_draft.page_values(_client(), NIRSPEC)
    assert values['program_ids'] == '1210, 1324, 3073'
    # a release carries no photometry: no value names a photometric catalog
    assert 'photometry' not in values and 'photometry' not in dr_draft.PAGE_FIELDS['nirspec']
    text = dr_draft.draft_page(_client(), NIRSPEC, template='<!-- mine -->\n## Data\n\nJWST programs {{program_ids}}.\n\n'
                                                            'Method: {{method_docs}}.\n')
    assert '## Data\n\nJWST programs 1210, 1324, 3073.' in text and 'Method' not in text and 'mine' not in text
    # each scope's template names only placeholders the draft fills
    for scope, release in (('nirspec', NIRSPEC), ('imaging', FIELD)):
        assert dr_draft.PAGE_TEMPLATES[scope] and dr_draft.draft_page(_client(), release)


def test_write_draft_copies_the_site_docs_and_never_overwrites(tmp_path):
    site = tmp_path / 'site'
    (site / 'reduction').mkdir(parents=True)
    (site / 'reduction' / 'nircam.md').write_text('# NIRCam Pipeline\n\n' + 'How the mosaics are made. ' * 30, encoding='utf-8')
    out = tmp_path / 'cosmos-v1.3-page'

    made = dr_draft.write_draft(_client(), FIELD, out, what_changed='x', docs_source=site)
    assert made['created'] and made['docs'] == [('reduction-nircam', 'NIRCam Pipeline')]
    assert (out / 'docs' / '01-reduction-nircam.md').read_text(encoding='utf-8').startswith('# NIRCam Pipeline')
    # what was written is exactly what `dr page push` accepts
    doc = dr_page.collect_page_dir(out)
    assert [d['slug'] for d in doc.docs] == ['reduction-nircam'] and doc.assets == []

    (out / 'README.md').write_text('# mine\n', encoding='utf-8')
    again = dr_draft.write_draft(_client(), FIELD, out, docs_source=site)
    assert not again['created'] and (out / 'README.md').read_text(encoding='utf-8') == '# mine\n'
    # without a checkout there are no docs to copy, and the draft is still written
    bare = dr_draft.write_draft(_client(), FIELD, tmp_path / 'bare', docs_source=tmp_path / 'nowhere')
    assert bare['created'] and bare['docs'] == [] and not (tmp_path / 'bare' / 'docs').exists()


def test_a_docs_page_that_is_not_written_is_left_out_and_named(tmp_path):
    """A release freezes its docs as its method documentation: a stub or a page with a placeholder
    is not copied, and the draft names it, as it names a page that does not exist."""
    site = tmp_path / 'site'
    (site / 'reduction').mkdir(parents=True)
    written = '# NIRCam Pipeline\n\n' + 'How the mosaics are made. ' * 30
    (site / 'reduction' / 'nircam.md').write_text(written, encoding='utf-8')
    both = {**FIELD, 'components': ['miri/cosmos', 'nircam/cosmos']}
    made = dr_draft.write_draft(_client(), both, tmp_path / 'a', docs_source=site)
    assert made['docs'] == [('reduction-nircam', 'NIRCam Pipeline')]
    assert made['missing_docs'] == [('reduction/miri.md', 'no such page')]
    for text, reason in (('# FITS File Reference\n\n*Documentation coming soon.*\n', 'contains "coming soon"'),
                         (written + '\n[work in progress]\n', 'contains "work in progress"'),
                         ('# Title\n\nA line.\n', 'a stub'), ('   \n', 'empty')):
        assert dr_draft.unwritten_reason(text) == reason
        (site / 'reduction' / 'nircam.md').write_text(text, encoding='utf-8')
        out = tmp_path / reason.replace(' ', '-').replace('"', '')
        made = dr_draft.write_draft(_client(), FIELD, out, docs_source=site)
        assert made['docs'] == [] and made['missing_docs'] == [('reduction/nircam.md', reason)] and not (out / 'docs').exists()
    assert dr_draft.unwritten_reason(written) is None


def test_the_release_page_step_drafts_asks_and_pushes(tmp_path, monkeypatch):
    pushed = []
    monkeypatch.setattr(dr_page, 'push_page',
                        lambda sb, s3, bucket, tag, d, **k: pushed.append((tag, str(d))) or {'docs': 1})
    monkeypatch.setattr(dr_draft, 'site_docs_dir', lambda: None)
    out = tmp_path / 'page'

    @main_cli.click.command()
    @main_cli.click.option('--yes', is_flag=True)
    def run(yes):
        main_cli._release_page_step(_client(), None, None, FIELD, str(out), yes=yes)

    res = CliRunner().invoke(run, [], input='n\n')            # drafted, then declined: nothing pushed
    assert 'Release page drafted' in res.output and 'Not pushed' in res.output and pushed == []
    res = CliRunner().invoke(run, ['--yes'])                    # the directory exists now: pushed as it is
    assert pushed == [('cosmos-v1.3', str(out))] and 'Release page set' in res.output
    # a release that already has a page, and no local directory, is left alone
    pushed.clear()
    main_cli._release_page_step(_client(), None, None, {**FIELD, 'page_md': '# set'}, str(tmp_path / 'none'), yes=True)
    assert pushed == [] and not (tmp_path / 'none').exists()


def test_authors_are_shown_and_set_in_order(monkeypatch):
    calls = []

    def set_authors(params):
        calls.append(params)
        return {'tag': params['p_tag'], 'authors': params['p_authors']}
    sb = FakePostgrest(tables={'dr_releases': [{'tag': 'cosmos-v1.3', 'state': 'published',
                                                'authors': [{'name': 'Ada Lovelace'}, {'name': 'Grace Hopper'}]}]},
                       rpc_handlers={'dr_set_authors': set_authors})
    monkeypatch.setattr(main_cli, '_dr_client', lambda local, what: ({}, sb))
    res = CliRunner().invoke(main_cli.cli, ['dr', 'authors', 'cosmos-v1.3'])
    assert res.exit_code == 0 and 'cosmos-v1.3: Ada Lovelace; Grace Hopper' in res.output
    res = CliRunner().invoke(main_cli.cli, ['dr', 'authors', 'cosmos-v1.3', '--set', 'Grace Hopper;  Ada Lovelace ;'])
    assert res.exit_code == 0 and 'Grace Hopper; Ada Lovelace' in res.output
    assert calls == [{'p_tag': 'cosmos-v1.3', 'p_authors': [{'name': 'Grace Hopper'}, {'name': 'Ada Lovelace'}]}]
    assert D.author_names({'authors': None}) == []


def test_the_tables_are_the_frozen_records_and_a_release_without_them_is_refused():
    import pytest
    client = _client()
    # the live tables say something else by now; they are never read
    client.tables['programs'] = [{'program_slug': 'glass', 'program_name': 'EDITED AFTER THE FREEZE'}]
    client.tables['observations'] = [{'observation': 'obs1', 'jwst_program_id': 1, 'pointings': [{'msametid': 9}] * 5}]
    client.tables['shutters'] = []
    client.tables['dr_shutters'] = [
        {'tag': 'nirspec-v1.0', 'shutter_id': 2, 'target_name': 't-ember', 'observation': 'obs4'},      # a proprietary target's
        {'tag': 'nirspec-v1.0', 'shutter_id': 1, 'target_name': 't-glass', 'observation': 'obs1', 'ra': 150.0, 'dec': 2.0},
        {'tag': 'nirspec-v0.9', 'shutter_id': 3, 'target_name': 't-glass', 'observation': 'obs1'}]      # another release's
    for s, target in zip(client.tables['dr_spectra'], ('t-glass', 't-glass2', 't-jades', 't-ember', 't-ember2')):
        s['target_name'] = target
    programs, observations, _ = dr_draft.program_tables(client, 'nirspec-v1.0')
    assert programs[0]['program_name'] == 'GLASS' and observations[0]['jwst_program_id'] == 1324
    assert observations[0]['n_pointings'] is None
    shutters = dr_draft.shutter_rows(client, 'nirspec-v1.0')
    assert [(r['shutter_id'], r['target_name'], r['ra']) for r in shutters] == [(1, 't-glass', 150.0)]
    from campfire import dr_ecsv
    assert len(dr_ecsv.table_values('shutters', shutters)[1]) == 1      # the model's columns, and nothing else
    assert [p['program_name'] for p in dr_draft.public_programs(client, 'nirspec-v1.0')] == ['GLASS', 'JADES']
    # frozen before the records were frozen with a release: re-freeze, never the live tables
    client.tables['dr_programs'] = []
    for build in (dr_draft.program_tables, dr_draft.public_programs):
        with pytest.raises(dr_draft.RecordsNotFrozen, match='re-freeze'):
            build(client, 'nirspec-v1.0')


def test_a_copied_page_leaves_out_its_live_parts(tmp_path):
    site, words = tmp_path / 'site', 'word ' * 200 + 'end.'
    (site / 'inspection').mkdir(parents=True)
    (site / 'inspection/flags.md').write_text(
        f'# Do Not Use\n\n{words}\n\n<!-- live -->\n\nIn the portal.\n\n<!-- /live -->\n\n## After\n\nText.\n'
        '\n<!-- live -->\n\n## Tags\n\n<!-- /live -->\n')
    dr_draft.copy_site_docs('nirspec', tmp_path / 'draft', source=site)
    assert (tmp_path / 'draft/docs/04-flags.md').read_text() == f'# Do Not Use\n\n{words}\n\n## After\n\nText.\n'
