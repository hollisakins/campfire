"""LOCAL ONLY: the local object store, with reads that fall through to production.

The local stack (`supabase start --runtime native`) has its own S3 endpoint,
but the seed's `storage_objects` rows name files that only production's bucket
holds. This proxy stands where the local S3 endpoint would, on loopback, and

* forwards every request to the local store unchanged (same path, same Host
  header, so a request signed for the proxy verifies at the store): uploads,
  multipart, lists and deletes only ever touch the local bucket;
* answers a GET or HEAD of an object the local bucket does not hold from
  production's data bucket, read-only (`get_object` / `head_object` are the
  only calls made on the production client);
* answers a copy whose source the local bucket does not hold (the retain step
  of a deploy over a seeded file) by reading the source from production and
  writing the copy locally;
* serves unsigned GETs (a tile's public URL) from the local bucket, then
  production.

So the seed renders with real files and a local deploy shows up on top of it,
while nothing here can write to production. Rows keep `backend = 'osn'`: which
store holds a file is this proxy's business, not the registry's.

Started and stopped by `localdev.py`; it reads its settings from the
environment that script sets (CAMPFIRE_LOCALDEV_*).
"""
from __future__ import annotations

import email.utils
import http.client
import http.server
import os
import sys
from datetime import datetime, timezone
from urllib.parse import parse_qs, unquote, urlsplit
from xml.sax.saxutils import escape

PREFIX = '/storage/v1/s3'
HOP_BY_HOP = {'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'te', 'trailers',
              'transfer-encoding', 'upgrade'}
CHUNK = 1 << 20
RESPONSE_OVERRIDES = {
    'response-content-disposition': 'ResponseContentDisposition',
    'response-content-type': 'ResponseContentType',
    'response-cache-control': 'ResponseCacheControl',
}


def s3_client(endpoint, key_id, secret, region):
    import boto3
    from botocore.config import Config
    return boto3.client('s3', endpoint_url=endpoint, region_name=region, aws_access_key_id=key_id,
                        aws_secret_access_key=secret,
                        config=Config(s3={'addressing_style': 'path'}, request_checksum_calculation='when_required',
                                      response_checksum_validation='when_required', retries={'max_attempts': 2}))


class Upstreams:
    """The local store (raw forwarding and boto3) and production's data bucket (boto3, read-only)."""

    def __init__(self, env=os.environ):
        local = urlsplit(env['CAMPFIRE_LOCALDEV_STORE_URL'])        # http://127.0.0.1:<port>/storage/v1/s3
        if local.hostname not in ('127.0.0.1', 'localhost', '::1'):
            raise SystemExit(f"refusing: the local store is at {local.hostname!r}, not this machine")
        self.local_host, self.local_port = local.hostname, local.port or 80
        self.local = s3_client(env['CAMPFIRE_LOCALDEV_STORE_URL'], env['CAMPFIRE_LOCALDEV_KEY_ID'],
                               env['CAMPFIRE_LOCALDEV_SECRET'], env.get('CAMPFIRE_LOCALDEV_REGION') or 'local')
        # local bucket -> production bucket it falls through to (only `data`; tiles stay local)
        self.prod = None
        self.fallthrough: dict[str, str] = {}
        if env.get('CAMPFIRE_LOCALDEV_PROD_ENDPOINT'):
            self.prod = s3_client(env['CAMPFIRE_LOCALDEV_PROD_ENDPOINT'], env['CAMPFIRE_LOCALDEV_PROD_KEY_ID'],
                                  env['CAMPFIRE_LOCALDEV_PROD_SECRET'], env.get('CAMPFIRE_LOCALDEV_PROD_REGION') or 'us-east-1')
            self.fallthrough['data'] = env['CAMPFIRE_LOCALDEV_PROD_BUCKET']


def http_date(when: datetime) -> str:
    return email.utils.format_datetime(when.astimezone(timezone.utc), usegmt=True)


