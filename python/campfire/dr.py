"""Data-release tooling: readiness (`campfire dr status`), freeze and purge.

P1 of the data-release plan for the
readiness report -- one SECURITY DEFINER RPC, ``dr_readiness()`` (admin or
service role), fetched and rendered here -- and P4a (§6) for the freeze:
``dr_enqueue_freeze`` starts it (pg_cron on production, inline where pg_cron is
absent), the CLI polls ``dr_releases`` until it leaves ``freezing``, and
``dr_purge_release`` deletes an unpublished tag.
Nothing here depends on the deploy extra — the CLI resolves the Supabase client
the same way ``campfire pull`` does and hands it in.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from .modality import IMAGING
from .transient import retry_transient


def fetch_readiness(client) -> dict:
    """Call ``dr_readiness()`` and return the report dict.

    Raises whatever the client raises (a non-admin gets the RPC's
    ``Access denied`` error; an older database without the function gets a
    PostgREST 404) — the CLI turns both into a one-line message.
    """
    resp = client.rpc('dr_readiness', {}).execute()
    data = resp.data
    if not isinstance(data, dict):
        raise RuntimeError(f"dr_readiness returned an unexpected payload: {data!r}")
    return data


# ---------------------------------------------------------------------------
# formatting
# ---------------------------------------------------------------------------

def _n(value: Any, absent: str = 'n/a') -> str:
    """Format a count; ``None`` (a column that does not exist yet) → *absent*."""
    if value is None:
        return absent
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value)


def _when(value: Any) -> str:
    """Short UTC timestamp for a jsonb timestamptz string."""
    if not value:
        return '-'
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return str(value)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime('%Y-%m-%d %H:%M UTC')


def _table(rows: list[list[str]], header: list[str], *, right: set[int] = frozenset()) -> list[str]:
    """Plain fixed-width table; columns in *right* are right-aligned."""
    widths = [len(h) for h in header]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    def fmt(cells: list[str]) -> str:
        return '  '.join(
            (c.rjust(widths[i]) if i in right else c.ljust(widths[i]))
            for i, c in enumerate(cells)
        ).rstrip()

    return ['  ' + fmt(header), '  ' + fmt(['-' * w for w in widths])] + ['  ' + fmt(r) for r in rows]


def versions_sorted(report: dict) -> list[tuple[str, int, int]]:
    """(cfpipe_version, spectra, observations) sorted by spectra desc, then name."""
    out = []
    for version, counts in (report.get('spectra_by_version') or {}).items():
        counts = counts or {}
        out.append((str(version), int(counts.get('spectra') or 0), int(counts.get('observations') or 0)))
    out.sort(key=lambda t: (-t[1], t[0]))
    return out


def format_readiness(report: dict) -> str:
    """Render the ``dr_readiness()`` payload as a readable report."""
    lines: list[str] = []
    lines.append(f"Data-release readiness  (generated {_when(report.get('generated_at'))})")
    lines.append('')

    pub = report.get('published') or {}
    lines.append(
        f"Published: {_n(pub.get('spectra'))} spectra · {_n(pub.get('observations'))} observations · "
        f"{_n(pub.get('programs'))} programs · {_n(pub.get('objects'))} objects")

    versions = versions_sorted(report)
    lines.append('')
    lines.append(f"Published spectra by cfpipe_version ({len(versions)} version string(s)):")
    if versions:
        lines.extend(_table(
            [[v, f"{s:,}", f"{o:,}"] for v, s, o in versions],
            ['cfpipe_version', 'spectra', 'observations'], right={1, 2}))
    else:
        lines.append('  (none)')

    drafts = report.get('drafts') or {}
    revoked = report.get('revoked') or {}
    lines.append('')
    # `mosaics` since the 2026-11 rename; a database that predates it answers
    # under `nircam_images`.
    draft_mosaics = drafts.get('mosaics', drafts.get('nircam_images'))
    lines.append(
        f"Drafts:  {_n(drafts.get('spectra'))} spectra · {_n(draft_mosaics)} mosaics · "
        f"{_n(drafts.get('deployments'))} deployments")
    lines.append(
        f"Revoked: {_n(revoked.get('spectra'))} spectra · {_n(revoked.get('deployments'))} deployments")

    leases = report.get('leases') or []
    lines.append('')
    lines.append(f"Deploy leases: {len(leases)}" + ('' if leases else '  (no deploy in progress)'))
    if leases:
        rows = []
        for lease in leases:
            who = lease.get('in_progress_by_username') or lease.get('in_progress_by') or 'service-role'
            rows.append([
                f"{lease.get('scope_type')}:{lease.get('scope_key')}",
                str(who), str(lease.get('in_progress_host') or '-'),
                _when(lease.get('in_progress_since')), _when(lease.get('heartbeat_at')),
                'STALE' if lease.get('stale') else 'live',
            ])
        lines.extend(_table(rows, ['scope', 'by', 'host', 'since', 'heartbeat', 'state']))

    lines.extend(format_releases(report))

    redrafted = report.get('redrafted_nircam_fields') or []
    lines.append('')
    lines.append(f"Re-drafted imaging fields: {len(redrafted)}" + ('' if redrafted else '  (none)'))
    if redrafted:
        lines.extend(_table(
            [[str(f.get('field')), _n(f.get('draft_images')), _n(f.get('published_images')),
              _n(f.get('published_deployments'))] for f in redrafted],
            ['field', 'draft mosaics', 'published mosaics', 'published deployments'], right={1, 2, 3}))

    dangling = report.get('dangling_registry_rows') or {}
    by_obs = dangling.get('by_observation') or {}
    lines.append('')
    lines.append(f"Dangling nirspec_spec registry rows (no spectra row): {_n(dangling.get('count'))}")
    if by_obs:
        top = sorted(by_obs.items(), key=lambda kv: (-int(kv[1] or 0), kv[0]))
        lines.extend(_table([[k, _n(v)] for k, v in top[:15]], ['observation', 'rows'], right={1}))
        if len(top) > 15:
            lines.append(f"  ... and {len(top) - 15} more observation(s)")

    etag = report.get('etag_hash_rows') or {}
    total_etag = sum(int(v or 0) for v in etag.values())
    lines.append('')
    lines.append(f"Provisional etag: hashes (active rows): {total_etag:,}")
    if etag:
        lines.extend(_table(
            [[k, _n(v)] for k, v in sorted(etag.items(), key=lambda kv: (-int(kv[1] or 0), kv[0]))],
            ['product_type', 'rows'], right={1}))

    lf = report.get('line_fits') or {}
    lines.append('')
    lines.append(
        f"Line fits: {_n(lf.get('total'))} total · {_n(lf.get('stale_redshift'))} stale redshift · "
        f"{_n(lf.get('stale_spectrum'))} stale spectrum")
    lines.append(
        f"Objects: {_n(report.get('needs_review'))} need review · "
        f"{_n(report.get('implicit_pins'))} implicit pins (inspected_used_auto)")

    sh = report.get('science_hash_missing') or {}
    absent = 'n/a (column not deployed yet)'
    lines.append(
        f"Science hash missing: spectra {_n(sh.get('spectra'), absent)} · "
        f"storage_objects {_n(sh.get('storage_objects'), absent)}")
    return '\n'.join(lines)


# ---------------------------------------------------------------------------
# freeze / purge (P4a)
# ---------------------------------------------------------------------------

#: What a release says of an imaging instrument besides its token: how it is
#: written, and the telescope it is on (the ``telescope`` column of an imaging
#: release's ``mosaics`` table). One entry per instrument of ``modality.IMAGING``
#: and of the database's instrument check.
IMAGING_INSTRUMENTS = {
    'nircam': {'label': 'NIRCam', 'telescope': 'JWST'},
    'miri': {'label': 'MIRI', 'telescope': 'JWST'},
    'acswfc': {'label': 'ACS/WFC', 'telescope': 'HST'},
    'wfc3ir': {'label': 'WFC3/IR', 'telescope': 'HST'},
}

FREEZE_TERMINAL_STATES = frozenset({'frozen', 'failed', 'exporting', 'exported', 'copying',
                                    'ready', 'purging', 'published', 'withdrawn', 'retired'})

def components_from_options(*, nirspec: bool, fields: tuple[str, ...] | list[str] = ()) -> list[str]:
    """Build the components array ``dr_enqueue_freeze`` validates.

    ``fields`` names the imaging field: ``imaging/<field>``, which the server
    expands to one component per instrument with published mosaics of it
    (``nircam/<field>``, ``miri/<field>``, ...). Order and duplicates are
    normalised so the same selection always produces the same array.

    A release has one scope: the NIRSpec catalog or exactly one imaging field
    with every instrument of it. It carries no photometry: the photometric
    catalogs are not CAMPFIRE's own product, and stay in the live catalog.
    The server refuses anything else; the same rule is checked here so the
    mistake is caught before a request is made.
    """
    out: list[str] = []
    if nirspec:
        out.append('nirspec')
    if nirspec and fields:
        raise ValueError('a release has one scope: --nirspec or one --field, not both')
    for f in fields:
        head, sep, _rest = f.partition('/')
        if sep and head in IMAGING.instruments:
            raise ValueError(f"--field takes a field name: a field release covers every instrument "
                             f"of the field, not {head} alone (got {f!r})")
        if sep or not f:
            raise ValueError(f"--field expects a field name, got {f!r}")
    if len(set(fields)) > 1:
        raise ValueError(f"an imaging release covers one field, got {', '.join(sorted(set(fields)))}; "
                         'release each field on its own')
    for f in sorted(set(fields)):
        out.append(f'imaging/{f}')
    if not out:
        raise ValueError('nothing to freeze: pass --nirspec or --field')
    return out


_VERSION_LABEL_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$')


def release_key(version: str, *, field: str | None = None) -> str:
    """The stored tag of a release named by its version alone.

    The reducer types ``--field cosmos --tag v1.3`` or ``--nirspec --tag v1.0``;
    the tag is the primary key of every frozen table, so the scope goes into
    it: ``cosmos-v1.3``, ``nirspec-v1.0``. The parts are stored in their own
    columns too (``field``, ``version_label``) and are never parsed back out.
    """
    if not _VERSION_LABEL_RE.match(version or ''):
        raise ValueError(f"invalid version {version!r} (letters, digits, . _ -; e.g. v1.3)")
    return f"{field or 'nirspec'}-{version}"


def version_major(version: str | None) -> str | None:
    """The major part of an X.Y version label (``v1.3`` -> ``1``), or None."""
    m = re.match(r'^v?(\d+)(?:[._-]|$)', version or '')
    return m.group(1) if m else None


def release_label(row: dict, *, short: bool = False) -> str:
    """How a release is named to people: never a bare version.

    ``short`` is the list form (``COSMOS-v1.3``, ``NIRSpec-v1.0``); the long
    form is the heading (``COSMOS imaging release v1.3``, ``NIRSpec data
    release v1.0``). An imaging release is named by its field: it holds every
    instrument of it. A release without a version label is named by its tag.
    """
    version, scope, field = row.get('version_label'), row.get('scope'), row.get('field')
    if not version or scope not in ('nirspec', 'imaging'):
        return str(row.get('tag'))
    if scope == 'imaging':
        name = str(field).upper()
        return f"{name}-{version}" if short else f"{name} imaging release {version}"
    return f"NIRSpec-{version}" if short else f"NIRSpec release {version}"


def enqueue_freeze(client, tag: str, components: list[str], *, notes: str | None = None,
                   inline: bool = False, version_label: str | None = None) -> dict:
    """Call ``dr_enqueue_freeze``; returns the row summary it answers with."""
    params = {'p_tag': tag, 'p_components': components, 'p_notes': notes, 'p_inline': inline}
    if version_label is not None:
        params['p_version_label'] = version_label
    resp = client.rpc('dr_enqueue_freeze', params).execute()
    data = resp.data
    if not isinstance(data, dict):
        raise RuntimeError(f"dr_enqueue_freeze returned an unexpected payload: {data!r}")
    return data


def fetch_release(client, tag: str, *, totals: bool = False) -> dict | None:
    """The ``dr_releases`` row for *tag* (admins see every state), or None.
    With ``totals``, an admin's row also carries ``totals``: what the freeze
    held over every program (the row's own ``counts`` are the public ones).

    A server from before field releases has no scope / version / retire
    columns and rejects a query that names them; the row is then read without
    them, so the older commands (`dr build`, `dr status`) keep working."""
    base = ('tag,state,components,counts,error,freeze_started_at,frozen_at,'
            'freeze_duration_ms,published_at,withdrawn_at,notes')
    fields = base + ',retired_at,scope,field,version_label,authors,page_md'
    # newest server first: a withdrawal's reason, what it affects, its replacement
    for columns in (fields + ',withdrawn_reason,withdrawn_affects,replaced_by', fields, base):
        try:
            resp = client.table('dr_releases').select(columns).eq('tag', tag).limit(1).execute()
            break
        except Exception as e:  # noqa: BLE001
            msg = str(getattr(e, 'message', None) or e)
            if (getattr(e, 'code', None) != '42703' and 'does not exist' not in msg) or columns == base:
                raise
    rows = resp.data or []
    if not rows:
        return None
    row = dict(rows[0])
    if not totals:
        return row
    # The row's `counts` describe the public programs only (the row is read by
    # everyone). What the freeze held over every program is admin-only, in
    # `dr_release_totals`: attached as `totals` when this caller may read it
    # (and the server has it), for the status and freeze diagnostics.
    try:
        t = client.table('dr_release_totals').select('counts').eq('tag', tag).limit(1).execute().data or []
        if t and t[0].get('counts'):
            row['totals'] = t[0]['counts']
    except Exception:  # noqa: BLE001 - an older server, or not an admin: the public counts stand
        pass
    return row


def wait_for_freeze(client, tag: str, *, poll_seconds: float = 5.0, timeout_seconds: float = 3600.0,
                    sleep=None, echo=None, clock=None) -> dict:
    """Poll ``dr_releases`` until the freeze leaves ``freezing``.

    Returns the final row. Raises ``TimeoutError`` after *timeout_seconds*;
    the freeze keeps running server-side (pg_cron), so the caller can simply
    poll again later with ``campfire dr status``.
    """
    import time as _time
    sleep = sleep or _time.sleep
    clock = clock or _time.monotonic
    t0 = clock()
    last_state = None
    while True:
        row = fetch_release(client, tag)
        if row is None:
            raise RuntimeError(f"release {tag} disappeared while waiting")
        state = row.get('state')
        if state != 'freezing' and state in FREEZE_TERMINAL_STATES or state == 'draft':
            return row
        if echo is not None and state != last_state:
            echo(f"  {tag}: {state} …")
            last_state = state
        if clock() - t0 > timeout_seconds:
            raise TimeoutError(f"freeze of {tag} still running after {int(timeout_seconds)} s")
        sleep(poll_seconds)


def previous_field_release(client, field: str, *, before_tag: str | None = None) -> dict | None:
    """The newest published release of *field* (other than *before_tag*), or None.
    A retired release counts: its file list is kept, and that is what the
    comparison reads."""
    q = (client.table('dr_releases')
         .select('tag,state,scope,field,version_label,published_at,frozen_at')
         .eq('scope', 'imaging').eq('field', field).in_('state', ['published', 'retired'])
         .order('published_at', desc=True).limit(5))
    for row in q.execute().data or []:
        if row.get('tag') != before_tag:
            return row
    return None


def alignment_catalogs(files: dict) -> dict[str, str]:
    """The alignment catalog copies in a release's file list
    (``{storage_key: content_hash}`` as :func:`manifest_hashes` returns it, or
    the rows of :func:`manifest_files`): the files the layout names
    ``<instrument>_align_catalog``."""
    from campfire_layout import ALIGN_CATALOG_PREFIX
    return {k: (h.get('hash') if isinstance(h, dict) else h) for k, h in files.items()
            if k.rsplit('/', 1)[-1].startswith(ALIGN_CATALOG_PREFIX)}


def realigned_components(old: dict[str, dict], new: dict[str, dict]) -> list[str]:
    """The components whose alignment catalog differs between two releases'
    file lists (:func:`manifest_files`). Only judged for a component both
    releases hold a catalog of (a release cut before the catalog was a member
    has none)."""
    def by_component(files):
        out: dict[str, dict[str, str]] = {}
        for key, h in alignment_catalogs(files).items():
            out.setdefault(files[key].get('component') or '', {})[key] = h
        return out
    was, now = by_component(old), by_component(new)
    return sorted(c for c in now if c in was and was[c] != now[c])


def field_changelog_since(client, field: str, since: str | None) -> list[dict]:
    """The changelog entries of *field*'s published deploys after *since*
    (an ISO timestamp; None = every deploy), oldest first:
    ``[{id, at, changelog, instrument}]``. A field deployment is one
    instrument's, so each entry says what changed for that instrument. These
    are what the field page lists as the changes since the latest release, and
    what seeds a release's notes."""
    from datetime import datetime

    def when(value):
        return datetime.fromisoformat(str(value).replace('Z', '+00:00'))

    # every entry, then the cutoff: a row cap applied first would keep the
    # oldest ids and drop the recent changes
    rows, start, page = [], 0, 1000
    while True:
        lo = start
        got = retry_transient(
            lambda: (client.table('deployments')
                     .select('id,deployed_at,published_at,changelog,instrument')
                     .eq('field', field).eq('status', 'published')
                     .not_.is_('changelog', 'null')
                     .order('id').range(lo, lo + page - 1).execute()),
            what='the deploy changelog').data or []
        rows.extend(got)
        if len(got) < page:
            break
        start += page
    cutoff = when(since) if since else None
    out = []
    for r in rows:
        at = r.get('published_at') or r.get('deployed_at')
        if not at or (cutoff is not None and when(at) <= cutoff):
            continue
        out.append({'id': r['id'], 'at': at, 'changelog': r['changelog'], 'instrument': r.get('instrument')})
    out.sort(key=lambda e: when(e['at']))
    return out


def instrument_label(instrument: str | None) -> str:
    """How an imaging instrument is written to people (``NIRCam``, ``MIRI``)."""
    return IMAGING_INSTRUMENTS.get(instrument or '', {}).get('label') or str(instrument or '').upper()


def notes_from_changelog(entries: list[dict]) -> str:
    """Release notes seeded from deploy changelog entries: one per line, in
    the order they happened, each led by its instrument (``MIRI: ...``),
    repeats dropped."""
    seen, lines = set(), []
    for e in entries:
        text = ' '.join(str(e['changelog']).split())
        if text and e.get('instrument'):
            text = f"{instrument_label(e['instrument'])}: {text}"
        if text and text not in seen:
            seen.add(text)
            lines.append(text)
    return '\n'.join(lines)


def manifest_hashes(client, tag: str, *, page: int = 1000) -> dict[str, str]:
    """``{storage_key: content_hash}`` of a release's data files (``dr_manifest``).

    The release page's own figures (component ``page``, under ``dr/<tag>/``)
    are left out: their keys carry the tag, so they would make every release
    differ from the one before it."""
    out: dict[str, str] = {}
    start = 0
    while True:
        lo = start
        resp = retry_transient(
            lambda: (client.table('dr_manifest').select('storage_key,content_hash')
                     .eq('tag', tag).neq('component', 'page').order('storage_key')
                     .range(lo, lo + page - 1).execute()),
            what='the release file list')
        rows = resp.data or []
        for r in rows:
            out[r['storage_key']] = r.get('content_hash')
        if len(rows) < page:
            return out
        start += page


def manifest_files(client, tag: str, *, page: int = 1000) -> dict[str, dict]:
    """``{storage_key: {hash, component, product_type}}`` of a release's data
    files (``dr_manifest``), the page's own figures left out as in
    :func:`manifest_hashes`."""
    out: dict[str, dict] = {}
    start = 0
    while True:
        lo = start
        resp = retry_transient(
            lambda: (client.table('dr_manifest').select('storage_key,content_hash,component,product_type')
                     .eq('tag', tag).neq('component', 'page').order('storage_key')
                     .range(lo, lo + page - 1).execute()),
            what='the release file list')
        rows = resp.data or []
        for r in rows:
            out[r['storage_key']] = {'hash': r.get('content_hash'), 'component': r.get('component'),
                                     'product_type': r.get('product_type')}
        if len(rows) < page:
            return out
        start += page


def is_mosaic_manifest(product_type: str | None) -> bool:
    return str(product_type or '').endswith('_mosaic_manifest')


def compare_components(old: dict[str, dict], new: dict[str, dict]) -> dict[str, dict]:
    """What changed between two releases of a field, per component
    (``<instrument>/<field>``), from their file lists (:func:`manifest_files`):
    ``{component: {changed, added, removed, modified, unchanged, diff}}`` with
    ``diff`` the keys as :func:`diff_manifests` gives them. A component only
    the old release had is there too (all removed).

    Mosaic manifests are left out: a manifest carries a timestamp, so its bytes
    change on every rebuild, while what it says changes only with its mosaic,
    which is compared. A component whose mosaics and other products are
    identical is unchanged however its manifests differ."""
    def split(files):
        by: dict[str, dict[str, str]] = {}
        for key, f in files.items():
            if not is_mosaic_manifest(f.get('product_type')):
                by.setdefault(f.get('component') or '', {})[key] = f.get('hash')
        return by
    was, now = split(old), split(new)
    for comp in {f.get('component') or '' for f in new.values()}:
        now.setdefault(comp, {})      # a component of manifests alone is still a component
    out = {}
    for comp in sorted(set(was) | set(now)):
        a, b = was.get(comp, {}), now.get(comp, {})
        diff = diff_manifests(a, b)
        counts = {'added': len(diff['added']), 'removed': len(diff['removed']), 'modified': len(diff['changed']),
                  'unchanged': sum(1 for k in b if k in a and a[k] == b[k])}
        out[comp] = {'changed': bool(counts['added'] or counts['removed'] or counts['modified']), **counts, 'diff': diff}
    return out


def format_component_changes(changes: dict[str, dict], *, samples: int = 6) -> list[str]:
    """One line per instrument (``NIRCam: unchanged (212 files)``), a changed
    one followed by what changed (:func:`format_manifest_diff`)."""
    lines = []
    for comp, c in changes.items():
        name = instrument_label(comp.split('/', 1)[0])
        if not c['changed']:
            lines.append(f"  {name}: unchanged ({c['unchanged']:,} files)")
            continue
        lines.append(f"  {name}: {c['modified']:,} changed, {c['added']:,} added, {c['removed']:,} removed, "
                     f"{c['unchanged']:,} unchanged")
        lines += ['  ' + line for line in format_manifest_diff(c['diff'], samples=samples)]
    return lines


def set_changes(client, tag: str, changes: dict[str, dict], *, since: str, components: list[str]) -> dict:
    """Record what changed since release *since* on the release row
    (``dr_set_changes``: ``counts.changes``), for the components the release
    holds. The release page says from it which instruments changed."""
    payload: dict = {comp: {k: changes[comp][k] for k in ('changed', 'added', 'removed', 'modified', 'unchanged')}
                     for comp in components if comp in changes}
    payload['since'] = since
    resp = client.rpc('dr_set_changes', {'p_tag': tag, 'p_changes': payload}).execute()
    return resp.data if isinstance(resp.data, dict) else {'tag': tag, 'changes': payload}


def unreleased_instruments(client, field: str) -> list[dict]:
    """The instruments of *field* with mosaics but none published: they are
    not part of a release of the field. ``[{instrument, drafts}]``."""
    rows, start, page = [], 0, 1000
    while True:
        lo = start
        got = retry_transient(
            lambda: (client.table('mosaics').select('mosaic_id,instrument,deploy_status')
                     .eq('field', field).order('mosaic_id').range(lo, lo + page - 1).execute()),
            what='the mosaics of the field').data or []
        rows.extend(got)
        if len(got) < page:
            break
        start += page
    by: dict[str, dict[str, int]] = {}
    for r in rows:
        n = by.setdefault(r.get('instrument') or 'nircam', {})
        n[r.get('deploy_status')] = n.get(r.get('deploy_status'), 0) + 1
    return [{'instrument': inst, 'drafts': n.get('draft', 0)} for inst, n in sorted(by.items())
            if not n.get('published')]


#: The mosaic manifest schema a release needs: from 2 on, a manifest names each
#: input's program, calibration software and reference context, and the
#: alignment the mosaic was built on. ``mosaic_inputs`` is read from it.
MANIFEST_SCHEMA_MIN = 2


def mosaics_without_manifest(client, s3, bucket: str, field: str, *, page: int = 1000) -> list[dict]:
    """The published mosaics of *field*, of any instrument, that a release
    cannot describe: no manifest registered, or one older than schema
    ``MANIFEST_SCHEMA_MIN``. ``[{instrument, tile, filter, pixel_scale, epoch,
    reason}]``, empty when the field can be released.

    A mosaic is matched to its manifest by what the manifest says it is (an
    epoch that is the full mosaic under another name has a manifest of its
    own, so no file name says which is whose).

    Only a manifest the freeze will take counts (``dr_freeze_job``'s rule for
    a field's products): on the data bucket, registered under a published
    deployment of the field. One pushed without a deploy, or under a draft
    deployment, would pass here and be left out of the release, and
    ``mosaic_inputs`` would silently lack its mosaic."""
    import json as _json

    def paged(build):
        out, start = [], 0
        while True:
            lo = start
            got = retry_transient(lambda: build().range(lo, lo + page - 1).execute(), what='the field').data or []
            out.extend(got)
            if len(got) < page:
                return out
            start += page

    mosaics = paged(lambda: (client.table('mosaics').select('mosaic_id,instrument,tile,filter,pixel_scale,epoch')
                             .eq('field', field).eq('deploy_status', 'published').eq('extension', 'sci').order('mosaic_id')))
    manifests = paged(lambda: (client.table('storage_objects')
                               .select('id,storage_key,product_type,backend,bucket,deployment_id')
                               .eq('field', field).eq('root', 'live').eq('status', 'active')
                               .like('product_type', '%_mosaic_manifest').order('id')))
    published = {d['id'] for d in paged(lambda: (client.table('deployments').select('id')
                                                 .eq('field', field).eq('status', 'published').order('id')))}

    def frozen_with_the_field(row) -> bool:
        return (row.get('backend') == 'osn' and row.get('bucket') == 'data'
                and row.get('deployment_id') is not None and row['deployment_id'] in published)

    def ident(instrument, tile, filt, scale, epoch):
        return (instrument or 'nircam', tile, filt, scale, epoch or None)

    schema_of: dict[tuple, int] = {}
    undeployed: set[tuple] = set()      # a manifest exists, but not one the freeze takes
    for row in manifests:
        try:
            m = _json.loads(s3.get_object(Bucket=bucket, Key=row['storage_key'])['Body'].read())
        except Exception:  # noqa: BLE001 - an unreadable manifest describes nothing
            continue
        instrument = m.get('instrument') or str(row.get('product_type') or '').split('_', 1)[0]
        key = ident(instrument, m.get('tile'), m.get('filter'), m.get('pixel_scale'), m.get('epoch'))
        if not frozen_with_the_field(row):
            undeployed.add(key)
            continue
        try:
            schema_of[key] = max(schema_of.get(key, 0), int(m.get('schema') or 1))
        except (TypeError, ValueError):
            schema_of[key] = max(schema_of.get(key, 0), 1)
    out, seen = [], set()
    for r in mosaics:
        key = ident(r.get('instrument'), r.get('tile'), r.get('filter'), r.get('pixel_scale'), r.get('epoch'))
        if key in seen:
            continue
        seen.add(key)
        have = schema_of.get(key)
        if have is None or have < MANIFEST_SCHEMA_MIN:
            out.append({'instrument': key[0], 'tile': key[1], 'filter': key[2], 'pixel_scale': key[3], 'epoch': key[4],
                        'reason': (f'manifest schema {have}' if have is not None
                                   else 'its manifest is not part of a published deploy' if key in undeployed
                                   else 'no manifest')})
    return sorted(out, key=lambda r: tuple(str(r[k] or '') for k in ('instrument', 'filter', 'tile', 'pixel_scale', 'epoch')))


def diff_manifests(old: dict[str, str], new: dict[str, str]) -> dict[str, list[str]]:
    """What differs between two releases' file lists, by storage key:
    ``added`` / ``removed`` / ``changed`` (same key, other content hash).
    Nothing is assumed to carry forward, so every key of either side is
    classified."""
    return {
        'added': sorted(k for k in new if k not in old),
        'removed': sorted(k for k in old if k not in new),
        'changed': sorted(k for k in new if k in old and new[k] != old[k]),
    }


def format_manifest_diff(diff: dict[str, list[str]], *, samples: int = 6) -> list[str]:
    """Readable lines for :func:`diff_manifests`, counted per filter directory."""
    lines = []
    for kind in ('changed', 'added', 'removed'):
        keys = diff.get(kind) or []
        if not keys:
            continue
        by_dir: dict[str, int] = {}
        for k in keys:
            parts = k.split('/')
            where = parts[-2] if len(parts) > 1 else ''
            by_dir[where] = by_dir.get(where, 0) + 1
        shown = ', '.join(f"{d}: {n}" for d, n in sorted(by_dir.items())[:samples])
        more = '' if len(by_dir) <= samples else f", … ({len(by_dir)} in all)"
        lines.append(f"  {len(keys):>5,} {kind}  ({shown}{more})")
    return lines


def frozen_field_config(client, tag: str, field: str):
    """The field's frozen ``fields.config`` (its fields.toml section: tile
    definitions and all) under *tag*, or None."""
    rows = (client.table('dr_fields').select('config')
            .eq('tag', tag).eq('field', field).limit(1).execute().data or [])
    return rows[0].get('config') if rows else None


def _is_tile_table(value) -> bool:
    return isinstance(value, dict) and (
        'corners' in value
        or any(isinstance(v, dict) and re.fullmatch(r'\d+mas', str(k))
               for k, v in value.items()))


def _tile_on_plane(tile: dict, tangent_point, rotation) -> dict:
    """A tile table with the tangent plane it is on, the same for both shapes
    of a field's config."""
    body = {k: v for k, v in tile.items()
            if k not in ('tangent_point', 'rotation', 'fiducial')}
    return {**body,
            'tangent_point': [float(x) for x in tangent_point or []] or None,
            'rotation': float(rotation or 0)}


def _rule_resolved(grid: dict) -> dict:
    """A grid by rule as the pipeline resolves it (``imaging/gridrule.py``):
    the default rotation filled in, and ``naxis`` and ``overlap`` as pairs,
    so two spellings of one rule compare equal."""
    def pair(value):
        return list(value) if isinstance(value, (list, tuple)) else [value, value]
    out = {k: v for k, v in grid.items() if not isinstance(v, dict)}
    out['rotation'] = float(grid.get('rotation') or 0)
    out['tangent_point'] = [float(x) for x in grid.get('tangent_point') or []] or None
    for key in ('naxis', 'overlap'):
        if key in grid:
            out[key] = pair(grid[key])
    return out


def tiling_of(config) -> dict:
    """The part of a field's config that defines its pixel grids: every tile,
    with the tangent point and rotation it is drizzled on. A change here means
    files of the two releases are not on the same grid, which the versioning
    rule calls a major.

    Releases frozen before fields.toml version 2 hold the older shape (tiles
    and ``tangent_point`` in the field table, per-tile ``rotation``). Both
    shapes reduce to ``{tile: table + plane}``, so re-declaring the same tiles
    in grids is not a change. The Roman sky map's own cells are fixed by the
    region, which is kept as ``region``. A grid of one tile given directly is
    that tile, named as the grid. A grid by rule has no tile tables: what
    defines its pixels is the rule, kept as resolved under ``grid:<name>``.
    """
    if not isinstance(config, dict):
        return {}
    out = {}
    tiling = config.get('tiling')
    if isinstance(tiling, dict):                      # version 2
        for gname, grid in tiling.items():
            if not isinstance(grid, dict):
                continue
            if 'skymap' in grid and grid.get('region'):
                out['region'] = grid['region']
            if 'scheme' in grid:
                out[f'grid:{gname}'] = _rule_resolved(grid)
                continue
            tiles = grid.get('tiles')
            if not isinstance(tiles, dict) and _is_tile_table(grid):
                tiles = {gname: {k: v for k, v in grid.items()
                                 if isinstance(v, dict)}}
            for name, tile in (tiles or {}).items():
                if isinstance(tile, dict):
                    out[name] = _tile_on_plane(
                        tile, grid.get('tangent_point'), grid.get('rotation'))
        return out
    if config.get('region'):
        out['region'] = config['region']
    field_tp = config.get('tangent_point')
    for key, value in config.items():
        if _is_tile_table(value):
            out[key] = _tile_on_plane(value, value.get('tangent_point', field_tp),
                                      value.get('rotation'))
        elif isinstance(value, dict) and key in IMAGING.instruments:
            # a tile kept in an instrument's table, on the field's tangent
            # point: named as it is in a grid, where tile names are the
            # field's (a tile of the field table itself takes precedence)
            for name, tile in value.items():
                if _is_tile_table(tile) and not _is_tile_table(config.get(name)):
                    out[name] = _tile_on_plane(
                        tile, tile.get('tangent_point', field_tp),
                        tile.get('rotation'))
    return out


def _archive_plan(client, rpc: str, tag: str, page: int, what: str) -> list[dict]:
    """Every row of a per-release archive plan RPC, paged on the registry id
    so PostgREST's row cap never truncates it."""
    out: list[dict] = []
    after = 0
    while True:
        resp = retry_transient(lambda: client.rpc(rpc, {'p_tag': tag, 'p_after_id': after,
                                                        'p_limit': page}).execute(), what=what)
        data = resp.data
        if data is None:
            data = []
        if not isinstance(data, list):
            raise RuntimeError(f"{rpc} returned an unexpected payload: {data!r}")
        out.extend(data)
        if len(data) < page:
            return out
        after = int(data[-1]['id'])


def purge_archive_plan(client, tag: str, *, page: int = 1000) -> list[dict]:
    """Every archive object only *tag* references (``dr_purge_archive_plan``,
    P4e, D-P4-6). ``campfire dr purge`` collects them before it purges the
    frozen rows."""
    return _archive_plan(client, 'dr_purge_archive_plan', tag, page, 'the purge plan page')


def retire_archive_plan(client, tag: str, *, page: int = 1000) -> list[dict]:
    """The archive objects a retired field release named through its mosaics
    and exposure maps and no release references any more
    (``dr_retire_archive_plan``). ``campfire dr retire`` collects them."""
    return _archive_plan(client, 'dr_retire_archive_plan', tag, page, 'the retire plan page')


def purge_release(client, tag: str) -> dict:
    """Call ``dr_purge_release``; returns the deleted-row summary."""
    resp = client.rpc('dr_purge_release', {'p_tag': tag}).execute()
    data = resp.data
    if not isinstance(data, dict):
        raise RuntimeError(f"dr_purge_release returned an unexpected payload: {data!r}")
    return data


def format_release(row: dict) -> str:
    """One readable block for a ``dr_releases`` row / enqueue summary."""
    # The row's own counts are the public programs' (everyone reads the row);
    # what the freeze held over every program is `totals`, which only an
    # admin's read returns (dr_release_totals). The freeze diagnostics below
    # are about every frozen file, so they use the totals when there are any.
    public = row.get('counts') or {}
    counts = row.get('totals') or public
    named = release_label(row)
    named = f" ({named})" if named != str(row.get('tag')) else ''
    lines = [f"{row.get('tag')}{named}: {row.get('state')}"]
    comps = row.get('components') or []
    if comps:
        lines.append(f"  components: {', '.join(str(c) for c in comps)}")
    if counts:
        label = {'manifest': 'manifest files'}
        keys = ('spectra', 'objects', 'line_fits', 'manifest')
        parts = [f"{_n(counts.get(k))} {label.get(k, k)}" for k in keys if counts.get(k) is not None]
        lines.append('  frozen: ' + ' · '.join(parts))
        by_type = counts.get('manifest_by_type') or {}
        if by_type:
            lines.append('  manifest: ' + ' · '.join(f"{_n(v)} {k}" for k, v in sorted(by_type.items())))
        if counts is not public and any(public.get(k) != counts.get(k) for k in keys):
            lines.append('  public: ' + ' · '.join(f"{_n(public.get(k))} {label.get(k, k)}"
                                                   for k in keys if public.get(k) is not None))
    if row.get('state') == 'freezing' and row.get('freeze_started_at'):
        # a freeze that never lands (the pg_cron job did not run) is visible as such
        lines.append(f"  freezing since {_when(row.get('freeze_started_at'))}")
    if row.get('frozen_at'):
        dur = row.get('freeze_duration_ms')
        dur_s = f" in {int(dur) / 1000:.1f} s" if dur is not None else ''
        lines.append(f"  frozen at {_when(row.get('frozen_at'))}{dur_s}")
    if row.get('published_at'):
        lines.append(f"  published at {_when(row.get('published_at'))}")
    if row.get('withdrawn_at'):
        lines.append(f"  withdrawn at {_when(row.get('withdrawn_at'))}")
    if row.get('withdrawn_reason'):
        lines.append(f"  reason: {row['withdrawn_reason']}")
    if row.get('withdrawn_affects'):
        lines.append(f"  affects: {row['withdrawn_affects']}")
    if row.get('replaced_by'):
        lines.append(f"  replaced by {row['replaced_by']}")
    if row.get('retired_at'):
        lines.append(f"  retired at {_when(row.get('retired_at'))}")
    if row.get('error'):
        lines.append(f"  error: {row.get('error')}")
    return '\n'.join(lines)


def format_releases(report: dict) -> list[str]:
    """The releases section of ``format_readiness``."""
    releases = report.get('releases')
    if releases is None:
        return []
    lines = ['', f"Data releases: {len(releases)}" + ('' if releases else '  (none frozen yet)')]
    if releases:
        rows = []
        for r in releases:
            counts = r.get('totals') or r.get('counts') or {}      # every frozen program: an admin's report
            rows.append([str(r.get('tag')), str(r.get('state')),
                         _n(counts.get('spectra'), '-'), _n(counts.get('objects'), '-'),
                         _n(counts.get('manifest'), '-'),
                         _when(r.get('frozen_at')), _when(r.get('published_at'))])
        lines.extend(_table(rows, ['tag', 'state', 'spectra', 'objects', 'files', 'frozen', 'published'],
                            right={2, 3, 4}))
        for r in releases:
            if r.get('state') == 'freezing' and r.get('freeze_started_at'):
                lines.append(f"  {r.get('tag')}: freezing since {_when(r.get('freeze_started_at'))}")
            if r.get('error'):
                lines.append(f"  {r.get('tag')}: {r.get('error')}")
    return lines


# ---------------------------------------------------------------------------
# exports (P4b): readers
# ---------------------------------------------------------------------------

def fetch_files(session, tag: str) -> dict:
    """``GET /api/v1/dr/<tag>/files`` for the caller (presigned urls of the
    export files they may read; building them is ``campfire.dr_export``)."""
    resp = session.get(f'/dr/{tag}/files', timeout=60)
    if resp.status_code == 404:
        raise RuntimeError(f"release {tag} is not available to you (unknown, or not published)")
    resp.raise_for_status()
    return resp.json()


# ---------------------------------------------------------------------------
# publish / withdraw / diff / removal references (P4d)
# ---------------------------------------------------------------------------

DIFF_KINDS = (
    ('spectrum_science_changed', 'spectra whose science changed'),
    ('spectrum_unpublished', 'spectra no longer published'),
    ('spectrum_gone', 'spectra deleted'),
    ('spectrum_new', 'published spectra not in the release'),
    ('object_gone', 'objects no longer active'),
    ('object_renamed', 'objects renamed'),
    ('object_redshift_changed', 'objects whose redshift changed'),
    ('object_quality_changed', 'objects whose quality changed'),
    ('review_raised', 'review contradictions raised since the freeze'),
    ('review_cleared', 'review contradictions cleared since the freeze'),
)


def _rpc_dict(client, name: str, params: dict) -> dict:
    data = client.rpc(name, params).execute().data
    if not isinstance(data, dict):
        raise RuntimeError(f"{name} returned an unexpected payload: {data!r}")
    return data


def publish_release(client, tag: str, *, doi: str | None = None, known_issues: str | None = None) -> dict:
    """``dr_publish``: ready (or withdrawn) → published; returns the release row."""
    return _rpc_dict(client, 'dr_publish', {'p_tag': tag, 'p_doi': doi, 'p_known_issues': known_issues})


def withdraw_release(client, tag: str, reason: str, *, affects: str | None = None,
                     replaced_by: str | None = None) -> dict:
    """``dr_withdraw``: published → withdrawn (rows and bytes kept), with the
    reason, what is affected and the replacing release shown on its page;
    on a release withdrawn already, the reason (and what is given) replaces
    what it said, and an empty *affects* or *replaced_by* takes that off
    (None keeps it). Returns the release row."""
    params = {'p_tag': tag, 'p_reason': reason}
    if affects is not None:
        params['p_affects'] = affects
    if replaced_by is not None:
        params['p_replaced_by'] = replaced_by
    return _rpc_dict(client, 'dr_withdraw', params)


# -- errata ----------------------------------------------------------------------
def add_erratum(client, tag: str, body: str, *, dated: str | None = None) -> dict:
    """``dr_erratum_add``: a dated erratum of a release that is out; returns the row."""
    return _rpc_dict(client, 'dr_erratum_add', {'p_tag': tag, 'p_body': body, 'p_dated': dated})


def list_errata(client, tag: str) -> list[dict]:
    """The errata of *tag*, newest first (``[{id, dated, body, created_at}]``)."""
    return list(client.table('dr_errata').select('id,tag,dated,body,created_at').eq('tag', tag)
                .order('dated', desc=True).order('id', desc=True).execute().data or [])


def remove_erratum(client, erratum_id: int) -> dict:
    """``dr_erratum_remove``: returns the removed row."""
    return _rpc_dict(client, 'dr_erratum_remove', {'p_id': int(erratum_id)})


# -- the retirement guideline ------------------------------------------------------
#: A release is retired once it is this old, or once this many newer versions
#: of its collection are out (the owner's guideline: a warning, never a refusal).
RETIRE_MIN_AGE_DAYS = 365
RETIRE_MIN_NEWER = 2


def retire_facts(client, tag: str) -> dict:
    """``dr_retire_facts``: the release's age and the newer versions of its collection that went out."""
    return _rpc_dict(client, 'dr_retire_facts', {'p_tag': tag})


def retire_guideline_unmet(facts: dict) -> str | None:
    """Why a release does not meet the retirement guideline (at least a year
    old, or at least two newer versions of its collection published), in
    words with the facts; None when it does."""
    newer = list(facts.get('newer_tags') or [])
    if facts.get('year_old') or len(newer) >= RETIRE_MIN_NEWER:
        return None
    age = facts.get('age_days')
    old = (f"published {age:,} day{'' if age == 1 else 's'} ago" if isinstance(age, int) else 'not published')
    if newer:
        later = f"{len(newer)} newer version is out ({', '.join(newer)})"
    else:
        later = 'no newer version is out'
    return (f"{facts.get('tag')} does not meet the retirement guideline (a year old, or {RETIRE_MIN_NEWER} newer "
            f"versions of its collection published): it was {old}, and {later}.")


def retire_release(client, tag: str) -> dict:
    """``dr_retire``: a published field release → retired (kept visible; its
    mosaics and exposure maps stop holding their archive objects). A second
    call on a retired release returns the row unchanged."""
    return _rpc_dict(client, 'dr_retire', {'p_tag': tag})


def fetch_diff(client, tag: str, *, limit: int = 20) -> dict:
    """``dr_diff``: what changed in live since the freeze (counts + samples per kind)."""
    return _rpc_dict(client, 'dr_diff', {'p_tag': tag, 'p_limit': limit})


def observation_references(client, observation: str) -> list[dict]:
    """``dr_observation_references``: releases that froze spectra of *observation*."""
    data = client.rpc('dr_observation_references', {'p_observation': observation}).execute().data
    return list(data or [])


def format_diff(diff: dict, *, samples: int = 5) -> str:
    counts = diff.get('counts') or {}
    head = f"{diff.get('tag')} ({diff.get('state')}, frozen {_when(diff.get('frozen_at'))}) vs live:"
    if not counts:
        return head + ' no differences'
    lines = [head]
    known = {k for k, _ in DIFF_KINDS}
    for kind, label in list(DIFF_KINDS) + [(k, k) for k in sorted(counts) if k not in known]:
        if not counts.get(kind):
            continue
        lines.append(f"  {_n(counts[kind]):>8}  {label}")
        for item in (diff.get('samples') or {}).get(kind, [])[:samples]:
            ident = item.get('spectrum_name') or f"{item.get('name')} (#{item.get('object_id')})"
            extra = ''
            if 'frozen' in item or 'live' in item:
                extra = f": {item.get('frozen')} → {item.get('live')}"
                if item.get('compared') == 'file_hash':
                    extra += ' (file hash)'
            lines.append(f"            {ident}{extra}")
    return '\n'.join(lines)


def format_references(observation: str, refs: list[dict]) -> str:
    if not refs:
        return f"{observation}: in no data release"
    lines = [f"{observation}: frozen in {len(refs)} release(s)"]
    for r in refs:
        flag = 'BLOCKS removal' if r.get('blocks') else 'ok to remove'
        lines.append(f"  {r.get('tag')} ({r.get('state')}): {_n(r.get('n_spectra'))} spectra, "
                     f"{_n(r.get('n_members'))} members, {_n(r.get('n_unarchived'))} not archived yet — {flag}")
    return '\n'.join(lines)


def removal_blockers(client, observation: str) -> list[dict]:
    """The releases that make a destructive live change to *observation* unsafe.

    Raises when the check itself cannot run (a database without the RPC, an
    error): ``deploy remove`` must fail closed rather than delete bytes a
    release still needs.
    """
    return [r for r in observation_references(client, observation) if r.get('blocks')]


# ---------------------------------------------------------------------------
# the lifecycle: what to run next
# ---------------------------------------------------------------------------

def next_step_hint(tag: str, state: str | None, *, archive_open: int = 0, archive_failed: int = 0,
                   exports_total: int = 0, exports_remaining: int = 0) -> str:
    """The next command for a release, from its state and its archive / export
    progress. The order is freeze -> archive -> export -> publish."""
    if state is None:
        return f"Next: `campfire dr freeze --tag {tag} --nirspec ...` (or `campfire dr build --tag {tag} --nirspec ...`)."
    if state == 'freezing':
        return f"{tag} is freezing; `campfire dr status` shows when it lands."
    if state == 'failed':
        return (f"The freeze of {tag} failed (the error is shown above): fix it and re-run "
                f"`campfire dr freeze --tag {tag} ...`, or `campfire dr purge {tag}`.")
    if state == 'published':
        return f"{tag} is published. (`campfire dr withdraw {tag} --reason ...` hides it again.)"
    if state == 'withdrawn':
        return f"{tag} is withdrawn; `campfire dr publish {tag}` publishes it again."
    if state == 'retired':
        return (f"{tag} is retired: it stays listed, its mosaics and exposure maps are deleted. "
                f"(`campfire dr retire {tag}` again finishes an interrupted deletion.)")
    if state == 'purging':
        return (f"{tag} is being purged (its archive objects are claimed); the only way out is "
                f"`campfire dr purge {tag}` again, which finishes it.")
    if archive_failed:
        return (f"{archive_failed:,} manifest file(s) of {tag} failed to archive: "
                f"`campfire dr archive --tag {tag} --status` lists them; fix the cause and re-run "
                f"`campfire dr archive --tag {tag} --retry-failed`.")
    if archive_open:
        exports = (f"; its {exports_total:,} export file(s) are built"
                   if exports_total and not exports_remaining else '')
        return (f"Next: `campfire dr archive --tag {tag}` ({archive_open:,} manifest file(s) still "
                f"pending{exports}) (or `campfire dr build --tag {tag}`, which also exports).")
    if exports_total == 0 or exports_remaining:
        return f"Next: `campfire dr export --tag {tag}` (or `campfire dr build --tag {tag}`)."
    if state == 'ready':
        return f"Next: review `campfire dr diff {tag}`, then `campfire dr publish {tag}` (it gets its DOI there)."
    return f"`campfire dr status` shows where {tag} stands."


def fetch_next_step(client, tag: str) -> str | None:
    """``next_step_hint`` for TAG, read from the database; None when the
    progress cannot be read (a hint never fails a command)."""
    try:
        row = fetch_release(client, tag)
        if row is None:
            return next_step_hint(tag, None)
        by = (client.rpc('dr_bytes_summary', {'p_tag': tag}).execute().data or {}).get('by_state') or {}
        n = lambda k: int((by.get(k) or {}).get('count') or 0)  # noqa: E731
        ledger = (client.table('dr_exports').select('state').eq('tag', tag).execute().data) or []
        return next_step_hint(tag, row.get('state'), archive_open=n('pending'), archive_failed=n('failed'),
                              exports_total=len(ledger),
                              exports_remaining=sum(1 for r in ledger if r.get('state') != 'ready'))
    except Exception:  # noqa: BLE001
        return None


def set_authors(client, tag: str, names: list) -> list[str]:
    """Set the ordered list a release is cited as (``dr_set_authors``);
    returns the names as stored. An entry is a name, or ``{name, orcid,
    affiliation}`` (the DOI record carries the last two)."""
    authors = [a if isinstance(a, dict) else {'name': a} for a in names]
    resp = client.rpc('dr_set_authors', {'p_tag': tag, 'p_authors': authors}).execute()
    data = resp.data if isinstance(resp.data, dict) else {}
    return [a.get('name') for a in (data.get('authors') or []) if isinstance(a, dict)]


def author_names(release: dict) -> list[str]:
    """The names a release is cited as, in order (empty when it has none)."""
    return [a['name'] for a in (release.get('authors') or []) if isinstance(a, dict) and a.get('name')]
