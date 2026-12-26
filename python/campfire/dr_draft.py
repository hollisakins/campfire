"""The first draft of a release's written page (``campfire dr release``).

What a release contains, in words, belongs in its text and not in cards on the
web page: how many spectra of how many objects, which filters and tiles, what
changed, how it was reduced. Most of that can be read off the frozen rows, so
``dr release`` writes a draft once the freeze has landed, the reducer edits
it, and it is pushed as the release's page (``dr_page.py``). The draft is a
starting point: every section is meant to be rewritten, and the page stays
editable after publication.

The draft's words, headings and order are a Markdown template per scope
(``campfire/data/release_page_*.md``, placeholders listed in its header
comment); this module supplies the numbers. Change the default page there.

A draft directory holds::

    README.md        the page
    docs/*.md        the documentation pages the release keeps as its own copy

The docs are copies of the site's own pages (``web/lib/docs/content``) as they
stand when the release is cut. They are found in the repository checkout this
package is installed from (releases are cut from one); without a checkout the
draft has no ``docs/`` and says so. The parts of a page about the live catalog
(``web/lib/docs/live.ts``) are left out of the copy.
"""
from __future__ import annotations

import re
from pathlib import Path

from .dr import IMAGING_INSTRUMENTS, instrument_label, release_label

_LIVE_PART = re.compile(r'^<!-- live -->$.*?^<!-- /live -->$\n*', re.MULTILINE | re.DOTALL)

#: The site docs a release copies, per scope: (path under the docs content
#: directory, file name in the draft's docs/). The numeric prefix orders them.
#: An imaging release copies the reduction page of each instrument it holds
#: (:func:`release_docs`); an instrument without a page yet copies nothing.
RELEASE_DOCS = {
    'nirspec': (('reduction/nirspec.md', '01-reduction.md'),
                ('data-products/fits-columns.md', '02-files.md'),
                ('inspection/redshift-quality.md', '03-redshift-quality.md'),
                ('inspection/flags.md', '04-flags.md')),
}


def release_instruments(release: dict) -> list[str]:
    """The imaging instruments of a field release, from its components
    (``<instrument>/<field>``), in the vocabulary's order."""
    held = {str(c).split('/', 1)[0] for c in release.get('components') or [] if '/' in str(c)}
    return [i for i in IMAGING_INSTRUMENTS if i in held]


def release_docs(scope: str, instruments: list[str] = ()) -> tuple:
    """The docs a release of *scope* copies: ``((path, name), ...)``."""
    if scope != 'imaging':
        return RELEASE_DOCS.get(scope, ())
    return tuple((f'reduction/{inst}.md', f'{n:02d}-reduction-{inst}.md') for n, inst in enumerate(instruments, 1))
_PAGE = 1000


def site_docs_dir() -> Path | None:
    """``web/lib/docs/content`` of the checkout this package runs from."""
    d = Path(__file__).resolve().parents[2] / 'web' / 'lib' / 'docs' / 'content'
    return d if d.is_dir() else None


def _rows(client, table: str, columns: str, tag: str) -> list[dict]:
    """Every row of a frozen table for *tag* (paged)."""
    out: list[dict] = []
    while True:
        chunk = (client.table(table).select(columns).eq('tag', tag)
                 .order(columns.split(',')[0]).range(len(out), len(out) + _PAGE - 1).execute().data) or []
        out.extend(chunk)
        if len(chunk) < _PAGE:
            return out


class RecordsNotFrozen(ValueError):
    """The release was frozen before its program, observation and shutter
    records were frozen with it."""


def _frozen_records(client, tag: str, spectra: list[dict]) -> tuple[list[dict], list[dict]]:
    """The program and observation records frozen with *tag* (``dr_programs``,
    ``dr_observations``): what the release's tables are built from, so an
    edit after the freeze changes nothing. A release that holds spectra and no
    frozen program row predates them: it is re-frozen, never read from the
    live records."""
    programs = _rows(client, 'dr_programs', 'program_slug,program_name,pi_name,cycle,description', tag)
    if spectra and not programs:
        raise RecordsNotFrozen(f"release {tag} was frozen before its programs, observations and shutters were "
                               f"frozen with it; re-freeze it (`campfire dr freeze {tag}`)")
    return programs, _rows(client, 'dr_observations', 'observation,field,jwst_program_id,pointings', tag)


