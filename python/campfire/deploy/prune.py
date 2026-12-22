"""Prune what a re-reduction no longer has from a same-name redeploy.

The catalog write is an upsert, so a redeploy only ever adds and updates: a
target the new summary dropped (e.g. one whose shutters are all stuck closed,
which earlier pipeline versions let through to stage 3), or a grating a target
lost, stayed live with its old spectrum and files. The deploy plan now names
those rows and the deploy deletes them after writing the new catalog:

* **spectra** rows not in the new summary (a dropped target's, and a dropped
  grating of a target that stays), with their spectrum-family files (final
  FITS, spectrum JSON, zfit, line fits) and ``line_fits`` (cascade);
* **targets** not in the new summary, with their per-source spectrum-exposure
  intermediates and render-grid rows. Their objects are left to the reconcile
  that follows, which soft-deletes any left without spectra.

A row carrying user state is never pruned: a target with comments or flag
history, a spectrum with DQ flags or flag history. It stays, with a warning;
``deploy rename-migrate`` / ``deploy remove`` are the explicit paths for those.
Object-level inspection is not user state *of the row* (it lives on the
object, and survives on any object that keeps another member). That includes
the target-level ``redshift_quality`` / ``redshift_inspected`` rows that
``flag_audit_log`` still holds from before inspection moved to objects
(``INSPECTION_FIELDS``): counting them kept every once-inspected stale target.

Files are matched on the live registry, not on the catalog rows, so an
interrupted prune heals on the next deploy: the plan finds what is still
registered for spectra / sources outside the summary. The same makes it safe
to leave files behind, for a later deploy to remove:

* a catalog-only deploy (``--supabase-only``) prunes rows but touches no bucket;
* a file a data release has frozen and not archived yet
  (``retain_required_hashes``) is never deleted;
* deleting needs OSN write keys, which a login-mode deploy does not have (its
  uploads are presigned, and there is no presigned delete). Neither that nor a
  bucket that refuses a delete stops the deploy: the steps after the prune
  (aggregates, shutters, reconcile, completion) matter more than old bytes.

Nothing is pruned when the deploy is narrowed (``--source-ids``), and a plan
that would drop a large share of the observation's targets is refused as a
likely truncated summary (``MAX_PRUNE_FRACTION``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from campfire_layout.products import get as get_product

#: Refuse to prune more than this share of an observation's live targets (and
#: always allow a handful): a summary that lost most of its rows is far more
#: likely a broken reduction than a real change. ``deploy remove`` is the way
#: to clear an observation on purpose.
MAX_PRUNE_FRACTION = 0.2
MIN_PRUNE_ALLOWED = 5

#: ``flag_audit_log.field_name`` values that record inspection, not flags.
INSPECTION_FIELDS = frozenset({'redshift_quality', 'redshift_inspected'})

PAGE = 1000
BATCH = 200

#: Registry products named per spectrum: ``<spectrum_name><suffix>``.
SPECTRUM_PRODUCTS = ('nirspec_spec', 'spectrum_json', 'spectrum_1d_json', 'zfit',
                     'nirspec_lines', 'nirspec_lines_json')
#: Registry products named per (exposure, source): ``<root>_<nod>_<nrsN>_<source>.fits``.
EXPOSURE_PRODUCTS = ('nirspec_spectrum_exposure',)
_EXPOSURE_STEM = re.compile(r'^jw\d+_\d+_\d+_nrs[12]_(\d+)$')


@dataclass
class PrunePlan:
    targets: list[dict] = field(default_factory=list)   # targets rows: target_id, target_name
    spectra: list[dict] = field(default_factory=list)   # spectra rows: spectrum_id, target_name, grating, filter
    files: list[dict] = field(default_factory=list)     # registry rows: storage_key, backend, bucket
    grid_ids: list[int] = field(default_factory=list)   # spectrum_exposures rows
    kept: list[str] = field(default_factory=list)       # target/spectrum names kept for user state
    refused: str = ''                                   # why nothing is pruned, if refused

    @property
    def empty(self) -> bool:
        return not (self.targets or self.spectra or self.files or self.grid_ids)


def _source_of(target_name: str, obs_name: str) -> str | None:
    prefix = f'{obs_name}_'
    return target_name[len(prefix):] if target_name.startswith(prefix) else None


def _paged(query_fn) -> list[dict]:
    rows, offset = [], 0
    while True:
        data = query_fn(offset, offset + PAGE - 1).execute().data or []
        rows.extend(data)
        if len(data) < PAGE:
            return rows
        offset += PAGE


def _in_batches(sb, table: str, columns: str, col: str, values, **eq) -> list[dict]:
    values = sorted(set(values))
    out: list[dict] = []
    for i in range(0, len(values), BATCH):
        q = sb.table(table).select(columns).in_(col, values[i:i + BATCH])
        for k, v in eq.items():
            q = q.eq(k, v)
        out.extend(q.execute().data or [])
    return out


def spectrum_name_of(fits_path: str) -> str:
    """``spectra.spectrum_name`` (a GENERATED column) for a record's ``fits_path``."""
    name = str(fits_path).rsplit('/', 1)[-1]
    return re.sub(r'_spec\.fits$', '', name, flags=re.IGNORECASE)


