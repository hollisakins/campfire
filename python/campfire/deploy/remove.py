"""
Remove (un-deploy) an observation's data from Supabase + R2.

Preserves the ``observations`` row and ``deployments`` history rows.
Wipes ``targets``, ``spectra`` and ``shutters`` for the observation, the matching R2 prefixes (``spectra/<obs>/``, ``rgb/<obs>/``,
``sed/<obs>/``), and every live object the storage registry holds for the
observation (the OSN data products under ``data/products/nirspec/<obs>/``:
finals, JSON, zfit, intermediates, rate files) together with its registry
row. Then reconciles the ``objects`` table for the affected field
(preserving inspection state via id-reuse) and refreshes materialized views.

Registered objects go bytes first, then rows, one DeleteObjects batch at a
time: a removal stopped part-way leaves rows naming keys that may already be
gone, and the next run deletes them again (a missing key is a success) and
drops the rows. Archive rows (``root = 'archive'``) are never touched; a
data release that still needs the live bytes refuses the removal up front.

Refuses to run if any spectrum of the observation was inspected (it is in its
object's ``reviewed_spectrum_ids``, the set stamped at the object's last
inspection, or it carries ``dq_flags``, or its object was inspected where that
set cannot speak for it: the set holds published spectra only, so a draft
that existed at the inspection counts, and an inspected object with no set
counts whole) unless ``force=True``.

Comments and ``flag_audit_log`` rows attached to affected targets are
removed via the existing ``ON DELETE CASCADE`` foreign-key constraints.
"""

import time
from datetime import datetime, timezone

from supabase import Client

from campfire_layout import Scope, key_prefix
from campfire.deploy.supabase import (
    DeployScopeBusy,
    DeployScopeUnavailable,
    ScopeLease,
    heartbeat_deploy_scope,
    deploy_event_metadata,
    get_supabase_client,
    get_user_id_from_token,
    log_deploy_event,
    refresh_filter_options,
    refresh_programs_overview,
    refresh_observations_overview,
)


BATCH_SIZE = 500
PAGE_SIZE = 1000
#: DeleteObjects takes at most 1000 keys per request.
DELETE_BATCH = 1000

# (display label, product_type) — the per-observation key prefixes hard-delete
# removes. The label keeps the report readable; the product_type drives the key.
R2_REMOVE_PRODUCTS = (('spectra', 'nirspec_spec'), ('rgb', 'rgb'), ('sed', 'sed'))

# ---------------------------------------------------------------------------
# Query helpers
# ---------------------------------------------------------------------------

def _fetch_observation(sb: Client, obs_name: str) -> dict | None:
    resp = (sb.table('observations')
            .select('observation, field, program_slug, latest_deployment_id')
            .eq('observation', obs_name)
            .execute())
    return resp.data[0] if resp.data else None


def _fetch_targets(sb: Client, obs_name: str) -> list[dict]:
    """All targets for the observation: ``target_id`` (key) and ``target_name``."""
    targets: list[dict] = []
    offset = 0
    while True:
        resp = (sb.table('targets')
                .select('target_id, target_name')
                .eq('observation', obs_name)
                .range(offset, offset + PAGE_SIZE - 1)
                .execute())
        if not resp.data:
            break
        targets.extend(resp.data)
        if len(resp.data) < PAGE_SIZE:
            break
        offset += PAGE_SIZE
    return targets


def _count_spectra(sb: Client, target_names: list[str]) -> int:
    if not target_names:
        return 0
    total = 0
    for i in range(0, len(target_names), BATCH_SIZE):
        batch = target_names[i:i + BATCH_SIZE]
        resp = (sb.table('spectra')
                .select('spectrum_id', count='exact')
                .in_('target_name', batch)
                .execute())
        total += resp.count or 0
    return total


def _count_shutters(sb: Client, obs_name: str) -> int:
    resp = (sb.table('shutters')
            .select('shutter_id', count='exact')
            .eq('observation', obs_name)
            .execute())
    return resp.count or 0


