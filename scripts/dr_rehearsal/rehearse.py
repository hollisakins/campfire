#!/usr/bin/env python
"""LOCAL ONLY: a byte-backed rehearsal of the seed data releases.

    python scripts/dr_rehearsal/rehearse.py run [--tags TAG ...] [--out DIR] [--serve-port 8792] [--deposit [--lifecycle]]
    python scripts/dr_rehearsal/rehearse.py sandbox [--tags TAG ...] [--stop-after STEP] [--community campfire] [--review]
    python scripts/dr_rehearsal/rehearse.py serve [--serve-port 8792]
    python scripts/dr_rehearsal/rehearse.py web-env --write-env PATH [--serve-port 8792]
    python scripts/dr_rehearsal/rehearse.py sidecars

After `supabase db reset` the seed holds published releases as rows only. `run`
puts a small synthetic file behind every member (synth.py), then takes each
release through the real code in python/campfire: byte pass, export, bundle,
index schema and snapshot (spectroscopy), and finally downloads the files of
each bundle from the addresses of its file list (the local stand-in serves the
public pool with no account) and checks it with scripts/verify_release_tree.py.

With --deposit the releases go out through the real publish sequence
(python/campfire/dr_deposit.py: DOI reserved, bundle built with it, checked,
deposited, activated) against an in-process stand-in for Zenodo
(fake_zenodo.py: no network, no account, test DOIs), each one interrupted
once and resumed. The record is deposited as proposed (no review stop).

With --lifecycle (after --deposit, on the seed releases) what happens to a
release once it is out is rehearsed too: an erratum, a withdrawal that marks
the DOI record and names its replacement, a withdrawn release published
again (the marking taken off), and the retirement of a field's oldest
release, after which the newest one is downloaded and verified again: the
files they share are still there. The database is left in that state, to
look at on the dev server.

`sandbox` is the one command here that leaves this machine: after a `run`, it
publishes the named releases of the LOCAL database through the same sequence
against sandbox.zenodo.org (never the real site), with the token in
CAMPFIRE_ZENODO_TOKEN. It makes real records in that sandbox account: the
umbrella record once, and one record per release (a field's later release as
a new version of its series). They carry test DOIs and a rehearsal notice.
With --review each publication stops at the review of its record (written to
./<tag>-zenodo/, as `campfire dr publish` does); run again to deposit it.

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
        page = (sb.table('dr_manifest').select('storage_key,product_type,spectrum_name,component,content_hash')
                .eq('tag', tag).gt('storage_key', after).order('storage_key').limit(1000).execute().data)
        out += page
        if len(page) < 1000:
            return out
        after = page[-1]['storage_key']


def fill(stack, sb, s3, tags, frozen: dict[str, str] | None = None) -> int:
    """A synthetic file behind every member, and the ledgers told its hash and
    size. *frozen* remembers the hash each key was frozen with by the releases
    filled before: a release that froze other bytes under the same key (the
    seed's re-reduced mosaic) gets another file, so the releases still differ
    where the seed says they do. Fill a release, then run its byte pass,
    before filling the next: the bucket holds one live file per key."""
    frozen = {} if frozen is None else frozen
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
            was = frozen.setdefault(key, m.get('content_hash') or '')
            stored, logical = synth.member_bytes(key, product, '' if was == (m.get('content_hash') or '') else str(m['content_hash']))
            frozen[key] = m.get('content_hash') or ''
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
                    where = f"spectrum_name = {quote(m['spectrum_name'])}" + (f" AND tag = {quote(tag)}" if table == 'dr_spectra' else '')
                    sql.append(f"UPDATE {table} SET file_hash = {quote(content)}, science_hash = {quote(science)}, "
                               f"file_size = {len(logical)} WHERE {where};")
            count += 1
    sql += [*(f'ALTER TABLE {t} ENABLE TRIGGER USER;' for t in TABLES_REWRITTEN), 'COMMIT;']
    psql(stack, sql='\n'.join(sql))
    return count


def fill_pz(sb, s3) -> int:
    import synth
    objects = {o['object_id']: o for o in (sb.table('objects').select('object_id,object_name,field').execute().data or [])}
    count = 0
    for m in sb.table('catalog_matches').select('match_id,object_id,photo_z,catalog_name').eq('has_pz', True).execute().data or []:
        o = objects.get(m['object_id'])
        if o:
            s3.put_object(Bucket=BUCKET, Key=f"data/photometry/{o['field']}/{o['object_name']}_pz.json",
                          Body=synth.pz_file(m['match_id'], m.get('photo_z'), m.get('catalog_name')), ContentType='application/json')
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


def fetch_files(tree: Path) -> int:
    """Every file of the bundle's file list, from its address, at its path
    beside the bundle's own files (verify_release_tree.py checks them)."""
    import csv
    import urllib.request
    lines = [line for line in (tree / 'tables' / 'files.ecsv').read_text().splitlines() if line and not line.startswith('#')]
    count = 0
    for r in csv.DictReader(lines):
        if not r['url']:
            continue
        target = tree / r['path']
        target.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(r['url']) as answer:
            target.write_bytes(answer.read())
        count += 1
    return count


def download_and_verify(bundle: Path, out: Path) -> None:
    with tarfile.open(bundle) as tar:
        tar.extractall(out, filter='data')
    tree = out / bundle.name[:-len('.tar.gz')]
    print(f"{tree.name}: bundle, {check_sums(tree)} files checked against SHA256SUMS")
    fetch_files(tree)
    subprocess.run([sys.executable, str(REPO / 'scripts' / 'verify_release_tree.py'), str(tree), '--complete'], check=True)


def run(args) -> None:
    # said before anything is touched
    if args.lifecycle and not (args.deposit and set(LIFECYCLE_TAGS.values()) <= set(args.tags)):
        raise SystemExit('--lifecycle needs --deposit and the seed releases ' + ', '.join(sorted(LIFECYCLE_TAGS.values())))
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
    known = {r['tag']: r for r in sb.table('dr_releases').select('tag,scope,state').in_('tag', tags).execute().data or []}
    if set(known) != set(tags):
        raise SystemExit(f"not in the database: {', '.join(sorted(set(tags) - set(known)))} (run `supabase db reset` first)")
    spent = sorted(t for t, r in known.items() if r.get('state') in ('retired', 'withdrawn'))
    if spent:      # an earlier --lifecycle run: a retired release's files are gone, and the states are not the seed's
        raise SystemExit(f"{', '.join(spent)}: retired or withdrawn by an earlier run; run `supabase db reset` first")
    quiet = lambda *_: None  # noqa: E731

    print(f"rehearsing {', '.join(tags)} on {stack!r}; output in {out}")
    if not start_server(s3, args.serve_port):
        print(f"port {args.serve_port} is in use: assuming `rehearse.py serve` is running there")
    psql(stack, '-v', f'tiles={base}', '-f', str(HERE / 'fixtures.sql'))
    filled, frozen = 0, {}
    for tag in tags:      # one release at a time: fill its files, then copy them, before the next changes a live file
        filled += fill(stack, sb, s3, [tag], frozen)
        set_state(stack, [tag], 'exported')
        run_byte_pass(sb, s3, BUCKET, tag, workers=8, log=quiet)
        print(format_summary(fetch_summary(sb, tag)))
    print(f"filled {filled} members with synthetic files")
    for tag in tags:
        run_export(sb, s3, BUCKET, tag, log=quiet)
    bundles = {}
    for tag in tags:
        bundles[tag] = out / 'bundles' / (bundle_name(tag) + '.tar.gz')
        bundles[tag].parent.mkdir(exist_ok=True)

    def index_and_snapshot(tag):
        if known[tag]['scope'] == 'nirspec':      # a spectroscopy release has a schema of its own and a snapshot
            build_index(sb, s3, BUCKET, tag, rebuild=True, log=quiet)
            dr_snapshot.build_snapshot(sb, tag, rebuild=True)
            dr_snapshot.dump_snapshot(sb, s3, BUCKET, tag, log=quiet)
            print(f"{tag}: index schema and snapshot built")

    if args.deposit:
        print(f"P(z) files: {fill_pz(sb, s3)}")

        def then(zenodo, fake):      # while the in-process Zenodo is still up
            for tag in tags:
                download_and_verify(bundles[tag], out / 'trees')
            if args.lifecycle:
                after_publication(sb, s3, zenodo, fake, bundles, out)
        publish_through_the_sequence(stack, sb, s3, tags, bundles, index_and_snapshot, then=then)
        print(f"rehearsal passed: {len(tags)} releases downloaded and verified ({out / 'trees'})"
              + ('; errata, withdrawal, publication again and retirement rehearsed' if args.lifecycle else ''))
        return
    else:
        set_state(stack, tags, 'published')
        print(f"P(z) files: {fill_pz(sb, s3)}")
        for tag in tags:
            build_bundle(sb, s3, BUCKET, tag, out_path=bundles[tag], log=quiet)
        for tag in tags:
            index_and_snapshot(tag)
    for tag in tags:
        download_and_verify(bundles[tag], out / 'trees')
    print(f"rehearsal passed: {len(tags)} releases downloaded and verified ({out / 'trees'})")


FAKE_DOI = '10.5072/fake/%'      # the in-process stand-in's DOIs (fake_zenodo.py)


def before_publication_sql(listed: str, *, keep_sandbox_records: bool = False) -> str:
    """SQL that puts the releases back as they stand before publication:
    ready, no date, no DOI, no publish record. The records of the in-process
    stand-in always go (their series too). A release with a draft or a record
    on the real sandbox is left alone when *keep_sandbox_records*: its
    publication goes on, or is already done."""
    kept = (" AND tag NOT IN (SELECT tag FROM dr_deposits WHERE doi IS NOT NULL "
            f"AND doi NOT LIKE '{FAKE_DOI}')") if keep_sandbox_records else ''
    return (f"UPDATE dr_releases SET state = 'ready', published_at = NULL, published_by = NULL, doi = NULL, "
            f"doi_rehearsal = false, concept_doi = NULL WHERE tag IN ({listed}){kept};\n"
            f"DELETE FROM dr_deposits WHERE tag IN ({listed}){kept};\n"
            f"DELETE FROM dr_deposit_series WHERE COALESCE(latest_doi, concept_doi, '') LIKE '{FAKE_DOI}' "
            f"OR (latest_doi IS NULL AND concept_doi IS NULL);\n")


def give_pages(sb, tags) -> None:
    """A release is published only with its page written (no text, or a TODO
    line, is refused): a release without one gets its draft, as `dr release`
    writes it, with each TODO line written. One already out is left alone."""
    from campfire import dr
    from campfire.dr_draft import draft_page
    from campfire.dr_page import has_placeholder
    for tag in tags:
        release = dr.fetch_release(sb, tag)
        if release.get('state') in ('published', 'retired', 'withdrawn') or (
                (release.get('page_md') or '').strip() and not has_placeholder(release['page_md'])):
            continue
        text = '\n'.join('A rehearsal of the release, written here.' if has_placeholder(line) else line
                         for line in draft_page(sb, release, what_changed=release.get('notes')).splitlines())
        sb.rpc('dr_page_set', {'p_tag': tag, 'p_markdown': text + '\n', 'p_assets': []}).execute()


def sandbox(args) -> None:
    """Publish releases of the local database on sandbox.zenodo.org."""
    stack = stack_mod.discover()
    stack_mod.find_psql()
    out = Path(tempfile.mkdtemp(prefix='dr-rehearsal-sandbox-'))
    base = f'http://127.0.0.1:{args.serve_port}'
    os.environ['CAMPFIRE_ROOT'] = str(out / 'campfire-root')
    os.environ['CAMPFIRE_DR_DOWNLOAD_BASE'] = base
    # the sandbox itself; a stand-in on this machine (fake_zenodo.py serving) is allowed for trying the command out
    test_api = os.environ.get('CAMPFIRE_ZENODO_API', '')
    if test_api and not test_api.startswith(('http://127.0.0.1:', 'http://localhost:')):
        raise SystemExit('error: CAMPFIRE_ZENODO_API may only name a stand-in on this machine; unset it for the sandbox')
    (out / 'campfire-root').mkdir(exist_ok=True)

    from campfire import dr_deposit, dr_snapshot
    from campfire.dr_index import build_index
    from campfire.zenodo import Zenodo, ZenodoConfigError, ZenodoError

    try:
        zenodo = Zenodo.from_env(sandbox=True)      # the sandbox, whatever the environment says
    except ZenodoConfigError as e:
        raise SystemExit(f"error: {e}")
    sb, s3 = clients(stack)
    tags = args.tags
    known = {r['tag']: r for r in sb.table('dr_releases').select('tag,scope,state').in_('tag', tags).execute().data or []}
    if set(known) != set(tags):
        raise SystemExit(f"not in the database: {', '.join(sorted(set(tags) - set(known)))} (`rehearse.py run` first)")
    if not start_server(s3, args.serve_port):
        print(f"port {args.serve_port} is in use: assuming `rehearse.py serve` is running there")
    listed = ', '.join(quote(t) for t in tags)
    psql(stack, sql='ALTER TABLE dr_releases DISABLE TRIGGER USER;\n'
                    + before_publication_sql(listed, keep_sandbox_records=True)
                    + 'ALTER TABLE dr_releases ENABLE TRIGGER USER;\n')
    give_pages(sb, tags)
    quiet = lambda *_: None  # noqa: E731

    def index_and_snapshot(tag):
        if known[tag]['scope'] == 'nirspec':
            build_index(sb, s3, BUCKET, tag, rebuild=True, log=quiet)
            dr_snapshot.build_snapshot(sb, tag, rebuild=True)

    where = f"the stand-in at {test_api}" if test_api else 'sandbox.zenodo.org'
    print(f"publishing {', '.join(tags)} of {stack!r} on {where} (a rehearsal; community {args.community})")
    try:
        umbrella = dr_deposit.create_umbrella(sb, zenodo, community=args.community, log=print)
        print(f"umbrella record: {umbrella['concept_doi']}")
        for tag in tags:
            state = sb.table('dr_releases').select('state,doi').eq('tag', tag).limit(1).execute().data[0]
            if state['state'] == 'published':
                print(f"{tag}: already published on the sandbox as {state['doi']}")
                continue
            res = dr_deposit.run_publish(sb, s3, BUCKET, tag, zenodo=zenodo, community=args.community, log=print,
                                         after_build=lambda tag=tag: index_and_snapshot(tag), stop_after=args.stop_after,
                                         review=args.review, review_dir=Path(f"{tag}-zenodo").resolve())
            d = res['deposit']
            if res.get('stopped') == 'review':
                # a later release of the same collection waits for this one's record
                print(f"{tag}: the record to review is in {res['review_dir']}/ (open preview.html); run again to deposit it")
                break
            if args.stop_after:
                # a later release of the same collection waits for this one's record (one deposit per series at a time)
                print(f"{tag}: stopped after {args.stop_after} (DOI {d.get('doi')}); run again to go on")
                break
            print(f"{tag}: published with {d['doi']} (rehearsal); all versions {d.get('concept_doi')}; {d.get('record_url')}")
    except (dr_deposit.DepositError, ZenodoError) as e:
        raise SystemExit(f"stopped: {e}\nRunning the same command again goes on from the first step that is not done.")
    except Exception as e:  # noqa: BLE001 - a refusal of the database, a dropped connection: said in one line
        raise SystemExit(f"stopped: {getattr(e, 'message', None) or e}\n"
                         f"Running the same command again goes on from the first step that is not done.")


def publish_through_the_sequence(stack, sb, s3, tags, bundles, index_and_snapshot, then=None) -> None:
    """Publish each release through the real sequence (dr_deposit.run_publish)
    against the in-process Zenodo: the umbrella record first, then every
    release, its publication lost once (the record is published, the answer
    never arrives) and resumed. Checks what the sequence promises: one record
    and one DOI per release, the releases of a field as versions of one
    series, and the archive in each record the very bundle the release
    serves."""
    import hashlib as _hashlib

    from campfire import dr_deposit
    from campfire.zenodo import Zenodo
    from fake_zenodo import FakeZenodo

    listed = ', '.join(quote(t) for t in tags)
    # as they stand before publication: ready, no date, no DOI, no publish record of an earlier run
    psql(stack, sql='ALTER TABLE dr_releases DISABLE TRIGGER USER;\n'
                    + before_publication_sql(listed) +
                    'ALTER TABLE dr_releases ENABLE TRIGGER USER;\n')
    give_pages(sb, tags)
    quiet = lambda *_: None  # noqa: E731
    with FakeZenodo() as fake:
        zenodo = Zenodo('local-rehearsal-not-a-token', sandbox=True, api=fake.api)
        umbrella = dr_deposit.create_umbrella(sb, zenodo)
        print(f"umbrella record: {umbrella['concept_doi']} (in-process Zenodo, a rehearsal DOI)")
        for tag in tags:
            fake.fail('POST', r'/actions/publish$', mode='lost')
            try:
                dr_deposit.run_publish(sb, s3, BUCKET, tag, zenodo=zenodo, log=quiet, review=False,
                                       after_build=lambda tag=tag: index_and_snapshot(tag))
                raise SystemExit(f"{tag}: the injected interruption did not interrupt the publication")
            except SystemExit:
                raise
            except Exception as e:  # noqa: BLE001 - the interruption
                state = sb.table('dr_releases').select('state').eq('tag', tag).limit(1).execute().data[0]['state']
                if state != 'ready':
                    raise SystemExit(f"{tag}: interrupted, yet {state}") from e
                print(f"{tag}: publication interrupted ({type(e).__name__}); not published; resuming")
            out = dr_deposit.run_publish(sb, s3, BUCKET, tag, zenodo=zenodo, log=quiet, review=False,
                                         after_build=lambda tag=tag: index_and_snapshot(tag))
            row, d = out['release'], out['deposit']
            records = [r for r in fake.published() if f'campfire-{tag}.tar.gz' in r['files']]
            bundle = (sb.table('dr_releases').select('bundle').eq('tag', tag).limit(1).execute().data[0]['bundle'])
            served = s3.get_object(Bucket=BUCKET, Key=bundle['storage_key'])['Body'].read()
            if (len(records) != 1 or row.get('state') != 'published' or row.get('doi') != records[0]['doi']
                    or not row.get('doi_rehearsal') or records[0]['files'][f'campfire-{tag}.tar.gz'] != served
                    or 'sha256:' + _hashlib.sha256(served).hexdigest() != d['bundle_sha256']
                    or str(row.get('published_at'))[:19] != str(d['planned_published_at'])[:19]):
                raise SystemExit(f"{tag}: the publication did not end as one record holding the served bundle")
            bundles[tag].write_bytes(served)
            print(f"{tag}: published with {row['doi']} (rehearsal), version of {d['concept_doi']}; "
                  f"deposited bundle = served bundle ({len(served):,} bytes)")
        drafts = fake.drafts()
        series = {}
        for r in fake.published():
            series.setdefault(r['conceptrecid'], []).append(r['id'])
        if drafts or len(fake.published()) != len(tags) + 1:
            raise SystemExit(f"expected {len(tags) + 1} records and no draft: {len(fake.published())} records, {len(drafts)} drafts")
        if fake.count('POST', r'/actions/publish$') != len(tags) + 1:
            raise SystemExit('a publication was sent to Zenodo more than once')
        print(f"in-process Zenodo: {len(fake.published())} records in {len(series)} series, no draft left; "
              f"each publication was sent once")
        if then is not None:
            then(zenodo, fake)


#: The seed releases the lifecycle rehearsal acts on.
# The field's middle release holds files neither of the others does (the newest re-reduced one
# filter), so its retirement deletes something; the oldest is the one withdrawn.
LIFECYCLE_TAGS = {'retired': 'a2744-v0.2', 'withdrawn': 'a2744-v0.1', 'latest': 'a2744-v0.3', 'again': 'DR-seed'}


def after_publication(sb, s3, zenodo, fake, bundles, out: Path) -> None:
    """What happens to a release once it is out, through the real code: an
    erratum; a withdrawal (the DOI record marked, the replacement named, the
    row hidden behind its notice); a withdrawn release published again (the
    marking off); and the retirement of a field's oldest release, after
    which its newest is downloaded and verified again."""
    from campfire import dr, dr_deposit
    from campfire.archive import collect

    t = LIFECYCLE_TAGS
    quiet = lambda *_: None  # noqa: E731

    def state(tag):
        return sb.table('dr_releases').select('state').eq('tag', tag).limit(1).execute().data[0]['state']

    def record(tag):
        return next(r for r in fake.published() if f'campfire-{tag}.tar.gz' in r['files'])

    # 1. an erratum on the newest release of the field
    dr.add_erratum(sb, t['latest'], 'Rehearsal: the F200W weight map of one tile is too high by a constant factor.')
    if not sb.table('dr_errata').select('id').eq('tag', t['latest']).execute().data:
        raise SystemExit(f"{t['latest']}: the erratum was not recorded")
    print(f"{t['latest']}: an erratum is recorded")

    # 2. a withdrawal: the row is hidden, the notice answers, the DOI record is marked and names the replacement
    reason = 'Rehearsal: the astrometric solution was tied to the wrong reference catalog.'
    dr.withdraw_release(sb, t['withdrawn'], reason, affects='Every mosaic.', replaced_by=t['latest'])
    if not dr_deposit.mark_withdrawal(sb, zenodo, t['withdrawn'], log=quiet).get('marked'):
        raise SystemExit(f"{t['withdrawn']}: its DOI record was not marked withdrawn")
    notice = sb.rpc('dr_release_notice', {'p_tag': t['withdrawn']}).execute().data or {}
    meta = record(t['withdrawn'])['metadata']
    if (state(t['withdrawn']) != 'withdrawn' or notice.get('withdrawn_reason') != reason
            or notice.get('replaced_by') != t['latest'] or 'counts' in notice or 'errata' in notice
            or '[WITHDRAWN] ' not in meta['title'] or 'wrong reference catalog' not in meta['description']
            or f"/releases/{t['latest']}" not in meta['description']):
        raise SystemExit(f"{t['withdrawn']}: the withdrawal is not stated as expected (notice {notice}; title {meta['title']!r})")
    if sb.rpc('dr_release_notice', {'p_tag': t['latest']}).execute().data:
        raise SystemExit(f"{t['latest']}: a notice answers for a release that is not withdrawn")
    print(f"{t['withdrawn']}: withdrawn; its page is the notice, its DOI record says so and names {t['latest']}")

    # 3. a withdrawn release published again: the same DOI and date, and the marking comes off
    before = sb.table('dr_releases').select('doi,published_at').eq('tag', t['again']).limit(1).execute().data[0]
    dr.withdraw_release(sb, t['again'], 'Rehearsal: withdrawn by mistake.')
    dr_deposit.mark_withdrawal(sb, zenodo, t['again'], log=quiet)
    if '[WITHDRAWN] ' not in record(t['again'])['metadata']['title']:
        raise SystemExit(f"{t['again']}: its DOI record was not marked withdrawn")
    dr.publish_release(sb, t['again'])
    if not dr_deposit.mark_withdrawal(sb, zenodo, t['again'], log=quiet).get('unmarked'):
        raise SystemExit(f"{t['again']}: the marking was not taken off its DOI record")
    after = sb.table('dr_releases').select('state,doi,published_at,withdrawn_reason').eq('tag', t['again']).limit(1).execute().data[0]
    if (after['state'] != 'published' or after['doi'] != before['doi'] or after['published_at'] != before['published_at']
            or after['withdrawn_reason'] or 'WITHDRAWN' in record(t['again'])['metadata']['title']
            or 'withdrawn' in record(t['again'])['metadata']['description'].lower().split('rehearsal')[0]):
        raise SystemExit(f"{t['again']}: published again, but not as it was ({after})")
    print(f"{t['again']}: withdrawn, then published again with the same DOI and date; its record is unmarked")

    # 4. retire the field's oldest release: only files no other release holds go, and the newest still verifies
    unmet = dr.retire_guideline_unmet(dr.retire_facts(sb, t['retired']))
    print(f"{t['retired']}: {unmet or 'meets the retirement guideline'}")
    dr.retire_release(sb, t['retired'])
    plan = dr.retire_archive_plan(sb, t['retired'])
    totals = collect(sb, s3, BUCKET, plan, log=quiet) if plan else {}
    if state(t['retired']) != 'retired' or dr.retire_archive_plan(sb, t['retired']):
        raise SystemExit(f"{t['retired']}: not retired, or files are still planned for deletion")
    if not int(totals.get('collected') or 0):
        raise SystemExit(f"{t['retired']}: its retirement deleted nothing (the fixture should hold files only it has)")
    print(f"{t['retired']}: retired; {int(totals.get('collected') or 0)} file(s) only it held are deleted")
    download_and_verify(bundles[t['latest']], out / 'trees-after-retirement')
    print(f"{t['latest']}: downloaded and verified again after the retirement of {t['retired']}")
    print('look at it: /releases/' + ', /releases/'.join((t['retired'], t['withdrawn'], t['latest'], t['again'])))


SIDECARS = ('spectrum_json', 'spectrum_1d_json', 'zfit', 'nirspec_lines_json')


def sidecar_keys(fits_path: str, osn_keys: set[str]) -> list[str]:
    """Where the portal reads the four sidecars of a spectrum (web/lib/r2.ts,
    resolveObjectBackends): the canonical key when the registry homes it on
    OSN, otherwise the key derived from the spectrum's own path."""
    from campfire_layout.bijection import KeyScheme, derive_sibling, key_for_parsed, parse_key
    out = []
    for product in SIDECARS:
        key = derive_sibling(fits_path, product)
        canonical = key_for_parsed(parse_key(key), scheme=KeyScheme.CANONICAL)
        out.append(canonical if canonical in osn_keys else key)
    return out


def sidecars(args) -> None:
    """Synthetic sidecars (spectrum, 1-D spectrum, redshift fit, line fit) for
    every live seed spectrum, and the P(z) files of the photometry matches
    that have one, in the local bucket, so the live portal's plots draw.
    Bytes only: no database row is written."""
    import synth
    stack = stack_mod.discover()
    sb, s3 = clients(stack)
    try:
        s3.head_bucket(Bucket=BUCKET)
    except Exception:  # noqa: BLE001
        s3.create_bucket(Bucket=BUCKET)
    osn = {r['storage_key'] for r in sb.table('storage_objects').select('storage_key')
           .eq('backend', 'osn').eq('root', 'live').like('storage_key', '%/nirspec/%').execute().data or []}
    paths = [r['fits_path'] for r in sb.table('spectra').select('fits_path').not_.is_('fits_path', 'null')
             .order('spectrum_id').execute().data or []]
    count = 0
    for path in paths:
        for key in sidecar_keys(path, osn):
            s3.put_object(Bucket=BUCKET, Key=key, Body=synth.spectrum_sidecar(key), ContentType='application/json')
            count += 1
    print(f"wrote {count} sidecar files for {len(paths)} spectra into the local bucket '{BUCKET}'")
    print(f"P(z) files: {fill_pz(sb, s3)}")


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
    for name, fn in (('run', run), ('sandbox', sandbox), ('serve', serve), ('web-env', web_env), ('sidecars', sidecars)):
        p = sub.add_parser(name)
        p.set_defaults(fn=fn)
        p.add_argument('--serve-port', type=int, default=8792, help='port of the bucket stand-in server (default 8792)')
        if name == 'run':
            p.add_argument('--tags', nargs='+', default=DEFAULT_TAGS, help='releases to rehearse (default: the seed releases)')
            p.add_argument('--out', help='directory for bundles and downloaded trees (default: a new temporary directory)')
            p.add_argument('--deposit', action='store_true',
                           help='publish through the DOI sequence against an in-process stand-in for Zenodo '
                                '(test DOIs, no network), each publication interrupted once and resumed')
            p.add_argument('--lifecycle', action='store_true',
                           help='with --deposit: then an erratum, a withdrawal, a publication again and a retirement')
        if name == 'sandbox':
            p.add_argument('--tags', nargs='+', default=['a2744-v0.1', 'a2744-v0.2'],
                           help='releases to publish on the sandbox, in order (default: two releases of one field)')
            p.add_argument('--community', default='campfire', help='Zenodo community of the records (default: campfire)')
            p.add_argument('--stop-after', choices=['reserve', 'build', 'check', 'review', 'deposit'],
                           help='stop each publication after this step (run again to go on)')
            p.add_argument('--review', action='store_true',
                           help='stop at the review of each record, as `campfire dr publish` does '
                                '(default: deposit the proposed record)')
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