def public_programs(client, tag: str, spectra: list[dict] | None = None) -> list[dict]:
    """The programs a NIRSpec release is published with, largest first:
    ``[{program_slug, program_name, jwst_program_ids, spectra, observations}]``. Public
    programs only: the page and the bundle are public, and a release is
    published as the programs public at its freeze. The JWST program ids (the
    STScI numbers a paper acknowledges) come from the observations the frozen
    spectra belong to."""
    if spectra is None:
        spectra = _rows(client, 'dr_spectra', 'spectrum_id,program_slug,observation,is_public', tag)
    proprietary = {s.get('program_slug') for s in spectra if s.get('is_public') is False}
    frozen_programs, frozen_observations = _frozen_records(client, tag, spectra)
    pid_of = {o['observation']: o.get('jwst_program_id') for o in frozen_observations}
    name_of = {p['program_slug']: p.get('program_name') for p in frozen_programs}
    by: dict[str, dict] = {}
    for s in spectra:
        slug = s.get('program_slug') or '(none)'
        if slug in proprietary:
            continue
        e = by.setdefault(slug, {'program_slug': slug, 'program_name': name_of.get(slug) or slug, 'spectra': 0,
                                 'obs': set()})
        e['spectra'] += 1
        if s.get('observation'):
            e['obs'].add(s['observation'])
    out = []
    for e in sorted(by.values(), key=lambda e: (-e['spectra'], e['program_slug'])):
        obs = e.pop('obs')
        out.append({**e, 'observations': len(obs),
                    'jwst_program_ids': sorted({pid_of[o] for o in obs if pid_of.get(o) is not None})})
    return out


def program_tables(client, tag: str) -> tuple[list[dict], list[dict], list[dict]]:
    """The rows of a NIRSpec release's ``programs``, ``observations`` and
    ``pointings`` tables (``campfire/model.json``): the program and observation
    records of the release's public spectra, as they were frozen with the
    release (``dr_programs``, ``dr_observations``). Public programs only, like
    everything the bundle holds; rows in key order. A pointing is numbered within its observation, in the order
    the observation's record lists them."""
    spectra = _rows(client, 'dr_spectra', 'spectrum_id,program_slug,observation,is_public', tag)
    proprietary = {s.get('program_slug') for s in spectra if s.get('is_public') is False}
    program_of: dict[str, str] = {}      # observation -> program, as the release's spectra have it
    for s in spectra:
        if s.get('program_slug') and s.get('program_slug') not in proprietary and s.get('observation'):
            program_of.setdefault(s['observation'], s['program_slug'])
    slugs = {s['program_slug'] for s in spectra if s.get('program_slug') and s['program_slug'] not in proprietary}
    frozen_programs, frozen_observations = _frozen_records(client, tag, spectra)
    record = {o['observation']: o for o in frozen_observations}
    observations, pointing_rows = [], []
    for name in sorted(program_of):
        o = record.get(name) or {}
        pointings = o.get('pointings')
        observations.append({'observation': name, 'program_slug': program_of[name], 'field': o.get('field'),
                             'jwst_program_id': o.get('jwst_program_id'),
                             'n_pointings': len(pointings) if isinstance(pointings, list) else None})
        for i, p in enumerate(pointings if isinstance(pointings, list) else [], start=1):
            pointing_rows.append({**{k: p.get(k) for k in _POINTING_KEYS}, 'observation': name, 'pointing_id': i,
                                  'footprint': _flat_footprint(p.get('footprint'))})
    known = {p['program_slug']: p for p in frozen_programs}
    programs = []
    for slug in sorted(slugs):
        p = known.get(slug) or {}
        programs.append({'program_slug': slug, 'program_name': p.get('program_name'), 'pi_name': p.get('pi_name'),
                         'cycle': p.get('cycle'), 'description': p.get('description'),
                         'jwst_program_ids': sorted({o['jwst_program_id'] for o in observations
                                                     if o['program_slug'] == slug and o['jwst_program_id'] is not None})})
    return programs, observations, pointing_rows