def _fetch_live_objects(sb: Client, obs_name: str) -> list[dict]:
    """The observation's live registry rows (key, backend, bucket), by id."""
    rows: list[dict] = []
    offset = 0
    while True:
        resp = (sb.table('storage_objects')
                .select('id, storage_key, backend, bucket')
                .eq('observation', obs_name)
                .eq('root', 'live')
                .order('id')
                .range(offset, offset + PAGE_SIZE - 1)
                .execute())
        rows.extend(resp.data or [])
        if not resp.data or len(resp.data) < PAGE_SIZE:
            break
        offset += PAGE_SIZE
    return rows


def _fetch_inspected(sb: Client, obs_name: str) -> list[dict]:
    """The observation's inspected spectra: ``[{spectrum_name, why}]``. A spectrum is
    inspected when its object's last inspection covered it
    (objects.reviewed_spectrum_ids) or it carries DQ flags. The stamp
    (``stamp_reviewed_spectra``) holds published spectra only, so a spectrum
    of an inspected object (``last_inspected_at`` set) also counts when it is
    not published and its row existed at that inspection, or when the object
    has no stamp at all (inspected before stamps were kept, never seeded).
    "Existed at" compares ``spectra.created_at`` (timestamp without time
    zone, ``now()`` on a UTC server: read as UTC) with
    ``objects.last_inspected_at`` (timestamptz), as ``seed_reviewed_spectra``
    does; a spectrum without ``created_at`` counts."""
    def paged(table: str, columns: str, key: str) -> list[dict]:
        # every row, not PostgREST's first max-rows: a spectrum past the cut would
        # go unreported and the removal would proceed
        rows: list[dict] = []
        offset = 0
        while True:
            data = (sb.table(table).select(columns).eq('observation', obs_name)
                    .order(key).range(offset, offset + PAGE_SIZE - 1).execute().data) or []
            rows.extend(data)
            if len(data) < PAGE_SIZE:
                return rows
            offset += PAGE_SIZE

    targets = paged('targets', 'target_id, target_name, object_id', 'target_id')
    object_of = {t['target_name']: t['object_id'] for t in targets}
    spectra = paged('spectra', 'spectrum_id, spectrum_name, target_name, dq_flags, deploy_status, created_at',
                    'spectrum_id')
    object_ids = sorted({o for o in object_of.values() if o is not None})
    reviewed: dict[int, set[int]] = {}
    inspected_at: dict[int, datetime] = {}     # objects with a last inspection
    unstamped: set[int] = set()                # ... and no reviewed set
    for i in range(0, len(object_ids), BATCH_SIZE):
        for o in (sb.table('objects').select('object_id, reviewed_spectrum_ids, last_inspected_at')
                  .in_('object_id', object_ids[i:i + BATCH_SIZE]).execute().data) or []:
            reviewed[o['object_id']] = set(o.get('reviewed_spectrum_ids') or [])
            at = _utc(o.get('last_inspected_at'))
            if at is not None:
                inspected_at[o['object_id']] = at
                if o.get('reviewed_spectrum_ids') is None:
                    unstamped.add(o['object_id'])
    out = []
    for s in spectra:
        oid = object_of.get(s['target_name'])
        at = inspected_at.get(oid)
        created = _utc(s.get('created_at'))
        if s['spectrum_id'] in reviewed.get(oid, set()):
            out.append({'spectrum_name': s['spectrum_name'], 'why': 'reviewed at the last inspection'})
        elif s.get('dq_flags'):
            out.append({'spectrum_name': s['spectrum_name'], 'why': f"dq_flags=0x{s['dq_flags']:x}"})
        elif at is not None and oid in unstamped:
            out.append({'spectrum_name': s['spectrum_name'],
                        'why': 'its object was inspected (no record of the spectra it covered)'})
        elif (at is not None and s.get('deploy_status') != 'published'
              and (created is None or created <= at)):
            out.append({'spectrum_name': s['spectrum_name'], 'why': 'its object was inspected (unpublished spectrum)'})
    return out


def _utc(value) -> 'datetime | None':
    """A PostgREST timestamp as an aware UTC datetime; one without an offset
    (a ``timestamp without time zone`` column written on a UTC server) is read as UTC."""
    if not value:
        return None
    t = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    return t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)


def _count_live_objects(sb: Client, obs_name: str) -> int:
    resp = (sb.table('storage_objects')
            .select('id', count='exact')
            .eq('observation', obs_name)
            .eq('root', 'live')
            .execute())
    return resp.count or 0


