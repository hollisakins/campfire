"""Publishing a data release: a sequence that can stop and resume, tied to one DOI.

``campfire dr publish TAG`` (and the tail of ``campfire dr release``) runs
:func:`run_publish`. The steps, each recorded in the release's publish record
(``dr_deposits``, through the ``dr_deposit_*`` RPCs) as it finishes:

1. **reserve**  a draft on Zenodo (the first version of the collection's
   series, or the next version of its latest record); its DOI is known at once.
2. **build**    the bundle, once, with that DOI and the planned publication
   date inside.
3. **check**    the publish gate's checks, recorded for that bundle
   (``dr_publish_checks_set``); ``dr_publish`` refuses without them.
4. **review**   the proposed Zenodo record is written to a folder for the
   owner to read and edit, and the run stops; run again, what the folder
   holds is checked and saved with the release (``record_metadata``,
   ``dr_record.py``). The deposit sends what was saved, never a new render.
5. **deposit**  the bundle and its small files go into the draft, the
   metadata is set, the checksums Zenodo reports are compared, and the record
   is published.
6. **activate** the record is confirmed public, a public file is fetched
   from its address again, and ``dr_publish`` makes the release visible, stamped
   with the date the bundle carries.

A re-run reads the record and goes on from the first step that is not done.
**A release never gets a second DOI**: the draft's id and DOI are written once
(the server refuses another value), an attempt whose answer was lost is found
again by the draft's title, and a new version of a series is the one draft
Zenodo keeps per series. **The deposited bundle is the served bundle**: it is
built before the deposit with the date ``dr_publish`` will stamp, checked,
uploaded as the very bytes the data bucket holds, and never built again.

Without a DOI record (``--no-doi``, or a DOI minted elsewhere) the same record
is kept with provider ``none``: build, check, activate.

A published record's metadata stays editable on Zenodo (only its files are
fixed): :func:`update_record` (``campfire dr deposit update``) sends an
edited description, title, creators or keywords and saves them, and
:func:`mark_withdrawal` (``campfire dr withdraw``, and ``dr publish`` of a
withdrawn release) sends the saved record with the withdrawal marking, or
without it once the release is published again. A record is never deleted.

A sandbox deposit (``--sandbox``) is a rehearsal. Its DOI (prefix 10.5072) is
not registered; it is marked as a rehearsal wherever it is stored or shown,
and a release carries one only when published as a rehearsal on purpose.
"""
from __future__ import annotations

import hashlib
import io
import json
import tarfile
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from pathlib import Path

from . import dr_record as rec
from . import zenodo as zn
from .cite import SITE_URL

COMMUNITY = 'campfire'
UMBRELLA = 'umbrella'
UMBRELLA_TITLE = 'CAMPFIRE data releases'
#: How many public files the gate fetches from their addresses, and how large at most.
SAMPLE_FILES = 3
SAMPLE_MAX_BYTES = 256 * 1024 * 1024
STEPS = ('reserve', 'build', 'check', 'review', 'deposit', 'activate')
_DEPOSIT_COLUMNS = ('tag,provider,sandbox,collection,deposition_id,record_url,doi,concept_doi,concept_recid,'
                    'bundle_sha256,files_sha256,planned_published_at,checks,checks_passed,checks_bundle_sha256,'
                    'checked_at,reserved_at,built_at,deposited_at,record_published_at,activated_at,'
                    'record_metadata,reviewed_at,metadata_updated_at')
#: Read when the server has it (a server from before withdrawal marking does not).
_DEPOSIT_MARK_COLUMN = 'withdrawal_marked_at,withdrawal_sent'


class DepositError(RuntimeError):
    """The publication cannot go on as it is (what to do is in the message)."""


class ChecksFailed(DepositError):
    """The publish gate's checks did not pass; ``checks`` holds them."""

    def __init__(self, checks: dict):
        self.checks = checks
        bad = [f"{k}: {v.get('detail') or 'failed'}" for k, v in sorted(checks.items()) if not v.get('ok')]
        super().__init__('the release did not pass its publish checks:\n  ' + '\n  '.join(bad))


# -- the record ---------------------------------------------------------------
def _rpc(client, name: str, params: dict) -> dict:
    data = client.rpc(name, params).execute().data
    if not isinstance(data, dict):
        raise RuntimeError(f"{name} returned an unexpected payload: {data!r}")
    return data


def collection_of(release: dict) -> str:
    """The version series a release belongs to: ``spectroscopy``, or
    ``imaging/<field>``."""
    if release.get('scope') == 'nirspec':
        return 'spectroscopy'
    if release.get('scope') == 'imaging' and release.get('field'):
        return f"imaging/{release['field']}"
    raise DepositError(f"{release.get('tag')} has no scope and belongs to no collection")


def fetch_deposit(client, tag: str) -> Optional[dict]:
    """The release's publish record (admins), or None."""
    try:
        rows = (client.table('dr_deposits').select(f"{_DEPOSIT_COLUMNS},{_DEPOSIT_MARK_COLUMN}").eq('tag', tag)
                .limit(1).execute().data) or []
    except Exception as e:  # noqa: BLE001 - a server from before withdrawal marking
        msg = str(getattr(e, 'message', None) or e)
        if getattr(e, 'code', None) != '42703' and 'does not exist' not in msg:
            raise
        rows = client.table('dr_deposits').select(_DEPOSIT_COLUMNS).eq('tag', tag).limit(1).execute().data or []
    return dict(rows[0]) if rows else None


def fetch_series(client, collection: str, *, sandbox: bool) -> Optional[dict]:
    rows = (client.table('dr_deposit_series').select('*').eq('collection', collection).eq('sandbox', sandbox)
            .limit(1).execute().data) or []
    return dict(rows[0]) if rows else None


def begin(client, tag: str, *, provider: str, sandbox: bool = False) -> dict:
    return _rpc(client, 'dr_deposit_begin', {'p_tag': tag, 'p_provider': provider, 'p_sandbox': bool(sandbox),
                                             'p_planned_published_at': None})


def record(client, tag: str, **patch) -> dict:
    """``dr_deposit_set``: what a step established (identities are written once)."""
    return _rpc(client, 'dr_deposit_set', {'p_tag': tag, 'p_patch': {k: v for k, v in patch.items() if v is not None}})