def plan_prune(sb, obs_name: str, targets: list[dict], spectra: list[dict]) -> PrunePlan:
    """What the deploy of *targets* / *spectra* (the plan's records) prunes. Read-only."""
    from campfire.deploy.summary import spectrum_key

    plan = PrunePlan()
    new_targets = {str(t['target_name']) for t in targets}
    new_keys = {spectrum_key(s) for s in spectra}
    new_spectrum_names = {spectrum_name_of(s['fits_path']) for s in spectra if s.get('fits_path')}

    live = _paged(lambda lo, hi: sb.table('targets').select('target_id, target_name')
                  .eq('observation', obs_name).order('target_id').range(lo, hi))
    if not live:
        return plan
    by_name = {r['target_name']: r for r in live}
    stale_t = {name for name in by_name if name not in new_targets}

    rows = _in_batches(sb, 'spectra', 'spectrum_id, target_name, grating, filter, spectrum_name, dq_flags',
                       'target_name', by_name)
    stale_s = [r for r in rows if r['target_name'] in stale_t or spectrum_key(r) not in new_keys]

    # user state: what makes a row someone's work rather than a pipeline product.
    # comments / flag_audit_log hold the integer keys (target_id, spectrum_id).
    t_ids = [by_name[t]['target_id'] for t in stale_t]
    s_ids = [r['spectrum_id'] for r in stale_s]
    commented = {r['target_id'] for r in _in_batches(sb, 'comments', 'target_id', 'target_id', t_ids,
                                                     is_deleted=False)}
    t_flagged = {r['target_id'] for r in _in_batches(sb, 'flag_audit_log', 'target_id, field_name',
                                                     'target_id', t_ids)
                 if r.get('field_name') not in INSPECTION_FIELDS}
    s_flagged = {r['spectrum_id'] for r in _in_batches(sb, 'flag_audit_log', 'spectrum_id', 'spectrum_id', s_ids)}
    keep_t = {t for t in stale_t if by_name[t]['target_id'] in commented | t_flagged}
    keep_s = {r['spectrum_id'] for r in stale_s if (r.get('dq_flags') or 0) or r['spectrum_id'] in s_flagged}
    # a kept spectrum keeps its target; a kept target keeps all its spectra
    keep_t |= {r['target_name'] for r in stale_s if r['spectrum_id'] in keep_s and r['target_name'] in stale_t}
    keep_s |= {r['spectrum_id'] for r in stale_s if r['target_name'] in keep_t}
    plan.kept = sorted(keep_t) + sorted(r['spectrum_name'] for r in stale_s
                                        if r['spectrum_id'] in keep_s and r['target_name'] not in keep_t)

    plan.targets = [by_name[t] for t in sorted(stale_t - keep_t)]
    plan.spectra = [r for r in stale_s if r['spectrum_id'] not in keep_s]

    limit = max(MIN_PRUNE_ALLOWED, int(MAX_PRUNE_FRACTION * len(live)))
    if len(plan.targets) > limit:
        plan.refused = (f"the new summary drops {len(plan.targets):,} of {len(live):,} live targets "
                        f"(more than {limit:,}): nothing pruned. If that is intended, "
                        f"`campfire deploy remove --obs {obs_name}` and deploy again")
        plan.targets, plan.spectra = [], []
        return plan

    # Files and grid rows: whatever is registered outside the summary, minus what is kept.
    keep_sources = {_source_of(t, obs_name) for t in keep_t} | {
        _source_of(t, obs_name) for t in new_targets}
    pruned_ids = {r['spectrum_id'] for r in plan.spectra}
    keep_spec_names = new_spectrum_names | {r['spectrum_name'] for r in rows
                                            if r['spectrum_id'] not in pruned_ids}
    prune_sources = {_source_of(t['target_name'], obs_name) for t in plan.targets} - {None}
    types = SPECTRUM_PRODUCTS + EXPOSURE_PRODUCTS
    registered = _paged(lambda lo, hi: sb.table('storage_objects')
                        .select('id, storage_key, backend, bucket, product_type, content_hash')
                        .eq('observation', obs_name).eq('root', 'live')
                        .in_('product_type', list(types)).order('id').range(lo, hi))
    for r in registered:
        name = r['storage_key'].rsplit('/', 1)[-1]
        suffix = get_product(r['product_type']).suffix
        if not name.endswith(suffix):
            continue
        stem = name[:-len(suffix)]
        if r['product_type'] in EXPOSURE_PRODUCTS:
            m = _EXPOSURE_STEM.match(stem)
            if m and m.group(1) not in keep_sources:
                plan.files.append(r)
        elif stem.startswith(f'{obs_name}_') and stem not in keep_spec_names:
            plan.files.append(r)

    if prune_sources:
        grid = _in_batches(sb, 'spectrum_exposures', 'id, source_id', 'source_id',
                           [int(s) for s in prune_sources if s.isdigit()], observation=obs_name)
        plan.grid_ids = sorted(r['id'] for r in grid)
    return plan


