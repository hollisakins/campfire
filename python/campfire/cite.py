"""``campfire cite`` and ``Campfire.cite()``.

One DOI per data release; proprietary programs are described, not cited. The
sentence a reader puts in a paper is built from the release record (the files
route's answer with the bundle's own record, authors included, kept as
``release.json`` in a pulled release, so a pulled release cites offline), the
programs the reader holds in it, and the roster the release routes answer per caller in
``programs`` (``dr_program_roster``: ``{slug: {is_public, spectra,
cfpipe_versions, crds_contexts}}`` for the programs public at the freeze, the
set the DOI record holds, plus the reader's own proprietary ones; never stored
on the release row, which every account reads whole)::

    A. Author, B. Author (December 2026). CAMPFIRE NIRSpec release v1.0. doi:10.5281/zenodo.123456
    Additional proprietary data included: EMBER v1.0 (cfpipe 0.7.0, CRDS context jwst_1535.pmap).

Work from live has no citation: generate a provenance file instead
(``campfire provenance``).
"""
from __future__ import annotations

import textwrap
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional

LIVE_SENTENCE = "live: generate a provenance file (campfire provenance) and cite the next data release"


def roster(release: dict) -> dict:
    """The per-program roster of a release record as this reader was
    answered it (``programs``), ``{}`` when the record carries none."""
    r = release.get('programs')
    return dict(r) if isinstance(r, dict) else {}


PUBLIC_SCOPE = 'public'
SITE_URL = 'https://campfire-jwst.org'
_MONTHS = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September',
           'October', 'November', 'December')


def reader_programs(release: dict) -> list[str]:
    """The programs the reader holds: in a pulled release, the programs of its
    tables (``held_programs`` of its ``release.json``); else the ``spectra``
    stream's scopes of the files route's answer, where the ``public`` file
    stands for every program the roster marks public."""
    if release.get('held_programs') is not None:
        return sorted(release['held_programs'])
    files = release.get('files') or []
    scopes = {f.get('scope') for f in files if f.get('stream') == 'spectra' and f.get('scope')}
    if PUBLIC_SCOPE in scopes:
        scopes.discard(PUBLIC_SCOPE)
        scopes |= {p for p, e in roster(release).items() if (e or {}).get('is_public')}
    return sorted(scopes)


def author_names(release: dict) -> list[str]:
    """The names a release is cited as, in order (empty when it has none)."""
    return [str(a['name']).strip() for a in (release.get('authors') or [])
            if isinstance(a, dict) and str(a.get('name') or '').strip()]


def _published(release: dict):
    """(year, month index or None) of publication, else of the freeze, in UTC."""
    when = release.get('published_at') or release.get('frozen_at')
    try:
        d = datetime.fromisoformat(str(when).replace('Z', '+00:00')).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return 'n.d.', None
    return str(d.year), d.month - 1


def release_citation(release: dict, site_url: str = SITE_URL) -> dict:
    """``{text, bibtex}``: how a release is cited. Its authors (the list on the
    release), the month and year it was published, its name, and its DOI once
    it has one (its url until then). A release without an author list is
    cited by title alone. Mirrors ``releaseCitation`` in
    ``web/lib/dr-releases.ts`` (the release page shows the same text)."""
    import re
    year, month = _published(release)
    tag = release.get('tag') or '?'
    url = f"{site_url.rstrip('/')}/releases/{tag}"
    doi = release.get('doi')
    title = f"CAMPFIRE {cite_name(release)}"
    authors = author_names(release)
    when = year if month is None else f"{_MONTHS[month]} {year}"
    # a sandbox DOI is a rehearsal: it is not registered and never reads as a real one
    rehearsal = bool(doi) and (bool(release.get('doi_rehearsal')) or str(doi).startswith('10.5072/'))
    where = (f"doi:{doi} (rehearsal DOI, not registered)" if rehearsal else f"doi:{doi}") if doi else url
    text = f"{', '.join(authors)} ({when}). {title}. {where}" if authors else f"{title} ({when}). {where}"
    lines = [f"@misc{{campfire_{re.sub(r'[^A-Za-z0-9]+', '_', tag)},",
             f"  author       = {{{' and '.join(authors)}}}," if authors else None,
             f"  title        = {{{{{title}}}}},",
             f"  year         = {{{year}}},",
             None if month is None else f"  month        = {_MONTHS[month][:3].lower()},",
             (f"  note         = {{rehearsal DOI {doi}, not registered}}," if rehearsal
              else f"  doi          = {{{doi}}},") if doi else None,
             f"  howpublished = {{\\url{{{url}}}}}",
             "}"]
    return {'text': text, 'bibtex': '\n'.join(l for l in lines if l is not None)}