def discard(client, tag: str, *, zenodo: Optional[zn.Zenodo] = None) -> dict:
    """Give up an unpublished publish record and its draft at the provider.

    The provider is asked first, and the record here is dropped last. A
    publication whose answer was lost leaves a public record that this
    database does not know is public: dropping the local record then would
    forget the DOI, and publishing again would make a second one. So a
    record with a draft at Zenodo is discarded only with *zenodo* (the
    token), only when Zenodo says it is not published, and only after the
    draft there is deleted or found already gone."""
    d = fetch_deposit(client, tag)
    draft_discarded = False
    if d and d.get('provider') == 'zenodo' and d.get('deposition_id') and not d.get('record_published_at'):
        if zenodo is None:
            raise DepositError(f"the DOI record of {tag} has a draft on Zenodo ({d['deposition_id']}): its state there is "
                               f"checked before it is given up; set {zn.TOKEN_ENV} and run again")
        if bool(d.get('sandbox')) != zenodo.sandbox:
            raise DepositError(f"the record of {tag} is on the {'sandbox' if d.get('sandbox') else 'real site'}"
                               f"{' (pass --sandbox)' if d.get('sandbox') else ''}")
        try:
            dep = zenodo.get(d['deposition_id'])
        except zn.ZenodoNotFound:
            dep = None      # deleted there already: nothing to keep
        if dep is not None and zn.is_published(dep):
            raise DepositError(f"the DOI record of {tag} is published on Zenodo ({d.get('doi')}): it is not given up; "
                               f"`campfire dr publish {tag}` goes on from it")
        if dep is not None:
            zenodo.discard_draft(d['deposition_id'])      # a failure here keeps the record
            draft_discarded = True
    out = _rpc(client, 'dr_deposit_discard', {'p_tag': tag})
    if draft_discarded:
        out['draft_discarded'] = True
    return out


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _parse(when) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(when).replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return None


def draft_title(tag: str, *, sandbox: bool) -> str:
    """The title a draft carries until its metadata is set: how an attempt
    whose answer was lost is found again."""
    return f"CAMPFIRE {tag} ({'rehearsal ' if sandbox else ''}draft)"


# -- 1. reserve ----------------------------------------------------------------
def reserve(client, zenodo: zn.Zenodo, release: dict, *, log: Callable[[str], None] = lambda m: None) -> dict:
    """The release's draft and DOI; returns the publish record. Safe to
    repeat: an existing draft is read back, never made again."""
    tag = release['tag']
    d = begin(client, tag, provider='zenodo', sandbox=zenodo.sandbox)
    if d.get('deposition_id'):
        try:
            dep = zenodo.get(d['deposition_id'])
        except zn.ZenodoNotFound:
            raise DepositError(
                f"the draft of {tag} ({d['deposition_id']}) no longer exists on Zenodo. "
                f"`campfire dr deposit discard {tag}` drops its record; then publish again") from None
        if not d.get('reserved_at'):
            d = record(client, tag, step='reserved', deposition_id=zn.deposition_id(dep), doi=zn.reserved_doi(dep),
                       concept_recid=zn.concept_recid(dep))
        return d
    series = d.get('series') or {}
    if series.get('latest_record_id'):
        # the next version of the collection: Zenodo keeps one draft per series, so asking again is safe
        dep = zenodo.new_version_draft(series['latest_record_id'])
        log(f"  new version of the {d['collection']} series (after {series.get('latest_tag') or series['latest_record_id']})")
    else:
        title = draft_title(tag, sandbox=zenodo.sandbox)
        dep = zenodo.find_draft(title)      # an attempt whose answer never arrived
        if dep is None:
            dep = zenodo.create_draft(title)
        log(f"  first version of the {d['collection']} series")
    doi = zn.reserved_doi(dep)
    if not doi:
        raise DepositError(f"Zenodo reserved no DOI for the draft {zn.deposition_id(dep)} of {tag}")
    if zn.is_rehearsal_doi(doi) != zenodo.sandbox:
        raise DepositError(f"{doi} is not a {'sandbox' if zenodo.sandbox else 'real'} DOI")
    return record(client, tag, step='reserved', deposition_id=zn.deposition_id(dep), doi=doi,
                  concept_recid=zn.concept_recid(dep))


# -- 2. build ------------------------------------------------------------------
def build(client, s3, bucket: str, tag: str, d: dict, *, log: Callable[[str], None] = lambda m: None,
          build_bundle=None) -> tuple[dict, dict]:
    """The bundle, with the DOI and the planned date inside; returns
    ``(record, bundle result)``. Until it is deposited the bundle may be built
    again (the page was edited): a planned date more than a day old is moved
    to now first, so the date in the bundle is the day it goes out."""
    if build_bundle is None:
        from .dr_bundle import build_bundle
    if not d.get('deposited_at'):
        planned = _parse(d.get('planned_published_at'))
        if planned is None or _now() - planned > timedelta(hours=24):
            d = record(client, tag, planned_published_at=_now().isoformat())
    result = build_bundle(client, s3, bucket, tag, log=log)
    if result.get('kept_deposited'):
        return d, result
    files_sha = _files_table_sha(client, s3, bucket, result['storage_key'], tag)
    if d.get('bundle_sha256') != result['sha256'] or not d.get('built_at') or d.get('files_sha256') != files_sha:
        d = record(client, tag, step='built', bundle_sha256=result['sha256'], files_sha256=files_sha)
    return d, result


def read_bundle_bytes(s3, bucket: str, key: str, sha256: str) -> bytes:
    """The bundle as the data bucket holds it, checked against its sha256."""
    data = s3.get_object(Bucket=bucket, Key=key)['Body'].read()
    got = 'sha256:' + hashlib.sha256(data).hexdigest()
    if got != sha256:
        raise DepositError(f"the bundle at {key} is {got}, the release records {sha256}")
    return data


def bundle_members(data: bytes) -> dict[str, bytes]:
    """``{path within the bundle: bytes}`` (the top directory stripped)."""
    out = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
        for m in tar.getmembers():
            if m.isfile():
                out[m.name.split('/', 1)[1] if '/' in m.name else m.name] = tar.extractfile(m).read()
    return out


def _files_table_sha(client, s3, bucket: str, key: str, tag: str) -> Optional[str]:
    try:
        data = s3.get_object(Bucket=bucket, Key=key)['Body'].read()
        table = bundle_members(data).get('tables/files.ecsv')
    except Exception:  # noqa: BLE001 - the check step reads the bundle again and reports
        return None
    return 'sha256:' + hashlib.sha256(table).hexdigest() if table is not None else None


# -- 3. check ------------------------------------------------------------------
def _ok(detail: str = '') -> dict:
    return {'ok': True, 'detail': detail}


def _bad(detail: str) -> dict:
    return {'ok': False, 'detail': detail}


def _ecsv_rows(data: bytes) -> list[dict]:
    import csv
    lines = [line for line in data.decode('utf-8').split('\n') if line and not line.startswith('#')]
    return list(csv.DictReader(io.StringIO('\n'.join(lines))))


PORTAL_HOSTS = frozenset({'campfire-jwst.org', 'campfire.hollisakins.com'})


