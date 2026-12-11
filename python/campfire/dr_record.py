"""The Zenodo record of a data release: what it says, and the review of it.

A release's DOI record describes the release in words. The words come from
a template and from the review:

* a **template** per scope in this package
  (``data/zenodo_description_spectroscopy.md``, ``..._imaging.md``) holds the
  words: what the release is, how to get the data, how to cite it, the links.
  Its owner edits it like any file of the repository. Its placeholders are
  listed in its own header comment: the record's own (:data:`RECORD_FIELDS`)
  and those of the release's default page (``dr_draft.PAGE_FIELDS``), filled
  from the rows frozen with the release;
* what is particular to one release is written at the review (below). The
  release's page (``dr_releases.page_md``) is available as ``{{page}}`` and
  not used by default. The umbrella record has a template of its own,
  ``data/zenodo_umbrella.md``.

The rendered text is Markdown; Zenodo takes HTML, so :func:`markdown_to_html`
converts the subset release pages use (headings, paragraphs, emphasis, code,
links, lists, tables, quotes, fenced code) and escapes everything else. No
Markdown library is a dependency of the client, and the subset is small.
Links are made absolute on the portal: a site path (``/releases/...``) gets
the site's address, ``docs/<slug>`` becomes the release's docs page (as the
release page resolves it), and a link or image relative to the page (a page
figure, an anchor) has nothing to point at on Zenodo: a link keeps its text,
an image is left out (an ``https:`` image becomes a link to it).

**The review point.** ``campfire dr publish`` stops between the checks and the
deposit and writes the proposed record to a folder: ``description.md`` (the
rendered Markdown, the form to edit), ``record.json`` (the other metadata,
under ``editable`` and ``fixed``) and ``preview.html``. Run again, it reads
the folder, validates it and saves what was approved with the release
(``dr_deposits.record_metadata``, step ``reviewed``); the deposit sends that
and nothing else, on whichever machine it runs. What is fixed (the DOI,
license, version, publication date, related identifiers including the
umbrella record, community, rehearsal marking) is set by CAMPFIRE when the
record is sent; a fixed key changed in the folder is an error. A sandbox
record's ``[REHEARSAL]`` title prefix and its notice are added when the
metadata is sent, not written into the editable text, so an edit cannot
remove them. The record of a withdrawn release is marked the same way
(``[WITHDRAWN]`` and a notice with the date, the reason and the
replacement: the fixed key ``withdrawn``, :func:`withdrawal_facts`), and
loses the marking when the release is published again.

A folder remembers what CAMPFIRE wrote in it (``.zenodo-record.json``: the
release, the DOI, a checksum of each file). A file whose checksum no longer
matches is the owner's edit: it is read, never overwritten (``preview.html``
excepted: it is only a rendering).
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from .cite import SITE_URL, cite_name, release_citation
from .dr import instrument_label

DATA_DIR = Path(__file__).with_name('data')
#: The description template per scope.
DESCRIPTION_TEMPLATES = {'nirspec': 'zenodo_description_spectroscopy.md', 'imaging': 'zenodo_description_imaging.md'}
UMBRELLA_TEMPLATE = 'zenodo_umbrella.md'
#: The placeholders about the record itself; a description template may also
#: name those of the release's default page (:func:`description_fields`).
RECORD_FIELDS = ('release_name', 'tag', 'summary', 'page', 'citation', 'program_ids', 'doi',
                 'release_page_url', 'files_api_url')
#: The placeholders of the umbrella template.
UMBRELLA_FIELDS = ('releases_url',)

REHEARSAL_TITLE = '[REHEARSAL] '
REHEARSAL_NOTICE = ('<p><strong>A rehearsal of the CAMPFIRE release procedure. Not a data release; do not '
                    'cite.</strong></p>')
WITHDRAWN_TITLE = '[WITHDRAWN] '
#: Shown by a preview made before the release's DOI is reserved.
PLACEHOLDER_DOI = '10.XXXX/zenodo.XXXXXXX'
LICENSE = 'cc-by-4.0'
#: What the owner may change at the review point (besides description.md).
EDITABLE = ('title', 'creators', 'keywords')
_CREATOR_KEYS = ('name', 'affiliation', 'orcid')

DESCRIPTION_FILE = 'description.md'
RECORD_FILE = 'record.json'
PREVIEW_FILE = 'preview.html'
STATE_FILE = '.zenodo-record.json'
#: The files whose edits are the owner's (preview.html is a rendering, always written again).
OWNED_FILES = (DESCRIPTION_FILE, RECORD_FILE)

ABOUT = [
    "The Zenodo record of a CAMPFIRE data release, as it will be sent.",
    "The description is description.md (Markdown; Zenodo gets it as HTML).",
    "Keys under 'editable' may be changed. Keys under 'fixed' are set by CAMPFIRE when the record is sent; "
    "changing one is an error.",
    "A sandbox record (rehearsal) gets '[REHEARSAL] ' before its title and a notice above its description.",
    "The record of a withdrawn release gets '[WITHDRAWN] ' before its title and a notice above its description.",
]


class TemplateError(ValueError):
    """A template names a placeholder it cannot have."""


class ReviewError(ValueError):
    """The review folder cannot be used as it is (what to fix is in the message)."""


# -- templates -----------------------------------------------------------------
_COMMENT = re.compile(r'<!--.*?-->', re.S)
_PLACEHOLDER = re.compile(r'\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}')
_FENCE = re.compile(r'^\s{0,3}(`{3,}|~{3,})')
_HEADING = re.compile(r'^(#{1,6})\s+\S')


def load_template(name: str) -> str:
    """A template of this package's ``data/`` directory."""
    return (DATA_DIR / name).read_text(encoding='utf-8')