def supplement_label(release: dict, program: str) -> str:
    """How a proprietary program's snapshot within a release is named: the
    program and the release's version ("EMBER v1.0")."""
    name = (roster(release).get(program) or {}).get('name') or program
    version = release.get('version_label')
    return f"{name} {version}" if version else str(name)


def _join(names: Iterable[str]) -> str:
    names = list(names)
    if len(names) <= 1:
        return ''.join(names)
    return ', '.join(names[:-1]) + ' and ' + names[-1]


def _union(roster_: dict, programs: Iterable[str], key: str) -> list[str]:
    out: set[str] = set()
    for p in programs:
        for v in (roster_.get(p) or {}).get(key) or []:
            if v:
                out.add(str(v))
    return sorted(out)


def versions_from_store(store, programs: Iterable[str]) -> dict:
    """The distinct cfpipe versions and CRDS contexts of a store's spectra in
    *programs* (exact for a pulled release; the roster is the fallback)."""
    programs = sorted(set(programs))
    if not programs:
        return {'cfpipe_versions': [], 'crds_contexts': []}
    marks = ','.join('?' * len(programs))
    rows = store._conn.execute(
        f"SELECT DISTINCT cfpipe_version, crds_context FROM spectra WHERE program_slug IN ({marks})",
        programs).fetchall()
    return {'cfpipe_versions': sorted({r[0] for r in rows if r[0]}),
            'crds_contexts': sorted({r[1] for r in rows if r[1]})}


def with_part(release: dict, store) -> dict:
    """*release* as read with a member's proprietary part (``dr_member``): its
    programs held beside the release's, and in the roster as not public, each
    named by the store's ``programs`` table, so :func:`cite_sentence` names
    them on their own line and never cites them through the DOI."""
    progs = list(store.part_programs())
    names: dict[str, str] = {}
    if progs:
        marks = ','.join('?' * len(progs))
        try:
            names = {r[0]: r[1] for r in store._conn.execute(
                f"SELECT program_slug, program_name FROM programs WHERE program_slug IN ({marks})", progs)}
        except Exception:  # noqa: BLE001 - a store without the table: the slugs stand
            names = {}
    r = roster(release)
    for p in progs:
        r[p] = {**(r.get(p) or {}), 'is_public': False, 'name': names.get(p) or p}
    return {**release, 'programs': r, 'held_programs': sorted(set(reader_programs(release)) | set(progs))}


def cite_name(release: dict) -> str:
    """What a release is called in a citation, after "CAMPFIRE": a release has
    one scope and is named by it and its version (``NIRSpec release
    v1.0``, ``COSMOS imaging release v1.3``), never by a bare version. A release
    without a version label is named by its tag."""
    version, scope = release.get('version_label'), release.get('scope')
    if version and scope == 'nirspec':
        return f"NIRSpec release {version}"
    if version and scope == 'imaging' and release.get('field'):
        return f"{str(release['field']).upper()} imaging release {version}"
    return release.get('tag') or '?'


#: What introduces a reader's proprietary programs, here and on the release page.
PROPRIETARY_LEAD = 'Additional proprietary data included'