def signed_in_fetch(session) -> Callable[[str], str]:
    """A ``fetch`` for :func:`fetch_public_sample` that reads a file as a
    signed-in reader does (a release's data needs an account): the address
    is followed by hand, and *session*'s credential (an ``APISession``) goes
    to the portal only (the host of its ``base_url``, whose file route takes
    a bearer), never to the download host before it or to the object store
    after it. Returns the sha256 of the bytes."""
    import requests
    from urllib.parse import urljoin, urlsplit

    portal = urlsplit(session.base_url).netloc
    # The portal answers under two names; a session on one is the same
    # account on the other (the download host redirects to the primary).
    trusted = PORTAL_HOSTS if portal in PORTAL_HOSTS else {portal}

    def fetch(url: str) -> str:
        for _ in range(5):
            own = urlsplit(url).netloc in trusted
            resp = (session.get(url, timeout=300, stream=True, allow_redirects=False) if own
                    else requests.get(url, timeout=300, stream=True, allow_redirects=False))
            if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get('Location'):
                url = urljoin(url, resp.headers['Location'])
                resp.close()
                continue
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}")
            h = hashlib.sha256()
            for chunk in resp.iter_content(1 << 20):
                h.update(chunk)
            return h.hexdigest()
        raise RuntimeError('too many redirects')
    return fetch


def fetch_public_sample(members: dict[str, bytes], *, fetch: Optional[Callable[[str], Any]] = None,
                        count: int = SAMPLE_FILES) -> dict:
    """Fetch a few of the release's public files from the addresses its file
    list gives and compare each with the sha256 the list states: the
    smallest ones, so the check costs little. With no *fetch*, with no
    credential (where the server serves a release's data signed out); the
    publish command passes :func:`signed_in_fetch`. A release with no public
    file passes."""
    table = members.get('tables/files.ecsv')
    if table is None:
        return _bad('the bundle has no tables/files.ecsv')
    rows = [r for r in _ecsv_rows(table) if r.get('url') and r.get('sha256')]
    if not rows:
        return _ok('no file has a public address')

    def size(r):
        try:
            return int(r.get('size_bytes') or 0)
        except ValueError:
            return 0
    rows = sorted((r for r in rows if size(r) <= SAMPLE_MAX_BYTES), key=size)[:count]
    if not rows:
        return _ok('every public file is larger than the sample limit')
    if fetch is None:
        import requests

        def fetch(url):
            resp = requests.get(url, timeout=300, stream=True)      # no credential
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}")
            h = hashlib.sha256()
            for chunk in resp.iter_content(1 << 20):
                h.update(chunk)
            return h.hexdigest()
    for r in rows:
        try:
            got = fetch(r['url'])
        except Exception as e:  # noqa: BLE001 - reported as the check's failure
            return _bad(f"{r.get('path')}: not fetched from its address ({str(e)[:120]})")
        if got != r['sha256']:
            return _bad(f"{r.get('path')}: fetched sha256 {got[:16]}…, the file list says {r['sha256'][:16]}…")
    return _ok(f"{len(rows)} file(s) fetched from their addresses and verified")


def bundle_checks(release: dict, d: dict, data: bytes, *, fetch=None) -> dict:
    """The checks a bundle answers by itself: its own checksums, the DOI and
    date it carries, its columns, its file list, a fetch of a few public
    files from their addresses, and for a field every mosaic's inputs."""
    from .dr_ecsv import undocumented
    checks: dict[str, dict] = {}
    members = bundle_members(data)
    # its own SHA256SUMS
    sums = members.get('SHA256SUMS', b'').decode('utf-8')
    wrong = [line.split('  ', 1)[1] for line in sums.splitlines() if '  ' in line
             and hashlib.sha256(members.get(line.split('  ', 1)[1], b'\0')).hexdigest() != line.split('  ', 1)[0]]
    listed = {line.split('  ', 1)[1] for line in sums.splitlines() if '  ' in line}
    unlisted = sorted(set(members) - listed - {'SHA256SUMS'})
    checks['bundle_checksums'] = (_bad(f"SHA256SUMS does not match: {', '.join((wrong + unlisted)[:5])}")
                                  if (wrong or unlisted or not listed) else _ok(f"{len(listed)} files"))
    # the DOI and the date it carries are the record's
    try:
        rec = json.loads(members['release.json'])
    except (KeyError, ValueError):
        rec = None
    if rec is None:
        checks['doi'] = _bad('the bundle has no release.json')
    else:
        want_doi = d.get('doi')
        planned, stated = _parse(d.get('planned_published_at')), _parse(rec.get('published_at'))
        if d.get('provider') == 'zenodo' and not want_doi:
            checks['doi'] = _bad('no DOI is reserved')
        elif rec.get('doi') != want_doi:
            checks['doi'] = _bad(f"the bundle says DOI {rec.get('doi')}, the record {want_doi}")
        elif planned is None or stated != planned:
            checks['doi'] = _bad(f"the bundle says it was published {rec.get('published_at')}, "
                                 f"the record plans {d.get('planned_published_at')}")
        elif want_doi and want_doi not in members.get('CITATION.txt', b'').decode('utf-8'):
            checks['doi'] = _bad('CITATION.txt does not carry the DOI')
        else:
            checks['doi'] = _ok(want_doi or 'published without a DOI')
    missing = undocumented()
    checks['columns_documented'] = _bad(', '.join(missing[:8])) if missing else _ok()
    checks['public_files'] = fetch_public_sample(members, fetch=fetch)
    if release.get('scope') == 'imaging':
        checks['mosaic_inputs'] = _mosaic_inputs_check(members)
    return checks


def _mosaic_inputs_check(members: dict[str, bytes]) -> dict:
    """A field release lists the exposures behind each mosaic (from manifests
    of schema 2): every mosaic of the ``mosaics`` table has rows in
    ``mosaic_inputs``."""
    mos, inp = members.get('tables/mosaics.ecsv'), members.get('tables/mosaic_inputs.ecsv')
    if mos is None or inp is None:
        return _bad('the bundle lacks the mosaics or mosaic_inputs table')
    ident = ('instrument', 'tile', 'filter', 'pixel_scale', 'epoch')
    have = {tuple(r.get(k) or '' for k in ident) for r in _ecsv_rows(inp)}
    lacking = sorted({tuple(r.get(k) or '' for k in ident) for r in _ecsv_rows(mos)} - have)
    if lacking:
        return _bad(f"{len(lacking)} mosaic(s) list no inputs (their manifest is missing or predates schema 2), "
                    f"e.g. {' '.join(x for x in lacking[0] if x)}")
    return _ok(f"{len(have)} mosaic(s) with inputs")