class RemovalStorageError(RuntimeError):
    """The bucket refused to delete some registered objects; their rows stay."""


def _delete_live_objects(sb: Client, config: dict, obs_name: str,
                         check=lambda step: None) -> int:
    """Delete the observation's registered live objects, then their rows.

    Per DeleteObjects batch (at most 1000 keys): the lease check, the bytes,
    then ``remove_observation_storage_rows`` for exactly those keys. Rows are
    dropped only for keys the bucket did not refuse. Returns how many rows
    were removed.
    """
    try:
        return delete_registered_objects(sb, config, obs_name, _fetch_live_objects(sb, obs_name),
                                         check=check)
    except RemovalStorageError as e:
        raise RemovalStorageError(
            f"{e}. Re-run `campfire deploy remove --obs {obs_name}` to finish") from e


def storage_purpose(row: dict) -> str:
    """The configured storage (``backend.PURPOSE_SECTIONS``) a registry row's
    bytes live in, from its backend and logical bucket ('data' | 'tiles')."""
    return 'osn' if row['backend'] == 'osn' else ('tiles' if row['bucket'] == 'tiles' else 'data')


def delete_registered_objects(sb: Client, config: dict, obs_name: str, rows: list[dict],
                              check=lambda step: None) -> int:
    """Delete these live registry rows of *obs_name*: bytes, then rows, per batch.

    *rows* carry ``storage_key``, ``backend`` and ``bucket``. Shared by
    ``deploy remove`` (every live row of the observation) and the deploy's
    prune of targets a re-reduction no longer has (``deploy/prune.py``).

    Needs this machine's own write keys (there is no presigned delete): raises
    ``ValueError`` before deleting anything when they are not configured.
    """
    from campfire.deploy.backend import make_client_for, resolve_backend

    groups: dict[str, list[str]] = {}
    for r in rows:
        groups.setdefault(storage_purpose(r), []).append(r['storage_key'])
    # every purpose's client first: a missing key stops before the first delete
    clients = {purpose: make_client_for(config, purpose) for purpose in groups}
    removed = 0
    for purpose, keys in groups.items():
        client = clients[purpose]
        bucket = resolve_backend(config, purpose).bucket
        for n, i in enumerate(range(0, len(keys), DELETE_BATCH), start=1):
            batch = keys[i:i + DELETE_BATCH]
            check(f'files {bucket} batch {n}')
            resp = client.delete_objects(
                Bucket=bucket, Delete={'Objects': [{'Key': k} for k in batch], 'Quiet': True})
            errors = (resp or {}).get('Errors') or []
            if errors:
                first = errors[0]
                raise RemovalStorageError(
                    f"{bucket} refused to delete {len(errors)} object(s) (first: {first.get('Key')}: "
                    f"{first.get('Code')}); their registry rows were kept")
            resp = sb.rpc('remove_observation_storage_rows',
                          {'p_observation': obs_name, 'p_keys': batch}).execute()
            removed += int(resp.data or 0)
    return removed


def _count_comments(sb: Client, target_db_ids: list[int]) -> int:
    if not target_db_ids:
        return 0
    total = 0
    for i in range(0, len(target_db_ids), BATCH_SIZE):
        batch = target_db_ids[i:i + BATCH_SIZE]
        resp = (sb.table('comments')
                .select('id', count='exact')
                .in_('target_id', batch)
                .eq('is_deleted', False)
                .execute())
        total += resp.count or 0
    return total


# ---------------------------------------------------------------------------
# Delete helpers
# ---------------------------------------------------------------------------

def _delete_db_rows(sb: Client, obs_name: str, target_names: list[str], check=lambda step: None) -> None:
    """Delete child rows, then targets; null latest_deployment_id.

    Order matters: spectra have a plain FK (no CASCADE) on targets.target_name,
    shutters have a plain FK on observations.observation. Targets have
    CASCADE from comments.target_id and flag_audit_log.target_id, which
    take care of attached inspection artifacts automatically.

    *check(step)* runs before every request and raises to stop the delete
    (the removal's lease re-check, Codex on #602).
    """
    for i in range(0, len(target_names), BATCH_SIZE):
        batch = target_names[i:i + BATCH_SIZE]
        check(f'spectra batch {i // BATCH_SIZE + 1}')
        sb.table('spectra').delete().in_('target_name', batch).execute()

    check('shutters')
    sb.table('shutters').delete().eq('observation', obs_name).execute()

    for i in range(0, len(target_names), BATCH_SIZE):
        batch = target_names[i:i + BATCH_SIZE]
        check(f'targets batch {i // BATCH_SIZE + 1}')
        sb.table('targets').delete().in_('target_name', batch).execute()

    check('the observation update')
    (sb.table('observations')
     .update({'latest_deployment_id': None})
     .eq('observation', obs_name)
     .execute())