# what a pointing's record says of it (observations.pointings, written by the deploy); the
# model's pointings columns read these keys (their release.from)
_POINTING_KEYS = ('msametid', 'msametfl', 'visit_ids', 'jwst_program', 'jwst_obs_ids', 'ra_center', 'dec_center', 'pa_aper',
                  'gratings', 'filters', 'n_exposures', 'n_dithers', 'exptime_total', 'date_obs_start', 'date_obs_end')


def _flat_footprint(footprint) -> list | None:
    """The four quadrants' corners (4 x 4 x [ra, dec]) as one list of 32
    numbers, quadrant by quadrant; None when the record has no outline of
    that shape."""
    try:
        flat = [float(x) for quadrant in footprint for corner in quadrant for x in corner]
    except (TypeError, ValueError):
        return None
    return flat if len(flat) == 32 else None


_SHUTTER_COLUMNS = ('shutter_id,target_name,observation,field,source_id,ra,dec,position_angle,shutter_idx,dither_id,'
                    'shutter_state,aperture_name,aperture_width_arcsec,aperture_height_arcsec,shape')


def shutter_rows(client, tag: str) -> list[dict]:
    """The rows of a NIRSpec release's ``shutters`` table (``campfire/model.json``):
    the apertures placed on the targets of the release's public spectra, as
    they were frozen with the release (``dr_shutters``), in id order. A
    shutter belongs to a target (``shutters.target_name``); those of a target
    without a public spectrum in the release are left out."""
    spectra = _rows(client, 'dr_spectra', 'spectrum_id,target_name,program_slug,observation,is_public', tag)
    proprietary = {s.get('program_slug') for s in spectra if s.get('is_public') is False}
    public_targets = {s['target_name'] for s in spectra
                      if s.get('program_slug') not in proprietary and s.get('target_name')}
    columns = _SHUTTER_COLUMNS.split(',')
    return [{k: r.get(k) for k in columns}
            for r in _rows(client, 'dr_shutters', _SHUTTER_COLUMNS, tag) if r.get('target_name') in public_targets]


def _n(v) -> str:
    return '—' if v is None else f"{int(v):,}"


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    return (['| ' + ' | '.join(header) + ' |', '|' + '---|' * len(header)]
            + ['| ' + ' | '.join(r) + ' |' for r in rows])


def _join(parts: list[str]) -> str:
    parts = [p for p in parts if p]
    return '' if not parts else parts[0] if len(parts) == 1 else ', '.join(parts[:-1]) + ' and ' + parts[-1]


def _version_key(v: str) -> tuple:
    """Sort key of a version string: by its leading numbers (``1.10`` after
    ``1.9``, a leading ``v`` ignored); one without a number sorts first."""
    import re
    m = re.match(r'v?(\d+(?:\.\d+)*)(.*)$', v)
    if not m:
        return ((-1,), v)
    numbers = tuple(int(n) for n in m.group(1).split('.'))
    dev = re.search(r'\.dev(\d+)', m.group(2))
    # a development build of X sorts before X itself
    return (numbers, 0 if dev else 1, int(dev.group(1)) if dev else 0, v)


def _by_wavelength(name: str) -> tuple:
    """Sort key of a filter name: F770W before F1000W."""
    digits = ''.join(c for c in name if c.isdigit())
    return (int(digits) if digits else 0, name)


#: The draft's template per scope (``campfire/data/``). The words, the headings
#: and their order are the template's; this module supplies the values.
PAGE_TEMPLATES = {'nirspec': 'release_page_spectroscopy.md', 'imaging': 'release_page_imaging.md'}

_SOFTWARE = (('campfire-pipeline', 'cfpipe_version'), ('jwst', 'cal_version'), ('CRDS context', 'crds_context'))
_GRADES = (('n_secure', 4), ('n_probable', 3), ('n_tentative', 2), ('n_impossible', 1))


