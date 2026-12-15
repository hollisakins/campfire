"""A release ready to publish, in memory, for the tests of the publish sequence.

``ReleaseDb`` holds the golden release of a data model (``tests/golden.py``)
as the database and the data bucket would: its row in state ``ready``, its
export files, and the publish RPCs (``dr_deposit_begin``, ``dr_deposit_set``,
``dr_publish_checks_set``, ``dr_publish``, ``dr_bundle_set``, ...) with the
rules of their SQL (``supabase/schemas/functions.sql``; the SQL itself is
held by ``supabase/tests/check_dr_deposit.sql``). The real bundle builder
runs against it.
"""
from __future__ import annotations

import copy
import io
from datetime import datetime, timezone

from campfire.dr_page import page_problem

from . import golden
from .fakes import FakePostgrest, _api_error


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _refuse(message: str):
    raise _api_error(message, 'P0001')


class FakeS3:
    """The data bucket: ``get_object`` / ``put_object`` / ``delete_object``."""

    def __init__(self, objects: dict[str, bytes]):
        self.objects = dict(objects)
        self.puts: list[str] = []

    def get_object(self, Bucket, Key):
        return {'Body': io.BytesIO(self.objects[Key])}

    def put_object(self, Bucket, Key, Body, **_):
        self.objects[Key] = Body if isinstance(Body, bytes) else Body.read()
        self.puts.append(Key)

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)


