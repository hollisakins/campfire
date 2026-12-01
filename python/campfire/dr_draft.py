"""The first draft of a release's written page (``campfire dr release``).

What a release contains, in words, belongs in its text and not in cards on the
web page: which programs and observations, which photometry catalogs, which
filters and tiles, what changed, how it was reduced. Most of that can be read
off the frozen rows, so ``dr release`` writes a draft once the freeze has
landed, the reducer edits it, and it is pushed as the release's page
(``dr_page.py``). The draft is a starting point: every section is meant to be
rewritten, and the page stays editable after publication.

A draft directory holds::

    README.md        the page
    docs/*.md        the documentation pages the release keeps as its own copy

The docs are copies of the site's own pages (``web/lib/docs/content``) as they
stand when the release is cut. They are found in the repository checkout this
package is installed from (releases are cut from one); without a checkout the
draft has no ``docs/`` and says so.
"""
from __future__ import annotations

from pathlib import Path

from .dr import release_label

#: The site docs a release copies, per scope: (path under the docs content
#: directory, file name in the draft's docs/). The numeric prefix orders them.
RELEASE_DOCS = {
    'nircam': (('reduction/nircam.md', '01-reduction.md'),),
    'nirspec': (('reduction/nirspec.md', '01-reduction.md'),
                ('data-products/fits-columns.md', '02-files.md'),
                ('inspection/redshift-quality.md', '03-redshift-quality.md'),
                ('inspection/flags.md', '04-flags.md')),
}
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


def _n(v) -> str:
    return '—' if v is None else f"{int(v):,}"


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    return (['| ' + ' | '.join(header) + ' |', '|' + '---|' * len(header)]
            + ['| ' + ' | '.join(r) + ' |' for r in rows])


def _nirspec_sections(client, release: dict) -> list[str]:
    tag = release['tag']
    spectra = _rows(client, 'dr_spectra', 'spectrum_id,program_slug,observation,is_public', tag)
    # The page is public, and a release is published as the programs public
    # at its freeze: a proprietary program frozen with it is not named here.
    proprietary = {s.get('program_slug') for s in spectra if s.get('is_public') is False}
    spectra = [s for s in spectra if s.get('program_slug') not in proprietary]
    counts = (release.get('counts') or {}).get('public') or {'spectra': len(spectra)}
    by_program: dict[str, list[int]] = {}
    observations = set()
    for s in spectra:
        entry = by_program.setdefault(s.get('program_slug') or '(none)', [0, set()])
        entry[0] += 1
        if s.get('observation'):
            entry[1].add(s['observation'])
            observations.add(s['observation'])
    objects = f" of {_n(counts['objects'])} objects" if counts.get('objects') is not None else ''
    lines = ['## What is in this release', '',
             f"{_n(counts.get('spectra'))} spectra{objects} from "
             f"**{len(by_program)} programs** and {len(observations)} observations.", '']
    # links open the release's own view of the metadata pages, not the live one
    rows = [[f"[{slug}](/nirspec/metadata/programs/{slug}?dr={tag})", _n(n), _n(len(obs))]
            for slug, (n, obs) in sorted(by_program.items(), key=lambda kv: (-kv[1][0], kv[0]))]
    lines += _table(['Program', 'Spectra', 'Observations'], rows) + ['']
    lines += [f"Every program and observation of the release: [metadata](/nirspec/metadata?dr={tag}).", '']
    photometry = [c[len('photometry/'):] for c in (release.get('components') or [])
                  if isinstance(c, str) and c.startswith('photometry/')]
    if photometry:
        lines += ['## Photometry', '',
                  'Objects are cross-matched to these photometric catalogs, frozen with the release:', '']
        lines += [f"- {p.split('/', 1)[1]} ({p.split('/', 1)[0]})" if '/' in p else f"- {p}" for p in sorted(photometry)]
        lines += ['']
    return lines