def _delete_r2_prefixes(config: dict, obs_name: str, check=lambda step: None) -> dict[str, int]:
    from campfire.deploy.backend import resolve_backend
    from campfire.deploy.r2 import get_r2_client
    from campfire.deploy.tiles import delete_r2_prefix

    client = get_r2_client(config)
    bucket = resolve_backend(config, 'data').bucket
    scope = Scope(obs=obs_name)
    counts: dict[str, int] = {}
    for label, product_type in R2_REMOVE_PRODUCTS:
        full = f"{key_prefix(product_type, scope)}/"
        # before EVERY delete page, not once per prefix (Codex on #602)
        counts[label] = delete_r2_prefix(client, bucket, full,
                                         before_page=lambda n, p=full: check(f'prefix {p} page {n}'))
    return counts


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def remove_observation(
    obs_name: str,
    config: dict,
    *,
    dry_run: bool = False,
    force: bool = False,
    supabase_only: bool = False,
    auto_approve: bool = False,
    skip_rebuild: bool = False,
) -> None:
    """Un-deploy ``obs_name``. See module docstring for semantics."""
    sb = get_supabase_client(config)

    obs = _fetch_observation(sb, obs_name)
    if obs is None:
        print(f"Observation '{obs_name}' not found. Nothing to do.")
        return

    # Data releases (P4d): a published release keeps its observations live,
    # and an unpublished one needs the live bytes until its byte pass has
    # archived them. The check runs UNDER the observation's deploy lease, held
    # until the deletes are done: begin_deploy_scope refuses while a freeze
    # runs, a live lease makes a freeze and dr_publish refuse, and both sides
    # take the same lock -- so no release can start depending on this
    # observation between the check and the deletes (Codex on #602). Fails
    # closed: without the lease or the check, nothing is deleted. A dry run
    # checks without leasing.
    #
    # An interactive removal previews and confirms BEFORE taking the lease, so
    # an operator sitting at (or abandoning) the prompt holds no lease that
    # would block deploys, freezes and publishes; the checks then run again
    # under the lease and refuse if the observation changed meanwhile (Codex
    # on #602).
    confirmed = None
    confirmed_version = None
    if not dry_run and not auto_approve:
        # the scope version BEFORE the preview: every deploy of the observation
        # that begins after it -- a full deploy, or a standalone json / zfit /
        # lines writer finishing while the prompt is open -- moves it past the
        # one bump our own begin makes (Codex on #602)
        confirmed_version = _read_scope_version(sb, obs_name)
        confirmed = _remove_checked(sb, obs, obs_name, config, dry_run=False, force=force,
                                    supabase_only=supabase_only, auto_approve=False,
                                    skip_rebuild=skip_rebuild, confirm_only=True)
        if confirmed is None:
            return
        obs = _fetch_observation(sb, obs_name)
        if obs is None:
            raise RemovalRefused(f"{obs_name}: the observation disappeared after the confirmation")
    lease = None
    if not dry_run:
        lease = ScopeLease(sb, 'observation', obs_name, actor=get_user_id_from_token(config))
        try:
            lease.begin()
        except DeployScopeUnavailable as e:
            print(f"\n  REFUSED: could not take the deploy lease on {obs_name} ({e}); "
                  f"a removal never runs without it.")
            raise RemovalRefused(f"{obs_name}: the deploy lease could not be taken") from e
        except DeployScopeBusy as e:
            print(f"\n  REFUSED: {e}")
            if e.holder:
                print("  " + e.describe().replace('\n', '\n  '))
            raise RemovalRefused(f"{obs_name}: {e}") from e
        # begin_deploy_scope bumps the version once (the bump is the holder's
        # token): anything more means another deploy began (and possibly
        # finished) while the confirmation waited (Codex on #602)
        if confirmed_version is not None and lease.version_at_start != confirmed_version + 1:
            lease.release()
            print(f"\n  REFUSED: {obs_name} was deployed again while the confirmation waited.")
            raise RemovalRefused(f"{obs_name} was redeployed after the confirmation "
                                 f"(scope version {confirmed_version} at the confirmation, the lease took "
                                 f"{lease.version_at_start}); nothing was deleted, re-run to review it again")
    def still_held() -> bool:
        # Checked right before each destructive step (Codex on #602): a lease
        # stolen or taken over meanwhile means another deploy may be writing
        # this observation, so nothing more is deleted. An unknown answer (the
        # RPC failed) is retried once, then treated as not held -- and said
        # so, rather than blamed on another deploy (Fable review of #602).
        if lease is None:
            return True
        for attempt in range(2):
            ok = heartbeat_deploy_scope(sb, 'observation', obs_name, actor=lease.actor, host=lease.host,
                                        version=lease.version_at_start)
            if ok is not None:
                break
            if attempt == 0:
                time.sleep(2)
        if ok is None:
            still_held.why = 'could not be confirmed (the heartbeat RPC failed twice)'
        return ok is True
    still_held.why = 'was lost (stolen, taken over, or invalidated by a publish)'
    try:
        removed = _remove_checked(sb, obs, obs_name, config, dry_run=dry_run, force=force,
                                  supabase_only=supabase_only, auto_approve=True,
                                  skip_rebuild=skip_rebuild, still_held=still_held,
                                  confirmed=confirmed)
        if lease is not None and removed:
            result = lease.claim()     # the data changed: bump the scope version
            if result.get('conflict'):
                raise RemovalLeaseLost(
                    f"another deploy took the lease on {obs_name} while it was being removed; "
                    f"re-check the observation (its rows or bytes may have been re-deployed)")
            if result.get('error') or not result.get('claimed'):
                # indeterminate (claim_deploy_scope turns RPC errors into a
                # nominal success): the version may not be bumped and the lease
                # may stay live until it goes stale (Codex on #602)
                raise RemovalLeaseLost(
                    f"{obs_name} was removed, but the final lease claim could not be confirmed "
                    f"({result.get('error') or 'not claimed'}); check `campfire dr status` / the deploy "
                    f"lease before deploying it again")
    finally:
        if lease is not None and lease.leased:
            lease.release()