def _nirspec_values(client, release: dict) -> dict:
    """What a spectroscopy draft names, from the rows frozen with the release.
    Public programs only: the page is public."""
    tag = release['tag']
    spectra = _rows(client, 'dr_spectra',
                    'spectrum_id,program_slug,observation,is_public,grating,cfpipe_version,cal_version,crds_context', tag)
    programs = public_programs(client, tag, spectra)
    held = {p['program_slug'] for p in programs}
    public = [s for s in spectra if (s.get('program_slug') or '(none)') in held]
    objects = [o for o in _rows(client, 'dr_objects', 'object_id,is_public,redshift_quality', tag) if o.get('is_public')]
    counts = (release.get('counts') or {}).get('public') or {}
    gratings: dict[str, int] = {}
    for s in public:
        if s.get('grating'):
            gratings[str(s['grating']).upper()] = gratings.get(str(s['grating']).upper(), 0) + 1
    grade = [int(o.get('redshift_quality') or 0) for o in objects]
    def versions(key):      # a release is normally one reduction; many versions are given as a range
        found = sorted({str(s[key]) for s in public if s.get(key)}, key=_version_key)
        if len(found) <= 3:
            return _join([f"`{v}`" for v in found])
        return f"`{found[0]}` to `{found[-1]}` ({len(found)} versions)"
    software = ', '.join(f"{label} {versions(key)}" for label, key in _SOFTWARE if any(s.get(key) for s in public))
    return {
        'n_spectra': _n(counts.get('spectra', len(public))),
        'n_objects': _n(counts.get('objects', len(objects))),
        'n_programs': _n(len(programs)),
        'n_observations': _n(len({s['observation'] for s in public if s.get('observation')})),
        'gratings': _join([f"{n:,} {g}" for g, n in sorted(gratings.items(), key=lambda kv: (-kv[1], kv[0]))]),
        'n_inspected': _n(sum(1 for g in grade if g > 0)),
        **{name: _n(sum(1 for g in grade if g == value)) for name, value in _GRADES},
        'program_ids': ', '.join(str(i) for i in sorted({i for p in programs for i in p['jwst_program_ids']})),
        'software': f"- {software}." if software else '',
        'pipeline_versions': versions('cfpipe_version') if any(s.get('cfpipe_version') for s in public) else '',
        'cal_versions': versions('cal_version') if any(s.get('cal_version') for s in public) else '',
        'crds_contexts': versions('crds_context') if any(s.get('crds_context') for s in public) else '',
        # the release's own metadata pages, not the live ones
        'metadata_url': f"/releases/{tag}/browse/metadata",
    }


def _imaging_values(client, release: dict) -> dict:
    """What a field draft names: a phrase over every instrument, a table of
    mosaics per instrument, and the software each was reduced with
    (``counts.by_component``)."""
    from .dr_record import summary
    tag, field = release['tag'], release.get('field')
    images = _rows(client, 'dr_mosaics', 'instrument,filter,tile,pixel_scale,extension,epoch', tag)
    by_component = (release.get('counts') or {}).get('by_component') or {}
    present = [i for i in IMAGING_INSTRUMENTS if any((r.get('instrument') or 'nircam') == i for r in images)]
    facts, lines, software = {}, [], []
    per = {f"{inst}_{name}": '' for inst in IMAGING_INSTRUMENTS for name in INSTRUMENT_FIELDS}      # absent: empty
    for inst in present:
        mine = [i for i in images if (i.get('instrument') or 'nircam') == inst]
        facts[inst] = {'filters': len({i['filter'] for i in mine}), 'tiles': len({i['tile'] for i in mine})}
        if len(present) > 1:
            lines += [f'### {instrument_label(inst)}', '']
        groups: dict[tuple, set] = {}
        for i in mine:
            groups.setdefault((i['filter'], i['tile'], i.get('pixel_scale') or '', i.get('epoch') or ''), set()).add(
                i.get('extension') or '')
        has_epoch = any(k[3] for k in groups)
        header = ['Filter', 'Tile', 'Pixel scale'] + (['Epoch'] if has_epoch else []) + ['Files']
        rows = [[k[0].upper(), k[1], k[2]] + ([k[3] or '—'] if has_epoch else []) + [', '.join(sorted(v))]
                for k, v in sorted(groups.items(), key=lambda kv: (_by_wavelength(kv[0][0].upper()), kv[0][1:]))]
        lines += _table(header, rows) + ['']
        comp = by_component.get(f"{inst}/{field}") or {}
        mine_filters = sorted({str(i['filter']).upper() for i in mine}, key=_by_wavelength)
        per.update({
            f'{inst}_n_filters': _n(len(mine_filters)),
            f'{inst}_filters': _join(mine_filters),
            f'{inst}_n_tiles': _n(facts[inst]['tiles']),
            f'{inst}_n_mosaics': _n(comp.get('mosaics') or len(groups)),
            f'{inst}_area': f"{float(comp['area_arcmin2']):,.0f}" if comp.get('area_arcmin2') else '',
            f'{inst}_table': '\n'.join(_table(header, rows)),
            f'{inst}_pipeline_version': f"`{comp['cfpipe_version']}`" if comp.get('cfpipe_version') else '',
            f'{inst}_cal_version': f"`{comp['cal_version']}`" if comp.get('cal_version') else '',
            f'{inst}_crds_context': f"`{comp['crds_context']}`" if comp.get('crds_context') else '',
        })
    instruments = release_instruments(release)
    for inst in instruments:
        comp = by_component.get(f"{inst}/{field}") or {}
        if any(comp.get(key) for _, key in _SOFTWARE):
            lead = f"{instrument_label(inst)}: " if len(instruments) > 1 else ''
            software += ['- ' + lead + ', '.join(f"{label} `{comp[key]}`" for label, key in _SOFTWARE if comp.get(key)) + '.']
    filters = sorted({str(i['filter']).upper() for i in images if i.get('filter')}, key=_by_wavelength)
    recorded = (((release.get('bundle') or {}).get('tables') or {}).get('mosaic_inputs') or {}).get('program_ids') or []
    return {
        'field': str(field or '').upper(),
        'instruments': _join([instrument_label(i) for i in present]),
        'filters': _join(filters),
        'n_filters': _n(len(filters)),
        # read from the mosaic manifests when the bundle is built (dr_bundle): empty before
        'program_ids': ', '.join(str(i) for i in recorded),
        'summary': summary({**release, 'scope': 'imaging'}, {'mosaics': facts}),
        'mosaic_tables': '\n'.join(lines).strip(),
        'software': '\n'.join(software),
        **per,
    }


