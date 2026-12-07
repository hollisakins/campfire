"""The Zenodo record of a release (``campfire/dr_record.py``): its description
from the template and the release's page, the Markdown it is converted from,
and the review point of the publish sequence, against the in-process
stand-in for Zenodo and a release held in memory (``deposit_fakes``).

What is held here: the template fills its placeholders and drops what is
empty, and refuses a placeholder it does not know; the rehearsal marking is
added when the record is sent, so no edit removes it; everything that is not
Markdown is escaped and links point where the portal serves them; a publish
stops at the review, deposits exactly what was approved (from any machine),
and refuses a folder whose fixed keys were changed; a published record's
metadata is edited and saved, and an edit that stopped half way is finished.
"""
import fnmatch
import importlib.resources
import json
import tomllib
from pathlib import Path

import pytest
from click.testing import CliRunner

from campfire import cli as main_cli
from campfire import dr_deposit
from campfire import dr_record as rec
from campfire import zenodo as zn

from .deposit_fakes import ReleaseDb
from .test_dr_deposit import TOKEN, client_of, fake_zenodo, honest_fetch

PYTHON = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    monkeypatch.setattr('campfire.transient._sleep', lambda s: None)


@pytest.fixture
def z():
    with fake_zenodo.FakeZenodo() as server:
        yield server


SPEC = {'tag': 'nirspec-v1.0', 'scope': 'nirspec', 'field': None, 'version_label': 'v1.0',
        'components': ['nirspec', 'photometry/cosmos/COSMOS v1.2'],
        'counts': {'public': {'spectra': 1234, 'objects': 1100, 'programs': 12}, 'spectra': 9999},
        'authors': [{'name': 'Akins, Hollis', 'orcid': '0000-0003-3596-8794'}, {'name': 'Casey, Caitlin'}],
        'published_at': '2026-12-06T00:00:00+00:00', 'doi': '10.5281/zenodo.123',
        'page_md': '<!-- Draft. Delete this comment. -->\n\n## What is in this release\n\nSpectra of '
                   '[CEERS](/releases/nirspec-v1.0/browse/metadata/programs/ceers).\n'}
FIELD = {'tag': 'a2744-v0.3', 'scope': 'imaging', 'field': 'a2744', 'version_label': 'v0.3',
         'components': ['miri/a2744', 'nircam/a2744'],
         'counts': {'public': {'spectra': 0}, 'by_component': {
             'nircam/a2744': {'mosaics': 8, 'area_arcmin2': 148.356181},
             'miri/a2744': {'mosaics': 4, 'area_arcmin2': 21.4}}},
         'authors': [{'name': 'Admin User'}], 'published_at': '2026-12-06T00:00:00+00:00', 'doi': None,
         'page_md': ''}


# -- the template --------------------------------------------------------------
SPEC_FACTS = {'n_spectra': '1,234', 'n_objects': '1,100', 'n_programs': '12', 'n_observations': '30',
              'gratings': '1,000 PRISM and 234 G395M', 'n_inspected': '900', 'n_secure': '700', 'n_probable': '100',
              'n_tentative': '60', 'n_impossible': '40', 'program_ids': '1345, 2565', 'what_changed': '',
              'pipeline_versions': '`1.0.3`', 'jwst_versions': '`2.0.1`', 'crds_contexts': '`jwst_1464.pmap`', 'method_docs': '[NIRSpec Pipeline](docs/reduction)'}


def test_a_spectroscopy_record_says_what_the_release_is():
    record = rec.default_record(SPEC, {'doi': '10.5281/zenodo.123'}, SPEC_FACTS)
    text = record['description_md']
    assert 'This record is CAMPFIRE NIRSpec data release v1.0.' in text
    # its own prose over the public numbers, never the totals over every program
    assert ('This release holds 1,234 spectra of 1,100 objects, from 12 programs and 30 observations. '
            'By grating: 1,000 PRISM and 234 G395M.') in text
    assert '900 of the objects have a visually inspected redshift: 700 secure' in text
    assert '9,999' not in text
    # the release's page is not the record's body: the template's words are
    assert 'Spectra of [CEERS]' not in text and '<!--' not in text
    assert rec.description_values(SPEC, None)['page'].startswith('## What is in this release')    # there to use
    assert '### What changed' not in text                 # no notes: the heading goes with them
    order = [text.index(s) for s in ('This record is CAMPFIRE', '## What is in this release', '## Reduction',
                                     '## Getting the data', '## Citing', '## Links')]
    assert order == sorted(order)
    assert 'sh download.sh' in text and 'campfire-nirspec-v1.0.tar.gz' in text and 'may be retired' in text
    assert '> Akins, Hollis, Casey, Caitlin (December 2026). CAMPFIRE NIRSpec data release v1.0. doi:10.5281/zenodo.123' in text
    assert 'the program IDs are: 1345, 2565.' in text
    assert 'https://campfire-jwst.org/releases/nirspec-v1.0' in text
    assert 'https://campfire-jwst.org/api/v1/dr/nirspec-v1.0/files' in text
    assert record['title'] == 'CAMPFIRE NIRSpec data release v1.0'
    assert record['creators'] == [{'name': 'Akins, Hollis', 'orcid': '0000-0003-3596-8794'}, {'name': 'Casey, Caitlin'}]
    assert record['keywords'] == ['JWST', 'CAMPFIRE', 'NIRSpec', 'data release']
    # the one-phrase summary is still a placeholder
    assert (rec.description_values(SPEC, None)['summary']
            == '1,234 spectra of 1,100 objects from 12 programs, cross-matched to 1 photometric catalog')


