"""An in-process stand-in for Zenodo's deposit API. LOCAL ONLY.

Exactly the endpoints ``python/campfire/zenodo.py`` uses, as
https://developers.zenodo.org/ documents them, held in memory and served on
127.0.0.1: for the unit tests of the publish sequence and for the local
rehearsal (``rehearse.py run --deposit``), which must run with no network and
no account. It mints test DOIs under the sandbox's prefix, marked as its own
(``10.5072/fake/zenodo.<n>``, so a record of it left in a local database is
never taken for one on the real sandbox) unless told otherwise, and nothing
it holds outlives the process.

    with FakeZenodo() as z:
        client = Zenodo('any-token', sandbox=True, api=z.api)

``fail(method, path_regex, mode=...)`` makes the next matching request fail:
``'error'`` answers 500 before doing anything; ``'lost'`` does the work and
drops the connection without an answer (the case a resumable client must
survive without making a second draft or publishing twice).
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.parse import parse_qs, urlparse


class FakeZenodo:
    def __init__(self, *, doi_prefix: str = '10.5072/fake', first_id: int = 1001):
        self.doi_prefix = doi_prefix
        self._next = first_id
        self.depositions: dict[int, dict] = {}
        self.buckets: dict[str, int] = {}
        self.requests: list[tuple[str, str]] = []
        self._failures: list[dict] = []
        self._lock = threading.RLock()
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.base = ''
        self.api = ''

    # -- lifecycle ----------------------------------------------------------
    def start(self) -> 'FakeZenodo':
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *a):      # quiet
                pass

            def _handle(self):
                outer._dispatch(self)

            do_GET = do_POST = do_PUT = do_DELETE = _handle

        self._server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self._server.daemon_threads = True
        self.base = f"http://127.0.0.1:{self._server.server_address[1]}"
        self.api = f"{self.base}/api"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def __enter__(self) -> 'FakeZenodo':
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    # -- test controls ------------------------------------------------------
    def fail(self, method: str, path_regex: str, *, mode: str = 'error', times: int = 1) -> None:
        """Make the next *times* requests matching *method* and *path_regex*
        fail: ``error`` (500, nothing done) or ``lost`` (done, no answer)."""
        assert mode in ('error', 'lost')
        self._failures.append({'method': method, 'path': re.compile(path_regex), 'mode': mode, 'times': times})

    def published(self) -> list[dict]:
        return [d for d in self.depositions.values() if d['submitted']]

    def drafts(self) -> list[dict]:
        return [d for d in self.depositions.values() if not d['submitted']]

    def count(self, method: str, path_regex: str) -> int:
        rx = re.compile(path_regex)
        return sum(1 for m, p in self.requests if m == method and rx.search(p))

    # -- the resource -------------------------------------------------------
    def _new(self, *, conceptrecid: Optional[int] = None, metadata: Optional[dict] = None,
             files: Optional[dict] = None) -> dict:
        with self._lock:
            if conceptrecid is None:
                conceptrecid = self._next
                self._next += 1
            recid = self._next
            self._next += 1
            bucket = str(uuid.uuid4())
            dep = {'id': recid, 'conceptrecid': str(conceptrecid), 'submitted': False, 'state': 'unsubmitted',
                   'metadata': dict(metadata or {}), 'files': dict(files or {}), 'bucket': bucket, 'doi': None,
                   'conceptdoi': None}
            self.depositions[recid] = dep
            self.buckets[bucket] = recid
            return dep

    def _view(self, dep: dict) -> dict:
        recid = dep['id']
        latest = self._latest_draft(dep) or dep
        meta = dict(dep['metadata'])
        meta['prereserve_doi'] = {'doi': f"{self.doi_prefix}/zenodo.{recid}", 'recid': recid}
        out = {
            'id': recid, 'record_id': recid, 'conceptrecid': dep['conceptrecid'], 'submitted': dep['submitted'],
            'state': dep['state'], 'title': meta.get('title', ''), 'metadata': meta,
            'files': self._files_view(dep),
            'links': {
                'self': f"{self.api}/deposit/depositions/{recid}",
                'bucket': f"{self.api}/files/{dep['bucket']}",
                'files': f"{self.api}/deposit/depositions/{recid}/files",
                'publish': f"{self.api}/deposit/depositions/{recid}/actions/publish",
                'edit': f"{self.api}/deposit/depositions/{recid}/actions/edit",
                'discard': f"{self.api}/deposit/depositions/{recid}/actions/discard",
                'newversion': f"{self.api}/deposit/depositions/{recid}/actions/newversion",
                'latest_draft': f"{self.api}/deposit/depositions/{latest['id']}",
                'html': f"{self.base}/deposit/{recid}",
            },
        }
        if dep['submitted']:
            out['doi'] = dep['doi']
            out['conceptdoi'] = dep['conceptdoi']
            out['links']['record_html'] = f"{self.base}/records/{recid}"
            out['links']['doi'] = f"https://doi.org/{dep['doi']}"
        return out

    @staticmethod
    def _files_view(dep: dict) -> list[dict]:
        return [{'id': hashlib.sha1(name.encode()).hexdigest()[:12], 'filename': name,      # noqa: S324
                 'checksum': hashlib.md5(data).hexdigest(), 'filesize': len(data)}           # noqa: S324
                for name, data in sorted(dep['files'].items())]

    def _latest_draft(self, dep: dict) -> Optional[dict]:
        for d in self.depositions.values():
            if d['conceptrecid'] == dep['conceptrecid'] and not d['submitted']:
                return d
        return None

    def _publish_errors(self, dep: dict) -> list[dict]:
        meta, errors = dep['metadata'], []
        for field in ('title', 'upload_type', 'description', 'creators'):
            if not meta.get(field):
                errors.append({'field': f'metadata.{field}', 'messages': ['Missing data for required field.']})
        if not dep['files']:
            errors.append({'field': 'files', 'messages': ['Minimum number of files is 1.']})
        return errors

    # -- http ---------------------------------------------------------------
    def _dispatch(self, h: BaseHTTPRequestHandler) -> None:
        url = urlparse(h.path)
        path, method = url.path, h.command
        length = int(h.headers.get('Content-Length') or 0)
        body = h.rfile.read(length) if length else b''
        self.requests.append((method, path))
        lost = False
        for f in self._failures:
            if f['times'] > 0 and f['method'] == method and f['path'].search(path):
                f['times'] -= 1
                if f['mode'] == 'error':
                    return self._send(h, 500, {'status': 500, 'message': 'injected failure'})
                lost = True
                break
        with self._lock:
            status, payload = self._route(method, path, parse_qs(url.query), body, h.headers)
        if lost:      # the work is done; the answer never arrives
            h.close_connection = True
            try:
                h.connection.shutdown(2)
            except OSError:
                pass
            return
        self._send(h, status, payload)

    @staticmethod
    def _send(h: BaseHTTPRequestHandler, status: int, payload) -> None:
        data = b'' if payload is None else json.dumps(payload).encode('utf-8')
        h.send_response(status)
        h.send_header('Content-Type', 'application/json')
        h.send_header('Content-Length', str(len(data)))
        h.end_headers()
        if data:
            h.wfile.write(data)

    def _route(self, method: str, path: str, query: dict, body: bytes, headers):
        m = re.fullmatch(r'/records/(\d+)', path)
        if m and method == 'GET':      # the public page: no credential
            dep = self.depositions.get(int(m.group(1)))
            return (200, {'id': dep['id']}) if dep and dep['submitted'] else (404, {'status': 404, 'message': 'Not found'})
        if not path.startswith('/api/'):
            return 404, {'status': 404, 'message': 'Not found'}
        if not str(headers.get('Authorization') or '').startswith('Bearer ') or len(headers.get('Authorization')) < 8:
            return 401, {'status': 401, 'message': 'The server could not verify that you are authorized.'}

        def jbody():
            try:
                return json.loads(body.decode('utf-8')) if body else {}
            except ValueError:
                return {}

        if path == '/api/deposit/depositions':
            if method == 'POST':
                dep = self._new(metadata={k: v for k, v in (jbody().get('metadata') or {}).items()
                                          if k != 'prereserve_doi'})
                return 201, self._view(dep)
            if method == 'GET':
                want = (query.get('status') or [''])[0]
                rows = [d for d in self.depositions.values()
                        if not want or (want == 'draft') != d['submitted']]
                return 200, [self._view(d) for d in sorted(rows, key=lambda d: -d['id'])]
        # a published record joins a community by a request its curators accept (as the real site does)
        m = re.fullmatch(r'/api/records/(\d+)/draft', path)      # the records API's view of a draft: its files options
        if m:
            dep = self.depositions.get(int(m.group(1)))
            if dep is None or dep['submitted']:
                return 404, {'status': 404, 'message': 'The draft does not exist.'}
            if 'inveniordm' not in str(headers.get('Accept') or ''):
                # without the records API's media type the real site answers in the deposit API's shape (files: a list)
                return 200, self._view(dep)
            if method == 'PUT':
                options = (jbody().get('files') or {})
                if options.get('default_preview') not in dep['files']:
                    return 400, {'status': 400, 'message': 'The default preview must be a file of the draft.'}
                dep['default_preview'], dep['order'] = options['default_preview'], list(options.get('order') or [])
            return 200, {'id': str(dep['id']), 'metadata': {'title': dep['metadata'].get('title')},
                         'files': {'enabled': True, 'default_preview': dep.get('default_preview'),
                                   'order': dep.get('order') or [], 'entries': {n: {'key': n} for n in sorted(dep['files'])}}}
        m = re.fullmatch(r'/api/records/(\d+)/(communities|requests)', path)
        if m:
            dep = self.depositions.get(int(m.group(1)))
            if dep is None or not dep['submitted']:
                return 404, {'status': 404, 'message': 'Not found'}
            asked = [c.get('identifier') for c in (dep['metadata'].get('communities') or [])]
            joined = dep.setdefault('joined', [])
            waiting = [c for c in asked + dep.setdefault('requested', []) if c not in joined]
            if m.group(2) == 'communities' and method == 'GET':
                return 200, {'hits': {'hits': [{'slug': c, 'id': c} for c in joined], 'total': len(joined)}}
            if m.group(2) == 'requests' and method == 'GET':
                hits = [{'id': f"req-{dep['id']}-{c}", 'type': 'community-inclusion', 'is_open': True, 'status': 'submitted',
                         'links': {'actions': {'accept': 'x', 'decline': 'x', 'cancel': 'x'}}} for c in waiting]
                return 200, {'hits': {'hits': hits, 'total': len(hits)}}
            if m.group(2) == 'communities' and method == 'POST':
                want = [c.get('id') for c in (jbody().get('communities') or [])]
                if any(c in waiting for c in want):
                    return 400, {'errors': [{'community_id': want[0],
                                             'message': 'There is already an open inclusion request for this community.'}]}
                dep['requested'] += [c for c in want if c not in joined]
                return 200, {'processed': [{'community_id': c} for c in want]}
        m = re.fullmatch(r'/api/requests/req-(\d+)-(.+)/actions/accept', path)
        if m and method == 'POST':
            dep = self.depositions.get(int(m.group(1)))
            if dep is None:
                return 404, {'status': 404, 'message': 'Not found'}
            if m.group(2) not in dep.setdefault('joined', []):
                dep['joined'].append(m.group(2))
            return 200, {'id': f"req-{m.group(1)}-{m.group(2)}", 'status': 'accepted'}
        m = re.fullmatch(r'/api/files/([0-9a-f-]+)/(.+)', path)
        if m and method == 'PUT':
            dep = self.depositions.get(self.buckets.get(m.group(1), -1))
            if dep is None:
                return 404, {'status': 404, 'message': 'Bucket not found'}
            if dep['submitted']:
                return 403, {'status': 403, 'message': 'The files of a published record cannot be changed.'}
            dep['files'][m.group(2)] = body
            return 201, {'key': m.group(2), 'checksum': 'md5:' + hashlib.md5(body).hexdigest(),      # noqa: S324
                         'size': len(body)}
        m = re.fullmatch(r'/api/deposit/depositions/(\d+)(/.*)?', path)
        if not m:
            return 404, {'status': 404, 'message': 'Not found'}
        dep, rest = self.depositions.get(int(m.group(1))), m.group(2) or ''
        if dep is None:
            return 404, {'status': 404, 'message': 'Deposition not found'}
        if rest == '':
            if method == 'GET':
                return 200, self._view(dep)
            if method == 'PUT':
                if dep['submitted'] and dep['state'] != 'inprogress':
                    return 400, {'status': 400, 'message': 'Deposition is not in an editable state.'}
                dep['metadata'] = {k: v for k, v in (jbody().get('metadata') or {}).items() if k != 'prereserve_doi'}
                return 200, self._view(dep)
            if method == 'DELETE':
                if dep['submitted']:
                    return 403, {'status': 403, 'message': 'A published deposition cannot be deleted.'}
                del self.depositions[dep['id']]
                return 204, None
        if rest == '/files' and method == 'GET':
            return 200, self._files_view(dep)
        fm = re.fullmatch(r'/files/([0-9a-f]+)', rest)
        if fm and method == 'DELETE':
            if dep['submitted']:
                return 403, {'status': 403, 'message': 'The files of a published record cannot be changed.'}
            for name in list(dep['files']):
                if hashlib.sha1(name.encode()).hexdigest()[:12] == fm.group(1):      # noqa: S324
                    del dep['files'][name]
                    return 204, None
            return 404, {'status': 404, 'message': 'File not found'}
        if rest == '/actions/publish' and method == 'POST':
            if dep['submitted'] and dep['state'] != 'inprogress':
                return 400, {'status': 400, 'message': 'Deposition is already published.'}
            errors = self._publish_errors(dep)
            if errors:
                return 400, {'status': 400, 'message': 'Validation error.', 'errors': errors}
            dep.update(submitted=True, state='done', doi=f"{self.doi_prefix}/zenodo.{dep['id']}",
                       conceptdoi=f"{self.doi_prefix}/zenodo.{dep['conceptrecid']}")
            return 202, self._view(dep)
        if rest == '/actions/edit' and method == 'POST':
            if not dep['submitted']:
                return 400, {'status': 400, 'message': 'Deposition is not published.'}
            if dep['state'] == 'inprogress':
                return 400, {'status': 400, 'message': 'Deposition is already being edited.'}
            dep['state'] = 'inprogress'
            return 201, self._view(dep)
        if rest == '/actions/discard' and method == 'POST':
            if dep['state'] != 'inprogress':
                return 400, {'status': 400, 'message': 'Deposition is not being edited.'}
            dep['state'] = 'done'
            return 201, self._view(dep)
        if rest == '/actions/newversion' and method == 'POST':
            if not dep['submitted']:
                return 400, {'status': 400, 'message': 'Deposition is not published.'}
            newest = max((d for d in self.depositions.values()
                          if d['conceptrecid'] == dep['conceptrecid'] and d['submitted']), key=lambda d: d['id'])
            if newest['id'] != dep['id']:
                return 400, {'status': 400, 'message': 'A new version is made from the latest version.'}
            if self._latest_draft(dep) is None:      # one unpublished new version per series
                self._new(conceptrecid=int(dep['conceptrecid']), metadata=dep['metadata'], files=dep['files'])
            return 201, self._view(dep)
        return 404, {'status': 404, 'message': 'Not found'}


if __name__ == '__main__':      # serve until interrupted: for trying a command out against it
    import sys
    import time

    # Served on its own it imitates the sandbox itself, DOIs included (10.5072/zenodo.<n>): a local
    # database it was used with must be reset afterwards, or its records read as the real sandbox's.
    with FakeZenodo(doi_prefix='10.5072') as server:
        print(f"in-process Zenodo stand-in: CAMPFIRE_ZENODO_API={server.api}", flush=True)
        if len(sys.argv) > 1:
            open(sys.argv[1], 'w').write(server.api + '\n')
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
