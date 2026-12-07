#!/usr/bin/env python
"""LOCAL ONLY: a byte-backed rehearsal of the seed data releases.

    python scripts/dr_rehearsal/rehearse.py run [--tags TAG ...] [--out DIR] [--serve-port 8792]
    python scripts/dr_rehearsal/rehearse.py serve [--serve-port 8792]
    python scripts/dr_rehearsal/rehearse.py web-env --write-env PATH [--serve-port 8792]

After `supabase db reset` the seed holds published releases as rows only. `run`
puts a small synthetic file behind every member (synth.py), then takes each
release through the real code in python/campfire: byte pass, export, bundle,
index schema and snapshot (spectroscopy), and finally downloads each bundle
with its own download.sh and checks it with scripts/verify_release_tree.py.

It rewrites release states and file hashes with triggers disabled, so it only
runs against the local stack (stack.py refuses any other host), and it leaves
that database in a state the SQL guards do not expect: `db reset` before
running them again. See README.md.
"""
from __future__ import annotations

import argparse
import hashlib
import http.server
import os
import secrets
import subprocess
import sys
import tarfile
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import stack as stack_mod  # noqa: E402
from stack import BUCKET, REPO, StackError  # noqa: E402

DEFAULT_TAGS = ['DR-seed', 'a2744-v0.1', 'a2744-v0.2', 'a2744-v0.3']
# The JWT secret every local Supabase stack signs with (the CLI's documented
# default, the same on every machine): the web app verifies sessions with it.
LOCAL_JWT_SECRET = 'super-secret-jwt-token-with-at-least-32-characters-long'
TABLES_REWRITTEN = ('dr_manifest', 'dr_spectra', 'storage_objects', 'spectra')


def clients(stack):
    import boto3
    from botocore.config import Config
    from supabase import create_client
    sb = create_client(stack.api_url, stack.service_role_key)
    s3 = boto3.client('s3', endpoint_url=stack.s3_url, region_name=stack.s3_region, aws_access_key_id=stack.s3_key_id,
                      aws_secret_access_key=stack.s3_secret,
                      config=Config(s3={'addressing_style': 'path'}, request_checksum_calculation='when_required',
                                    response_checksum_validation='when_required'))

    # the local storage stand-in answers DeleteObjects with an empty error: delete one key at a time
    def delete_objects(Bucket, Delete, **_):
        for o in Delete['Objects']:
            s3.delete_object(Bucket=Bucket, Key=o['Key'])
        return {'Deleted': Delete['Objects']}

    s3.delete_objects = delete_objects
    return sb, s3


def psql(stack, *args, sql: str | None = None) -> None:
    command = [stack_mod.find_psql(), stack.db_url, '-X', '-q', '-v', 'ON_ERROR_STOP=1', *args]
    if sql is not None:
        with tempfile.NamedTemporaryFile('w', suffix='.sql', delete=False) as f:
            f.write(sql)
        try:
            subprocess.run([*command, '-f', f.name], check=True, stdout=subprocess.DEVNULL)
        finally:
            os.unlink(f.name)
    else:
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)


def quote(value) -> str:
    return 'NULL' if value is None else "'" + str(value).replace("'", "''") + "'"


def set_state(stack, tags, state: str) -> None:
    """Put the releases back before publication so the byte pass may run, or publish them again."""
    psql(stack, sql='ALTER TABLE dr_releases DISABLE TRIGGER USER;\n'
                    f"UPDATE dr_releases SET state = {quote(state)} WHERE tag IN ({', '.join(quote(t) for t in tags)});\n"
                    'ALTER TABLE dr_releases ENABLE TRIGGER USER;\n')


def members(sb, tag):
    out, after = [], ''
    while True:
        page = (sb.table('dr_manifest').select('storage_key,product_type,spectrum_id,component')
                .eq('tag', tag).gt('storage_key', after).order('storage_key').limit(1000).execute().data)
        out += page
        if len(page) < 1000:
            return out
        after = page[-1]['storage_key']


