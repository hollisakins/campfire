"""A small client of Zenodo's deposit API, for the DOI record of a data release.

Only what ``dr_deposit.py`` needs: make a draft (its DOI is reserved at once),
make the draft of a new version, put files in it, set its metadata, publish
it, and edit the metadata of a published record. The API is the "deposit"
REST API documented at https://developers.zenodo.org/.

Rules this module holds:

* **The token comes from the environment** (``CAMPFIRE_ZENODO_TOKEN``), never
  from a file, and is never printed, logged or put in an exception.
* **The site is explicit.** ``sandbox=True`` is https://sandbox.zenodo.org, a
  separate site with its own accounts whose DOIs (prefix ``10.5072``) do not
  resolve; anything else is the real one. ``CAMPFIRE_ZENODO_SANDBOX=1`` sets
  the default.
* **Only reads and whole-file uploads are retried** on a dropped connection.
  A call that makes something (a draft, a new version, a publication) is sent
  once: after a lost answer its caller looks at what exists before deciding
  (``campfire/transient.py``: never resend a call bound to something the call
  itself creates).
"""
from __future__ import annotations

import hashlib
import os
from typing import Any, Callable, Optional

from ._version import __version__
from .transient import retry_transient

REAL_API = 'https://zenodo.org/api'
SANDBOX_API = 'https://sandbox.zenodo.org/api'
TOKEN_ENV = 'CAMPFIRE_ZENODO_TOKEN'
SANDBOX_ENV = 'CAMPFIRE_ZENODO_SANDBOX'
API_ENV = 'CAMPFIRE_ZENODO_API'           # a test server; never set for a real deposit
#: The prefix of every DOI the sandbox mints: a rehearsal DOI. It is not
#: registered and does not resolve.
SANDBOX_DOI_PREFIX = '10.5072/'
USER_AGENT = f'campfire-dr/{__version__}'


class ZenodoError(RuntimeError):
    """Zenodo answered with an error. ``status`` is the HTTP status,
    ``message`` what it said (never the request, which carries the token)."""

    def __init__(self, status: int, message: str, *, what: str = ''):
        self.status, self.message, self.what = status, message, what
        super().__init__(f"Zenodo {what + ': ' if what else ''}{status} {message}".strip())


class ZenodoNotFound(ZenodoError):
    """The deposition does not exist (a draft that was discarded)."""


class ZenodoConfigError(RuntimeError):
    """No token, or a site that cannot be told real from rehearsal."""


def is_rehearsal_doi(doi: Optional[str]) -> bool:
    """Whether *doi* is a sandbox DOI: a rehearsal, never cited as a real one."""
    return bool(doi) and str(doi).startswith(SANDBOX_DOI_PREFIX)


def sandbox_default() -> bool:
    return os.environ.get(SANDBOX_ENV, '').strip().lower() in ('1', 'true', 'yes', 'on')


def record_html_url(record_id: str | int, *, sandbox: bool) -> str:
    """The public page of a published record."""
    return f"{'https://sandbox.zenodo.org' if sandbox else 'https://zenodo.org'}/records/{record_id}"