def cite_sentence(release: dict, programs: Optional[Iterable[str]] = None, *,
                  versions_of: Optional[Callable[[list[str]], dict]] = None) -> str:
    """The citation for *release* as read through *programs* (default: every
    program the reader holds in it): the release's own citation
    (:func:`release_citation`: the public, deposited artifact, and the only
    citation), then on a second line, as a statement and not a citation, the
    reader's proprietary programs, each named by the program and the
    release's version ("EMBER v1.0") with the pipeline versions it was
    reduced with: *versions_of(programs)* when given (the pulled store's own
    rows, :func:`versions_from_store`), else the roster's union over them. A
    program the roster marks public is part of the release itself."""
    head = release_citation(release)['text']
    held = reader_programs(release)
    chosen = sorted(set(programs)) if programs is not None else held
    if programs is not None and held:
        chosen = [p for p in chosen if p in held]
    r = roster(release)
    proprietary = [p for p in chosen if p in r and not r[p].get('is_public')]
    if not proprietary:
        return head
    if versions_of is not None:   # the pulled store's own rows: the authority when there is one
        versions = versions_of(proprietary) or {}
        cfpipe = list(versions.get('cfpipe_versions') or [])
        crds = list(versions.get('crds_contexts') or [])
    else:
        cfpipe = _union(r, proprietary, 'cfpipe_versions')
        crds = _union(r, proprietary, 'crds_contexts')
    how = []
    if cfpipe:
        how.append(f"cfpipe {_join(cfpipe)}")
    if crds:
        how.append(f"CRDS context {_join(crds)}")
    names = _join(sorted(supplement_label(release, p) for p in proprietary))
    return f"{head}\n{PROPRIETARY_LEAD}: {names}{' (' + ', '.join(how) + ')' if how else ''}."


def _day(value) -> str:
    if not value:
        return '—'
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).date().isoformat()
    except ValueError:
        return str(value)[:10]


def write_readme(root: Path, release: dict, *, versions_of: Optional[Callable[[list[str]], dict]] = None) -> Path:
    """``README.md`` at the top of a pulled release tree: the citation sentence
    and the facts behind it (design §4.6: every pulled DR tree carries the
    citation). Rewritten on every load; never read back."""
    from ._version import __version__

    tag = release.get('tag') or root.name
    held = reader_programs(release)
    r = roster(release)
    public = [p for p in held if (r.get(p) or {}).get('is_public')]
    private = [p for p in held if p in r and not r[p].get('is_public')]
    counts = release.get('counts_loaded') or {}
    lines = [f"# CAMPFIRE {cite_name({**release, 'tag': tag})}", "",
             "Cite this release as:", "",
             *(x for i, line in enumerate(cite_sentence(release, versions_of=versions_of).split('\n'))
               for x in ((f"    {line}", "") if i == 0 else (line, "")))]
    if release.get('doi'):
        lines.append(f"DOI: {release['doi']}")
    lines += [f"Frozen: {_day(release.get('frozen_at'))}. Published: {_day(release.get('published_at'))}. "
              f"Release format v{release.get('format_version') or 1}.",
              f"Loaded here: {_day(release.get('loaded_at'))} by campfire-jwst {__version__}.", ""]
    if held:
        lines.append(f"Programs held in this copy: {', '.join(held)}.")
        if public or private:
            lines.append(f"  public, on the DOI record: {', '.join(public) or 'none'}; "
                         f"proprietary, described in the sentence: {', '.join(private) or 'none'}.")
        lines.append("")
    if counts:
        lines += ["Rows loaded: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())) + ".", ""]
    lines += ["Open it:", "",
              "    from campfire import Campfire",
              f"    cf = Campfire(dr={tag!r})",
              f"    cf.cite()                         # this sentence, for the programs you select",
              "",
              f"Bytes: `campfire pull spec --dr {tag} --obs ... | --program ... | --all` lands the",
              "release's archived files under products/. The live tree is never touched.", ""]
    if release.get('known_issues'):
        lines += ["Known issues:", "", textwrap.indent(str(release['known_issues']).strip(), "    "), ""]
    if release.get('notes'):
        lines += ["Notes:", "", textwrap.indent(str(release['notes']).strip(), "    "), ""]
    lines.append(f"Written by campfire pull spec --dr on {datetime.now(timezone.utc).date().isoformat()}; "
                 f"regenerated on every load.")
    path = root / 'README.md'
    tmp = path.with_name('README.md.part')
    tmp.write_text("\n".join(lines) + "\n", encoding='utf-8')
    tmp.replace(path)
    return path