def test_an_imaging_record_names_its_instruments_and_drops_what_is_empty():
    mosaics = {'mosaics': {'nircam': {'filters': 8, 'tiles': 2}, 'miri': {'filters': 4, 'tiles': 1}}}
    phrase = rec.summary(FIELD, mosaics)
    assert phrase == ('NIRCam mosaics in 8 filters on 2 tiles covering 148 arcmin² and MIRI mosaics in 4 filters '
                      'on 1 tile covering 21 arcmin²')
    facts = {'instruments': 'NIRCam and MIRI', 'field': 'A2744', 'nircam_n_filters': '8', 'nircam_filters': 'F115W and F444W',
             'nircam_n_tiles': '2', 'nircam_area': '148', 'nircam_table': '| Filter |\n|---|\n| F115W |'}
    record = rec.default_record(FIELD, None, facts)
    text = record['description_md']
    assert 'This record is CAMPFIRE A2744 imaging v0.3.' in text
    assert 'This release holds NIRCam and MIRI imaging of the A2744 field.' in text
    assert 'NIRCam mosaics in 8 filters (F115W and F444W) on 2 tiles, covering 148 arcmin².' in text and '| F115W |' in text
    assert '### MIRI' not in text                         # nothing known of it: its heading and paragraph go
    assert 'program IDs' not in text                      # none known: the paragraph goes, the section stays
    assert '## Citing' in text and 'Cite this release as:' in text
    assert '## Reduction' not in text and '\n\n\n' not in text       # nothing to say there: no heading, no gap
    assert rec.PLACEHOLDER_DOI in text                    # no DOI reserved yet
    assert record['keywords'] == ['JWST', 'CAMPFIRE', 'imaging', 'data release', 'A2744', 'NIRCam', 'MIRI']
    # the programs behind the mosaics, once the bundle recorded them
    known = rec.default_record(FIELD, None, {**facts, 'program_ids': '1837, 2561'})['description_md']
    assert 'To acknowledge the observations in this release, the program IDs are: 1837, 2561.' in known
    # without the frozen mosaic index, the counts alone
    assert rec.summary(FIELD, {}).startswith('8 NIRCam mosaics covering 148 arcmin² and 4 MIRI mosaics')


def test_the_facts_come_from_the_frozen_records():
    db = ReleaseDb('imaging-field')
    db.client.tables['dr_mosaics'] = [
        {'tag': db.tag, 'instrument': i, 'filter': f, 'tile': t, 'pixel_scale': '30mas', 'extension': 'sci', 'epoch': ''}
        for i, f, t in (('nircam', 'f444w', 'a'), ('nircam', 'f444w', 'b'), ('nircam', 'f150w', 'a'), ('miri', 'f770w', 'a'))]
    db.release['bundle'] = {'tables': {'mosaic_inputs': {'program_ids': ['1837', '2561']}}}
    facts = rec.record_facts(db.client, db.release)
    assert facts['instruments'] == 'NIRCam and MIRI' and facts['filters'] == 'F150W, F444W and F770W'
    assert facts['n_filters'] == '3' and facts['program_ids'] == '1837, 2561'
    assert 'NIRCam mosaics in 2 filters on 2 tiles' in facts['summary'] and 'MIRI mosaics in 1 filter on 1 tile' in facts['summary']
    assert 'TODO' not in facts['what_changed']             # a record never carries a draft's reminders
    spec = ReleaseDb('spectroscopy')
    facts = rec.record_facts(spec.client, spec.release)
    assert facts['program_ids'] == '1345, 1871, 3073' and facts['n_programs'] == '3'
    assert set(facts) <= set(rec.description_fields('nirspec'))