def _nircam_sections(client, release: dict) -> list[str]:
    tag, field = release['tag'], release.get('field')
    images = _rows(client, 'dr_nircam_images', 'filter,tile,pixel_scale,extension,epoch', tag)
    filters = sorted({i['filter'] for i in images})
    tiles = sorted({i['tile'] for i in images})
    comp = ((release.get('counts') or {}).get('by_component') or {}).get(f'nircam/{field}') or {}
    area = comp.get('area_arcmin2')
    lines = ['## What is in this release', '',
             f"Mosaics of {str(field).upper()} in **{len(filters)} filter{'s' if len(filters) != 1 else ''}** on "
             f"**{len(tiles)} tile{'s' if len(tiles) != 1 else ''}**"
             + (f", covering {float(area):.0f} arcmin²" if area else '') + '.', '']
    groups: dict[tuple, set] = {}
    for i in images:
        groups.setdefault((i['filter'], i['tile'], i.get('pixel_scale') or '', i.get('epoch') or ''), set()).add(
            i.get('extension') or '')
    has_epoch = any(k[3] for k in groups)
    header = ['Filter', 'Tile', 'Pixel scale'] + (['Epoch'] if has_epoch else []) + ['Files']
    rows = [[k[0].upper(), k[1], k[2]] + ([k[3] or '—'] if has_epoch else []) + [', '.join(sorted(v))]
            for k, v in sorted(groups.items())]
    lines += _table(header, rows) + ['']
    return lines


def _reduction_section(release: dict, docs: list[str]) -> list[str]:
    comp = {}
    if release.get('scope') == 'nircam':
        comp = ((release.get('counts') or {}).get('by_component') or {}).get(f"nircam/{release.get('field')}") or {}
    lines = ['## Reduction', '']
    software = [(label, comp.get(key)) for label, key in
                (('campfire-pipeline', 'cfpipe_version'), ('jwst', 'jwst_version'), ('CRDS context', 'crds_context'))]
    if any(v for _, v in software):
        lines += ['- ' + ', '.join(f"{label} `{v}`" for label, v in software if v) + '.']
    lines += ['- TODO: one or two sentences on what is specific to this reduction.', '']
    if docs:
        lines += ['The method as of this release: '
                  + ', '.join(f"[{title}](docs/{slug})" for slug, title in docs) + '.', '']
    return lines


def draft_page(client, release: dict, *, what_changed: str | None = None, docs: list[tuple[str, str]] = ()) -> str:
    """The draft ``README.md`` of *release* (its ``dr_releases`` row).
    *what_changed* is the release's notes (or the deploy changelog they came
    from); *docs* lists ``(slug, title)`` of the docs pages copied beside it."""
    scope = release.get('scope') or ('nircam' if release.get('field') else 'nirspec')
    lines = [f"<!-- Draft written by `campfire dr release` for {release_label(release)}. "
             f"Edit freely: this is the release's public page. Delete this comment. -->", '']
    lines += _nircam_sections(client, release) if scope == 'nircam' else _nirspec_sections(client, release)
    lines += ['## What changed', '', (what_changed or '').strip() or 'TODO: what changed since the previous release.', '']
    lines += _reduction_section({**release, 'scope': scope}, list(docs))
    lines += ['## Known limitations', '', '- TODO, or delete this section.', '']
    return '\n'.join(lines)


def copy_site_docs(scope: str, directory: Path, *, source: Path | None = None) -> list[tuple[str, str]]:
    """Copy the site docs a *scope* release keeps into ``directory/docs``.
    Returns ``[(slug, title)]`` of what was copied (empty without a checkout,
    or when none of the pages exist)."""
    from .dr_page import DOCS_DIR, doc_slug, doc_title
    source = source if source is not None else site_docs_dir()
    if source is None:
        return []
    copied = []
    for rel, name in RELEASE_DOCS.get(scope, ()):
        src = source / rel
        if not src.is_file():
            continue
        text = src.read_text(encoding='utf-8')
        if not text.strip():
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
        return {'directory': d, 'created': False, 'docs': []}
    d.mkdir(parents=True, exist_ok=True)
    scope = release.get('scope') or ('nircam' if release.get('field') else 'nirspec')
    docs = copy_site_docs(scope, d, source=docs_source)
    readme.write_text(draft_page(client, release, what_changed=what_changed, docs=docs), encoding='utf-8')
    return {'directory': d, 'created': True, 'docs': docs}