def strip_comments(text: str) -> str:
    """*text* without its HTML comments (a page draft starts with one)."""
    return _COMMENT.sub('', text or '')


def _blocks(text: str) -> list[str]:
    """Blank-line separated blocks, a fenced code block kept whole."""
    blocks, cur, fence = [], [], None
    for line in text.split('\n'):
        m = _FENCE.match(line)
        if fence is not None:
            cur.append(line)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence):
                fence = None
            continue
        if m:
            fence = m.group(1)
            cur.append(line)
            continue
        if line.strip():
            cur.append(line)
        elif cur:
            blocks.append('\n'.join(cur))
            cur = []
    if cur:
        blocks.append('\n'.join(cur))
    return blocks


def _heading_level(block: str) -> Optional[int]:
    m = _HEADING.match(block)
    return len(m.group(1)) if m and '\n' not in block.strip() else None


def render_template(template: str, values: dict) -> str:
    """Fill *template*'s ``{{name}}`` placeholders from *values*.

    Comments are removed first (a template documents itself in one). A
    block (paragraph, list, table, quote) that names a placeholder whose
    value is empty is left out, and so is a heading left with nothing under
    it before the next heading of its level. A placeholder that is not a key
    of *values* is an error. A value is inserted as it is and never read
    for placeholders again."""
    body = strip_comments(template)
    unknown = sorted(set(_PLACEHOLDER.findall(body)) - set(values))
    if unknown:
        raise TemplateError(f"unknown placeholder{'s' if len(unknown) > 1 else ''} "
                            f"{', '.join('{{' + n + '}}' for n in unknown)}; known: "
                            f"{', '.join('{{' + n + '}}' for n in values)}")

    def empty(name):
        return not str(values.get(name) if values.get(name) is not None else '').strip()
    kept = [b for b in _blocks(body) if not any(empty(n) for n in _PLACEHOLDER.findall(b))]
    dropped = True
    while dropped:      # a heading with nothing under it, until none is left
        dropped = False
        for i, block in enumerate(kept):
            level = _heading_level(block)
            if level is None:
                continue
            nxt = _heading_level(kept[i + 1]) if i + 1 < len(kept) else 0
            if nxt is not None and nxt <= level:
                del kept[i]
                dropped = True
                break
    rendered = [_PLACEHOLDER.sub(lambda m: str(values[m.group(1)]).strip(), b) for b in kept]
    return '\n\n'.join(rendered).strip() + '\n'


# -- Markdown to HTML ----------------------------------------------------------
_ITEM = re.compile(r'^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$')
_ATX = re.compile(r'^\s{0,3}(#{1,6})\s+(.*?)(?:\s+#+)?\s*$')
_RULE = re.compile(r'^\s{0,3}([-*_])(?:\s*\1){2,}\s*$')
_QUOTE = re.compile(r'^\s{0,3}>\s?(.*)$')
_TABLE_SEP = re.compile(r'^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$')
_LINK_BODY = r'\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\(\s*<?([^\s<>()]*(?:\([^\s()]*\)[^\s<>()]*)*)>?(?:\s+"[^"]*")?\s*\)'
_IMAGE = re.compile('!' + _LINK_BODY)
_LINK = re.compile(_LINK_BODY)
_AUTOLINK = re.compile(r'<((?:https?://|mailto:)[^\s<>]+)>', re.I)
_BARE_URL = re.compile(r'(?<![\w/@])(https?://[^\s<>\x00]*[^\s<>\x00.,;:!?\'")\]*])', re.I)
_DOC_LINK = re.compile(r'^(?:\./)?docs/(?:\d+[-_.])?([A-Za-z0-9][A-Za-z0-9._-]*?)(?:\.md)?(#.*)?$')


def _href(url: str, ctx: dict) -> Optional[str]:
    """Where a link of the page points from a Zenodo record, or None when
    nothing there can be reached (a link relative to the page, a script)."""
    site_url, tag = ctx['site_url'], ctx.get('tag')
    u = url.strip()
    if re.match(r'^(https?:|mailto:)', u, re.I):
        return u
    if u.startswith('//') or re.match(r'^[a-z][a-z0-9+.-]*:', u, re.I):
        return None
    m = _DOC_LINK.match(u)
    if m and tag:
        slug = re.sub(r'[^a-z0-9]+', '-', m.group(1).lower()).strip('-')
        return f"{site_url.rstrip('/')}/releases/{tag}/docs/{slug}{m.group(2) or ''}" if slug else None
    if u.startswith('/'):
        return site_url.rstrip('/') + u
    return None


