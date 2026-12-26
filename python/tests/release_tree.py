"""A published release as the server hands it to a reader, for the release
reader's tests: the golden spectroscopy bundle (``tests/data/golden``, built
by the real builder) behind a fake files route and bundle route."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from campfire.dr_bundle import assemble

GOLDEN = Path(__file__).parent / 'data' / 'golden' / 'spectroscopy'
TAG = 'nirspec-v0.1'
BASE_URL = 'https://campfire.example/api/v1'
ROSTER = {
    'castellano3073': {'is_public': True, 'spectra': 1, 'cfpipe_versions': ['v0.3'], 'crds_contexts': ['jwst_1481.pmap']},
    'ceers': {'is_public': True, 'spectra': 1, 'cfpipe_versions': ['0.6.1'], 'crds_contexts': ['jwst_1464.pmap']},
    'go_1871': {'is_public': True, 'spectra': 2, 'cfpipe_versions': ['0.6.1'], 'crds_contexts': ['jwst_1464.pmap']},
}


def golden_members() -> dict[str, bytes]:
    """The files of the golden bundle, keyed by their path in it."""
    return {str(p.relative_to(GOLDEN)): p.read_bytes() for p in sorted(GOLDEN.rglob('*')) if p.is_file()}


def with_record(members: dict[str, bytes], **changes) -> dict[str, bytes]:
    """*members* with ``release.json`` changed and ``SHA256SUMS`` written again."""
    out = dict(members)
    record = json.loads(out['release.json'])
    record.update(changes)
    out['release.json'] = (json.dumps(record, indent=2, sort_keys=True) + '\n').encode()
    out['SHA256SUMS'] = ''.join(f"{hashlib.sha256(v).hexdigest()}  {k}\n"
                                for k, v in sorted(out.items()) if k != 'SHA256SUMS').encode()
    return out


def bundle_bytes(members: dict[str, bytes]) -> bytes:
    return assemble(json.loads(members['release.json']), members)


class FakeServer:
    """The routes a reader asks (``/api/v1/dr/<tag>/files``,
    ``/api/dr/bundle``, the release-aware presign) and the presigned
    download, in memory. Its answers are the same signed in or out (a server
    that serves a release's data signed out); a test that needs the 401 of
    one that does not answers it itself."""

    def __init__(self, members=None, *, state='published', authors=None, tag=TAG, old_server=False):
        self.tag = tag
        self.old_server = old_server      # no `bundle` in the files route's answer: the bundle route's redirect
        self.base_url = BASE_URL
        self.state = state
        self.authors = authors
        self.calls = []
        self.fetches = []
        self.reads_live = False           # what whoami says of the account
        self.latest = tag                 # the newest published spectroscopic release
        self.imaging = []                 # the imaging releases GET /dr lists
        self.snapshot = None              # {table: rows this caller reads}: the snapshot routes
        self.set_bundle(members if members is not None else golden_members())

    def set_bundle(self, members):
        self.bundle = bundle_bytes(members)
        self.sha = hashlib.sha256(self.bundle).hexdigest()

    def tamper(self):
        """Serve other bytes than the ones the server names."""
        self.served = self.bundle[:-10] + b'0' * 10

    @property
    def location(self):
        return f'https://osn.example/campfire/dr/{self.tag}/bundle/{self.sha[:16]}/campfire-{self.tag}.tar.gz?sig=1'

    def files_answer(self):
        return {'tag': self.tag, 'scope': 'nirspec', 'field': None, 'version_label': 'v0.1', 'state': self.state,
                'format_version': 1, 'components': ['nirspec'], 'counts': {'spectra': 4},
                'frozen_at': '2026-12-01T00:00:00Z', 'published_at': '2026-12-02T00:00:00Z',
                'doi': '10.5281/zenodo.42', 'concept_doi': None, 'doi_rehearsal': False, 'authors': self.authors,
                'notes': None, 'known_issues': None, 'complete': True, 'programs': dict(ROSTER), 'files': [],
                **({} if self.old_server else {'bundle': None if self.bundle is None else {
                    'url': self.location, 'sha256': 'sha256:' + self.sha, 'size_bytes': len(self.bundle)}})}

    # the session
    def get(self, path, timeout=None, allow_redirects=True, **kw):
        self.calls.append(path)
        server = self

        class R:
            headers = {}

            def __init__(self, status, payload=None, location=None):
                self.status_code = status
                self._payload = payload
                if location:
                    self.headers = {'Location': location}

            def json(self):
                return self._payload

            def raise_for_status(self):
                if self.status_code >= 400:
                    import requests
                    raise requests.HTTPError(f'{self.status_code}', response=self)

        if path == '/auth/whoami':
            return R(200, {'email': 'u@x.test', 'reads_live': server.reads_live,
                           'latest_dr': server.latest and {'tag': server.latest, 'published_at': '2026-12-02T00:00:00Z'}})
        if path == '/dr':
            return R(200, {'releases': [{'tag': server.tag, 'scope': 'nirspec', 'state': 'published'}, *server.imaging]})
        if path == f'/dr/{server.tag}/files':
            return R(200, server.files_answer())
        if path.startswith(f'/dr/{server.tag}/snapshot') and server.snapshot is not None:
            return R(200, server.snapshot_answer(path[len(f'/dr/{server.tag}/snapshot'):], kw.get('params') or {}))
        if path == f'https://campfire.example/api/dr/bundle?tag={server.tag}' and server.bundle is not None:
            assert allow_redirects is False and server.old_server
            return R(302, location=server.location)
        return R(404)

    def snapshot_answer(self, rest: str, params: dict):
        """The snapshot routes over ``self.snapshot``: the summary, or a page
        of a table filtered by an ``in`` / ``overlaps`` tree, keyset by position."""
        import json as _json
        snap = self.snapshot
        if not rest:
            slugs = sorted({s['program_slug'] for s in snap.get('spectra', [])})
            return {'tag': self.tag, 'programs': [{'slug': p} for p in slugs],
                    'totals': {'n_spectra': len(snap.get('spectra', [])), 'n_objects': len(snap.get('objects', []))}}
        table = rest.lstrip('/')
        rows = list(snap.get(table, []))
        tree = _json.loads(params['q']) if params.get('q') else None
        if tree:
            want = set(tree['v'])
            if tree['op'] == 'in':
                rows = [r for r in rows if r.get(tree['col']) in want]
            else:
                rows = [r for r in rows if want & set(r.get(tree['col']) or [])]
        start = _json.loads(params['after'])['i'] if params.get('after') else 0
        limit = int(params.get('limit') or 1000)
        page = rows[start:start + limit]
        return {'rows': page, 'next': {'i': start + limit} if start + limit < len(rows) else None}

    def post(self, path, json=None, timeout=None, **kw):
        """The release-aware presign (``/storage/presign?dr=<tag>``): a signed
        link for every key asked (a signed-in pull fetches every file so)."""
        self.calls.append(path)

        class R:
            status_code = 200

            def __init__(self, payload):
                self._payload = payload

            def json(self):
                return self._payload
        assert path == f'/storage/presign?dr={self.tag}', path
        return R({'urls': {k: f'https://osn.example/presigned/{k}' for k in (json or {}).get('keys', [])}})

    # the download
    def fetch(self, url, dest: Path):
        self.fetches.append(url)
        assert url == self.location
        Path(dest).write_bytes(getattr(self, 'served', None) or self.bundle)


def pull(data_dir: Path, server: FakeServer | None = None):
    """``load_release`` of the fake release into *data_dir*; ``(server, report)``."""
    from campfire.dr_store import load_release
    server = server or FakeServer()
    report = load_release(server, server.tag, data_dir=data_dir, fetch=server.fetch)
    return server, report
