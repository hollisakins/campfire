"""Worker-count resolution for the ``-mem`` memory budget.

``cfpipe nirspec`` caps parallelism with ``-p``; ``-mem`` adds a memory budget
on top. Each parallel step resolves how many workers fit its measured per-task
peak, with ``-p`` remaining the ceiling: the budget can only pull a step's
worker count down, never raise it. Steps run serially inside a stage call, so
every step gets the full budget - there is no carry-over between steps.

The profiles ship as package data (``data/memory_profiles.json``, built by
``pipeline/scripts/build_memory_profiles.py`` from the measurement campaign).
The number the budget is divided by is the task's peak estimate: ``per_task_mb``,
the worst successful-task peak measured in a production-like forkserver worker
(preload baseline included), or - for steps whose peak tracks input size, and
when the caller knows it - the step's size fit ``intercept_mb + pad_mb +
slope_mb_per_gib * GiB`` (the stage1.detector1 model the owner adopted on
2026-12-09: fitted on the old-era programs, whose dark reference files set the
higher baseline; see the profile's ``scale`` block). The fit is a mean line,
so about half its points sit above it; ``pad_mb`` (its largest positive
residual) lifts it to an envelope that covers every measured fit point, since
the count must not undercut a task the campaign actually saw:

    effective = budget - margin
    n_workers = min(n_processes, max(1, floor(effective / estimate)))

``n_processes`` is the ceiling the dispatch site was given - ``-p`` from the
CLI, or whatever a programmatic caller passed.

Only the memory-intensive stages (1, 2a, 2b, 3) were measured; every other
step is light-weight and, having no profile, simply honors ``-p`` (with a
warning so a genuinely new unmeasured dispatch site is visible). Steps the
shipped file itself documents as unmeasured - its ``not_measured`` block, e.g.
``linefit.fit`` pending Run C - honor ``-p`` silently; the warning is reserved
for sites that are genuinely new. The margin
(``N%`` of the budget or a fixed ``NG``/``NM``/``NT`` headroom; default 15%)
keeps slack for the parent process and allocator noise. A step whose worst task
does not fit the effective budget cannot be parallelized within it: warn and
run serial.

A :class:`MemoryPolicy` carries the decision surface (max ``-p``, budget,
margin, profiles), built once by the CLI. Call sites resolve through
:func:`workers_for`, which returns ``n_processes`` untouched when the policy is
``None`` - no budget, today's behavior exactly.

Memory sizes are parsed by :func:`parse_memory`: a bare number is gigabytes,
and a suffix (no space) selects the unit - ``G``/``g`` GB, ``M``/``m`` MB,
``T``/``t`` TB - all binary (1024-based) to match the MiB profiles, fractions
allowed (``'1.5G'``).

Zero third-party dependencies (stdlib plus ``common.io``) so the module
imports cheaply anywhere, including early CLI paths.
"""

import json
import math
import os

from campfire_pipeline.common.io import log

#: Binary unit multipliers, matching the MiB-based profiles.
GB = 1024 ** 3
MB = 1024 ** 2
TB = 1024 ** 4

_SUFFIX_MULT = {'g': GB, 'm': MB, 't': TB}

#: Margin used when the user does not give one: fifteen percent of the budget
#: (owner, 2026-12-09; was 10% before the stage1 size fit was adopted).
DEFAULT_MARGIN = '15%'

PROFILES_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'data', 'memory_profiles.json')

# Standalone detect-stuck steps run the same worker functions as the measured
# stage2a steps, so they resolve against those profiles instead of going
# unmeasured (plan step table: "same workers as the stage2a steps").
_STEP_ALIASES = {
    'detect-stuck.resample': 'stage2a.resample',
    'detect-stuck.plots': 'stage2a.plots',
}

_profiles_cache = None
_profiles_doc_cache = None


def _split_number_suffix(text):
    """Split ``'16G'`` / ``'1.5'`` into ``(16.0, 'g')`` / ``(1.5, '')``.

    No space is allowed between the number and a suffix. Raises ``ValueError``
    on anything that is not a (fractional) number optionally followed by one
    of G/M/T.
    """
    s = text.strip()
    if not s:
        raise ValueError('empty memory size')
    suffix = ''
    num = s
    if s[-1].lower() in _SUFFIX_MULT:
        suffix = s[-1].lower()
        num = s[:-1]
    if not num or num != num.strip():
        raise ValueError(
            f'invalid memory size {text!r}: no space between the number and '
            "its G/M/T suffix, e.g. '16G'")
    try:
        value = float(num)
    except ValueError:
        raise ValueError(
            f'invalid memory size {text!r}: use a number with an optional '
            "G/M/T suffix, e.g. '16', '16G', '512M', '2T'") from None
    return value, suffix