def _inline(text: str, ctx: dict, *, links: bool = True) -> str:
    """One run of inline Markdown as HTML; everything that is not markup is
    escaped. *links* False: the text of a link (no link inside a link)."""
    tokens: list[str] = []

    def keep(s: str) -> str:
        tokens.append(s)
        return f'\x00{len(tokens) - 1}\x00'

    def image(m):
        alt, src = m.group(1), m.group(2)
        if links and re.match(r'^https://', src, re.I):      # an image Zenodo can link to; a page figure it cannot show
            return keep(f'<a href="{html.escape(src, quote=True)}">{html.escape(alt or src)}</a>')
        return keep(html.escape(alt) if not links else '')

    def link(m):
        label, href = m.group(1), _href(m.group(2), ctx)
        inner = _inline(label, ctx, links=False)
        return keep(f'<a href="{html.escape(href, quote=True)}">{inner}</a>' if href and links else inner)

    def url(m):
        u = m.group(1)
        shown = html.escape(u.removeprefix('mailto:'))
        return keep(f'<a href="{html.escape(u, quote=True)}">{shown}</a>' if links else shown)

    text = text.replace('\x00', '')
    text = re.sub(r'\\([\\`*_{}\[\]()#+\-.!|<>~])', lambda m: keep(html.escape(m.group(1))), text)
    text = re.sub(r'(`+)(.+?)\1', lambda m: keep(f'<code>{html.escape(m.group(2).strip())}</code>'), text)
    text = _IMAGE.sub(image, text)
    text = _LINK.sub(link, text)
    text = _AUTOLINK.sub(url, text)
    text = _BARE_URL.sub(url, text)
    text = html.escape(text, quote=False)
    text = re.sub(r'\*\*(?=\S)(.+?)(?<=\S)\*\*', r'<strong>\1</strong>', text)
    text = re.sub(r'(?<!\w)__(?=\S)(.+?)(?<=\S)__(?!\w)', r'<strong>\1</strong>', text)
    text = re.sub(r'\*(?=\S)(.+?)(?<=\S)\*', r'<em>\1</em>', text)
    text = re.sub(r'(?<!\w)_(?=\S)(.+?)(?<=\S)_(?!\w)', r'<em>\1</em>', text)
    return re.sub(r'\x00(\d+)\x00', lambda m: tokens[int(m.group(1))], text)


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(' '))


def _starts_block(lines: list[str], i: int) -> bool:
    line = lines[i]
    return bool(_ATX.match(line) or _FENCE.match(line) or _QUOTE.match(line) or _ITEM.match(line)
                or (line.lstrip().startswith('|') and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1])))


def _cells(line: str) -> list[str]:
    s = line.strip()
    s = s[1:] if s.startswith('|') else s
    s = s[:-1] if s.endswith('|') and not s.endswith('\\|') else s
    return [c.strip().replace('\\|', '|') for c in re.split(r'(?<!\\)\|', s)]


def _list(lines: list[str], i: int, ctx: dict) -> tuple[str, int]:
    first = _ITEM.match(lines[i])
    base, ordered = len(first.group(1)), first.group(2)[0].isdigit()
    items: list[list[str]] = []
    n = len(lines)
    while i < n:
        line = lines[i]
        if not line.strip():
            j = i + 1
            while j < n and not lines[j].strip():
                j += 1
            m = _ITEM.match(lines[j]) if j < n else None
            if j < n and ((m and len(m.group(1)) == base and m.group(2)[0].isdigit() == ordered)
                          or (_indent(lines[j]) > base and not (m and len(m.group(1)) <= base))):
                i = j
                continue
            break
        m = _ITEM.match(line)
        if m and len(m.group(1)) <= base:
            if len(m.group(1)) < base or m.group(2)[0].isdigit() != ordered:
                break
            items.append([m.group(3)])
        elif _indent(line) > base and items:
            items[-1].append(line)
        else:
            break
        i += 1
    out = []
    for item in items:
        head, rest = item[0], item[1:]
        if rest:
            cut = min(_indent(r) for r in rest if r.strip())
            rest = [r[cut:] for r in rest]
        k = next((j for j in range(len(rest)) if _starts_block(rest, j)), len(rest))
        text = ' '.join([head] + [r.strip() for r in rest[:k]])
        body = _inline(text, ctx) + ''.join(_blocks_html(rest[k:], ctx))
        out.append(f'<li>{body}</li>')
    tag = 'ol' if ordered else 'ul'
    return f'<{tag}>' + ''.join(out) + f'</{tag}>', i