def release_checks(client, release: dict) -> dict:
    """The checks that read the database: a field release changed something
    since the field's previous one; a spectroscopy release has its index."""
    from .dr import compare_components, manifest_files, previous_field_release
    tag, checks = release['tag'], {}
    if release.get('scope') == 'imaging':
        prev = previous_field_release(client, release['field'], before_tag=tag)
        if prev is None:
            checks['changed_since_previous'] = _ok('first release of the field')
        else:
            changes = compare_components(manifest_files(client, prev['tag']), manifest_files(client, tag))
            changed = sorted(c for c, v in changes.items() if v.get('changed'))
            checks['changed_since_previous'] = (_ok('changed: ' + ', '.join(changed)) if changed else
                                                _bad(f"every file is identical to {prev['tag']}"))
    elif release.get('scope') == 'nirspec':
        rows = (client.table('dr_index_schemas').select('state,kind').eq('tag', tag).eq('kind', 'release')
                .limit(1).execute().data) or []
        checks['index'] = (_ok('sealed') if rows and rows[0].get('state') == 'sealed'
                           else _bad(f"no sealed database index (`campfire dr index {tag}`)"))
    return checks


def run_checks(client, s3, bucket: str, release: dict, d: dict, bundle: dict, *, fetch=None) -> dict:
    """Run the publish checks for the release's bundle and record them
    (``dr_publish_checks_set``); raises :class:`ChecksFailed` when one fails."""
    data = read_bundle_bytes(s3, bucket, bundle['storage_key'], bundle['sha256'])
    checks = {**bundle_checks(release, d, data, fetch=fetch), **release_checks(client, release)}
    d = _rpc(client, 'dr_publish_checks_set', {'p_tag': release['tag'], 'p_checks': checks,
                                               'p_bundle_sha256': bundle['sha256']})
    if not all(c.get('ok') for c in checks.values()):
        raise ChecksFailed(checks)
    return d


# -- 4. deposit ----------------------------------------------------------------
def record_files(tag: str, data: bytes) -> dict[str, bytes]:
    """What the DOI record holds: the bundle archive and nothing beside it.
    Its page, citation, license, data model and tables are inside. (Zenodo
    previews, at full size, the first text file of a record and offers no
    way to turn that off; a record of one archive has no preview.)"""
    return {f"campfire-{tag}.tar.gz": data}


#: The record's creators (the release's authors): kept here for callers of this module.
creators = rec.creators


def record_proposal(client, release: dict, d: Optional[dict], *, sandbox: Optional[bool] = None,
                    community: Optional[str] = COMMUNITY, site_url: str = SITE_URL) -> tuple[dict, dict]:
    """``(proposal, fixed)``: the record CAMPFIRE proposes for *release*
    (``{description_md, title, creators, keywords}``, from the template and
    the release's page) and what it sets itself (``dr_record.fixed_values``).
    The umbrella record is the one recorded for the site."""
    sandbox = bool((d or {}).get('sandbox')) if sandbox is None else bool(sandbox)
    facts = rec.record_facts(client, release)
    umbrella = fetch_series(client, UMBRELLA, sandbox=sandbox) or {}
    proposal = rec.default_record(release, d, facts, site_url=site_url)
    withdrawal = rec.withdrawal_facts(client, release, site_url=site_url) if release.get('state') == 'withdrawn' else None
    fixed = rec.fixed_values(release, d, sandbox=sandbox, umbrella_doi=umbrella.get('concept_doi'),
                             community=community, site_url=site_url, withdrawal=withdrawal)
    return proposal, fixed


def record_metadata(release: dict, d: dict, record: Optional[dict] = None, *, umbrella_doi: Optional[str] = None,
                    community: Optional[str] = COMMUNITY, site_url: str = SITE_URL, update: bool = False) -> dict:
    """The metadata a release's DOI record is sent: *record* (the approved
    ``{description_md, title, creators, keywords}``; CAMPFIRE's proposal
    without the facts that need the database when None) with what CAMPFIRE
    fixes. *update*: for a record already published."""
    if record is None:
        record = rec.default_record(release, d, site_url=site_url)
    fixed = rec.fixed_values(release, d, umbrella_doi=umbrella_doi, community=community, site_url=site_url)
    return rec.zenodo_metadata(record, fixed, site_url=site_url, update=update)


def _sync_files(zenodo: zn.Zenodo, dep: dict, files: dict[str, bytes],
                log: Callable[[str], None] = lambda m: None) -> None:
    """Make the draft hold exactly *files*: remove what does not belong (a
    new version starts with the previous version's files), upload what is
    missing or differs, then compare Zenodo's checksums with the bytes."""
    dep_id, bucket = zn.deposition_id(dep), zn.bucket_url(dep)
    if not bucket:
        raise DepositError(f"the draft {dep_id} has no file bucket")
    want = {name: hashlib.md5(data).hexdigest() for name, data in files.items()}      # noqa: S324 - Zenodo's checksum
    have = {}
    for f in zenodo.files(dep_id):
        name, md5 = f.get('filename') or f.get('key'), str(f.get('checksum') or '').removeprefix('md5:')
        if name in want and want[name] == md5:
            have[name] = md5
        else:
            zenodo.delete_file(dep_id, str(f.get('id')))
    for name in sorted(files, key=lambda n: (len(files[n]), n)):
        if name not in have:
            zenodo.upload(bucket, name, files[name])
            log(f"    uploaded {name} ({len(files[name]):,} bytes)")
    got = {(f.get('filename') or f.get('key')): str(f.get('checksum') or '').removeprefix('md5:')
           for f in zenodo.files(dep_id)}
    if got != want:
        odd = sorted(set(got) ^ set(want)) or sorted(n for n in want if got.get(n) != want[n])
        raise DepositError(f"the draft {dep_id} does not hold the release's files as sent ({', '.join(odd[:5])})")