def parse_memory(text):
    """Parse a ``-mem`` value to bytes.

    A bare number - an ``int``/``float`` or a string of one - is gigabytes. A
    suffix (no space between number and suffix) selects the unit: ``G``/``g``
    -> GB, ``M``/``m`` -> MB, ``T``/``t`` -> TB. Units are binary (1024-based),
    matching the MiB profiles; fractional values are allowed (``'1.5G'``).
    Returns a positive ``int`` byte count; raises ``ValueError`` otherwise.
    """
    if isinstance(text, bool):
        raise ValueError(f'invalid memory budget {text!r}')
    if isinstance(text, (int, float)):
        value, suffix = float(text), ''
    elif isinstance(text, str):
        value, suffix = _split_number_suffix(text)
    else:
        raise ValueError(f'invalid memory budget {text!r}')
    if not math.isfinite(value) or value <= 0:
        raise ValueError(
            f'invalid memory budget {text!r}: must be a positive number')
    return int(value * _SUFFIX_MULT.get(suffix, GB))


def parse_margin(text, budget):
    """Parse the margin option to bytes: ``'N%'`` of *budget* or a fixed head.

    One option accepts both expressions. ``'N%'`` (fractional allowed, no space
    before the sign) takes that percent of the budget; ``'0%'`` is valid (no
    headroom). Anything else is a fixed headroom parsed by :func:`parse_memory`
    (``'2G'``, ``'512M'``, ``'2T'``, or a bare number = GB). A margin at or
    above the budget leaves nothing effective and :func:`resolve` sends the
    step serial.
    """
    if isinstance(text, bool):
        raise ValueError(f'invalid margin {text!r}')
    if isinstance(text, str):
        s = text.strip()
        if s.endswith('%'):
            num = s[:-1]
            try:
                pct = float(num) if num and num == num.strip() else None
            except ValueError:
                pct = None
            if pct is None or not 0 <= pct <= 100:
                raise ValueError(
                    f'invalid margin {text!r}: use "N%" of the budget (0-100) '
                    "or a fixed headroom like '2G'")
            return int(int(budget) * pct / 100)
    return parse_memory(text)


def _read_document(path):
    """The whole profiles document, or None when unreadable (with a warning)."""
    try:
        with open(path) as f:
            doc = json.load(f)
        steps = doc.get('steps') or {}
        if not isinstance(steps, dict):
            raise ValueError('steps is not a mapping')
        return doc
    except (OSError, ValueError) as exc:
        log(f'WARNING: could not read memory profiles from {path} ({exc}); '
            'all steps resolve as unmeasured')
        return None


def _read_profiles(path):
    return (_read_document(path) or {}).get('steps') or {}


def load_profiles(path=None):
    """The measured per-step profiles: ``{step: {'per_task_mb': ..., ...}}``.

    Reads the package-data ``memory_profiles.json`` and caches it. *path*
    loads an explicit file instead (tests, stale-file checks). A missing or
    unreadable file yields ``{}`` - every step then resolves as unmeasured
    (honoring ``-p``).
    """
    global _profiles_cache, _profiles_doc_cache
    if path is None:
        if _profiles_cache is None:
            _profiles_doc_cache = _read_document(PROFILES_FILE)
            _profiles_cache = (_profiles_doc_cache or {}).get('steps') or {}
        return _profiles_cache
    return _read_profiles(path)


def _documented_unmeasured(profiles):
    """Step ids the shipped profiles file lists in its ``not_measured`` block.

    Only the shipped data carries the list (identity check against the cache):
    explicit profile dicts - tests, stale-file checks - carry no list, so the
    unmeasured-step warning stays visible there.
    """
    if profiles is not _profiles_cache or _profiles_doc_cache is None:
        return set()
    return set(_profiles_doc_cache.get('not_measured') or {})


def _entry(step, profiles):
    """The profile entry for *step*, following the step aliases."""
    entry = profiles.get(step)
    if entry is None:
        entry = profiles.get(_STEP_ALIASES.get(step))
    return entry


def _per_task(step, profiles):
    """Worst-task peak for *step* in bytes, or None when unmeasured."""
    entry = _entry(step, profiles)
    if entry is None:
        return None
    return int(entry['per_task_mb']) * MB


def _estimate(step, profiles, input_bytes=None):
    """Per-task peak estimate for *step* in bytes, plus its basis.

    The basis is ``'per_task'`` - the measured worst-task peak - unless
    *input_bytes* (the largest input the step's tasks will see) is given and the
    profile carries a ``scale`` block, in which case it is the size fit
    ``intercept_mb + pad_mb + slope_mb_per_gib * GiB``: the stage1.detector1
    model the owner adopted on 2026-12-09, lifted by ``pad_mb`` (absent = 0)
    from the mean line to an envelope over its measured points. Returns
    ``(bytes, basis)`` or ``(None, None)`` when the step is unmeasured.
    """
    entry = _entry(step, profiles)
    if entry is None:
        return None, None
    scale = entry.get('scale')
    if input_bytes is not None and scale:
        gib = int(input_bytes) / 2 ** 30
        est = (scale['intercept_mb'] + scale.get('pad_mb', 0)
               + scale['slope_mb_per_gib'] * gib)
        return max(0, int(est)) * MB, 'scale'
    return int(entry['per_task_mb']) * MB, 'per_task'