def _read_scope_version(sb, obs_name: str) -> int:
    """The observation's deploy-scope version, strictly: the generic helper
    turns an RPC failure into 0, which would later read as "redeployed while
    the confirmation waited" (Fable review of #602)."""
    try:
        resp = sb.rpc('get_deploy_scope_version', {
            'p_scope_type': 'observation', 'p_scope_key': obs_name}).execute()
    except Exception as e:  # noqa: BLE001
        print(f"\n  REFUSED: could not read the deploy-scope version of {obs_name} "
              f"({getattr(e, 'message', None) or e}).")
        raise RemovalRefused(f"{obs_name}: could not read its deploy-scope version") from e
    return int(resp.data) if resp.data is not None else 0


class RemovalLeaseLost(RuntimeError):
    """The deploy lease of a removal was lost (stolen or taken over) mid-way."""


class RemovalRefused(RuntimeError):
    """A removal refused before deleting anything: a data release needs the
    observation, the release check could not run, or the deploy lease could
    not be taken. The CLI exits non-zero (Codex on #602: automation must not
    read a refused removal as a successful one)."""


def _release_blockers_refuse(sb, obs_name: str) -> bool:
    """True (after printing why) when a data release forbids removing *obs_name*."""
    from campfire.dr import format_references, observation_references
    try:
        refs = observation_references(sb, obs_name)
    except Exception as e:  # noqa: BLE001 - a missing RPC or an error both refuse
        print(f"\n  REFUSED: could not check the data releases that reference {obs_name} "
              f"({getattr(e, 'message', None) or e}).")
        return True
    if any(r.get('blocks') for r in refs):
        print()
        print("  REFUSED: " + format_references(obs_name, refs).replace('\n', '\n  '))
        print("  A published release is withdrawn with `campfire dr withdraw`; an unpublished one "
              "finishes `campfire dr archive` or is purged with `campfire dr purge`.")
        return True
    return False