def test_a_section_with_nothing_left_goes_and_an_unknown_placeholder_is_refused():
    template = ('<!-- {{documented}} -->\nLead {{a}}.\n\n## Empty\n\n{{b}}\n\n### Also empty\n\n- {{b}}\n\n'
                '## Kept\n\nText {{c}}\n')
    out = rec.render_template(template, {'a': 'one', 'b': '  ', 'c': 'with {{a}} inside'})
    assert out == 'Lead one.\n\n## Kept\n\nText with {{a}} inside\n'      # a value is never expanded again
    with pytest.raises(rec.TemplateError, match=r'unknown placeholder \{\{summry\}\}'):
        rec.render_template('It holds {{summry}}.', {'summary': 'x'})


def test_the_shipped_templates_document_their_placeholders_and_are_packaged():
    from campfire import dr_draft
    shipped = [(rec.DESCRIPTION_TEMPLATES[scope], rec.description_fields(scope)) for scope in ('nirspec', 'imaging')]
    shipped += [(dr_draft.PAGE_TEMPLATES[scope], dr_draft.PAGE_FIELDS[scope]) for scope in ('nirspec', 'imaging')]
    shipped += [(rec.UMBRELLA_TEMPLATE, rec.UMBRELLA_FIELDS)]
    for name, fields in shipped:
        text = rec.load_template(name)
        header = text[:text.index('-->')]
        used = set(rec._PLACEHOLDER.findall(rec.strip_comments(text)))
        assert used <= set(fields), (name, used - set(fields))
        for f in fields:                                   # every placeholder is described in the header
            if f.startswith(('miri_', 'acswfc_', 'wfc3ir_')):      # said once, for nircam_, with the other prefixes named
                assert f.split('_', 1)[0] + '_' in header
                continue
            assert '{{' + f + '}}' in header, (name, f)
        rec.render_template(text, {f: 'x' for f in fields})
        # the installed package reads it, and the package data ships it
        assert (importlib.resources.files('campfire') / 'data' / name).read_text(encoding='utf-8') == text
    globs = tomllib.loads((PYTHON / 'pyproject.toml').read_text())['tool']['setuptools']['package-data']['campfire']
    for path in (PYTHON / 'campfire' / 'data').iterdir():
        assert any(fnmatch.fnmatch(f"data/{path.name}", g) for g in globs), path.name


# -- Markdown to HTML ----------------------------------------------------------
def test_markdown_is_converted_and_everything_else_escaped():
    out = rec.markdown_to_html('A <script>alert(1)</script> & "q" **bold** *it* `a<b` snake_case_name\n'
                               '<b>raw</b>\n\n<!-- hidden -->\n\n```\n<code> & more\n```\n', tag='t')
    assert '<script>' not in out and '&lt;script&gt;alert(1)&lt;/script&gt;' in out and '&amp;' in out
    assert '<strong>bold</strong>' in out and '<em>it</em>' in out and '<code>a&lt;b</code>' in out
    assert 'snake_case_name' in out and '&lt;b&gt;raw&lt;/b&gt;' in out and 'hidden' not in out
    assert '<pre><code>&lt;code&gt; &amp; more</code></pre>' in out
    assert rec.markdown_to_html('\\*not emphasis\\*') == '<p>*not emphasis*</p>'


def test_links_point_where_the_portal_serves_them():
    out = rec.markdown_to_html(
        '[program](/releases/t/browse/metadata/programs/ceers), [method](docs/01-reduction.md#steps), '
        '[figure](figure.png), [x](javascript:alert(1)), [site](https://example.org/a?b=1&c=2), <https://x.org>, '
        'see https://y.org/p.\n\n![a plot](figure.png)\n\n![remote](https://example.org/i.png)', tag='t',
        site_url='https://campfire-jwst.org')
    assert '<a href="https://campfire-jwst.org/releases/t/browse/metadata/programs/ceers">program</a>' in out
    assert '<a href="https://campfire-jwst.org/releases/t/docs/reduction#steps">method</a>' in out
    assert 'figure</a>' not in out and ', figure,' in out                # relative to the page: its text only
    assert 'javascript' not in out and ', x,' in out
    assert '<a href="https://example.org/a?b=1&amp;c=2">site</a>' in out
    assert '<a href="https://x.org">https://x.org</a>' in out and '<a href="https://y.org/p">https://y.org/p</a>.' in out
    assert 'a plot' not in out and 'figure.png' not in out               # a page figure Zenodo cannot show
    assert '<a href="https://example.org/i.png">remote</a>' in out