def _status(exc) -> int | None:
    resp = getattr(exc, 'response', None) or {}
    code = resp.get('ResponseMetadata', {}).get('HTTPStatusCode')
    if code is None:
        code = {'NoSuchKey': 404, 'NotFound': 404, '404': 404}.get(resp.get('Error', {}).get('Code'))
    return code


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    up: Upstreams                                    # set by serve()

    # -- request shape ------------------------------------------------------
    def _parts(self):
        """(bucket, key, query) of an S3 path under PREFIX; key '' for bucket-level requests."""
        u = urlsplit(self.path)
        path = u.path
        if not path.startswith(PREFIX + '/'):
            return None, None, parse_qs(u.query)
        bucket, _, key = path[len(PREFIX) + 1:].partition('/')
        return unquote(bucket), unquote(key), parse_qs(u.query, keep_blank_values=True)

    def _signed(self, query) -> bool:
        return 'authorization' in {k.lower() for k in self.headers} or 'X-Amz-Signature' in query

    def _body(self) -> bytes:
        if 'chunked' in (self.headers.get('Transfer-Encoding') or '').lower():
            out = bytearray()
            while True:
                size = int(self.rfile.readline().split(b';')[0].strip(), 16)
                if size == 0:
                    self.rfile.readline()
                    return bytes(out)
                out += self.rfile.read(size)
                self.rfile.readline()
        n = int(self.headers.get('Content-Length') or 0)
        return self.rfile.read(n) if n else b''

    # -- verbs --------------------------------------------------------------
    def do_OPTIONS(self):  # noqa: N802 - CORS preflight for presigned URLs the browser fetches
        self.send_response(204)
        self._cors()
        self.send_header('Access-Control-Allow-Methods', 'GET, HEAD, PUT, POST, DELETE')
        self.send_header('Access-Control-Allow-Headers', self.headers.get('Access-Control-Request-Headers') or '*')
        self.send_header('Access-Control-Max-Age', '600')
        self.send_header('Content-Length', '0')
        self.end_headers()

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as e:  # noqa: BLE001 - answer, log, keep serving
            sys.stderr.write(f"error: {self.command} {self.path.split('?')[0]}: {e!r}\n")
            try:
                self._error(502, 'LocaldevProxyError', '')
            except Exception:  # noqa: BLE001 - headers already sent
                pass
            self.close_connection = True

    def do_GET(self):  # noqa: N802
        self._read(head=False)

    def do_HEAD(self):  # noqa: N802
        self._read(head=True)

    def do_PUT(self):  # noqa: N802
        bucket, key, query = self._parts()
        body = self._body()
        source = self.headers.get('x-amz-copy-source')
        if source and key and 'uploadId' not in query:
            status, headers, payload = self._forward(body)
            if status == 404 and self._copy_from_production(bucket, key, source):
                return
            return self._reply(status, headers, payload)
        self._relay(*self._forward(body))

    def do_POST(self):  # noqa: N802
        self._relay(*self._forward(self._body()))

    def do_DELETE(self):  # noqa: N802
        self._relay(*self._forward(self._body()))

    # -- reads --------------------------------------------------------------
    def _read(self, head: bool):
        bucket, key, query = self._parts()
        is_object = bool(bucket and key) and not ({'uploadId', 'list-type', 'uploads'} & set(query))
        if not is_object:
            return self._relay(*self._forward(b''))
        if self._signed(query):
            resp, conn = self._open(b'')
            if resp.status != 404 or bucket not in self.up.fallthrough:
                return self._stream(resp, conn, head=head)
            resp.read()
            conn.close()
        elif self._serve_boto(self.up.local, bucket, key, query, head, source='local'):
            return
        if bucket in self.up.fallthrough and self._serve_boto(self.up.prod, self.up.fallthrough[bucket], key, query,
                                                              head, source='production'):
            return
        self._error(404, 'NoSuchKey', key, head=head)

    def _serve_boto(self, client, bucket, key, query, head, *, source) -> bool:
        """Serve one object with boto3; False when the bucket does not hold it."""
        args = {'Bucket': bucket, 'Key': key}
        if self.headers.get('Range'):
            args['Range'] = self.headers['Range']
        for q, name in RESPONSE_OVERRIDES.items():
            if query.get(q):
                args[name] = query[q][0]
        try:
            obj = client.head_object(**{k: v for k, v in args.items() if k in ('Bucket', 'Key')}) if head \
                else client.get_object(**args)
        except Exception as e:  # noqa: BLE001
            if _status(e) in (404, 403) or 'NoSuchBucket' in str(e):
                return False
            raise
        partial = bool(obj.get('ContentRange'))
        self.send_response(206 if partial else 200)
        self._cors()
        self.send_header('x-campfire-source', source)
        for name, field in (('Content-Type', 'ContentType'), ('Content-Range', 'ContentRange'),
                            ('Content-Disposition', 'ContentDisposition'), ('Content-Encoding', 'ContentEncoding'),
                            ('Cache-Control', 'CacheControl'), ('ETag', 'ETag')):
            if obj.get(field):
                self.send_header(name, obj[field])
        if obj.get('LastModified'):
            self.send_header('Last-Modified', http_date(obj['LastModified']))
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(obj.get('ContentLength') or 0))
        self.end_headers()
        if not head:
            stream = obj['Body']
            try:
                while chunk := stream.read(CHUNK):
                    self.wfile.write(chunk)
            finally:
                stream.close()
        return True

    def _copy_from_production(self, bucket, key, source) -> bool:
        """A copy whose source only production holds: read it there, write the copy locally."""
        src_bucket, _, src_key = unquote(source.split('?')[0]).lstrip('/').partition('/')
        if src_bucket not in self.up.fallthrough:
            return False
        try:
            obj = self.up.prod.get_object(Bucket=self.up.fallthrough[src_bucket], Key=src_key)
        except Exception as e:  # noqa: BLE001
            if _status(e) == 404:
                return False
            raise
        want = (self.headers.get('x-amz-copy-source-if-match') or '').strip('"')
        if want and want != obj['ETag'].strip('"'):
            obj['Body'].close()
            self._error(412, 'PreconditionFailed', src_key)
            return True
        try:                                              # streamed (multipart above 8 MB), never held whole
            self.up.local.upload_fileobj(obj['Body'], bucket, key, ExtraArgs={
                'ContentType': obj.get('ContentType') or 'application/octet-stream'})
        finally:
            obj['Body'].close()
        out = self.up.local.head_object(Bucket=bucket, Key=key)
        modified = obj['LastModified'].astimezone(timezone.utc).isoformat() if obj.get('LastModified') else ''
        body = (f'<?xml version="1.0" encoding="UTF-8"?><CopyObjectResult><ETag>{escape(out["ETag"])}</ETag>'
                f'<LastModified>{escape(modified)}</LastModified></CopyObjectResult>').encode()
        self._reply(200, [('Content-Type', 'application/xml'), ('x-campfire-source', 'production')], body)
        return True

    # -- plumbing -----------------------------------------------------------
    def _open(self, body: bytes):
        """Send the request to the local store as it came (Host included); returns the unread response."""
        conn = http.client.HTTPConnection(self.up.local_host, self.up.local_port, timeout=300)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
        if body or self.command in ('PUT', 'POST'):
            headers['Content-Length'] = str(len(body))
        conn.request(self.command, self.path, body=body or None, headers=headers)
        return conn.getresponse(), conn

    def _forward(self, body: bytes):
        """`_open`, read whole: for the small replies (lists, uploads, copies, errors)."""
        resp, conn = self._open(body)
        payload = resp.read()
        conn.close()
        return resp.status, resp.getheaders(), payload

    def _stream(self, resp, conn, head: bool):
        """Relay a local object in chunks: a mosaic can be several GB."""
        headers = resp.getheaders()
        length = resp.getheader('Content-Length')
        if length is None:                                # no length to announce: read it whole
            payload = resp.read()
            conn.close()
            return self._reply(resp.status, headers, payload, head=head)
        try:
            self.send_response(resp.status)
            names = set()
            for k, v in headers:
                if k.lower() in HOP_BY_HOP or k.lower() == 'content-length':
                    continue
                names.add(k.lower())
                self.send_header(k, v)
            if 'access-control-allow-origin' not in names:
                self._cors()
            self.send_header('Content-Length', length)
            self.end_headers()
            if not head:
                while chunk := resp.read(CHUNK):
                    self.wfile.write(chunk)
        finally:
            conn.close()

    def _relay(self, status, headers, payload):
        self._reply(status, headers, payload, head=self.command == 'HEAD')

    def _reply(self, status, headers, payload, head=False):
        self.send_response(status)
        names = set()
        for k, v in headers:
            if k.lower() in HOP_BY_HOP or k.lower() == 'content-length':
                continue
            names.add(k.lower())
            self.send_header(k, v)
        if 'access-control-allow-origin' not in names:
            self._cors()
        length = next((v for k, v in headers if k.lower() == 'content-length'), None) if head else None
        self.send_header('Content-Length', length if length is not None else str(len(payload)))
        self.end_headers()
        if not head:
            self.wfile.write(payload)

    def _error(self, status, code, key, head=False):
        body = (f'<?xml version="1.0" encoding="UTF-8"?><Error><Code>{code}</Code>'
                f'<Key>{escape(key or "")}</Key></Error>').encode()
        self._reply(status, [('Content-Type', 'application/xml')], body, head=head)

    def _cors(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Expose-Headers', 'ETag, Content-Range, Content-Length, x-campfire-source')

    def log_message(self, fmt, *args):
        sys.stderr.write(f"{self.command} {self.path.split('?')[0]} {args[1] if len(args) > 1 else ''}\n")


def serve(port: int) -> None:
    Handler.up = Upstreams()
    server = http.server.ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.daemon_threads = True
    where = f"production bucket {Handler.up.fallthrough['data']!r}" if Handler.up.fallthrough else 'nothing (no production read key)'
    print(f"localdev store proxy on http://127.0.0.1:{port}{PREFIX}; misses in 'data' fall through to {where}", flush=True)
    server.serve_forever()


if __name__ == '__main__':
    serve(int(sys.argv[1]))
