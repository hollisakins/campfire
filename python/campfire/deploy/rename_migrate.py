"""Carry user-made state from an observation to its renamed re-reduction.

An observation is renamed (``cosmos_ddt`` -> ``dd6585``) without rewriting
anything in place: names are baked into target ids, storage keys and local
paths, and the data is being re-reduced anyway. The sequence is

1. add the new program / observation sections and ``campfire config push``;
   copy the reducer decisions (``reference/nirspec/<old>/``) under the new name
   and push them with ``--flags``;
2. re-reduce and ``campfire deploy --obs <new>`` while ``<old>`` is still live,
   so object reconciliation puts both targets of each source in one object;
3. ``campfire deploy rename-migrate --from <old> --to <new> --apply`` (this);
4. ``campfire deploy remove --obs <old> --force`` (``--force`` because the old
   targets still carry the deprecated target-tier inspection columns), then
   ``campfire config retire observations <old>`` (and ``programs <old>``).

Step 3 is the ``migrate_renamed_observation`` database function, one
transaction; see its header in ``supabase/schemas/functions.sql`` for exactly
what moves and what blocks. This module plans (a dry run of the same
function), prints, confirms and applies.
"""

from __future__ import annotations

from supabase import Client


class RenameMigrationRefused(RuntimeError):
    """The plan has blockers and --force was not given."""


def plan(sb: Client, old: str, new: str) -> dict:
    return _call(sb, old, new, apply=False, force=False)


def apply(sb: Client, old: str, new: str, *, force: bool = False) -> dict:
    return _call(sb, old, new, apply=True, force=force)


def _call(sb: Client, old: str, new: str, *, apply: bool, force: bool) -> dict:
    resp = sb.rpc('migrate_renamed_observation', {
        'p_old': old, 'p_new': new, 'p_apply': apply, 'p_force': force,
    }).execute()
    data = resp.data
    if isinstance(data, list):  # defensive: some clients wrap scalar returns
        data = data[0] if data else {}
    return data or {}


def format_report(r: dict) -> str:
    t, s, c, a = r.get('targets', {}), r.get('spectra', {}), r.get('comments', {}), r.get('audit', {})
    pub = r.get('programs_public', {})
    lines = [
        f"  {r.get('old')} -> {r.get('new')}  (field {r.get('field')}, "
        f"program {r.get('old_program')} -> {r.get('new_program')})",
        f"    Targets:        {t.get('paired', 0)} paired of {t.get('old', 0)} old / "
        f"{t.get('new', 0)} new  ({t.get('old_only', 0)} old-only, "
        f"{t.get('new_only', 0)} new-only)",
    ]
    if t.get('object_mismatch'):
        lines.append(f"                    {t['object_mismatch']} pair(s) sit in different objects")
    lines += [
        f"    Spectra:        {s.get('paired', 0)} paired; DQ flags to copy: {s.get('dq_copy', 0)}"
        + (f", conflicts left as-is: {s['dq_conflict']}" if s.get('dq_conflict') else ''),
        f"    Comments:       {c.get('to_new_target', 0)} to new target, "
        f"{c.get('to_object', 0)} to object (unpaired target)"
        + (f", {c['stranded']} stranded (no object)" if c.get('stranded') else ''),
        f"    Flag history:   {a.get('targets', 0)} target rows, {a.get('spectra', 0)} spectrum rows",
        f"    Reviewed sets:  {r.get('reviewed_objects', 0)} object(s)",
        f"    Grants:         {r.get('grants', 0)} to copy",
        f"    Share links:    {r.get('share_links', 0)} to repoint",
    ]
    if pub and pub.get('old') != pub.get('new'):
        lines.append(f"    NOTE: is_public differs (old {pub.get('old')}, new {pub.get('new')})")
    risk = r.get('at_risk_objects') or []
    if risk:
        more = '' if len(risk) < 50 else ' (first 50)'
        lines.append(f"    At risk{more}: {', '.join(risk)}")
    for b in r.get('blockers') or []:
        lines.append(f"    BLOCKER: {b}")
    written = r.get('written')
    if written:
        lines.append('    Written: ' + ', '.join(f"{k}={v}" for k, v in sorted(written.items())))
    return '\n'.join(lines)