def resolve(step, max_p, budget, margin, profiles=None, warned=None,
            input_bytes=None):
    """Worker count for one step under the memory budget.

    ``effective = budget - margin``; the count is
    ``min(max_p, max(1, floor(effective / per_task)))`` where *per_task* is the
    task peak estimate (:func:`_estimate`): the measured worst-task peak, or
    the step's size fit when *input_bytes* is given and the profile carries one.
    A step whose worst task exceeds *effective* cannot be parallelized within
    the budget: warn and return 1 (serial). A step with no profile (and no
    alias) honors *max_p* with a warning - unmeasured steps keep today's
    behavior - except steps the shipped profiles document as unmeasured (its
    ``not_measured`` block), which honor *max_p* silently.

    *profiles* defaults to the shipped package data. *warned*, when given, is
    a set of step ids already warned about - the policy passes one so each
    step warns at most once per run; without it, every call warns.
    """
    if profiles is None:
        profiles = load_profiles()
    max_p = int(max_p)
    per_task, _basis = _estimate(step, profiles, input_bytes)
    if per_task is None:
        documented = step in _documented_unmeasured(profiles)
        if not documented and (warned is None or step not in warned):
            log(f'WARNING: no memory profile for {step}; honoring -p ({max_p})')
        if warned is not None and not documented:
            warned.add(step)
        return max_p
    effective = int(budget) - int(margin)
    if per_task > effective:
        if warned is None or step not in warned:
            log(f'WARNING: {step}: task peak ~{per_task / GB:.1f}G does not '
                f'fit the effective budget ({effective / GB:.1f}G = budget - '
                f'margin); running serial')
            if warned is not None:
                warned.add(step)
        return 1
    return min(max_p, max(1, effective // per_task))


class MemoryPolicy:
    """One ``-mem`` decision surface: max ``-p``, budget, margin, profiles.

    Built once by the CLI from ``--processes`` / ``--memory`` /
    ``--memory-margin`` and passed into stage functions as an optional kwarg;
    call sites resolve through :func:`workers_for` (or :meth:`workers`, which
    also logs the decision). *budget* and *margin* are parsed by
    :func:`parse_memory` / :func:`parse_margin` (a bare number means GB);
    *margin* None means :data:`DEFAULT_MARGIN`. *profiles* None loads the
    package data.
    """

    def __init__(self, max_p, budget, margin=None, profiles=None):
        self.max_p = max(1, int(max_p))
        self.budget = parse_memory(budget)
        if margin is None:
            self.margin_text = DEFAULT_MARGIN
            self.margin = parse_margin(DEFAULT_MARGIN, self.budget)
        elif isinstance(margin, str):
            self.margin_text = margin.strip()
            self.margin = parse_margin(self.margin_text, self.budget)
        else:
            self.margin = parse_margin(margin, self.budget)
            self.margin_text = f'{self.margin / GB:g}G'
        self.profiles = load_profiles() if profiles is None else profiles
        self._warned = set()

    def workers(self, step, input_bytes=None, max_p=None):
        """Resolved worker count for one dispatch site of *step* (logged).

        *input_bytes* is the largest input the step's tasks will see - a dispatch
        batch can mix sizes, and the count must cover the worst task in it.
        *max_p* is this site's own ceiling (its ``n_processes``); the count
        never exceeds it nor the policy's ``-p``.
        """
        max_p = self.max_p if max_p is None else max(1, min(self.max_p, int(max_p)))
        n = resolve(step, max_p, self.budget, self.margin,
                    self.profiles, warned=self._warned,
                    input_bytes=input_bytes)
        per_task, basis = _estimate(step, self.profiles, input_bytes)
        if per_task:
            detail = (f', ~{per_task / GB:.1f}G/task'
                      + (' (size fit)' if basis == 'scale' else ''))
        else:
            detail = ', no profile: honors -p'
        log(f'{step}: {n} workers ({self.budget / GB:g}G budget'
            f' - {self.margin_text} margin{detail})')
        return n


def workers_for(step, n_processes, policy=None, input_bytes=None):
    """Worker count for one dispatch site of *step*.

    The call-site seam for the budget: a ``None`` policy returns *n_processes*
    untouched (today's behavior, no logging); otherwise the policy resolves the
    count against the profiles and logs the decision, e.g.
    ``stage2a.spec2: 6 workers (16G budget - 15% margin, ~2.1G/task)``.
    *input_bytes* (the largest input the tasks will see) selects the step's size
    fit when its profile carries one.

    *n_processes* stays a ceiling with a policy too: the count is at most
    ``min(n_processes, policy.max_p)``, and the budget can only lower it. The
    CLI builds the policy from the same ``-p`` it passes down, but a
    programmatic caller (or a site that caps by task count) can hand in a
    smaller ``n_processes``, and that smaller number must win.
    """
    if policy is None:
        return n_processes
    return policy.workers(step, input_bytes=input_bytes, max_p=n_processes)