#: What a field template may say of one instrument, as ``{{<instrument>_<name>}}``
#: (``nircam_n_filters``, ``miri_area``, ...): empty for an instrument the
#: release does not hold, so the paragraph about it is left out.
INSTRUMENT_FIELDS = ('n_filters', 'filters', 'n_tiles', 'n_mosaics', 'area', 'table',
                     'pipeline_version', 'cal_version', 'crds_context')

#: The placeholders a template of each scope may name (besides the Zenodo
#: record's own, ``dr_record.RECORD_FIELDS``).
PAGE_FIELDS = {
    'nirspec': ('release_name', 'version', 'tag', 'n_spectra', 'n_objects', 'n_programs', 'n_observations', 'gratings',
                'n_inspected', 'n_secure', 'n_probable', 'n_tentative', 'n_impossible', 'program_ids',
                'pipeline_versions', 'cal_versions', 'crds_contexts', 'software', 'metadata_url', 'what_changed',
                'method_docs'),
    'imaging': ('release_name', 'version', 'tag', 'field', 'instruments', 'filters', 'n_filters', 'program_ids',
                *(f"{inst}_{name}" for inst in IMAGING_INSTRUMENTS for name in INSTRUMENT_FIELDS),
                'summary', 'mosaic_tables', 'software', 'what_changed', 'method_docs'),
}


def page_values(client, release: dict, *, what_changed: str | None = None, docs: list[tuple[str, str]] = (),
                todo: bool = True) -> dict:
    """The values of a template's placeholders for *release*
    (:data:`PAGE_FIELDS`). *todo*: a draft says what is still to write; a
    record leaves it out."""
    from .cite import cite_name
    scope = release.get('scope') or ('imaging' if release.get('field') else 'nirspec')
    values = _imaging_values(client, release) if scope == 'imaging' else _nirspec_values(client, release)
    return {
        'release_name': cite_name({**release, 'scope': scope}),
        'version': str(release.get('version_label') or ''),
        'tag': release['tag'],
        **values,
        'what_changed': (what_changed or '').strip() or ('TODO: what changed since the previous release.' if todo else ''),
        'method_docs': ', '.join(f"[{title}](docs/{slug})" for slug, title in docs),
    }