def deposit(client, s3, bucket: str, zenodo: zn.Zenodo, release: dict, d: dict, *, community: str = COMMUNITY,
            log: Callable[[str], None] = lambda m: None) -> dict:
    """Upload the bundle to the draft, set its metadata and publish the
    record; returns the publish record. Each half is recorded when done; the
    publication is never sent twice (the record is read first). The metadata
    is the record approved at the review (``record_metadata``), as saved."""
    tag = release['tag']
    dep = zenodo.get(d['deposition_id'])
    if not d.get('deposited_at'):
        if not d.get('reviewed_at') or not d.get('record_metadata'):
            raise DepositError(f"the record of {tag} is not reviewed yet: `campfire dr publish {tag}` stops for "
                               f"the review before the deposit")
        if not zn.is_published(dep):
            bundle = release.get('bundle') or {}
            if bundle.get('sha256') != d.get('bundle_sha256'):
                raise DepositError(f"the bundle of {tag} is not the one built for the deposit; publish again")
            data = read_bundle_bytes(s3, bucket, bundle['storage_key'], d['bundle_sha256'])
            _sync_files(zenodo, dep, record_files(tag, data), log)
            umbrella = fetch_series(client, UMBRELLA, sandbox=zenodo.sandbox) or {}
            if not umbrella.get('concept_doi'):
                log("  (no umbrella record yet: `campfire dr deposit umbrella` makes it; this record is not linked to one)")
            zenodo.set_metadata(d['deposition_id'], record_metadata(release, d, d['record_metadata'],
                                                                    umbrella_doi=umbrella.get('concept_doi'),
                                                                    community=community))
        d = record(client, tag, step='deposited')
    if not d.get('record_published_at'):
        dep = zenodo.get(d['deposition_id'])
        if not zn.is_published(dep):
            dep = zenodo.publish(d['deposition_id'])
            if not zn.is_published(dep):      # the answer may be the action's echo: read the record
                dep = zenodo.get(d['deposition_id'])
        if not zn.is_published(dep):
            raise DepositError(f"Zenodo did not publish the record {d['deposition_id']} of {tag}")
        doi = dep.get('doi') or zn.reserved_doi(dep)
        if doi != d.get('doi'):
            raise DepositError(f"the record of {tag} was published as {doi}, its reserved DOI was {d.get('doi')}")
        d = record(client, tag, step='record_published', concept_doi=zn.concept_doi(dep),
                   concept_recid=zn.concept_recid(dep), record_url=zn.record_url(dep, sandbox=zenodo.sandbox))
        log(f"  DOI record published: {d.get('record_url')}")
    _join_community(zenodo, d['deposition_id'], community, log)
    return d


def _join_community(zenodo: zn.Zenodo, record_id, community: Optional[str], log: Callable[[str], None]) -> None:
    """A published record joins its community by a request, accepted here
    when the account may. Not part of what makes a release published: a
    record still waiting is said, and a later run tries again."""
    if not community:
        return
    try:
        state = zenodo.ensure_in_community(record_id, community)
    except zn.ZenodoError as e:
        log(f"  (the record is not in the community {community} yet: {str(e)[:160]})")
        return
    if state == 'pending':
        log(f"  (the record waits to be accepted into the community {community}: a curator accepts it on Zenodo)")
    elif state == 'accepted':
        log(f"  in the community {community}")


# -- 5. activate ---------------------------------------------------------------
def record_is_public(d: dict, *, get: Optional[Callable[[str], int]] = None) -> dict:
    """Whether the DOI record answers with no credential: its page, and on
    the real site its DOI (a sandbox DOI is not registered and never
    resolves)."""
    if get is None:
        import requests

        def get(url):
            return requests.get(url, timeout=60, allow_redirects=True, headers={'User-Agent': zn.USER_AGENT}).status_code
    url = d.get('record_url')
    try:
        if url and get(url) != 200:
            return _bad(f"{url} does not answer signed out")
        if not d.get('sandbox') and d.get('doi'):
            status = get(f"https://doi.org/{d['doi']}")
            if status != 200:
                return _bad(f"https://doi.org/{d['doi']} does not resolve yet (HTTP {status}); registration can "
                            f"take a few minutes: run the command again")
    except Exception as e:  # noqa: BLE001
        return _bad(f"the record could not be reached ({str(e)[:120]})")
    return _ok(url or '')


def activate(client, release: dict, d: dict, *, known_issues: Optional[str] = None, rehearsal: bool = False,
             get=None, s3=None, bucket: Optional[str] = None, fetch=None) -> dict:
    """Make the release visible (``dr_publish``); returns the release row.
    With a DOI record: it is public first, and a public file is fetched
    from its address once more."""
    tag = release['tag']
    if d.get('provider') == 'zenodo':
        public = record_is_public(d, get=get)
        if not public['ok']:
            raise DepositError(public['detail'])
        if s3 is not None and (release.get('bundle') or {}).get('storage_key'):
            b = release['bundle']
            again = fetch_public_sample(bundle_members(read_bundle_bytes(s3, bucket, b['storage_key'], b['sha256'])),
                                        fetch=fetch, count=1)
            if not again['ok']:
                raise DepositError(again['detail'])
    return _rpc(client, 'dr_publish', {'p_tag': tag, 'p_doi': d.get('doi'), 'p_known_issues': known_issues,
                                       'p_rehearsal': bool(rehearsal)})


# -- the sequence --------------------------------------------------------------
def run_publish(client, s3, bucket: str, tag: str, *, zenodo: Optional[zn.Zenodo] = None, doi: Optional[str] = None,
                known_issues: Optional[str] = None, community: str = COMMUNITY,
                log: Callable[[str], None] = lambda m: None, after_build: Optional[Callable[[], None]] = None,
                fetch=None, get=None, build_bundle=None, stop_after: Optional[str] = None,
                review: bool = True, review_dir=None) -> dict:
    """Publish *tag*, resuming at the first step that is not done. With
    *zenodo* the release gets a DOI record there (its sandbox: a rehearsal);
    without, it is published with no DOI of its own (*doi* names one minted
    elsewhere). *after_build* runs after the bundle is built (the database
    index and the snapshot are loaded from it). *stop_after* ends the run
    after that step (``reserve`` … ``deposit``), for a rehearsal of resuming.
    A release with no page text, or a TODO line left in it
    (``dr_page.page_problem``), is refused before the first step.

    Before the deposit the proposed record is reviewed (:func:`review_step`):
    written to *review_dir*, the run stops (``stopped``: ``review``) until it
    is run again. ``review=False`` approves CAMPFIRE's proposal as it is.
    Returns ``{release, deposit, steps}`` (and ``stopped``, ``review_dir``)."""
    from .dr_bundle import fetch_bundle_release
    from .dr_page import page_problem
    steps: list[str] = []

    def done(step: str) -> bool:
        steps.append(step)
        return stop_after == step

    release = fetch_bundle_release(client, tag)
    if release.get('state') in ('published', 'retired'):
        raise DepositError(f"{tag} is already {release['state']}")
    # the page goes into the bundle: written before anything is reserved or built
    problem = page_problem(tag, release.get('page_md'))
    if problem:
        raise DepositError(problem)
    existing = fetch_deposit(client, tag)
    if existing and existing.get('provider') == 'zenodo' and zenodo is None:
        raise DepositError(f"{tag} has a DOI record in progress ({existing.get('doi') or existing.get('deposition_id')}"
                           f"{', sandbox' if existing.get('sandbox') else ''}): publish it with "
                           f"{'--sandbox and ' if existing.get('sandbox') else ''}the Zenodo token set, or "
                           f"`campfire dr deposit discard {tag}` first")
    if zenodo is not None:
        if existing and existing.get('provider') == 'zenodo' and bool(existing.get('sandbox')) != zenodo.sandbox:
            raise DepositError(f"{tag} is being deposited on the {'sandbox' if existing.get('sandbox') else 'real site'}; "
                               f"a release keeps one DOI (`campfire dr deposit discard {tag}` drops an unpublished one)")
        log(f"  reserving the DOI on Zenodo{' (sandbox: a rehearsal)' if zenodo.sandbox else ''} …")
        d = reserve(client, zenodo, release, log=log)
        log(f"  DOI {d['doi']}{' (rehearsal, not registered)' if zenodo.sandbox else ''}")
    else:
        d = begin(client, tag, provider='none')
        if doi and d.get('doi') != doi:
            d = record(client, tag, doi=doi)
    if done('reserve'):
        return {'release': release, 'deposit': d, 'steps': steps}

    d, bundle = build(client, s3, bucket, tag, d, log=log, build_bundle=build_bundle)
    if after_build is not None and not bundle.get('kept_deposited'):
        after_build()
    release = fetch_bundle_release(client, tag)
    if done('build'):
        return {'release': release, 'deposit': d, 'steps': steps}

    if not d.get('deposited_at'):
        current = (d.get('checks_passed') and d.get('checks_bundle_sha256') == (release.get('bundle') or {}).get('sha256')
                   and (_parse(d.get('checked_at')) or _now()) >= (_parse(release.get('frozen_at')) or _now()))
        if not current:
            log("  checking the release …")
            d = run_checks(client, s3, bucket, release, d, release.get('bundle') or {}, fetch=fetch)
    if done('check'):
        return {'release': release, 'deposit': d, 'steps': steps}

    if zenodo is not None and not d.get('deposited_at') and not (d.get('reviewed_at') and d.get('record_metadata')):
        d = review_step(client, release, d, community=community, review=review, review_dir=review_dir, log=log)
        if not d.get('reviewed_at'):
            return {'release': release, 'deposit': d, 'steps': steps, 'stopped': 'review',
                    'review_dir': str(review_dir)}
    if done('review'):
        return {'release': release, 'deposit': d, 'steps': steps}

    if zenodo is not None:
        if not d.get('record_published_at'):
            log("  depositing the bundle …")
        d = deposit(client, s3, bucket, zenodo, release, d, community=community, log=log)
    if done('deposit'):
        return {'release': release, 'deposit': d, 'steps': steps}

    row = activate(client, release, d, known_issues=known_issues,
                   rehearsal=bool(zenodo is not None and zenodo.sandbox) or zn.is_rehearsal_doi(d.get('doi')),
                   get=get, s3=s3, bucket=bucket, fetch=fetch)
    steps.append('activate')
    return {'release': row, 'deposit': fetch_deposit(client, tag) or d, 'steps': steps}