def test_lists_tables_and_quotes():
    from campfire.dr_draft import _table
    table = '\n'.join(_table(['Program', 'JWST program ID'], [['[CEERS](/releases/t/x)', '1345'], ['a | b', '—']]))
    out = rec.markdown_to_html(f"{table}\n\n- one\n- two\n  - nested\n\n1. first\n2. second\n\n> quoted **text**\n",
                               tag='t')
    assert ('<table><tbody><tr><th>Program</th><th>JWST program ID</th></tr><tr><td><a '
            'href="https://campfire-jwst.org/releases/t/x">CEERS</a></td><td>1345</td></tr>') in out
    assert '<ul><li>one</li><li>two<ul><li>nested</li></ul></li></ul>' in out
    assert '<ol><li>first</li><li>second</li></ol>' in out
    assert '<blockquote><p>quoted <strong>text</strong></p></blockquote>' in out
    assert rec.markdown_to_html('# Title\n\nPara one\nline two.\n\n---\n') == \
        '<h1>Title</h1><p>Para one\nline two.</p><hr>'


# -- what is sent ------------------------------------------------------------------
def test_the_rehearsal_marking_cannot_be_edited_away():
    record = {'description_md': 'Edited, no notice.', 'title': 'A title of my own', 'creators': [{'name': 'A'}],
              'keywords': ['JWST']}
    fixed = rec.fixed_values(SPEC, {'doi': '10.5072/zenodo.9', 'sandbox': True, 'planned_published_at': '2026-12-06T10:00:00+00:00'},
                             umbrella_doi='10.5072/zenodo.7', community='campfire')
    meta = rec.zenodo_metadata(record, fixed)
    assert meta['title'] == '[REHEARSAL] A title of my own'
    assert meta['description'].startswith(rec.REHEARSAL_NOTICE) and 'Edited, no notice.' in meta['description']
    assert rec.zenodo_metadata({**record, 'title': '[REHEARSAL] Mine'}, fixed)['title'] == '[REHEARSAL] Mine'
    assert {'identifier': '10.5072/zenodo.7', 'relation': 'isPartOf', 'scheme': 'doi'} in meta['related_identifiers']
    assert meta['prereserve_doi'] is True and 'doi' not in meta and meta['publication_date'] == '2026-12-06'
    real = rec.fixed_values(SPEC, {'doi': '10.5281/zenodo.9'})
    assert rec.zenodo_metadata(record, real)['title'] == 'A title of my own'
    update = rec.zenodo_metadata(record, real, update=True)
    assert update['doi'] == '10.5281/zenodo.9' and 'prereserve_doi' not in update


# -- the review folder ---------------------------------------------------------------
def _proposal(**over):
    return {'description_md': 'Proposed text.\n', 'title': 'CAMPFIRE NIRSpec data release v1.0',
            'creators': [{'name': 'A'}], 'keywords': ['JWST'], **over}


def _fixed(doi='10.5072/zenodo.9'):
    return rec.fixed_values(SPEC, {'doi': doi, 'sandbox': True, 'planned_published_at': '2026-12-06T00:00:00+00:00'})


def test_the_review_writes_the_folder_then_reads_it_back(tmp_path):
    folder = tmp_path / 'r'
    assert rec.review(folder, _proposal(), _fixed()) is None
    assert {p.name for p in folder.iterdir()} == {'description.md', 'record.json', 'preview.html', '.zenodo-record.json'}
    doc = json.loads((folder / 'record.json').read_text())
    assert set(doc['editable']) == {'title', 'creators', 'keywords'}
    assert {'doi', 'license', 'publication_date', 'related_identifiers', 'rehearsal', 'version'} <= set(doc['fixed'])
    assert '[REHEARSAL] CAMPFIRE' in (folder / 'preview.html').read_text()
    # run again unedited: approved as proposed
    assert rec.review(folder, _proposal(), _fixed()) == _proposal()
    # edited: the edits are what is approved
    (folder / 'description.md').write_text('My own words.\n')
    doc['editable']['title'] = 'My title'
    (folder / 'record.json').write_text(json.dumps(doc))
    assert rec.review(folder, _proposal(), _fixed()) == _proposal(description_md='My own words.\n', title='My title')