def _remove_checked(sb, obs: dict, obs_name: str, config: dict, *, dry_run: bool, force: bool,
                    supabase_only: bool, auto_approve: bool, skip_rebuild: bool,
                    still_held=lambda: True, confirm_only: bool = False, confirmed=None):
    """The removal proper (the caller holds the lease). True once rows were deleted.

    With *confirm_only* (no lease held): run the checks, show the preview, ask,
    and return what was confirmed (the counts) or None; nothing is deleted.
    With *confirmed*: the checks re-run under the lease and the removal refuses
    when the counts are no longer the ones the operator confirmed.
    """
    field = obs['field']
    if _release_blockers_refuse(sb, obs_name):
        raise RemovalRefused(f"{obs_name}: a data release still needs it (see above)")

    targets = _fetch_targets(sb, obs_name)
    target_names = [t['target_name'] for t in targets]
    target_ids = [t['target_id'] for t in targets if t.get('target_id') is not None]

    n_spectra = _count_spectra(sb, target_names)
    n_shutters = _count_shutters(sb, obs_name)
    n_comments = _count_comments(sb, target_ids)
    n_objects = 0 if supabase_only else _count_live_objects(sb, obs_name)
    inspected = _fetch_inspected(sb, obs_name)

    print(f"\n{'='*60}")
    print(f"Remove observation: {obs_name}")
    print(f"{'='*60}")
    print(f"  Field:             {field}")
    print(f"  Program:           {obs.get('program_slug', '?')}")
    print(f"  Targets:           {len(targets)}")
    print(f"  Spectra:           {n_spectra}")
    print(f"  Shutters:          {n_shutters}")
    print(f"  Comments:          {n_comments}")
    print(f"  Inspected spectra: {len(inspected)}")
    if not supabase_only:
        print(f"  Stored files:      {n_objects}")
    if obs.get('latest_deployment_id') is None:
        print(f"  Latest deployment: <unset>")
    else:
        print(f"  Latest deployment: id={obs['latest_deployment_id']} "
              f"(will be cleared; deployments history preserved)")

    if inspected and not force:
        n = len(inspected)
        spectra_were = "1 spectrum of this observation was" if n == 1 else f"{n} spectra of this observation were"
        carry = "carries" if n == 1 else "carry"
        print(f"\n  REFUSED: {spectra_were} inspected or {carry} DQ flags.")
        for row in inspected[:5]:
            print(f"    {row['spectrum_name']}: {row['why']}")
        if len(inspected) > 5:
            print(f"    ... and {len(inspected) - 5} more")
        print("  Pass --force to proceed anyway.")
        # a refusal, not a success: the CLI exits non-zero (Codex on #602)
        raise RemovalRefused(f"{obs_name}: {n} {'spectrum' if n == 1 else 'spectra'} inspected or "
                             f"DQ-flagged (--force overrides)")

    if not targets and not n_shutters and not n_objects:
        # No rows left, but an earlier removal may have stopped after its rows
        # and before the rest (the bucket prefixes, clearing the latest
        # deployment, the field reconcile): finish those -- harmless no-ops on
        # an observation that never had any -- instead of stranding them
        # (Fable review / Codex on #602).
        rest = "the latest deployment cleared and the field reconciled"
        if not supabase_only:
            rest = "the bucket prefixes deleted, " + rest
        print(f"\nNo database rows remain; {rest} (finishing an earlier removal that stopped part-way).")

    if dry_run:
        print("\nDry run — no changes made.")
        return False

    # what the operator reviews: the counts, and the identity of what they
    # count -- the latest deployment and every target -- so a same-size
    # redeploy during the prompt is not mistaken for it (Codex on #602)
    plan = {
        'counts': (len(targets), n_spectra, n_shutters, n_comments, n_objects),
        'deployment': obs.get('latest_deployment_id'),
        'targets': tuple(sorted(str(t) for t in target_names)),
    }
    if confirmed is not None and plan != confirmed:
        what = ('its counts' if plan['counts'] != confirmed['counts']
                else 'its latest deployment' if plan['deployment'] != confirmed['deployment']
                else 'its targets')
        raise RemovalRefused(
            f"{obs_name} changed between the confirmation and the removal ({what}); "
            f"nothing was deleted, re-run to review it again")

    if confirm_only and not auto_approve:
        summary = (
            f"{len(targets)} targets, {n_spectra} spectra, "
            f"{n_shutters} shutters"
        )
        if n_comments:
            summary += f", {n_comments} comments"
        prompt = f"\nProceed with deleting {summary}"
        if not supabase_only:
            scope = Scope(obs=obs_name)
            prefixes = ', '.join(
                f"{key_prefix(pt, scope)}/" for _label, pt in R2_REMOVE_PRODUCTS
            )
            prompt += f"\n  + R2 prefixes: {prefixes}"
            prompt += f"\n  + {n_objects} stored file(s) and their registry rows"
        prompt += "? [y/N] "
        response = input(prompt)
        if response.lower() != 'y':
            print("Aborted.")
            return None
        return plan
    if confirm_only:
        return plan

    done: list[str] = []

    def check(step: str) -> None:
        # before EVERY destructive request (Codex on #602): a lease lost
        # mid-way stops the delete at the next batch
        if not still_held():
            bucket_step = ('prefix', 'files')
            pages = [d for d in done if d.startswith(bucket_step)]
            if not done:
                what = 'nothing was deleted'
            elif not step.startswith(bucket_step):
                what = (f"deleted so far: {', '.join(done)}; stopped before {step}; "
                        f"the bucket prefixes were NOT deleted")
            else:
                what = (f"its rows were deleted; bucket pages deleted: {', '.join(pages) or 'none'}; "
                        f"stopped before bucket {step} (another deploy may be uploading it)")
            why = getattr(still_held, 'why', 'was lost')
            raise RemovalLeaseLost(f"the deploy lease on {obs_name} {why} during the removal: "
                                   f"{what}. Re-run `campfire deploy remove --obs {obs_name}` to finish it "
                                   f"(it deletes what is left, rows or bucket prefixes)")
        done.append(step)

    print(f"\nDeleting DB rows...")
    _delete_db_rows(sb, obs_name, target_names, check=check)
    print(f"  Done.")

    n_r2_deleted = 0
    n_objects_deleted = 0
    if not supabase_only:
        print(f"\nDeleting R2 prefixes...")
        counts = _delete_r2_prefixes(config, obs_name, check=check)
        for prefix, n in counts.items():
            print(f"  {prefix}/{obs_name}/: {n} object(s)")
        n_r2_deleted = sum(counts.values())
        print(f"\nDeleting stored files...")
        n_objects_deleted = _delete_live_objects(sb, config, obs_name, check=check)
        print(f"  {n_objects_deleted} file(s) and registry row(s)")

    # Audit the un-deploy (audit B3): a hard delete was previously silent — no
    # deploy_events row, so the ledger drifted from the bucket. Best-effort.
    log_deploy_event(
        sb, action='delete', actor=get_user_id_from_token(config),
        observation=obs_name, affected_count=n_spectra,
        metadata=deploy_event_metadata(
            'nirspec', observation=obs_name, items=len(targets),
            supabase_only=supabase_only,
            targets=len(targets), spectra=n_spectra, shutters=n_shutters,
            comments=n_comments,
            r2_objects_deleted=n_r2_deleted, storage_objects_deleted=n_objects_deleted))

    if not skip_rebuild:
        from campfire.deploy.reconcile import reconcile_field_objects

        def lease_before_reconcile_write() -> None:
            # reconciliation writes objects and target assignments too: still
            # under the lease, checked at its write boundary (after its
            # reads), or not at all (Codex on #602)
            if not still_held():
                raise RemovalLeaseLost(
                    f"the deploy lease on {obs_name} was lost after its rows and bytes were deleted; the "
                    f"object reconciliation of field '{field}' was NOT applied (run `campfire deploy objects "
                    f"reconcile --field {field}` once the other deploy has finished)")
        print(f"\nReconciling objects for field '{field}'...")
        n_clusters, _stats, _changed_ids = reconcile_field_objects(
            sb, field, abort_on_split_merge=True, before_write=lease_before_reconcile_write,
        )
        print(f"  {n_clusters} clusters")

    print(f"\nRefreshing materialized views...")
    refresh_filter_options(sb)
    refresh_programs_overview(sb)
    refresh_observations_overview(sb)

    print(f"\nRemoved observation '{obs_name}'.")
    return True