def review_step(client, release: dict, d: dict, *, community: Optional[str] = COMMUNITY, review: bool = True,
                review_dir=None, log: Callable[[str], None] = lambda m: None) -> dict:
    """The review point: the proposed record goes to *review_dir* and the
    publish record is returned unchanged (not reviewed: the run stops), or
    the folder written by an earlier run is read back, checked, and saved
    with the release as the approved record (step ``reviewed``). With
    ``review=False`` CAMPFIRE's proposal is approved as it is."""
    proposal, fixed = record_proposal(client, release, d, community=community)
    if not review:
        return record(client, release['tag'], step='reviewed', record_metadata=proposal)
    if review_dir is None:
        raise ValueError('review_dir names the folder of the review (or pass review=False)')
    try:
        approved = rec.review(review_dir, proposal, fixed, log=log)
    except rec.ReviewError as e:
        raise DepositError(str(e)) from None
    if approved is None:
        return d
    log(f"  record approved from {Path(review_dir)}/")
    return record(client, release['tag'], step='reviewed', record_metadata=approved)


# -- after publication -----------------------------------------------------------
def update_record(client, zenodo: zn.Zenodo, tag: str, directory, *, community: Optional[str] = COMMUNITY,
                  log: Callable[[str], None] = lambda m: None) -> dict:
    """Edit the metadata of *tag*'s published DOI record (description,
    title, creators, keywords; its files and DOI stay). The first run writes
    the record as saved (or, for a record deposited before records were
    saved, CAMPFIRE's proposal) to *directory*; run again after editing, it
    is checked, sent (``Zenodo.update_published_metadata``) and saved.
    Returns ``{written}``, ``{unchanged}`` or ``{updated, deposit}``.

    An edit that stopped half way on Zenodo (the record left open for
    editing) is finished by running again: the edit is reopened or found
    open, the metadata replaced and published."""
    from .dr_bundle import fetch_bundle_release
    d = fetch_deposit(client, tag)
    if not d or d.get('provider') != 'zenodo' or not d.get('record_published_at'):
        raise DepositError(f"{tag} has no published DOI record; `campfire dr publish {tag}` deposits it, "
                           f"with a review of its record first")
    if bool(d.get('sandbox')) != zenodo.sandbox:
        raise DepositError(f"the record of {tag} is on the {'sandbox' if d.get('sandbox') else 'real site'}"
                           f"{' (pass --sandbox)' if d.get('sandbox') else ''}")
    release = fetch_bundle_release(client, tag)
    proposal, fixed = record_proposal(client, release, d, community=community)
    saved = d.get('record_metadata')
    folder = Path(directory)
    state = rec.read_state(folder)
    if not rec.matches(state, tag=tag, doi=d.get('doi')):
        try:
            rec.write_folder(folder, saved or proposal, fixed, kind='update', proposed=proposal)
        except rec.ReviewError as e:
            raise DepositError(str(e)) from None
        return {'written': folder}
    try:
        record_now = rec.read_folder(folder, state)
    except rec.ReviewError as e:
        raise DepositError(str(e)) from None
    dep = zenodo.get(d['deposition_id'])
    unfinished = str(dep.get('state') or '') == 'inprogress'      # an edit that stopped half way
    if saved is not None and record_now == saved and not unfinished:
        return {'unchanged': True, 'directory': folder}
    if unfinished:
        log(f"  the record {d['deposition_id']} was left open for editing: finishing the edit")
    _keep_community(fixed, dep)
    _announce_marking(client, tag, fixed)
    meta = rec.zenodo_metadata(record_now, fixed, update=True)
    out = zenodo.update_published_metadata(d['deposition_id'], meta)
    if not zn.is_published(out or {}):      # the answer may be the action's echo: read the record
        out = zenodo.get(d['deposition_id'])
    if not zn.is_published(out):
        raise DepositError(f"Zenodo did not publish the edit of the record {d['deposition_id']} of {tag}; "
                           f"run the command again")
    # a withdrawn release's record went out with its marking: what it states is recorded with it
    d = record(client, tag, step='metadata_updated', record_metadata=record_now, withdrawal=fixed.get('withdrawn'))
    return {'updated': True, 'deposit': d, 'directory': folder}