@pytest.mark.parametrize('edit, message', [
    (lambda d: d['fixed'].update(doi='10.5072/zenodo.1'), "fixed.doi was changed"),
    (lambda d: d['fixed'].update(license='cc0-1.0'), "fixed.license was changed"),
    (lambda d: d['fixed'].pop('publication_date'), "fixed.publication_date was removed"),
    (lambda d: d['fixed'].update(related_identifiers=[]), "fixed.related_identifiers was changed"),
    (lambda d: d['fixed'].update(rehearsal=False), "fixed.rehearsal was changed"),
    (lambda d: d['editable'].pop('title'), "editable.title is missing"),
    (lambda d: d['editable'].update(subtitle='x'), "editable.subtitle is not a key"),
    (lambda d: d['editable'].update(creators=[]), "creators must be a non-empty list"),
    (lambda d: d['editable'].update(creators=[{'name': 'A', 'orcid': 'nope'}]), "is not an ORCID iD"),
    (lambda d: d['editable'].update(keywords='JWST'), "keywords must be a list"),
])
def test_an_edited_record_is_checked(tmp_path, edit, message):
    rec.review(tmp_path, _proposal(), _fixed())
    doc = json.loads((tmp_path / 'record.json').read_text())
    edit(doc)
    (tmp_path / 'record.json').write_text(json.dumps(doc))
    with pytest.raises(rec.ReviewError, match=message):
        rec.review(tmp_path, _proposal(), _fixed())


def test_a_broken_folder_is_said(tmp_path):
    rec.review(tmp_path, _proposal(), _fixed())
    (tmp_path / 'description.md').write_text('<!-- only a comment -->\n\n')
    with pytest.raises(rec.ReviewError, match='description.md is empty'):
        rec.review(tmp_path, _proposal(), _fixed())
    (tmp_path / 'description.md').write_text('Fine.\n')
    (tmp_path / 'record.json').write_text('{"editable": ')
    with pytest.raises(rec.ReviewError, match='not valid JSON'):
        rec.review(tmp_path, _proposal(), _fixed())


def test_an_edit_is_never_overwritten(tmp_path):
    rec.review(tmp_path, _proposal(), _fixed())
    (tmp_path / 'description.md').write_text('Edits made for another DOI.\n')
    with pytest.raises(rec.ReviewError, match='description.md, edited since CAMPFIRE wrote it'):
        rec.review(tmp_path, _proposal(), _fixed('10.5072/zenodo.10'))
    assert (tmp_path / 'description.md').read_text() == 'Edits made for another DOI.\n'
    # files CAMPFIRE did not write are not overwritten either
    other = tmp_path / 'other'
    other.mkdir()
    (other / 'record.json').write_text('{}')
    with pytest.raises(rec.ReviewError, match='record.json'):
        rec.review(other, _proposal(), _fixed())


def test_a_changed_proposal_is_shown_again_unless_it_was_edited(tmp_path):
    said = []
    rec.review(tmp_path, _proposal(), _fixed())
    # the page changed before the owner ran again, and nothing was edited: shown again, not approved
    assert rec.review(tmp_path, _proposal(description_md='New page.\n'), _fixed(), log=said.append) is None
    assert (tmp_path / 'description.md').read_text() == 'New page.\n' and 'written again' in said[-1]
    # edited, then the proposal changed: the edits are approved, and that is said
    (tmp_path / 'description.md').write_text('Mine.\n')
    out = rec.review(tmp_path, _proposal(description_md='Newer page.\n'), _fixed(), log=said.append)
    assert out['description_md'] == 'Mine.\n' and 'edited files are used' in said[-1]


# -- the publish sequence stops at the review ------------------------------------------
def publish(db, z, folder, **kw):
    return dr_deposit.run_publish(db.client, db.s3, 'data', db.tag, zenodo=client_of(z), fetch=honest_fetch(db),
                                  review_dir=folder, **kw)