def _blocks_html(lines: list[str], ctx: dict) -> list[str]:
    out: list[str] = []
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        m = _FENCE.match(line)
        if m:
            fence, body = m.group(1), []
            i += 1
            while i < n and not (_FENCE.match(lines[i]) and lines[i].strip()[0] == fence[0]
                                 and len(_FENCE.match(lines[i]).group(1)) >= len(fence)):
                body.append(lines[i])
                i += 1
            i += 1
            out.append('<pre><code>' + html.escape('\n'.join(body)) + '</code></pre>')
            continue
        m = _ATX.match(line)
        if m:
            level = len(m.group(1))
            out.append(f'<h{level}>{_inline(m.group(2), ctx)}</h{level}>')
            i += 1
            continue
        if _RULE.match(line):
            out.append('<hr>')
            i += 1
            continue
        if line.lstrip().startswith('|') and i + 1 < n and _TABLE_SEP.match(lines[i + 1]):
            header = _cells(line)
            rows = []
            i += 2
            while i < n and lines[i].lstrip().startswith('|'):
                rows.append(_cells(lines[i]))
                i += 1
            cells = ''.join(f'<th>{_inline(c, ctx)}</th>' for c in header)
            body = ''.join('<tr>' + ''.join(f'<td>{_inline(c, ctx)}</td>' for c in r) + '</tr>' for r in rows)
            out.append(f'<table><tbody><tr>{cells}</tr>{body}</tbody></table>')
            continue
        if _QUOTE.match(line):
            quoted = []
            while i < n and lines[i].strip() and _QUOTE.match(lines[i]):
                quoted.append(_QUOTE.match(lines[i]).group(1))
                i += 1
            inner = ''.join(_blocks_html(quoted, ctx))
            if inner:
                out.append(f'<blockquote>{inner}</blockquote>')
            continue
        if _ITEM.match(line):
            block, i = _list(lines, i, ctx)
            out.append(block)
            continue
        para = [line.strip()]
        i += 1
        while i < n and lines[i].strip() and not _starts_block(lines, i) and not _RULE.match(lines[i]):
            para.append(lines[i].strip())
            i += 1
        text = _inline('\n'.join(para), ctx)
        if text.strip():
            out.append(f'<p>{text}</p>')
    return out


def markdown_to_html(text: str, *, site_url: str = SITE_URL, tag: Optional[str] = None) -> str:
    """The HTML of *text* (Markdown) for a Zenodo description. *tag* names
    the release whose page the text is, for its ``docs/`` links."""
    lines = strip_comments(text).replace('\r\n', '\n').replace('\t', '    ').split('\n')
    return ''.join(_blocks_html(lines, {'site_url': site_url, 'tag': tag}))


# -- what a record says --------------------------------------------------------
def _n(v) -> str:
    return f"{int(v):,}"