def releasable_files(sb, files: list[dict]) -> tuple[list[dict], int]:
    """The files no data release still needs, and how many were held back.

    A file whose hash a frozen, not-yet-archived release needs stays (the byte
    pass reads it from its live row). If the server cannot say, every file stays.
    """
    if not files:
        return [], 0
    from campfire.deploy.retain import required_hashes
    try:
        needed = required_hashes(sb, [r['content_hash'] for r in files if r.get('content_hash')])
    except Exception:  # noqa: BLE001 - deleting is never worth stranding a release
        return [], len(files)
    free = [r for r in files if r.get('content_hash') not in needed]
    return free, len(files) - len(free)


def can_delete_files(config: dict, files: list[dict]) -> bool:
    """Whether this machine has write keys for the storage *files* live in."""
    from campfire.deploy.backend import resolve_backend
    from campfire.deploy.remove import storage_purpose
    try:
        for purpose in {storage_purpose(r) for r in files}:
            resolve_backend(config, purpose)
    except ValueError:
        return False
    return True


def apply_prune(sb, config: dict, obs_name: str, plan: PrunePlan, *, delete_files: bool = True,
                check=lambda step: None) -> dict:
    """Delete what *plan* names: catalog rows first, then files. Returns counts.

    ``delete_files=False`` (a catalog-only deploy) leaves every file; files a
    data release still needs are always left (``files_held``). When the files
    cannot be deleted, ``files_failed`` says why and how many there were
    (``files_left``; some of them may be gone if the bucket failed part-way).
    """
    from botocore.exceptions import BotoCoreError, ClientError

    from campfire.deploy.remove import RemovalStorageError, delete_registered_objects

    counts = {'targets': 0, 'spectra': 0, 'files': 0, 'grid': 0, 'files_held': 0,
              'files_left': 0, 'files_failed': ''}
    if plan.refused or plan.empty:
        return counts
    ids = [r['spectrum_id'] for r in plan.spectra]
    for i in range(0, len(ids), BATCH):
        check('prune spectra')
        sb.table('spectra').delete().in_('spectrum_id', ids[i:i + BATCH]).execute()
    counts['spectra'] = len(ids)
    for i in range(0, len(plan.grid_ids), BATCH):
        check('prune grid rows')
        sb.table('spectrum_exposures').delete().in_('id', plan.grid_ids[i:i + BATCH]).execute()
    counts['grid'] = len(plan.grid_ids)
    target_ids = [r['target_id'] for r in plan.targets]
    for i in range(0, len(target_ids), BATCH):
        check('prune targets')
        sb.table('targets').delete().in_('target_id', target_ids[i:i + BATCH]).execute()
    counts['targets'] = len(target_ids)
    if plan.files and delete_files:
        free, counts['files_held'] = releasable_files(sb, plan.files)
        if free:
            try:
                counts['files'] = delete_registered_objects(sb, config, obs_name, free, check=check)
            except (ValueError, RemovalStorageError, BotoCoreError, ClientError) as e:
                counts['files_left'], counts['files_failed'] = len(free), str(e)
    return counts