def test_a_publish_stops_for_the_review_and_deposits_what_was_approved(z, tmp_path):
    db = ReleaseDb('spectroscopy')
    for row in db.client.tables['dr_spectra']:      # the fixture's frozen rows are cut down; a real one names its grating
        row['grating'] = 'PRISM'
    folder = tmp_path / f'{db.tag}-zenodo'
    out = publish(db, z, folder)
    assert out['stopped'] == 'review' and out['steps'] == ['reserve', 'build', 'check']
    d = db.deposit()
    assert d['checks_passed'] and not d['reviewed_at'] and d['record_metadata'] is None
    assert z.count('PUT', r'/api/files/') == 0 and not z.published() and db.release['state'] == 'ready'
    proposed = (folder / 'description.md').read_text()
    assert 'This release holds 4 spectra' in proposed and d['doi'] in proposed
    assert db.release['page_md'].split('\n\n', 1)[1] not in proposed      # the page is not the record's body
    assert '1345, 1871, 3073' in proposed
    # the owner edits the text and the title, and removes what marks a rehearsal: it comes back
    (folder / 'description.md').write_text('# Our release\n\nWords the owner wrote.\n')
    doc = json.loads((folder / 'record.json').read_text())
    doc['editable']['title'] = 'CAMPFIRE spectroscopy, first release'
    doc['editable']['creators'] = [{'name': 'Akins, Hollis', 'affiliation': 'UT Austin'}]
    (folder / 'record.json').write_text(json.dumps(doc))
    out = publish(db, z, folder)
    assert out['release']['state'] == 'published' and 'stopped' not in out
    meta = z.published()[0]['metadata']
    assert meta['title'] == '[REHEARSAL] CAMPFIRE spectroscopy, first release'
    assert meta['description'] == rec.REHEARSAL_NOTICE + '<h1>Our release</h1><p>Words the owner wrote.</p>'
    assert meta['creators'] == [{'name': 'Akins, Hollis', 'affiliation': 'UT Austin'}]
    assert meta['version'] == 'v0.1' and meta['license'] == 'cc-by-4.0'
    # what was approved is saved with the release
    saved = db.deposit()['record_metadata']
    assert saved['description_md'] == '# Our release\n\nWords the owner wrote.\n'
    assert saved['title'] == 'CAMPFIRE spectroscopy, first release' and db.deposit()['reviewed_at']


def test_a_resume_on_another_machine_deposits_the_saved_record(z, tmp_path, monkeypatch):
    db = ReleaseDb('spectroscopy')
    folder = tmp_path / 'laptop'
    publish(db, z, folder)
    (folder / 'description.md').write_text('Approved on the laptop.\n')
    out = publish(db, z, folder, stop_after='review')
    assert out['steps'][-1] == 'review' and db.deposit()['reviewed_at']
    # the template changes meanwhile: a resume elsewhere sends the approved words, never a new render
    monkeypatch.setattr(rec, 'load_template', lambda name: 'Another template for {{release_name}}.\n')
    elsewhere = tmp_path / 'desktop'
    out = publish(db, z, elsewhere, stop_after='deposit')
    assert not elsewhere.exists()
    meta = z.published()[0]['metadata']
    assert meta['description'] == rec.REHEARSAL_NOTICE + '<p>Approved on the laptop.</p>'


def test_a_page_edited_after_the_review_takes_the_review_back(z, tmp_path):
    """The bundle carries the page: built again with other bytes, its review is taken back. The record
    does not quote the page, so the folder still holds what was approved and the next run approves it again."""
    db = ReleaseDb('spectroscopy')
    folder = tmp_path / 'r'
    publish(db, z, folder)
    publish(db, z, folder, stop_after='review')
    approved = db.deposit()['record_metadata']
    db.release['page_md'] += '\n\nAn edit after the review.\n'
    out = publish(db, z, folder)
    assert 'review' in out['steps'] and out['release']['state'] == 'published'      # reviewed again, from the folder
    assert db.deposit()['record_metadata'] == approved


def test_without_review_the_proposal_is_deposited(z, tmp_path):
    db = ReleaseDb('imaging-field')
    out = publish(db, z, None, review=False)
    assert out['release']['state'] == 'published'
    saved = db.deposit()['record_metadata']
    assert saved == rec.default_record(db.release | {'doi': db.release['doi'], 'published_at': db.deposit()['planned_published_at']},
                                       db.deposit(), rec.record_facts(db.client, db.release))
    meta = z.published()[0]['metadata']
    assert meta['keywords'] == ['JWST', 'CAMPFIRE', 'imaging', 'data release', 'A2744', 'NIRCam', 'MIRI']
    assert 'A2744 imaging' in meta['description'] and 'the program IDs are: 2561.' in meta['description']


def test_a_folder_that_fails_its_checks_stops_before_the_deposit(z, tmp_path):
    db = ReleaseDb('spectroscopy')
    folder = tmp_path / 'r'
    publish(db, z, folder)
    doc = json.loads((folder / 'record.json').read_text())
    doc['fixed']['license'] = 'cc0-1.0'
    (folder / 'record.json').write_text(json.dumps(doc))
    with pytest.raises(dr_deposit.DepositError, match='fixed.license was changed'):
        publish(db, z, folder)
    assert not db.deposit()['reviewed_at'] and z.count('PUT', r'/api/files/') == 0