def fill(stack, sb, s3, tags) -> int:
    """A synthetic file behind every member, and the ledgers told its hash and size."""
    import synth
    from campfire.deploy.dr_bytes import science_hash_of
    try:
        s3.head_bucket(Bucket=BUCKET)
    except Exception:  # noqa: BLE001
        s3.create_bucket(Bucket=BUCKET)
    sql = ['BEGIN;', *(f'ALTER TABLE {t} DISABLE TRIGGER USER;' for t in TABLES_REWRITTEN)]
    count = 0
    for tag in tags:
        for m in members(sb, tag):
            if m['component'] == 'page':
                continue
            key, product = m['storage_key'], m['product_type']
            stored, logical = synth.member_bytes(key, product)
            s3.put_object(Bucket=BUCKET, Key=key, Body=stored)
            content = 'sha256:' + hashlib.sha256(logical).hexdigest()
            science = science_hash_of(logical) if product in synth.SCIENCE_HASHED else None
            stored_size = len(stored) if stored is not logical else None
            sql.append(f"UPDATE storage_objects SET content_hash = {quote(content)}, size_bytes = {len(logical)}, "
                       f"stored_size_bytes = {quote(stored_size)}::bigint, science_hash = {quote(science)} "
                       f"WHERE storage_key = {quote(key)} AND root = 'live';")
            sql.append(f"UPDATE dr_manifest SET content_hash = {quote(content)}, size_bytes = {len(logical)}, "
                       f"science_hash = {quote(science)}, byte_state = 'pending', archive_key = NULL, stamped_hash = NULL, "
                       f"byte_error = NULL WHERE tag = {quote(tag)} AND storage_key = {quote(key)};")
            if product == 'nirspec_spec':
                for table in ('spectra', 'dr_spectra'):
                    where = f"spectrum_id = {quote(m['spectrum_id'])}" + (f" AND tag = {quote(tag)}" if table == 'dr_spectra' else '')
                    sql.append(f"UPDATE {table} SET file_hash = {quote(content)}, science_hash = {quote(science)}, "
                               f"file_size = {len(logical)} WHERE {where};")
            count += 1
    sql += [*(f'ALTER TABLE {t} ENABLE TRIGGER USER;' for t in TABLES_REWRITTEN), 'COMMIT;']
    psql(stack, sql='\n'.join(sql))
    return count


def fill_pz(sb, s3) -> int:
    import synth
    objects = {o['id']: o for o in (sb.table('objects').select('id,object_id,field').execute().data or [])}
    count = 0
    for m in sb.table('catalog_matches').select('id,object_id,photo_z,catalog_name').eq('has_pz', True).execute().data or []:
        o = objects.get(m['object_id'])
        if o:
            s3.put_object(Bucket=BUCKET, Key=f"data/photometry/{o['field']}/{o['object_id']}_pz.json",
                          Body=synth.pz_file(m['id'], m.get('photo_z'), m.get('catalog_name')), ContentType='application/json')
            count += 1
    return count


def bucket_server(s3, port: int):
    """The public pool over plain HTTP, like the download Worker, plus stand-in map tiles."""
    import synth

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path.startswith('/tiles/'):
                self._send(200, synth.star_field(self.path.split('?')[0], 256, 256), {'Content-Type': 'image/png'})
            elif not self.path.startswith('/public/'):      # the public pool and nothing else
                self._send(403, b'')
            else:
                asked = {'Range': self.headers['Range']} if self.headers.get('Range') else {}
                try:
                    obj = s3.get_object(Bucket=BUCKET, Key=self.path.lstrip('/'), **asked)
                except Exception as e:  # noqa: BLE001
                    code = getattr(e, 'response', {}).get('ResponseMetadata', {}).get('HTTPStatusCode', 404)
                    return self._send(code if code in (404, 416) else 404, b'')
                headers = {'Access-Control-Allow-Origin': '*'}      # readable from the portal's pages
                if obj.get('ContentRange'):
                    headers['Content-Range'] = obj['ContentRange']
                self._send(206 if asked else 200, obj['Body'].read(), headers)

        def _send(self, code, body, headers=None):
            self.send_response(code)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    return http.server.ThreadingHTTPServer(('127.0.0.1', port), Handler)


def start_server(s3, port: int) -> bool:
    """Serve the bucket in the background; False when the port is taken (a `serve` is assumed to be running)."""
    try:
        server = bucket_server(s3, port)
    except OSError:
        return False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return True


def check_sums(tree: Path) -> int:
    lines = (tree / 'SHA256SUMS').read_text().splitlines()
    for line in lines:
        want, name = line.split(None, 1)
        if hashlib.sha256((tree / name.lstrip('*')).read_bytes()).hexdigest() != want:
            raise SystemExit(f"{tree.name}: {name} does not match SHA256SUMS")
    return len(lines)


def download_and_verify(bundle: Path, out: Path) -> None:
    with tarfile.open(bundle) as tar:
        tar.extractall(out, filter='data')
    tree = out / bundle.name[:-len('.tar.gz')]
    print(f"{tree.name}: bundle, {check_sums(tree)} files checked against SHA256SUMS")
    subprocess.run(['sh', 'download.sh'], cwd=tree, check=True, stdout=subprocess.DEVNULL)
    subprocess.run([sys.executable, str(REPO / 'scripts' / 'verify_release_tree.py'), str(tree), '--complete'], check=True)