def draft_page(client, release: dict, *, what_changed: str | None = None, docs: list[tuple[str, str]] = (),
               template: str | None = None) -> str:
    """The draft ``README.md`` of *release* (its ``dr_releases`` row): the
    page template of its scope, filled in. *what_changed* is the release's
    notes (or the deploy changelog they came from); *docs* lists
    ``(slug, title)`` of the docs pages copied beside it."""
    from .dr_record import load_template, render_template
    scope = release.get('scope') or ('imaging' if release.get('field') else 'nirspec')
    body = render_template(template if template is not None else load_template(PAGE_TEMPLATES[scope]),
                           page_values(client, release, what_changed=what_changed, docs=docs))
    return (f"<!-- Draft written by `campfire dr release` for {release_label(release)}. "
            f"Edit freely: this is the release's public page. Delete this comment. -->\n\n" + body)


#: What marks a page as not written yet. A release freezes its docs as its
#: method documentation, so an unwritten page is left out and said, never copied.
_UNWRITTEN = ('coming soon', 'work in progress', 'lorem ipsum')
_MIN_WORDS = 60


def _page_text(src: Path) -> str:
    """A site docs page as a release keeps it: without its live parts."""
    return _LIVE_PART.sub('', src.read_text(encoding='utf-8')).rstrip() + '\n'


def unwritten_reason(text: str) -> str | None:
    """Why a docs page is not fit to freeze with a release, or None: it is
    empty, a stub of a few lines, or still carries a placeholder."""
    body = (text or '').strip()
    if not body:
        return 'empty'
    low = body.lower()
    for mark in _UNWRITTEN:
        if mark in low:
            return f'contains "{mark}"'
    if len(body.split()) < _MIN_WORDS:
        return 'a stub'
    return None


def missing_site_docs(scope: str, *, source: Path | None = None, instruments: list[str] = ()) -> list[tuple[str, str]]:
    """The docs pages a *scope* release should carry and cannot: ``[(path,
    reason)]``, a page that does not exist or is not written
    (:func:`unwritten_reason`). Empty without a checkout (nothing is copied
    then, and the draft says so)."""
    source = source if source is not None else site_docs_dir()
    if source is None:
        return []
    out = []
    for rel, _name in release_docs(scope, list(instruments)):
        src = source / rel
        if not src.is_file():
            out.append((rel, 'no such page'))
            continue
        reason = unwritten_reason(_page_text(src))
        if reason:
            out.append((rel, reason))
    return out


def copy_site_docs(scope: str, directory: Path, *, source: Path | None = None,
                   instruments: list[str] = ()) -> list[tuple[str, str]]:
    """Copy the site docs a *scope* release keeps into ``directory/docs``
    (an imaging release: the reduction page of each of its *instruments*).
    Returns ``[(slug, title)]`` of what was copied (empty without a checkout,
    or when none of the pages exist). A page that is not written yet
    (:func:`unwritten_reason`) is not copied: :func:`missing_site_docs`
    names it, and ``dr release`` says so."""
    from .dr_page import DOCS_DIR, doc_slug, doc_title
    source = source if source is not None else site_docs_dir()
    if source is None:
        return []
    copied = []
    for rel, name in release_docs(scope, list(instruments)):
        src = source / rel
        if not src.is_file():
            continue
        text = _page_text(src)
        if unwritten_reason(text):
            continue
        out = directory / DOCS_DIR
        out.mkdir(parents=True, exist_ok=True)
        (out / name).write_text(text, encoding='utf-8')
        copied.append((doc_slug(name), doc_title(text, doc_slug(name))))
    return copied


def write_draft(client, release: dict, directory: str | Path, *, what_changed: str | None = None,
                docs_source: Path | None = None) -> dict:
    """Write the draft page of *release* into *directory* (created). Never
    overwrites: a directory that already holds a ``README.md`` is the
    reducer's own and is returned untouched (``created`` False)."""
    from .dr_page import README
    d = Path(directory)
    readme = d / README
    if readme.exists():
        return {'directory': d, 'created': False, 'docs': [], 'missing_docs': []}
    d.mkdir(parents=True, exist_ok=True)
    scope = release.get('scope') or ('imaging' if release.get('field') else 'nirspec')
    instruments = release_instruments(release)
    docs = copy_site_docs(scope, d, source=docs_source, instruments=instruments)
    readme.write_text(draft_page(client, release, what_changed=what_changed, docs=docs), encoding='utf-8')
    return {'directory': d, 'created': True, 'docs': docs,
            'missing_docs': missing_site_docs(scope, source=docs_source, instruments=instruments)}