class ReleaseDb:
    def __init__(self, model: str = 'spectroscopy', *, tag: str | None = None, version: str | None = None):
        release, tables, objects = golden.fixture(model)
        release = copy.deepcopy(release)
        old_tag = release['tag']
        if tag:      # another version of the same collection
            release['tag'] = tag
            release['version_label'] = version or release['version_label']
            for rows in tables.values():
                for r in rows:
                    if isinstance(r, dict) and r.get('tag') == old_tag:
                        r['tag'] = tag
            objects = {k.replace(f'dr/{old_tag}/', f'dr/{tag}/'): v for k, v in objects.items()}
            for r in tables.get('dr_exports', []):
                r['storage_key'] = r['storage_key'].replace(f'dr/{old_tag}/', f'dr/{tag}/')
        release.update(state='ready', published_at=None, doi=None, doi_rehearsal=False, concept_doi=None,
                       frozen_at='2026-12-01T00:00:00+00:00', bundle=None)
        tables = dict(tables)
        tables['dr_releases'] = [release]
        tables.setdefault('dr_deposits', [])
        tables.setdefault('dr_deposit_series', [])
        tables.setdefault('dr_errata', [])
        tables['dr_index_schemas'] = [{'tag': release['tag'], 'kind': 'release', 'state': 'sealed'}]
        self.tag = release['tag']
        self.release = release
        self.tables = tables
        self.s3 = FakeS3(objects)
        self.client = FakePostgrest(tables=tables, rpc_handlers={
            'dr_deposit_begin': self._begin, 'dr_deposit_set': self._set,
            'dr_publish_checks_set': self._checks, 'dr_publish': self._publish,
            'dr_deposit_discard': self._discard, 'dr_deposit_series_set': self._series_set,
            'dr_bundle_set': self._bundle_set, 'dr_doi_set': self._doi_set,
            'dr_withdraw': self._withdraw,
        })

    # -- helpers ------------------------------------------------------------
    def deposit(self):
        rows = [d for d in self.tables['dr_deposits'] if d['tag'] == self.tag]
        return rows[0] if rows else None

    def series(self, collection, sandbox):
        rows = [x for x in self.tables['dr_deposit_series']
                if x['collection'] == collection and x['sandbox'] == sandbox]
        return rows[0] if rows else None

    def share_series_with(self, other: 'ReleaseDb') -> None:
        """Two releases of one database: the same series and publish records."""
        for name in ('dr_deposit_series', 'dr_deposits'):
            self.tables[name] = other.tables[name]
            self.client.tables[name] = other.tables[name]

    def _collection(self):
        r = self.release
        return 'spectroscopy' if r['scope'] == 'nirspec' else f"imaging/{r['field']}"

    # -- the RPCs, with the rules of their SQL --------------------------------
    def _begin(self, p):
        provider, sandbox = p['p_provider'], bool(p.get('p_sandbox')) and p['p_provider'] == 'zenodo'
        if self.release['state'] not in ('frozen', 'exporting', 'exported', 'copying', 'ready'):
            _refuse(f"release {self.tag} is {self.release['state']}; its publication starts once it is frozen "
                    f"and before it is published")
        d = self.deposit()
        others = [o['tag'] for o in self.tables['dr_deposits']
                  if o['tag'] != self.tag and o['collection'] == self._collection() and o['sandbox'] == sandbox
                  and o['provider'] == 'zenodo' and o['deposition_id'] and not o['record_published_at']]
        if provider == 'zenodo' and others and not (d and d['deposition_id']):
            _refuse(f"the {self._collection()} series is in the middle of the publication of {', '.join(others)}; "
                    f"finish it (`campfire dr publish`) or discard its record first")
        if d is None:
            d = {'tag': self.tag, 'provider': provider, 'sandbox': sandbox, 'collection': self._collection(),
                 'deposition_id': None, 'record_url': None, 'doi': None, 'concept_doi': None, 'concept_recid': None,
                 'bundle_sha256': None, 'files_sha256': None,
                 'planned_published_at': datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
                 'checks': None, 'checks_passed': None, 'checks_bundle_sha256': None, 'checked_at': None,
                 'reserved_at': None, 'built_at': None, 'deposited_at': None, 'record_published_at': None,
                 'activated_at': None, 'record_metadata': None, 'reviewed_at': None, 'metadata_updated_at': None,
                 'withdrawal_marked_at': None, 'withdrawal_sent': None}
            self.tables['dr_deposits'].append(d)
        elif d['provider'] != provider or d['sandbox'] != sandbox:
            if d['deposition_id'] or d['doi']:
                _refuse(f"release {self.tag} already has a deposit; a release keeps one DOI")
            d.update(provider=provider, sandbox=sandbox)
        return {**d, 'series': self.series(d['collection'], d['sandbox']),
                'umbrella': self.series('umbrella', d['sandbox'])}

    def _set(self, p):
        patch, d, r = p['p_patch'], self.deposit(), self.release
        if d is None:
            _refuse(f"release {self.tag} has no publish record (dr_deposit_begin)")
        step = patch.get('step')
        marks = ('withdrawal_marked', 'withdrawal_unmarked')
        if d['activated_at'] and (step not in ('metadata_updated',) + marks or set(patch) - {'record_metadata', 'step', 'withdrawal'}):
            _refuse(f"release {self.tag} is published; its publish record is closed")
        if step in marks:
            if 'record_metadata' in patch:
                _refuse(f"the step {step} names no record_metadata")
            if d['provider'] != 'zenodo' or not d['record_published_at']:
                _refuse(f"release {self.tag} has no published DOI record to mark")
            if step == 'withdrawal_marked' and r['state'] != 'withdrawn':
                _refuse(f"release {self.tag} is {r['state']}; only the record of a withdrawn release is marked withdrawn")
            if step == 'withdrawal_unmarked' and r['state'] == 'withdrawn':
                _refuse(f"release {self.tag} is withdrawn; its record keeps the marking until it is published again")
        if 'withdrawal' in patch and (step not in ('withdrawal_marked', 'metadata_updated') or r['state'] != 'withdrawn'):
            _refuse('withdrawal goes with the record of a withdrawn release (step withdrawal_marked or metadata_updated)')
        if step == 'withdrawal_marked' and 'withdrawal' not in patch:
            _refuse('the step withdrawal_marked names what the record states (withdrawal)')
        for k in ('deposition_id', 'doi', 'concept_recid', 'concept_doi', 'record_url'):
            if patch.get(k) and d[k] and str(d[k]) != str(patch[k]):
                _refuse(f"release {self.tag} already has {k} {d[k]} (not {patch[k]}); a release keeps one DOI record")
        if d['provider'] == 'none' and (any(patch.get(k) for k in ('deposition_id', 'concept_recid', 'record_url',
                                                                   'record_metadata'))
                                        or step in ('reserved', 'reviewed', 'deposited', 'record_published',
                                                    'metadata_updated')):
            _refuse(f"release {self.tag} is published without a DOI record of its own (provider none)")
        if patch.get('doi') and d['provider'] == 'zenodo' and d['sandbox'] != str(patch['doi']).startswith('10.5072/'):
            _refuse(f"{patch['doi']} does not belong to this deposit")
        if d['deposited_at'] and any(k in patch and patch[k] != d[k]
                                     for k in ('bundle_sha256', 'files_sha256', 'planned_published_at')):
            _refuse(f"the bundle of {self.tag} is deposited; it is not replaced")
        meta = patch.get('record_metadata')
        if 'record_metadata' in patch:
            if step not in ('reviewed', 'metadata_updated'):
                _refuse('record_metadata is written with the step reviewed or metadata_updated')
            if (not isinstance(meta, dict) or not isinstance(meta.get('description_md'), str)
                    or not isinstance(meta.get('title'), str) or not isinstance(meta.get('creators'), list)
                    or not isinstance(meta.get('keywords'), list)):
                _refuse('record_metadata names the description (description_md), the title, the creators and the keywords')
            if not meta['description_md'].strip() or not meta['title'].strip() or not meta['creators']:
                _refuse('record_metadata needs a description, a title and at least one creator')
        if step == 'reviewed':
            if d['deposited_at']:
                _refuse(f"the bundle of {self.tag} is deposited; its record's metadata changes once it is published")
            if 'record_metadata' not in patch:
                _refuse('the reviewed step names the approved record (record_metadata)')
            if not d['built_at'] or d['checks_passed'] is not True or d['checks_bundle_sha256'] != d['bundle_sha256']:
                _refuse(f"the record of {self.tag} is reviewed after its checks passed for its bundle")
        if step == 'metadata_updated':
            if not d['record_published_at']:
                _refuse(f"the metadata of {self.tag} is updated once its record is published")
            if 'record_metadata' not in patch:
                _refuse('the metadata_updated step names the record sent (record_metadata)')
        bundle_sha = (r.get('bundle') or {}).get('sha256')
        if step == 'reserved' and not ((patch.get('deposition_id') or d['deposition_id'])
                                       and (patch.get('doi') or d['doi'])):
            _refuse('the reserved step names the draft (deposition_id) and its DOI')
        if step == 'built':
            if d['provider'] == 'zenodo' and not d['reserved_at']:
                _refuse(f"the bundle of {self.tag} is built after its DOI is reserved")
            if patch.get('bundle_sha256', d['bundle_sha256']) != bundle_sha:
                _refuse('the built step names the bundle the release has')
        if step == 'deposited':
            if not d['built_at'] or d['bundle_sha256'] != bundle_sha:
                _refuse(f"the bundle of {self.tag} is not the one built for the deposit")
            if d['checks_passed'] is not True or d['checks_bundle_sha256'] != d['bundle_sha256']:
                _refuse(f"release {self.tag} is deposited only after its checks passed for this bundle")
            if not d['reviewed_at'] or d['record_metadata'] is None:
                _refuse(f"the record of {self.tag} is deposited after its metadata is reviewed")
        if step == 'record_published':
            if not d['deposited_at']:
                _refuse(f"the record of {self.tag} is published after its bundle is deposited")
            if not (patch.get('concept_doi') or d['concept_doi']):
                _refuse('the record_published step names the concept DOI of the series')
        for k in ('deposition_id', 'doi', 'concept_recid', 'concept_doi', 'record_url'):
            if patch.get(k) and not d[k]:
                d[k] = str(patch[k])
        if step == 'built' and 'bundle_sha256' in patch and patch['bundle_sha256'] != d['bundle_sha256']:
            d['reviewed_at'] = None      # a bundle built again with other bytes is reviewed again
        for k in ('bundle_sha256', 'files_sha256'):
            if k in patch:
                d[k] = patch[k]
        if 'record_metadata' in patch:
            d['record_metadata'] = copy.deepcopy(meta)
        if step == 'reviewed':
            d['reviewed_at'] = _now()
        if step == 'metadata_updated':
            d['metadata_updated_at'] = _now()
            marked = r['state'] == 'withdrawn' and 'withdrawal' in patch      # sent with the marking, and saying so
            d['withdrawal_marked_at'] = (d.get('withdrawal_marked_at') or _now()) if marked else None
            if not marked:
                d['withdrawal_sent'] = None
        if step == 'withdrawal_marked':
            d['withdrawal_marked_at'] = _now()
        if step == 'withdrawal_unmarked':
            d['withdrawal_marked_at'] = d['withdrawal_sent'] = None
        if 'withdrawal' in patch:
            d['withdrawal_sent'] = copy.deepcopy(patch['withdrawal'])
        if 'planned_published_at' in patch:
            d['planned_published_at'] = (datetime.fromisoformat(patch['planned_published_at'])
                                         .replace(microsecond=0).isoformat())
        stamp = {'reserved': 'reserved_at', 'built': 'built_at', 'deposited': 'deposited_at',
                 'record_published': 'record_published_at'}.get(step)
        if stamp and (step == 'built' or not d[stamp]):
            d[stamp] = _now()
        if d['doi']:
            r.update(doi=d['doi'], doi_rehearsal=d['doi'].startswith('10.5072/'))
            if d['concept_doi']:
                r['concept_doi'] = d['concept_doi']
        if step == 'record_published':
            s = self.series(d['collection'], d['sandbox'])
            if s is None:
                s = {'collection': d['collection'], 'sandbox': d['sandbox'], 'provider': d['provider'],
                     'concept_doi': d['concept_doi'], 'concept_recid': d['concept_recid']}
                self.tables['dr_deposit_series'].append(s)
            s.update(latest_record_id=d['deposition_id'], latest_doi=d['doi'], latest_tag=self.tag)
        return dict(d)

    def _checks(self, p):
        d, r = self.deposit(), self.release
        if d is None:
            _refuse(f"release {self.tag} has no publish record (dr_deposit_begin)")
        if p.get('p_bundle_sha256') != (r.get('bundle') or {}).get('sha256'):
            _refuse('the checks describe another bundle')
        checks = p['p_checks']
        d.update(checks=checks, checks_passed=all(c['ok'] for c in checks.values()),
                 checks_bundle_sha256=p.get('p_bundle_sha256'), checked_at=_now())
        return dict(d)

    def _publish(self, p):
        r, d = self.release, self.deposit()
        doi = p.get('p_doi') or r.get('doi')
        if r['state'] in ('published', 'retired'):
            _refuse(f"release {self.tag} is already {r['state']}")
        when = _now()
        if r['state'] != 'withdrawn':
            if r['state'] != 'ready':
                _refuse(f"release {self.tag} is {r['state']} (publish needs ready)")
            problem = page_problem(self.tag, r.get('page_md'))
            if problem:
                _refuse(problem)
            if d is None:
                _refuse(f"release {self.tag} has no publish record")
            if d['checks_passed'] is not True:
                _refuse(f"release {self.tag} did not pass its publish checks")
            if d['checks_bundle_sha256'] != (r.get('bundle') or {}).get('sha256'):
                _refuse(f"the publish checks of {self.tag} are older than its freeze or its bundle")
            if d['provider'] == 'zenodo':
                if not d['record_published_at'] or not d['doi']:
                    _refuse(f"the DOI record of {self.tag} is not published yet")
                if d['bundle_sha256'] != (r.get('bundle') or {}).get('sha256'):
                    _refuse(f"the bundle of {self.tag} changed after it was deposited")
                if d['sandbox'] and not p.get('p_rehearsal'):
                    _refuse(f"release {self.tag} is deposited on the sandbox: a rehearsal DOI")
            if doi != d['doi']:
                _refuse(f"release {self.tag} was checked with DOI {d['doi']}, not {doi}")
            when = d['planned_published_at']
            d['activated_at'] = _now()
        if doi and doi.startswith('10.5072/') and not p.get('p_rehearsal') and r['state'] != 'withdrawn':
            _refuse(f"{doi} is a rehearsal DOI")
        r.update(state='published', published_at=when, doi=doi, doi_rehearsal=bool(doi and doi.startswith('10.5072/')),
                 withdrawn_at=None, withdrawn_reason=None, withdrawn_affects=None, replaced_by=None)
        if (p.get('p_known_issues') or '').strip():
            self.tables['dr_errata'].append({'id': len(self.tables['dr_errata']) + 1, 'tag': self.tag,
                                             'dated': when[:10], 'body': p['p_known_issues'].strip()})
        return dict(r)

    def _withdraw(self, p):
        r = self.release
        reason = (p.get('p_reason') or '').strip()
        if not reason:
            _refuse("a withdrawal needs a reason (it is shown on the release's page)")
        if r['state'] not in ('published', 'withdrawn'):
            _refuse(f"release {self.tag} is {r['state']} (only a published release is withdrawn)")
        repl = (p.get('p_replaced_by') or '').strip() or None
        if repl == self.tag:
            _refuse(f"release {self.tag} cannot replace itself")
        if repl and not any(x['tag'] == repl for x in self.tables['dr_releases']):
            _refuse(f"no release {repl} (the replacement names an existing release)")
        affects = (p.get('p_affects') or '').strip() or None
        if r['state'] == 'withdrawn':      # not given: kept; given empty: taken off
            r.update(withdrawn_reason=reason,
                     withdrawn_affects=r.get('withdrawn_affects') if p.get('p_affects') is None else affects,
                     replaced_by=r.get('replaced_by') if p.get('p_replaced_by') is None else repl)
        else:
            r.update(state='withdrawn', withdrawn_at=_now(), withdrawn_reason=reason, withdrawn_affects=affects,
                     replaced_by=repl)
        return dict(r)

    def _discard(self, p):
        d = self.deposit()
        if d is None:
            return {'tag': self.tag, 'discarded': False}
        if d['record_published_at'] or d['activated_at']:
            _refuse(f"the DOI record of {self.tag} is published; a published record is never discarded")
        self.tables['dr_deposits'].remove(d)
        if d['doi'] and self.release.get('doi') == d['doi']:
            self.release.update(doi=None, doi_rehearsal=False, concept_doi=None)
        return {'tag': self.tag, 'discarded': True, 'deposition_id': d['deposition_id'], 'doi': d['doi'],
                'sandbox': d['sandbox'], 'provider': d['provider']}

    def _series_set(self, p):
        s = self.series(p['p_collection'], bool(p['p_sandbox']))
        if s is None:
            s = {'collection': p['p_collection'], 'sandbox': bool(p['p_sandbox']), 'provider': 'zenodo',
                 'concept_doi': None, 'concept_recid': None, 'latest_record_id': None, 'latest_doi': None,
                 'latest_tag': None}
            self.tables['dr_deposit_series'].append(s)
        for k, v in p['p_patch'].items():
            if v:
                s[k] = str(v)
        return dict(s)

    def _bundle_set(self, p):
        b, d = p['p_bundle'], self.deposit()
        if d and d['provider'] == 'zenodo' and d['deposited_at'] and d['bundle_sha256'] != b['sha256']:
            _refuse(f"the bundle of {self.tag} is deposited with its DOI record; it is not replaced")
        old = self.release.get('bundle') or {}
        self.release['bundle'] = {**b, 'built_at': _now()}
        return {'tag': self.tag, 'removed_key': old.get('storage_key') if old.get('storage_key') != b['storage_key'] else None,
                'removed_tables': [t['storage_key'] for n, t in (old.get('tables') or {}).items()
                                   if t['storage_key'] not in {x['storage_key'] for x in b.get('tables', {}).values()}]}

    def _doi_set(self, p):
        r, d = self.release, self.deposit()
        if r['state'] not in ('published', 'retired', 'withdrawn'):
            _refuse(f"release {self.tag} is {r['state']}; before publication its DOI comes from `campfire dr publish`")
        if d and d['provider'] == 'zenodo' and d['doi'] and p.get('p_doi') != d['doi']:
            _refuse(f"release {self.tag} is deposited as {d['doi']}; its DOI is its record's")
        doi = p.get('p_doi')
        r.update(doi=doi, doi_rehearsal=bool(doi and doi.startswith('10.5072/')),
                 concept_doi=(p.get('p_concept_doi') or r.get('concept_doi')) if doi else None)
        return dict(r)