def run(args) -> None:
    stack = stack_mod.discover()
    stack_mod.find_psql()
    out = Path(args.out).expanduser().resolve() if args.out else Path(tempfile.mkdtemp(prefix='dr-rehearsal-'))
    out.mkdir(parents=True, exist_ok=True)
    base = f'http://127.0.0.1:{args.serve_port}'
    # the builders read these; set before campfire is imported, and never the shell's own (a deploy machine's point at production)
    os.environ['CAMPFIRE_ROOT'] = str(out / 'campfire-root')
    os.environ['CAMPFIRE_DR_DOWNLOAD_BASE'] = base
    (out / 'campfire-root').mkdir(exist_ok=True)

    from campfire import dr_snapshot
    from campfire.deploy.dr_bytes import fetch_summary, format_summary, run_byte_pass
    from campfire.dr_bundle import build_bundle, bundle_name
    from campfire.dr_export import run_export
    from campfire.dr_index import build_index

    sb, s3 = clients(stack)
    tags = args.tags
    known = {r['tag']: r for r in sb.table('dr_releases').select('tag,scope').in_('tag', tags).execute().data or []}
    if set(known) != set(tags):
        raise SystemExit(f"not in the database: {', '.join(sorted(set(tags) - set(known)))} (run `supabase db reset` first)")
    quiet = lambda *_: None  # noqa: E731

    print(f"rehearsing {', '.join(tags)} on {stack!r}; output in {out}")
    if not start_server(s3, args.serve_port):
        print(f"port {args.serve_port} is in use: assuming `rehearse.py serve` is running there")
    psql(stack, '-v', f'tiles={base}', '-f', str(HERE / 'fixtures.sql'))
    print(f"filled {fill(stack, sb, s3, tags)} members with synthetic files")
    set_state(stack, tags, 'exported')
    for tag in tags:
        run_byte_pass(sb, s3, BUCKET, tag, workers=8, log=quiet)
        print(format_summary(fetch_summary(sb, tag)))
    for tag in tags:
        run_export(sb, s3, BUCKET, tag, log=quiet)
    set_state(stack, tags, 'published')
    print(f"P(z) files: {fill_pz(sb, s3)}")
    bundles = {}
    for tag in tags:
        bundles[tag] = out / 'bundles' / (bundle_name(tag) + '.tar.gz')
        bundles[tag].parent.mkdir(exist_ok=True)
        build_bundle(sb, s3, BUCKET, tag, out_path=bundles[tag], log=quiet)
    for tag in tags:
        if known[tag]['scope'] == 'nirspec':      # a spectroscopy release has a schema of its own and a snapshot
            build_index(sb, s3, BUCKET, tag, rebuild=True, log=quiet)
            dr_snapshot.build_snapshot(sb, tag, rebuild=True)
            dr_snapshot.dump_snapshot(sb, s3, BUCKET, tag, log=quiet)
            print(f"{tag}: index schema and snapshot built")
    for tag in tags:
        download_and_verify(bundles[tag], out / 'trees')
    print(f"rehearsal passed: {len(tags)} releases downloaded and verified ({out / 'trees'})")


def serve(args) -> None:
    stack = stack_mod.discover()
    _, s3 = clients(stack)
    print(f"serving the local bucket's public pool on http://127.0.0.1:{args.serve_port} (ctrl-c to stop)")
    bucket_server(s3, args.serve_port).serve_forever()


def web_env(args) -> None:
    """Write what `npm run dev` needs to browse the rehearsed stack, as a file to `source`, outside the repository."""
    path = stack_mod.outside_repo(args.write_env)
    stack = stack_mod.discover()
    values = {
        'NEXT_PUBLIC_SUPABASE_URL': stack.api_url, 'NEXT_PUBLIC_SUPABASE_ANON_KEY': stack.anon_key,
        'SUPABASE_SERVICE_ROLE_KEY': stack.service_role_key, 'SUPABASE_JWT_SECRET': LOCAL_JWT_SECRET,
        'JWT_SECRET': secrets.token_hex(24), 'WORKER_JWT_SECRET': secrets.token_hex(18),
        'NEXT_PUBLIC_APP_URL': 'http://localhost:3000', 'NEXT_PUBLIC_DR_PAGES': 'public', 'OSN_READ_ENABLED': 'true',
    }
    for prefix in ('S3_OSN_', 'S3_'):      # the local object store stands in for OSN
        values |= {f'{prefix}ENDPOINT': stack.s3_url, f'{prefix}REGION': stack.s3_region, f'{prefix}ACCESS_KEY_ID': stack.s3_key_id,
                   f'{prefix}SECRET_ACCESS_KEY': stack.s3_secret, f'{prefix}BUCKET_NAME': BUCKET, f'{prefix}FORCE_PATH_STYLE': 'true'}
    path.write_text('# LOCAL ONLY: the local Supabase stack, for `npm run dev` (scripts/dr_rehearsal). Never commit.\n'
                    + ''.join(f'export {k}="{v}"\n' for k, v in values.items()))
    path.chmod(0o600)
    print(f"wrote {path}; then: (cd web && source {path} && npm run dev)")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = parser.add_subparsers(dest='command', required=True)
    for name, fn in (('run', run), ('serve', serve), ('web-env', web_env)):
        p = sub.add_parser(name)
        p.set_defaults(fn=fn)
        p.add_argument('--serve-port', type=int, default=8792, help='port of the bucket stand-in server (default 8792)')
        if name == 'run':
            p.add_argument('--tags', nargs='+', default=DEFAULT_TAGS, help='releases to rehearse (default: the seed releases)')
            p.add_argument('--out', help='directory for bundles and downloaded trees (default: a new temporary directory)')
        if name == 'web-env':
            p.add_argument('--write-env', required=True, metavar='PATH', help='file to write, outside the repository')
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(line_buffering=True)      # keep our lines in order with the tools we run
    try:
        args.fn(args)
    except StackError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