def _plural(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ', '.join(parts[:-1]) + ' and ' + parts[-1]


def _scope(release: dict) -> str:
    return release.get('scope') or ('imaging' if release.get('field') else 'nirspec')


def description_fields(scope: str) -> tuple:
    """Every placeholder a description template of *scope* may name."""
    from .dr_draft import PAGE_FIELDS
    return tuple(dict.fromkeys(RECORD_FIELDS + PAGE_FIELDS[scope]))


def record_facts(client, release: dict) -> dict:
    """What a description names that the release row does not hold: the
    values of the default page's placeholders (``dr_draft.page_values``:
    counts, gratings, redshift grades, filters, software, program IDs), read
    from the rows frozen with the release, and links to its docs pages."""
    from .dr_draft import _rows, page_values
    docs = [(r['slug'], r.get('title') or r['slug'])
            for r in sorted(_rows(client, 'dr_docs', 'slug,title,position', release['tag']),
                            key=lambda r: (r.get('position') or 0, r['slug']))]
    return page_values(client, release, what_changed=release.get('notes'), docs=docs, todo=False)


def summary(release: dict, facts: Optional[dict] = None) -> str:
    """The headline numbers of a release, as a phrase: its public spectra,
    objects and programs, or each instrument's filters, tiles and area. From
    the release row's ``counts`` (the public data only) and *facts*
    (``{'mosaics': {instrument: {filters, tiles}}}``, from the frozen mosaic
    index); empty when there is nothing to say."""
    from .dr_draft import release_instruments
    facts = facts or {}
    counts = release.get('counts') or {}
    if release.get('scope') == 'nirspec':
        pub = counts.get('public') if isinstance(counts.get('public'), dict) else None
        src = pub if pub is not None else counts
        spectra, objects = src.get('spectra'), src.get('objects')
        programs = pub.get('programs') if pub is not None else counts.get('nirspec_programs')
        if spectra is None:
            return ''
        text = f"{_n(spectra)} spectra"
        if objects is not None:
            text += f" of {_n(objects)} objects"
        if programs is not None:
            text += f" from {_plural(int(programs), 'program')}"
        catalogs = [c for c in release.get('components') or [] if str(c).startswith('photometry/')]
        if catalogs:
            text += f", cross-matched to {_plural(len(catalogs), 'photometric catalog')}"
        return text
    if release.get('scope') == 'imaging':
        by_component = counts.get('by_component') or {}
        parts = []
        for inst in release_instruments(release):
            f = (facts.get('mosaics') or {}).get(inst) or {}
            comp = by_component.get(f"{inst}/{release.get('field')}") or {}
            label = instrument_label(inst)
            if f.get('filters') or f.get('tiles'):
                text = f"{label} mosaics"
                if f.get('filters'):
                    text += f" in {_plural(f['filters'], 'filter')}"
                if f.get('tiles'):
                    text += f" on {_plural(f['tiles'], 'tile')}"
            elif comp.get('mosaics'):
                text = f"{_n(comp['mosaics'])} {label} mosaic{'' if comp['mosaics'] == 1 else 's'}"
            else:
                text = f"{label} mosaics"
            if comp.get('area_arcmin2'):
                text += f" covering {float(comp['area_arcmin2']):,.0f} arcmin²"
            parts.append(text)
        return _join(parts) if parts else ''
    return ''


def urls(tag: str, site_url: str = SITE_URL) -> tuple[str, str]:
    """``(release page, file-list API route)`` of *tag*."""
    base = site_url.rstrip('/')
    return f"{base}/releases/{tag}", f"{base}/api/v1/dr/{tag}/files"


def description_values(release: dict, d: Optional[dict], facts: Optional[dict] = None, *,
                       site_url: str = SITE_URL) -> dict:
    """The values of the description template's placeholders for *release*
    (its row as the bundle states it) and its publish record *d*."""
    tag = release['tag']
    doi = (d or {}).get('doi') or release.get('doi') or PLACEHOLDER_DOI
    page_url, api_url = urls(tag, site_url)
    values = {name: '' for name in description_fields(_scope(release))}
    values.update({
        'release_name': cite_name(release),
        'tag': tag,
        'summary': summary(release),
        'page': strip_comments(release.get('page_md') or '').strip(),
        'citation': release_citation({**release, 'doi': doi}, site_url)['text'],
        'doi': doi,
        'release_page_url': page_url,
        'files_api_url': api_url,
    })
    # what the release row itself says
    for name, value in (('version', release.get('version_label')), ('field', str(release.get('field') or '').upper())):
        if name in values:
            values[name] = str(value or '')
    # what the frozen rows say (a phrase over them where the row alone gave one)
    values.update({k: str(v) for k, v in (facts or {}).items() if k in values and str(v).strip()})
    return values


def creators(release: dict) -> list[dict]:
    """The record's creators: the release's authors, in order, with the ORCID
    iD and affiliation of those who gave one."""
    out = []
    for a in release.get('authors') or []:
        if not isinstance(a, dict) or not str(a.get('name') or '').strip():
            continue
        c = {'name': str(a['name']).strip()}
        if a.get('affiliation'):
            c['affiliation'] = str(a['affiliation'])
        if a.get('orcid'):
            c['orcid'] = str(a['orcid'])
        out.append(c)
    return out or [{'name': 'CAMPFIRE collaboration'}]


def keywords(release: dict) -> list[str]:
    """The record's keywords; a field release's also name its field and instruments."""
    from .dr_draft import release_instruments
    if release.get('scope') == 'nirspec':
        return ['JWST', 'CAMPFIRE', 'NIRSpec', 'data release']
    out = ['JWST', 'CAMPFIRE', 'imaging', 'data release']
    if release.get('field'):
        out.append(str(release['field']).upper())
    return out + [instrument_label(i) for i in release_instruments(release)]


def default_record(release: dict, d: Optional[dict], facts: Optional[dict] = None, *, site_url: str = SITE_URL,
                   template: Optional[str] = None) -> dict:
    """The record CAMPFIRE proposes for *release*: ``{description_md, title,
    creators, keywords}``, the editable part of what is sent."""
    text = render_template(template if template is not None else load_template(DESCRIPTION_TEMPLATES[_scope(release)]),
                           description_values(release, d, facts, site_url=site_url))
    return {'description_md': text, 'title': f"CAMPFIRE {cite_name(release)}", 'creators': creators(release),
            'keywords': keywords(release)}


def _parse(when) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(when).replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return None


def withdrawal_facts(client, release: dict, *, site_url: str = SITE_URL) -> Optional[dict]:
    """The withdrawal a release's record states while the release is
    withdrawn (``{date, reason, replacement}``: the replacing release's DOI
    as a link, or its page when it has no registered DOI), else None."""
    tag = release['tag']
    rows = (client.table('dr_releases').select('tag,state,withdrawn_at,withdrawn_reason,replaced_by')
            .eq('tag', tag).limit(1).execute().data) or []
    row = rows[0] if rows else {}
    if row.get('state') != 'withdrawn':
        return None
    when = _parse(row.get('withdrawn_at')) or datetime.now(timezone.utc)
    replacement = None
    if row.get('replaced_by'):
        repl = (client.table('dr_releases').select('tag,state,doi,doi_rehearsal').eq('tag', row['replaced_by'])
                .limit(1).execute().data) or []
        # named only while it is out, as on the release's page (dr_release_notice): a public
        # record never points at a release readers cannot open
        if repl and repl[0].get('state') in ('published', 'retired'):
            doi = repl[0].get('doi') or None
            rehearsal = bool(repl[0].get('doi_rehearsal') or str(doi or '').startswith('10.5072/'))
            replacement = (f"https://doi.org/{doi}" if doi and not rehearsal
                           else urls(row['replaced_by'], site_url)[0])
    return {'date': when.astimezone(timezone.utc).strftime('%Y-%m-%d'),
            'reason': str(row.get('withdrawn_reason') or '').strip() or None,
            'replacement': replacement}


def withdrawn_notice(withdrawn: dict) -> str:
    """The notice above the description of a withdrawn release's record."""
    parts = [f"<strong>This release was withdrawn on {html.escape(str(withdrawn.get('date') or ''))}.</strong>"]
    if withdrawn.get('reason'):
        parts.append(f"Reason: {html.escape(str(withdrawn['reason']))}")
    if withdrawn.get('replacement'):
        url = html.escape(str(withdrawn['replacement']), quote=True)
        parts.append(f'Replaced by: <a href="{url}">{url}</a>')
    return '<p>' + '<br>'.join(parts) + '</p>'


def fixed_values(release: dict, d: Optional[dict], *, sandbox: Optional[bool] = None,
                 umbrella_doi: Optional[str] = None, community: Optional[str] = None,
                 site_url: str = SITE_URL, withdrawal: Optional[dict] = None) -> dict:
    """What CAMPFIRE sets in a release's record and nobody edits. A
    withdrawn release's (*withdrawal*, :func:`withdrawal_facts`) adds the
    key ``withdrawn``."""
    d = d or {}
    tag = release['tag']
    page_url, api_url = urls(tag, site_url)
    planned = _parse(d.get('planned_published_at')) or _parse(release.get('published_at')) or datetime.now(timezone.utc)
    related = [{'identifier': page_url, 'relation': 'isDocumentedBy', 'scheme': 'url'},
               {'identifier': api_url, 'relation': 'isSupplementedBy', 'scheme': 'url'}]
    if umbrella_doi:
        related.append({'identifier': umbrella_doi, 'relation': 'isPartOf', 'scheme': 'doi'})
    notes = []
    if d.get('files_sha256'):
        notes.append(f"sha256 of tables/files.ecsv, which lists every data file with its checksum: "
                     f"{str(d['files_sha256']).removeprefix('sha256:')}")
    if d.get('bundle_sha256'):
        notes.append(f"sha256 of campfire-{tag}.tar.gz: {str(d['bundle_sha256']).removeprefix('sha256:')}")
    out = {
        'tag': tag,
        'doi': d.get('doi') or release.get('doi') or PLACEHOLDER_DOI,
        'version': str(release['version_label']) if release.get('version_label') else None,
        'upload_type': 'dataset',
        'access_right': 'open',
        'license': LICENSE,
        'publication_date': planned.astimezone(timezone.utc).strftime('%Y-%m-%d'),
        'related_identifiers': related,
        'community': community or None,
        'rehearsal': bool(d.get('sandbox')) if sandbox is None else bool(sandbox),
        'notes': '<br>'.join(notes) or None,
    }
    if withdrawal:
        out['withdrawn'] = dict(withdrawal)
    return out


def zenodo_metadata(record: dict, fixed: dict, *, site_url: str = SITE_URL, update: bool = False) -> dict:
    """The metadata Zenodo is sent: the approved *record* (its description
    converted to HTML) with the *fixed* values, the rehearsal marking on a
    sandbox record and the withdrawal marking on a withdrawn release's.
    *update*: for a published record (its DOI named, none to reserve)."""
    rehearsal = bool(fixed.get('rehearsal'))
    withdrawn = fixed.get('withdrawn') or None
    title = str(record['title']).strip()
    if withdrawn and not title.startswith(WITHDRAWN_TITLE.strip()):
        title = WITHDRAWN_TITLE + title
    if rehearsal and not title.startswith(REHEARSAL_TITLE.strip()):
        title = REHEARSAL_TITLE + title
    body = markdown_to_html(record['description_md'], site_url=site_url, tag=fixed.get('tag'))
    meta = {
        'title': title,
        'upload_type': fixed['upload_type'],
        'description': ((withdrawn_notice(withdrawn) if withdrawn else '') + (REHEARSAL_NOTICE if rehearsal else '')
                        + body),
        'creators': [{k: c[k] for k in _CREATOR_KEYS if c.get(k)} for c in record['creators']],
        'publication_date': fixed['publication_date'],
        'access_right': fixed['access_right'],
        'license': fixed['license'],
        'keywords': list(record.get('keywords') or []),
        'related_identifiers': list(fixed['related_identifiers']),
    }
    if update:
        meta['doi'] = fixed['doi']
    else:
        meta['prereserve_doi'] = True
    if fixed.get('version'):
        meta['version'] = fixed['version']
    if fixed.get('notes'):
        meta['notes'] = fixed['notes']
    if fixed.get('community'):
        meta['communities'] = [{'identifier': fixed['community']}]
    return meta


def umbrella_description(*, sandbox: bool, site_url: str = SITE_URL, template: Optional[str] = None) -> str:
    """The HTML description of the umbrella record, from its template."""
    text = render_template(template if template is not None else load_template(UMBRELLA_TEMPLATE),
                           {'releases_url': f"{site_url.rstrip('/')}/releases"})
    return (REHEARSAL_NOTICE if sandbox else '') + markdown_to_html(text, site_url=site_url)


# -- checking an edited record -------------------------------------------------
_ORCID = re.compile(r'^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$')


def check_record(record: dict, *, site_url: str = SITE_URL, tag: Optional[str] = None) -> list[str]:
    """What is wrong with an edited record (``{description_md, title,
    creators, keywords}``); empty when it can be sent."""
    problems = []
    if not markdown_to_html(str(record.get('description_md') or ''), site_url=site_url, tag=tag).strip():
        problems.append(f"{DESCRIPTION_FILE} is empty (it must say something once comments are removed)")
    if not isinstance(record.get('title'), str) or not record['title'].strip():
        problems.append(f"{RECORD_FILE}: editable.title must be a non-empty string")
    people = record.get('creators')
    if not isinstance(people, list) or not people:
        problems.append(f"{RECORD_FILE}: editable.creators must be a non-empty list")
    else:
        for n, c in enumerate(people, 1):
            if not isinstance(c, dict) or not isinstance(c.get('name'), str) or not c['name'].strip():
                problems.append(f"{RECORD_FILE}: creator {n} needs a name")
                continue
            odd = sorted(set(c) - set(_CREATOR_KEYS))
            if odd:
                problems.append(f"{RECORD_FILE}: creator {n} ({c['name']}) has unknown key(s) {', '.join(odd)}; "
                                f"a creator has {', '.join(_CREATOR_KEYS)}")
            if c.get('orcid') and not _ORCID.match(str(c['orcid'])):
                problems.append(f"{RECORD_FILE}: creator {n} ({c['name']}): {c['orcid']} is not an ORCID iD "
                                f"(0000-0000-0000-0000)")
            if c.get('affiliation') is not None and not isinstance(c['affiliation'], str):
                problems.append(f"{RECORD_FILE}: creator {n} ({c['name']}): affiliation must be a string")
    words = record.get('keywords')
    if not isinstance(words, list) or not all(isinstance(w, str) and w.strip() for w in words):
        problems.append(f"{RECORD_FILE}: editable.keywords must be a list of non-empty strings")
    return problems


# -- the review folder ---------------------------------------------------------
def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def proposal_sha(record: dict) -> str:
    return _sha(json.dumps(record, sort_keys=True, ensure_ascii=False).encode('utf-8'))


def record_json(record: dict, fixed: dict) -> str:
    editable = {k: record[k] for k in EDITABLE}
    return json.dumps({'about': ABOUT, 'editable': editable, 'fixed': fixed}, indent=2, ensure_ascii=False) + '\n'


def preview_html(record: dict, fixed: dict, *, site_url: str = SITE_URL) -> str:
    """A minimal page showing the record as Zenodo will: title, creators, description."""
    meta = zenodo_metadata(record, fixed, site_url=site_url)
    people = '; '.join(c['name'] for c in meta['creators'])
    facts = ' · '.join(x for x in (f"DOI {fixed.get('doi')}", fixed.get('version'), fixed.get('publication_date'),
                                   'CC BY 4.0') if x)
    return ('<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{html.escape(meta["title"])}</title><style>'
            'body{max-width:48rem;margin:2rem auto;padding:0 1rem;font:16px/1.55 system-ui,sans-serif;color:#222}'
            'table{border-collapse:collapse;margin:1rem 0}td,th{border:1px solid #ccc;padding:.25rem .5rem;'
            'text-align:left}code{background:#f2f2f2;padding:0 .2rem}blockquote{margin:1rem 0;padding-left:1rem;'
            'border-left:3px solid #ccc;color:#444}.meta{color:#666}</style></head><body>\n'
            f'<h1>{html.escape(meta["title"])}</h1>\n<p>{html.escape(people)}</p>\n'
            f'<p class="meta">{html.escape(facts)}<br>Keywords: {html.escape(", ".join(meta["keywords"]))}</p>\n'
            f'{meta["description"]}\n</body></html>\n')


def read_state(directory: Path) -> Optional[dict]:
    """What CAMPFIRE wrote in *directory* (None when it wrote nothing there)."""
    p = Path(directory) / STATE_FILE
    try:
        state = json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return state if isinstance(state, dict) else None


def edited_files(directory: Path, state: Optional[dict]) -> list[str]:
    """The owner's files of *directory* that differ from what CAMPFIRE wrote
    (all that exist, when it wrote nothing there)."""
    d, written = Path(directory), (state or {}).get('written') or {}
    out = []
    for name in OWNED_FILES:
        p = d / name
        if p.exists() and written.get(name) != _sha(p.read_bytes()):
            out.append(name)
    return out


def matches(state: Optional[dict], *, tag: str, doi: Optional[str]) -> bool:
    """Whether a folder was written for this release and DOI."""
    return bool(state) and state.get('tag') == tag and state.get('doi') == doi


def write_folder(directory, record: dict, fixed: dict, *, kind: str, site_url: str = SITE_URL,
                 proposed: Optional[dict] = None) -> Path:
    """Write *record* and *fixed* to *directory* (created). Refuses when a
    file there was edited since CAMPFIRE wrote it: an edit is never
    overwritten. *proposed* is CAMPFIRE's own proposal, remembered to tell
    later whether it changed."""
    d = Path(directory)
    edited = edited_files(d, read_state(d))
    if edited:
        raise ReviewError(f"{d} holds {', '.join(edited)}, edited since CAMPFIRE wrote {'it' if len(edited) == 1 else 'them'} "
                          f"for another DOI or release, or not written by CAMPFIRE: not overwritten. Move "
                          f"{'it' if len(edited) == 1 else 'them'} aside or choose another folder.")
    d.mkdir(parents=True, exist_ok=True)
    files = {DESCRIPTION_FILE: record['description_md'].encode('utf-8'),
             RECORD_FILE: record_json(record, fixed).encode('utf-8'),
             PREVIEW_FILE: preview_html(record, fixed, site_url=site_url).encode('utf-8')}
    for name, data in files.items():
        (d / name).write_bytes(data)
    state = {'tag': fixed['tag'], 'doi': fixed['doi'], 'kind': kind, 'fixed': fixed,
             'proposed': proposal_sha(proposed or record),
             'written': {name: _sha(data) for name, data in files.items()},
             'written_at': datetime.now(timezone.utc).replace(microsecond=0).isoformat()}
    (d / STATE_FILE).write_text(json.dumps(state, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    return d


def read_folder(directory, state: dict, *, site_url: str = SITE_URL) -> dict:
    """The record in *directory*, checked: ``{description_md, title,
    creators, keywords}``. Raises :class:`ReviewError` naming every problem,
    among them a fixed key that differs from what CAMPFIRE wrote."""
    d = Path(directory)
    problems = []
    try:
        description = (d / DESCRIPTION_FILE).read_text(encoding='utf-8')
    except OSError:
        description = ''
        problems.append(f"{DESCRIPTION_FILE} is missing")
    try:
        doc = json.loads((d / RECORD_FILE).read_text(encoding='utf-8'))
    except OSError:
        raise ReviewError(f"{d / RECORD_FILE} is missing") from None
    except ValueError as e:
        raise ReviewError(f"{d / RECORD_FILE} is not valid JSON: {e}") from None
    if not isinstance(doc, dict) or not isinstance(doc.get('editable'), dict) or not isinstance(doc.get('fixed'), dict):
        raise ReviewError(f"{d / RECORD_FILE} must keep its 'editable' and 'fixed' objects")
    editable, fixed, wrote = doc['editable'], doc['fixed'], state.get('fixed') or {}
    for k in sorted(set(editable) - set(EDITABLE)):
        problems.append(f"{RECORD_FILE}: editable.{k} is not a key of the record (editable: {', '.join(EDITABLE)})")
    for k in EDITABLE:
        if k not in editable:
            problems.append(f"{RECORD_FILE}: editable.{k} is missing")
    for k in sorted(set(wrote) | set(fixed)):
        if k not in fixed:
            problems.append(f"{RECORD_FILE}: fixed.{k} was removed; fixed keys are set by CAMPFIRE")
        elif k not in wrote:
            problems.append(f"{RECORD_FILE}: fixed.{k} is not a key CAMPFIRE sets; put changes under 'editable'")
        elif fixed[k] != wrote[k]:
            problems.append(f"{RECORD_FILE}: fixed.{k} was changed; it is set by CAMPFIRE and is not editable")
    record = {'description_md': description, **{k: editable.get(k) for k in EDITABLE}}
    if not problems:
        problems = check_record(record, site_url=site_url, tag=state.get('tag'))
    if problems:
        raise ReviewError(f"the record in {d} cannot be used:\n  " + '\n  '.join(problems))
    return record


def review(directory, proposal: dict, fixed: dict, *, site_url: str = SITE_URL,
           log: Callable[[str], None] = lambda m: None) -> Optional[dict]:
    """The review point of a publication: the approved record, or None after
    writing the proposal to *directory* for the owner to read and edit (the
    publication stops; run again, it reads the folder back).

    A folder written for this release and DOI is read back: edited or not,
    running again approves it. Unedited, while CAMPFIRE's proposal changed
    since (the page or the numbers changed), it is written again and the
    publication stops once more."""
    d = Path(directory)
    state = read_state(d)
    if not matches(state, tag=fixed['tag'], doi=fixed['doi']):
        write_folder(d, proposal, fixed, kind='review', site_url=site_url)
        return None
    record = read_folder(d, state, site_url=site_url)
    if state.get('proposed') != proposal_sha(proposal):
        if not edited_files(d, state):
            write_folder(d, proposal, fixed, kind='review', site_url=site_url)
            log(f"  the proposed record changed since {d}/ was written (the release page or its numbers): "
                f"written again")
            return None
        log(f"  (the proposed record changed since {d}/ was written; your edited files are used as they are)")
    return record


def preview(directory, proposal: dict, fixed: dict, *, site_url: str = SITE_URL) -> dict:
    """Write the proposed record to *directory* for reading (``preview.html``
    to open in a browser). A folder of this release and DOI whose files were
    edited keeps them: ``preview.html`` is written again from the edits."""
    d = Path(directory)
    state = read_state(d)
    if matches(state, tag=fixed['tag'], doi=fixed['doi']) and edited_files(d, state):
        record = read_folder(d, state, site_url=site_url)
        page = preview_html(record, fixed, site_url=site_url).encode('utf-8')
        (d / PREVIEW_FILE).write_bytes(page)
        state['written'][PREVIEW_FILE] = _sha(page)
        (d / STATE_FILE).write_text(json.dumps(state, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        return {'directory': d, 'kept_edits': True}
    write_folder(d, proposal, fixed, kind='preview', site_url=site_url)
    return {'directory': d, 'kept_edits': False}