def _announce_marking(client, tag: str, fixed: dict) -> None:
    """Before a record is sent with the withdrawal marking, say so: from
    here on the record may carry it. A run that stops between Zenodo and
    this database then leaves a record known to be (perhaps) marked and not
    confirmed, which the next run sends again, or unmarks if the release is
    out again by then. Every path that sends the marking calls this first."""
    if fixed.get('withdrawn'):
        record(client, tag, step='withdrawal_marked', withdrawal={**fixed['withdrawn'], 'confirmed': False})


def _keep_community(fixed: dict, dep: dict) -> None:
    """An edit replaces the record's metadata whole: the community the record
    is in stays the one it has, whatever this command's default is."""
    have = [c.get('identifier') for c in (dep.get('metadata') or {}).get('communities') or [] if isinstance(c, dict)]
    if have and have[0] and have[0] != fixed.get('community'):
        fixed['community'] = have[0]


def withdrawal_pending(client, release: dict, d: Optional[dict], *, site_url: str = SITE_URL) -> Optional[str]:
    """What the published DOI record of *release* still needs so that it
    says what the release is: ``'mark'`` (the release is withdrawn and the
    record does not say so, or says it with a reason or replacement that is
    no longer the release's), ``'unmark'`` (the record says withdrawn and
    the release is out again), or None. Decided from what the record was
    last sent (``dr_deposits.withdrawal_sent``), never from whether a
    command just changed something: a run that stopped is finished by any
    later one."""
    if not d or d.get('provider') != 'zenodo' or not d.get('record_published_at'):
        return None
    marked = bool(d.get('withdrawal_marked_at'))
    if release.get('state') != 'withdrawn':
        return 'unmark' if marked else None
    if not marked:
        return 'mark'
    return 'mark' if d.get('withdrawal_sent') != rec.withdrawal_facts(client, release, site_url=site_url) else None


def mark_withdrawal(client, zenodo: zn.Zenodo, tag: str, *, community: Optional[str] = COMMUNITY,
                    log: Callable[[str], None] = lambda m: None) -> dict:
    """Make *tag*'s published DOI record say whether the release is
    withdrawn: while it is, the record saved at the review (or since) is sent
    with ``[WITHDRAWN]`` before its title and a notice with the date, the
    reason and the replacement above its description; once it is published
    again, without them. Its files and DOI stay, and it is never deleted.
    What was sent is recorded (``withdrawal_marked_at``, ``withdrawal_sent``),
    so a run that stopped, or a reason corrected since, is finished by
    running again (:func:`withdrawal_pending`).

    Returns ``{no_record}`` (no published DOI record), ``{unchanged}``,
    ``{marked}`` or ``{unmarked}``."""
    from .dr_bundle import fetch_bundle_release
    d = fetch_deposit(client, tag)
    if not d or d.get('provider') != 'zenodo' or not d.get('record_published_at'):
        return {'no_record': True}
    release = fetch_bundle_release(client, tag)
    withdrawn = release.get('state') == 'withdrawn'
    if withdrawal_pending(client, release, d) is None:
        return {'unchanged': True, 'deposit': d}
    if bool(d.get('sandbox')) != zenodo.sandbox:
        raise DepositError(f"the record of {tag} is on the {'sandbox' if d.get('sandbox') else 'real site'}")
    proposal, fixed = record_proposal(client, release, d, community=community)
    record_now = d.get('record_metadata') or proposal      # the words as saved; the marking is added when sent
    facts = fixed.get('withdrawn') or {}
    _announce_marking(client, tag, fixed)
    dep = zenodo.get(d['deposition_id'])
    _keep_community(fixed, dep)
    if str(dep.get('state') or '') == 'inprogress':
        log(f"  the record {d['deposition_id']} was left open for editing: finishing the edit")
    out = zenodo.update_published_metadata(d['deposition_id'], rec.zenodo_metadata(record_now, fixed, update=True))
    if not zn.is_published(out or {}):      # the answer may be the action's echo: read the record
        out = zenodo.get(d['deposition_id'])
    if not zn.is_published(out):
        raise DepositError(f"Zenodo did not publish the edit of the record {d['deposition_id']} of {tag}; "
                           f"run the command again")
    if withdrawn:      # with what was sent: a correction made meanwhile is seen by the next run
        d = record(client, tag, step='withdrawal_marked', withdrawal=facts)
    else:
        d = record(client, tag, step='withdrawal_unmarked')
    return {'marked' if withdrawn else 'unmarked': True, 'deposit': d}


def preview_record(client, tag: str, directory, *, sandbox: Optional[bool] = None,
                   community: Optional[str] = COMMUNITY) -> dict:
    """Write the proposed record of *tag* to *directory* for reading, with
    ``preview.html``; nothing is sent or recorded. Before the DOI is
    reserved the record shows a placeholder DOI. Returns
    ``{directory, kept_edits, doi, saved}``."""
    from .dr_bundle import fetch_bundle_release
    release = fetch_bundle_release(client, tag)
    d = fetch_deposit(client, tag)
    if sandbox is None:
        sandbox = bool(d.get('sandbox')) if d and d.get('provider') == 'zenodo' else zn.sandbox_default()
    proposal, fixed = record_proposal(client, release, d, sandbox=sandbox, community=community)
    shown = (d or {}).get('record_metadata') or proposal       # once approved, the record as it is saved
    try:
        out = rec.preview(directory, shown, fixed)
    except rec.ReviewError as e:
        raise DepositError(str(e)) from None
    return {**out, 'doi': fixed['doi'], 'saved': bool((d or {}).get('record_metadata'))}


# -- the umbrella record -------------------------------------------------------
def umbrella_metadata(*, sandbox: bool, community: str = COMMUNITY, authors: Optional[list[dict]] = None,
                      site_url: str = SITE_URL) -> dict:
    """The metadata of the umbrella record; its description is the template
    ``data/zenodo_umbrella.md``."""
    page = f"{site_url.rstrip('/')}/releases"
    meta = {
        'title': ('[REHEARSAL] ' if sandbox else '') + UMBRELLA_TITLE,
        'upload_type': 'dataset',
        'description': rec.umbrella_description(sandbox=sandbox, site_url=site_url),
        'creators': [c for c in creators({'authors': authors or []})],
        'access_right': 'open',
        'license': 'cc-by-4.0',
        'keywords': ['JWST', 'CAMPFIRE', 'data release'],
        'related_identifiers': [{'identifier': page, 'relation': 'isDocumentedBy', 'scheme': 'url'}],
        'prereserve_doi': True,
    }
    if community:
        meta['communities'] = [{'identifier': community}]
    return meta