class Zenodo:
    """One site of Zenodo and the token to deposit there.

    ``Zenodo.from_env(sandbox=...)`` is the way in. *session* is a
    ``requests``-like object (tests pass their own); *api* overrides the site
    for a test server only."""

    def __init__(self, token: str, *, sandbox: bool, api: Optional[str] = None, session: Any = None,
                 log: Optional[Callable[[str], None]] = None):
        if not token:
            raise ZenodoConfigError(f"no Zenodo token: set {TOKEN_ENV} in the environment")
        self._token = token
        self.sandbox = bool(sandbox)
        self.api = (api or (SANDBOX_API if self.sandbox else REAL_API)).rstrip('/')
        if session is None:
            import requests
            session = requests.Session()
        self._session = session
        self._log = log

    def __repr__(self) -> str:      # never the token
        return f"Zenodo({'sandbox' if self.sandbox else 'real'}, {self.api})"

    @classmethod
    def from_env(cls, *, sandbox: Optional[bool] = None, session: Any = None,
                 log: Optional[Callable[[str], None]] = None) -> 'Zenodo':
        sandbox = sandbox_default() if sandbox is None else bool(sandbox)
        token = os.environ.get(TOKEN_ENV, '').strip()
        if not token:
            raise ZenodoConfigError(
                f"no Zenodo token: set {TOKEN_ENV} in the environment for this command "
                f"(for example `op run --env-file <file> -- campfire dr publish ...`); it is never read from a file")
        api = os.environ.get(API_ENV, '').strip() or None
        if api and not sandbox:
            # a test server stands in for the sandbox only: a real deposit goes to the real site
            raise ZenodoConfigError(f"{API_ENV} names a test server; it is used only with --sandbox")
        return cls(token, sandbox=sandbox, api=api, session=session, log=log)

    # -- transport ----------------------------------------------------------
    def _headers(self, extra: Optional[dict] = None) -> dict:
        return {'Authorization': f'Bearer {self._token}', 'User-Agent': USER_AGENT, **(extra or {})}

    def _request(self, method: str, url: str, *, what: str, retry: bool, expect: tuple = (200, 201, 202, 204),
                 **kwargs) -> Any:
        headers = self._headers(kwargs.pop('headers', None))
        timeout = kwargs.pop('timeout', 120)

        def send():
            return self._session.request(method, url, headers=headers, timeout=timeout, **kwargs)
        resp = retry_transient(send, what=what, log=self._log) if retry else send()
        if resp.status_code in expect:
            if resp.status_code == 204 or not resp.content:
                return None
            try:
                return resp.json()
            except ValueError:
                return None
        raise self._error(resp, what)

    @staticmethod
    def _error(resp, what: str) -> ZenodoError:
        try:
            body = resp.json()
        except ValueError:
            body = None
        message = ''
        if isinstance(body, dict):
            message = str(body.get('message') or '')
            errors = body.get('errors')
            if isinstance(errors, list) and errors:
                parts = []
                for e in errors[:6]:
                    if isinstance(e, dict):
                        field, msgs = e.get('field'), e.get('messages') or e.get('message')
                        msgs = '; '.join(map(str, msgs)) if isinstance(msgs, list) else str(msgs or '')
                        parts.append(f"{field}: {msgs}" if field else msgs)
                message = f"{message} ({' | '.join(p for p in parts if p)})".strip()
        if not message:
            message = (getattr(resp, 'text', '') or '')[:200]
        cls = ZenodoNotFound if resp.status_code in (404, 410) else ZenodoError
        return cls(resp.status_code, message, what=what)

    def _dep(self, deposition_id: str | int) -> str:
        return f"{self.api}/deposit/depositions/{deposition_id}"

    # -- drafts -------------------------------------------------------------
    def create_draft(self, title: Optional[str] = None) -> dict:
        """A new draft: the first version of a series. Its DOI is reserved
        (``reserved_doi``). Sent once (it makes a draft). *title* marks it so
        that :meth:`find_draft` recognises it if the answer is lost."""
        body = {'metadata': {'title': title, 'upload_type': 'dataset', 'prereserve_doi': True}} if title else {}
        try:
            return self._request('POST', f"{self.api}/deposit/depositions", what='create a draft', retry=False,
                                 json=body, expect=(201, 200))
        except ZenodoError as e:
            if not title or e.status != 400:
                raise
        # a site that wants complete metadata at creation: an empty draft, then its title
        dep = self._request('POST', f"{self.api}/deposit/depositions", what='create a draft', retry=False,
                            json={}, expect=(201, 200))
        try:
            self.set_metadata(deposition_id(dep), {'title': title, 'upload_type': 'dataset', 'prereserve_doi': True})
        except ZenodoError:
            pass      # the draft exists; its id is recorded next, the title was only a marker
        return dep

    def find_draft(self, title: str) -> Optional[dict]:
        """This account's unpublished draft titled exactly *title*, if any:
        the draft of an attempt whose answer never arrived."""
        out = self._request('GET', f"{self.api}/deposit/depositions", what='list drafts', retry=True,
                            params={'status': 'draft', 'sort': 'mostrecent', 'size': 100})
        for dep in out if isinstance(out, list) else []:
            if not dep.get('submitted') and (dep.get('title') == title
                                             or (dep.get('metadata') or {}).get('title') == title):
                return self.get(deposition_id(dep))
        return None

    def get(self, deposition_id: str | int) -> dict:
        """A deposition (draft or published record); ``ZenodoNotFound`` when
        it does not exist."""
        return self._request('GET', self._dep(deposition_id), what=f'read deposition {deposition_id}', retry=True)

    def new_version_draft(self, latest_record_id: str | int) -> dict:
        """The draft of the next version of the series whose latest record is
        *latest_record_id*. Zenodo keeps one unpublished new version per
        series: asked again, it answers with the same draft, so this is safe
        to repeat. The answer to the action is the OLD record; the draft is
        behind its ``links.latest_draft``."""
        old = self._request('POST', self._dep(latest_record_id) + '/actions/newversion',
                            what=f'new version of {latest_record_id}', retry=False, expect=(201, 200))
        link = ((old or {}).get('links') or {}).get('latest_draft')
        if not link:
            raise ZenodoError(0, 'the answer names no latest_draft', what=f'new version of {latest_record_id}')
        return self._request('GET', link, what='read the new version draft', retry=True)

    def set_metadata(self, deposition_id: str | int, metadata: dict) -> dict:
        """Replace the draft's metadata (idempotent: a full replacement)."""
        return self._request('PUT', self._dep(deposition_id), what=f'set the metadata of {deposition_id}', retry=True,
                             json={'metadata': metadata})

    def files(self, deposition_id: str | int) -> list[dict]:
        """The draft's files: ``[{id, filename, checksum (md5), filesize}]``."""
        out = self._request('GET', self._dep(deposition_id) + '/files', what=f'list the files of {deposition_id}',
                            retry=True)
        return out if isinstance(out, list) else []

    def set_default_preview(self, record_id: str | int, name: str) -> None:
        """Make *name* the file the record's page previews, and the first of
        its files. A draft only (a published record's files are locked).

        The deposit API has no call for this (its file-order call answers
        405), so the draft is read and written back through the records API
        with its ``files`` options changed and nothing else. Idempotent."""
        url = f"{self.api}/records/{record_id}/draft"
        # Asked for by name: Zenodo otherwise answers in the deposit API's shape, which this call cannot write back.
        rdm = {'Accept': 'application/vnd.inveniordm.v1+json'}
        draft = self._request('GET', url, what=f'read the draft {record_id}', retry=True, headers=rdm)
        files = draft.get('files') if isinstance(draft, dict) else None
        if not isinstance(files, dict) or not isinstance(draft.get('metadata'), dict):
            raise ZenodoError(0, 'the draft did not come back in the records API\'s shape', what=f'read the draft {record_id}')
        entries = files.get('entries')
        names = list(entries) if isinstance(entries, dict) else [e.get('key') for e in entries or [] if isinstance(e, dict)]
        order = [name] + [n for n in (files.get('order') or names) if n and n != name]
        draft['files'] = {'enabled': True, 'default_preview': name, **({'order': order} if len(order) > 1 else {})}
        self._request('PUT', url, what=f'set the preview of {record_id}', retry=True, json=draft, headers=rdm)

    def delete_file(self, deposition_id: str | int, file_id: str) -> None:
        """Remove one file of a draft (a new version starts with the previous
        version's files). Idempotent: a file already gone is fine."""
        try:
            self._request('DELETE', self._dep(deposition_id) + f'/files/{file_id}',
                          what=f'delete a file of {deposition_id}', retry=True, expect=(204, 200, 201))
        except ZenodoNotFound:
            pass

    def upload(self, bucket_url: str, name: str, data: bytes) -> dict:
        """PUT one file into the draft's bucket and check the md5 Zenodo
        reports against the bytes sent. A whole-file PUT under a name
        replaces what was there, so it is retried on a dropped connection."""
        out = self._request('PUT', f"{bucket_url.rstrip('/')}/{name}", what=f'upload {name}', retry=True,
                            data=data, headers={'Content-Type': 'application/octet-stream'}, timeout=600,
                            expect=(200, 201))
        want = hashlib.md5(data).hexdigest()      # noqa: S324 - Zenodo's file checksum is md5
        got = str((out or {}).get('checksum') or '').removeprefix('md5:')
        if got and got != want:
            raise ZenodoError(0, f"{name} arrived with md5 {got}, sent {want}", what='upload')
        return out or {}

    def publish(self, deposition_id: str | int) -> dict:
        """Publish the draft: its DOI is registered and its files are fixed
        for good. Sent once; after a lost answer, :meth:`get` says whether it
        went through (``submitted``)."""
        return self._request('POST', self._dep(deposition_id) + '/actions/publish',
                             what=f'publish {deposition_id}', retry=False, expect=(202, 201, 200))

    def ensure_in_community(self, record_id: str | int, community: str) -> str:
        """Put a published record in a community; returns ``member``,
        ``accepted`` or ``pending``.

        Zenodo does not add a record whose metadata names a community: it
        opens an inclusion request (seen on the sandbox, 2026-12; the legacy
        deposit documentation does not say so). The request is accepted here
        when this account may curate the community (its owner does), and left
        for the community's curators otherwise. Safe to call again."""
        base = f"{self.api}/records/{record_id}"
        got = self._request('GET', f"{base}/communities", what=f'communities of {record_id}', retry=True, expect=(200,))
        if any(c.get('slug') == community or c.get('id') == community
               for c in ((got or {}).get('hits') or {}).get('hits', [])):
            return 'member'

        def open_request():
            reqs = self._request('GET', f"{base}/requests", what=f'requests of {record_id}', retry=True, expect=(200,))
            for q in ((reqs or {}).get('hits') or {}).get('hits', []):
                if q.get('type') == 'community-inclusion' and q.get('is_open'):
                    return q
            return None

        request = open_request()
        if request is None:
            # creates the request (or adds the record outright for a curator); asking twice is refused, not doubled
            try:
                self._request('POST', f"{base}/communities", what=f'add {record_id} to {community}', retry=False,
                              json={'communities': [{'id': community}]}, expect=(200, 201, 202))
            except ZenodoError as e:
                if 'already' not in str(e).lower():
                    raise
            got = self._request('GET', f"{base}/communities", what=f'communities of {record_id}', retry=True,
                                expect=(200,))
            if any(c.get('slug') == community for c in ((got or {}).get('hits') or {}).get('hits', [])):
                return 'accepted'
            request = open_request()
        if request is None or 'accept' not in ((request.get('links') or {}).get('actions') or {}):
            return 'pending'
        try:
            self._request('POST', f"{self.api}/requests/{request['id']}/actions/accept",
                          what=f'accept {record_id} into {community}', retry=False, json={}, expect=(200, 201, 202))
        except ZenodoError:
            return 'pending'
        return 'accepted'

    def discard_draft(self, deposition_id: str | int) -> None:
        """Delete an unpublished draft (its reserved DOI is given up)."""
        try:
            self._request('DELETE', self._dep(deposition_id), what=f'delete the draft {deposition_id}', retry=True,
                          expect=(204, 200, 201))
        except ZenodoNotFound:
            pass

    def update_published_metadata(self, record_id: str | int, metadata: dict) -> dict:
        """Change the metadata of a published record (its files and DOI stay):
        open it for editing, replace the metadata, publish the edit (the
        caller reads the record back when the answer does not show it
        published). Used by ``dr deposit update``, to mark a withdrawn
        release and to name a successor. An edit left open by an earlier
        call is found open (400) and finished."""
        try:
            self._request('POST', self._dep(record_id) + '/actions/edit', what=f'edit {record_id}', retry=False,
                          expect=(201, 200))
        except ZenodoError as e:
            if e.status != 400:      # 400: already open for editing (an interrupted edit)
                raise
        self.set_metadata(record_id, metadata)
        return self.publish(record_id)