def test_the_deposit_refuses_an_unreviewed_record(z):
    db = ReleaseDb('spectroscopy')
    dr_deposit.run_publish(db.client, db.s3, 'data', db.tag, zenodo=client_of(z), fetch=honest_fetch(db),
                           stop_after='check', review=False)
    with pytest.raises(dr_deposit.DepositError, match='not reviewed'):
        dr_deposit.deposit(db.client, db.s3, 'data', client_of(z), db.release, db.deposit())
    with pytest.raises(Exception, match='after its metadata is reviewed'):
        db.client.rpc('dr_deposit_set', {'p_tag': db.tag, 'p_patch': {'step': 'deposited'}}).execute()


# -- preview -------------------------------------------------------------------------
def test_a_preview_writes_the_folder_and_touches_nothing(tmp_path):
    db = ReleaseDb('spectroscopy')
    out = dr_deposit.preview_record(db.client, db.tag, tmp_path / 'p', sandbox=False)
    assert out['doi'] == rec.PLACEHOLDER_DOI and not out['saved']
    text = (tmp_path / 'p' / 'description.md').read_text()
    assert rec.PLACEHOLDER_DOI in text and '[REHEARSAL]' not in (tmp_path / 'p' / 'preview.html').read_text()
    assert '<h2>Getting the data</h2>' in (tmp_path / 'p' / 'preview.html').read_text()
    assert db.deposit() is None and not db.client.rpcs
    # an edited preview of the same DOI keeps the edits; preview.html shows them
    (tmp_path / 'p' / 'description.md').write_text('Draft of mine.\n')
    again = dr_deposit.preview_record(db.client, db.tag, tmp_path / 'p', sandbox=False)
    assert again['kept_edits'] and 'Draft of mine.' in (tmp_path / 'p' / 'preview.html').read_text()
    assert (tmp_path / 'p' / 'description.md').read_text() == 'Draft of mine.\n'


def test_the_preview_command(monkeypatch, tmp_path, z):
    db = ReleaseDb('imaging-field')
    monkeypatch.setattr(main_cli, '_dr_client', lambda local, what: ({}, db.client))
    monkeypatch.chdir(tmp_path)
    res = CliRunner().invoke(main_cli.cli, ['dr', 'deposit', 'preview', db.tag])
    assert res.exit_code == 0, res.output
    assert f'{db.tag}-zenodo-preview/' in res.output and 'placeholder' in res.output
    assert (tmp_path / f'{db.tag}-zenodo-preview' / 'preview.html').exists()
    # once approved, the preview shows the saved record with its DOI
    dr_deposit.run_publish(db.client, db.s3, 'data', db.tag, zenodo=client_of(z), fetch=honest_fetch(db),
                           stop_after='review', review=False)
    res = CliRunner().invoke(main_cli.cli, ['dr', 'deposit', 'preview', db.tag, '--dir', 'later'])
    assert res.exit_code == 0 and 'approved' in res.output and 'placeholder' not in res.output
    assert db.deposit()['doi'] in (tmp_path / 'later' / 'description.md').read_text()


# -- after publication ------------------------------------------------------------------
def test_a_published_record_is_edited_and_saved(z, tmp_path):
    db = ReleaseDb('spectroscopy')
    dr_deposit.run_publish(db.client, db.s3, 'data', db.tag, zenodo=client_of(z), fetch=honest_fetch(db), review=False)
    record = z.published()[0]
    files, doi = dict(record['files']), record['doi']
    folder = tmp_path / 'u'
    assert dr_deposit.update_record(db.client, client_of(z), db.tag, folder)['written'] == folder
    assert dr_deposit.update_record(db.client, client_of(z), db.tag, folder)['unchanged']
    assert z.count('POST', r'/actions/edit$') == 0
    (folder / 'description.md').write_text('An erratum: see the release page.\n')
    doc = json.loads((folder / 'record.json').read_text())
    doc['editable']['keywords'].append('erratum')
    (folder / 'record.json').write_text(json.dumps(doc))
    out = dr_deposit.update_record(db.client, client_of(z), db.tag, folder)
    assert out['updated']
    record = z.published()[0]
    assert record['state'] == 'done' and record['doi'] == doi and record['files'] == files
    assert record['metadata']['description'] == rec.REHEARSAL_NOTICE + '<p>An erratum: see the release page.</p>'
    assert record['metadata']['keywords'][-1] == 'erratum' and record['metadata']['title'].startswith('[REHEARSAL] ')
    d = db.deposit()
    assert d['record_metadata']['description_md'] == 'An erratum: see the release page.\n' and d['metadata_updated_at']
    assert len(z.depositions) == 1