def create_umbrella(client, zenodo: zn.Zenodo, *, community: str = COMMUNITY, authors: Optional[list[dict]] = None,
                    log: Callable[[str], None] = lambda m: None) -> dict:
    """Make the umbrella record once and record it as the ``umbrella`` series;
    returns the series row. A record already made is returned as it is; an
    attempt whose answer was lost is found by the draft's title."""
    have = fetch_series(client, UMBRELLA, sandbox=zenodo.sandbox)
    if have and have.get('concept_doi'):
        return have
    title = draft_title(UMBRELLA, sandbox=zenodo.sandbox)
    dep = None
    if have and have.get('latest_record_id'):
        try:
            dep = zenodo.get(have['latest_record_id'])
        except zn.ZenodoNotFound:      # the draft remembered was deleted: look for one, or start over
            dep = None
    dep = dep or zenodo.find_draft(title) or zenodo.create_draft(title)
    dep_id = zn.deposition_id(dep)
    # remembered before anything else is done to it, so a re-run goes on with this draft
    _rpc(client, 'dr_deposit_series_set', {'p_collection': UMBRELLA, 'p_sandbox': zenodo.sandbox,
                                           'p_patch': {'latest_record_id': dep_id,
                                                       'concept_recid': zn.concept_recid(dep)}})
    if not zn.is_published(dep):
        readme = (f"# {UMBRELLA_TITLE}\n\nEach CAMPFIRE data release is a record of its own, with its own versions "
                  f"and DOI, and is part of this record. Releases: {SITE_URL}/releases\n").encode('utf-8')
        _sync_files(zenodo, dep, {'README.md': readme}, log)
        zenodo.set_metadata(dep_id, umbrella_metadata(sandbox=zenodo.sandbox, community=community, authors=authors))
        dep = zenodo.publish(dep_id)
        if not zn.is_published(dep):
            dep = zenodo.get(dep_id)
    if not zn.is_published(dep):
        raise DepositError(f"Zenodo did not publish the umbrella record {dep_id}")
    _join_community(zenodo, dep_id, community, log)
    return _rpc(client, 'dr_deposit_series_set', {
        'p_collection': UMBRELLA, 'p_sandbox': zenodo.sandbox,
        'p_patch': {'concept_doi': zn.concept_doi(dep), 'concept_recid': zn.concept_recid(dep),
                    'latest_record_id': dep_id, 'latest_doi': dep.get('doi') or zn.reserved_doi(dep)}})


# -- authors, proposed ---------------------------------------------------------
def suggest_authors(client, release: dict, *, page: int = 1000) -> list[dict]:
    """A proposed author list for *release*, for its owner to edit: the
    people already on it (the freeze seeds them from who deployed its files,
    most files first), then who inspected its frozen objects, most objects
    first. ``[{name, why}]``; nothing is stored."""
    out, seen = [], set()
    for a in release.get('authors') or []:
        name = str((a or {}).get('name') or '').strip() if isinstance(a, dict) else ''
        if name and name.lower() not in seen:
            seen.add(name.lower())
            out.append({'name': name, 'why': 'on the release (deployed its files)',
                        **({k: a[k] for k in ('orcid', 'affiliation') if a.get(k)})})
    if release.get('scope') != 'nirspec':
        return out
    counts: dict[str, int] = {}
    start = 0
    while True:
        rows = (client.table('dr_objects').select('object_id,last_inspected_by').eq('tag', release['tag'])
                .order('object_id').range(start, start + page - 1).execute().data) or []
        for r in rows:
            name = str(r.get('last_inspected_by') or '').strip()
            if name:
                counts[name] = counts.get(name, 0) + 1
        if len(rows) < page:
            break
        start += page
    for name, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        if name.lower() not in seen:
            seen.add(name.lower())
            out.append({'name': name, 'why': f"inspected {n:,} object{'' if n == 1 else 's'}"})
    return out


def set_doi(client, tag: str, doi: Optional[str], *, concept_doi: Optional[str] = None) -> dict:
    """``dr_doi_set``: set, correct or clear the DOI of a release that is out."""
    return _rpc(client, 'dr_doi_set', {'p_tag': tag, 'p_doi': doi, 'p_concept_doi': concept_doi})


def format_deposit(d: Optional[dict], *, release_state: Optional[str] = None,
                   pending: Optional[str] = None) -> list[str]:
    """The publish record, for ``dr deposit status``. With *release_state*,
    whether the published record says what the release's state is
    (withdrawn or not)."""
    if not d:
        return ['  no publish record']
    where = 'no DOI record' if d.get('provider') == 'none' else ('Zenodo sandbox (rehearsal)' if d.get('sandbox') else 'Zenodo')
    lines = [f"  {where}; series {d.get('collection')}"]
    if d.get('doi'):
        lines.append(f"  DOI {d['doi']}{' (rehearsal, not registered)' if zn.is_rehearsal_doi(d['doi']) else ''}"
                     + (f"; all versions {d['concept_doi']}" if d.get('concept_doi') else ''))
    if d.get('record_url'):
        lines.append(f"  record {d['record_url']}")
    for label, key in (('DOI reserved', 'reserved_at'), ('bundle built', 'built_at'), ('checks', 'checked_at'),
                       ('record reviewed', 'reviewed_at'), ('bundle deposited', 'deposited_at'),
                       ('record published', 'record_published_at'), ('release published', 'activated_at'),
                       ('record metadata updated', 'metadata_updated_at')):
        if key in ('reserved_at', 'reviewed_at', 'deposited_at', 'record_published_at') and d.get('provider') == 'none':
            continue
        if key == 'metadata_updated_at' and not d.get(key):
            continue
        mark = '✓' if d.get(key) and (key != 'checked_at' or d.get('checks_passed')) else ('✗' if key == 'checked_at' and d.get(key) else '·')
        lines.append(f"  {mark} {label}" + (f"  {str(d[key])[:19]}" if d.get(key) else ''))
    for name, c in sorted((d.get('checks') or {}).items()):
        if not c.get('ok'):
            lines.append(f"      ✗ {name}: {c.get('detail') or 'failed'}")
    published_record = d.get('provider') == 'zenodo' and d.get('record_published_at')
    if published_record and d.get('withdrawal_marked_at'):
        lines.append(f"  {'✓' if release_state in (None, 'withdrawn') else '✗'} record marked withdrawn"
                     f"  {str(d['withdrawal_marked_at'])[:19]}")
        if release_state not in (None, 'withdrawn'):
            lines.append(f"      the release is {release_state}: `campfire dr deposit sync {d.get('tag')}` takes the "
                         f"marking off (needs {zn.TOKEN_ENV})")
        elif pending == 'mark':      # *pending*: withdrawal_pending()
            lines.append(f"      ✗ not confirmed, or its reason or replacement is out of date: `campfire dr deposit "
                         f"sync {d.get('tag')}` sends it again (needs {zn.TOKEN_ENV})")
    elif published_record and release_state == 'withdrawn':
        lines.append(f"  ✗ record not marked withdrawn yet: `campfire dr deposit sync {d.get('tag')}` "
                     f"marks it (needs {zn.TOKEN_ENV})")
    return lines