# -- reading an answer --------------------------------------------------------
def deposition_id(dep: dict) -> str:
    return str(dep.get('id') or dep.get('record_id') or '')


def _on_sandbox(dep: dict) -> bool:
    """Whether an answer came from the sandbox site (its links say so)."""
    return any('sandbox.zenodo.org' in str(v) for v in (dep.get('links') or {}).values())


def reserved_doi(dep: dict) -> Optional[str]:
    """The DOI of a published record, or the one a draft will have
    (``metadata.prereserve_doi.doi``).

    The sandbox reports a draft's reserved DOI with the real site's prefix
    (``10.5281/zenodo.<id>``) and then publishes the record as
    ``10.5072/zenodo.<id>`` (seen 2026-12: the documentation does not say
    so). A sandbox draft's DOI is therefore given with the sandbox prefix,
    which is what the record gets; the deposit compares the two again when
    the record is published."""
    meta = dep.get('metadata') or {}
    if dep.get('submitted') and dep.get('doi'):
        return str(dep['doi'])
    pre = meta.get('prereserve_doi')
    if isinstance(pre, dict) and pre.get('doi'):
        doi = str(pre['doi'])
        if _on_sandbox(dep) and doi.startswith('10.5281/zenodo.'):
            return SANDBOX_DOI_PREFIX + doi[len('10.5281/'):]
        return doi
    return dep.get('doi') or meta.get('doi') or None


def concept_recid(dep: dict) -> Optional[str]:
    v = dep.get('conceptrecid')
    return str(v) if v not in (None, '') else None


def concept_doi(dep: dict) -> Optional[str]:
    """The DOI of every version of the series: reported once a version is
    published. Zenodo forms it from the concept record id."""
    v = dep.get('conceptdoi')
    if v:
        return str(v)
    doi, recid = reserved_doi(dep) or dep.get('doi'), concept_recid(dep)
    if doi and recid and '/zenodo.' in str(doi):
        return f"{str(doi).split('/zenodo.')[0]}/zenodo.{recid}"
    return None


def is_published(dep: dict) -> bool:
    return bool(dep.get('submitted')) and str(dep.get('state') or 'done') == 'done'


def bucket_url(dep: dict) -> Optional[str]:
    return (dep.get('links') or {}).get('bucket')


def record_url(dep: dict, *, sandbox: bool) -> str:
    """The public page of the record a deposition is, or will be."""
    links = dep.get('links') or {}
    return links.get('record_html') or record_html_url(deposition_id(dep), sandbox=sandbox)