def test_an_edit_that_stopped_half_way_is_finished(z, tmp_path):
    db = ReleaseDb('spectroscopy')
    dr_deposit.run_publish(db.client, db.s3, 'data', db.tag, zenodo=client_of(z), fetch=honest_fetch(db), review=False)
    folder = tmp_path / 'u'
    dr_deposit.update_record(db.client, client_of(z), db.tag, folder)
    (folder / 'description.md').write_text('Corrected.\n')
    z.fail('PUT', r'/deposit/depositions/\d+$', mode='error')        # opened for editing, the metadata refused
    with pytest.raises(zn.ZenodoError):
        dr_deposit.update_record(db.client, client_of(z), db.tag, folder)
    record = z.published()[0]
    assert record['state'] == 'inprogress' and not db.deposit()['metadata_updated_at']
    out = dr_deposit.update_record(db.client, client_of(z), db.tag, folder)
    record = z.published()[0]
    assert out['updated'] and record['state'] == 'done' and 'Corrected.' in record['metadata']['description']
    # a published edit whose answer was lost is read back, not sent twice
    (folder / 'description.md').write_text('Corrected again.\n')
    z.fail('POST', r'/actions/publish$', mode='lost')
    with pytest.raises(Exception):
        dr_deposit.update_record(db.client, client_of(z), db.tag, folder)
    assert dr_deposit.update_record(db.client, client_of(z), db.tag, folder)['updated']
    assert 'Corrected again.' in z.published()[0]['metadata']['description']


def test_a_record_deposited_before_records_were_saved_gets_the_proposal(z, tmp_path):
    db = ReleaseDb('imaging-field')
    dr_deposit.run_publish(db.client, db.s3, 'data', db.tag, zenodo=client_of(z), fetch=honest_fetch(db), review=False)
    db.deposit()['record_metadata'] = None
    z.published()[0]['metadata']['description'] = '<p>The old three paragraphs.</p>'
    folder = tmp_path / 'u'
    dr_deposit.update_record(db.client, client_of(z), db.tag, folder)
    assert dr_deposit.update_record(db.client, client_of(z), db.tag, folder)['updated']      # sent although unedited
    assert 'A2744 imaging' in z.published()[0]['metadata']['description'] and db.deposit()['record_metadata']


def test_update_published_metadata_edits_then_publishes(z):
    client = zn.Zenodo(TOKEN, sandbox=True, api=z.api)
    dep = client.create_draft('a record')
    rid = zn.deposition_id(dep)
    client.upload(dep['links']['bucket'], 'README.md', b'x')
    base = {'title': 'a record', 'upload_type': 'dataset', 'description': 'd', 'creators': [{'name': 'A'}]}
    client.set_metadata(rid, base)
    client.publish(rid)
    out = client.update_published_metadata(rid, {**base, 'description': 'edited'})
    assert zn.is_published(out) and z.depositions[int(rid)]['metadata']['description'] == 'edited'
    # opened for editing, the metadata replaced, the edit published
    sent = [(m, p.rsplit('/', 1)[-1]) for m, p in z.requests if f'/depositions/{rid}' in p and m != 'GET']
    assert sent[-3:] == [('POST', 'edit'), ('PUT', rid), ('POST', 'publish')]
    assert z.count('POST', rf'/{rid}/actions/edit$') == 1 and z.count('POST', rf'/{rid}/actions/publish$') == 2
    with pytest.raises(zn.ZenodoError):      # the files of a published record stay as they are
        client.upload(dep['links']['bucket'], 'README.md', b'y')


def test_the_update_command_asks_before_sending(monkeypatch, tmp_path, z):
    db = ReleaseDb('spectroscopy')
    dr_deposit.run_publish(db.client, db.s3, 'data', db.tag, zenodo=client_of(z), fetch=honest_fetch(db), review=False)
    monkeypatch.setattr(main_cli, '_dr_client', lambda local, what: ({}, db.client))
    monkeypatch.setenv(zn.TOKEN_ENV, TOKEN)
    monkeypatch.setenv(zn.API_ENV, z.api)
    monkeypatch.chdir(tmp_path)
    res = CliRunner().invoke(main_cli.cli, ['dr', 'deposit', 'update', db.tag, '--sandbox'])
    assert res.exit_code == 0 and f'{db.tag}-zenodo/' in res.output, res.output
    (tmp_path / f'{db.tag}-zenodo' / 'description.md').write_text('Changed.\n')
    res = CliRunner().invoke(main_cli.cli, ['dr', 'deposit', 'update', db.tag, '--sandbox'], input='\n')
    assert res.exit_code == 1 and 'Aborted' in res.output
    res = CliRunner().invoke(main_cli.cli, ['dr', 'deposit', 'update', db.tag, '--sandbox', '--yes'])
    assert res.exit_code == 0 and 'updated' in res.output, res.output
    assert TOKEN not in res.output
