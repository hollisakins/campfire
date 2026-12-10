"""``common.memory`` - the -mem budget resolver (Phase 3 helper).

Covers the parsing forms, the resolve arithmetic and its edge cases (budget
below one task -> serial, budget above -p -> -p, unknown step, margin as % and
GB), the size-fit basis (per-task estimate from a step's ``scale`` block when
the input size is known), the policy object, the call-site seam, and
helper-level parity. The end-to-end "no -mem flag == today" parity test lands
with the CLI plumbing in Phase 5.
"""
import pytest

from campfire_pipeline.common import memory
from campfire_pipeline.common.memory import (
    GB, MB, TB, MemoryPolicy, load_profiles, parse_margin, parse_memory,
    resolve, workers_for,
)

# A tiny fake profile table so tests do not depend on the shipped numbers.
_FAKE = {
    'fake.big': {'per_task_mb': 27574},      # ~26.9 GiB, like detector1
    'fake.mid': {'per_task_mb': 2116},       # ~2.07 GiB, like spec2
    'fake.tiny': {'per_task_mb': 88},        # ~0.086 GiB, like a stamp step
    'stage2a.resample': {'per_task_mb': 272},
    'stage2a.plots': {'per_task_mb': 238},
}

# Same table plus one step carrying the shipped detector1 scale fit, so the
# size-fit basis can be tested without the package data.
_FAKE_SCALED = dict(_FAKE)
_FAKE_SCALED['fake.scaled'] = {
    'per_task_mb': 27574,
    'scale': {'intercept_mb': 6837.9, 'slope_mb_per_gib': 4929.1},
}


# -- parsing: -mem -----------------------------------------------------------

@pytest.mark.parametrize('text,expected', [
    ('16G', 16 * GB),
    ('16g', 16 * GB),
    ('16', 16 * GB),             # bare integer reads as GB
    ('1.5', int(1.5 * GB)),      # bare float reads as GB
    ('1.5G', int(1.5 * GB)),     # fractional GB
    (' 16G ', 16 * GB),          # outer whitespace tolerated
    ('1G', GB),
    ('512M', 512 * MB),          # M/m -> MB
    ('512m', 512 * MB),
    ('2T', 2 * TB),              # T/t -> TB
    ('2t', 2 * TB),
    ('0.5G', int(0.5 * GB)),
])
def test_parse_memory_accepts(text, expected):
    assert parse_memory(text) == expected


@pytest.mark.parametrize('text', [
    '16MB',     # two-letter suffix is not a spec (B is not a unit letter)
    '16 G',     # no space between number and suffix
    '16  G',    # ... nor several
    'abc', '', '0', '-4', '16 GG', 'G', '1.5.5G', 'inf',
])
def test_parse_memory_rejects(text):
    with pytest.raises(ValueError):
        parse_memory(text)


def test_parse_memory_accepts_numeric_types():
    assert parse_memory(16) == 16 * GB          # bare int -> GB
    assert parse_memory(1.5) == int(1.5 * GB)   # bare float -> GB


@pytest.mark.parametrize('text', [True, False, None, [16]])
def test_parse_memory_rejects_non_numbers(text):
    with pytest.raises(ValueError):
        parse_memory(text)


# -- parsing: margin ----------------------------------------------------------

@pytest.mark.parametrize('text,budget,expected', [
    ('10%', 100 * GB, 10 * GB),
    ('0%', 100 * GB, 0),
    ('7.5%', 100 * GB, int(100 * GB * 7.5 / 100)),
    ('2G', 100 * GB, 2 * GB),
    ('2', 100 * GB, 2 * GB),             # bare number reads as GB headroom
    ('512M', 100 * GB, 512 * MB),        # fixed headroom takes M/T too
    ('2T', 100 * GB, 2 * TB),
])
def test_parse_margin_accepts(text, budget, expected):
    assert parse_margin(text, budget) == expected


@pytest.mark.parametrize('text', ['abc', '-5%', '110%', '%', '2GB', '', '10 %'])
def test_parse_margin_rejects(text):
    with pytest.raises(ValueError):
        parse_margin(text, 100 * GB)


def test_parse_margin_numeric_is_gb():
    assert parse_margin(2, 100 * GB) == 2 * GB   # bare numeric margin -> GB


def test_margin_percent_scales_with_budget():
    # exact at 25%: 4G of 16G, 16G of 64G
    assert parse_margin('25%', 16 * GB) == 4 * GB
    assert parse_margin('25%', 64 * GB) == 16 * GB


# -- resolve: arithmetic ------------------------------------------------------

def test_resolve_divides_effective_by_per_task():
    # 16G budget, 10% margin -> 14.4G effective; 2.07G/task -> 6 workers
    budget = parse_memory('16G')
    margin = parse_margin('10%', budget)
    assert resolve('fake.mid', 8, budget, margin, _FAKE) == 6


def test_resolve_caps_at_max_p_when_budget_generous():
    budget = parse_memory('1024G')
    assert resolve('fake.tiny', 4, budget, 0, _FAKE) == 4


def test_resolve_max_p_always_wins_over_budget():
    # even a budget that would allow more workers never exceeds -p
    budget = parse_memory('4096G')
    for step in _FAKE:
        assert resolve(step, 3, budget, 0, _FAKE) <= 3


def test_resolve_task_beyond_budget_is_serial_and_warns(capsys):
    # 16G budget - 10% = 14.4G effective; a 26.9G task does not fit -> 1
    budget = parse_memory('16G')
    n = resolve('fake.big', 8, budget, parse_margin('10%', budget), _FAKE)
    assert n == 1
    out = capsys.readouterr().out
    assert 'WARNING' in out and 'serial' in out


def test_resolve_task_beyond_budget_warns_once_per_warned_set(capsys):
    budget = parse_memory('16G')
    warned = set()
    for _ in range(3):
        assert resolve('fake.big', 8, budget, 0, _FAKE, warned=warned) == 1
    out = capsys.readouterr().out
    assert out.count('WARNING') == 1
    assert 'fake.big' in warned


def test_resolve_without_warned_set_warns_every_call(capsys):
    budget = parse_memory('16G')
    resolve('fake.big', 8, budget, 0, _FAKE)
    resolve('fake.big', 8, budget, 0, _FAKE)
    assert capsys.readouterr().out.count('WARNING') == 2


def test_resolve_unknown_step_honors_max_p_and_warns(capsys):
    n = resolve('no.such.step', 5, parse_memory('16G'), 0, _FAKE)
    assert n == 5
    out = capsys.readouterr().out
    assert 'WARNING' in out and 'no memory profile' in out


def test_resolve_margin_as_fixed_gb():
    budget = parse_memory('16G')
    # 16G - 2G fixed = 14G effective; 2.07G/task -> 6
    assert resolve('fake.mid', 8, budget, parse_margin('2G', budget), _FAKE) == 6


def test_resolve_zero_margin_uses_full_budget():
    budget = parse_memory('16G')
    # 16G effective; 2.07G/task -> 7
    assert resolve('fake.mid', 8, budget, 0, _FAKE) == 7


def test_resolve_detect_stuck_aliases_to_stage2a():
    # detect-stuck.resample runs the stage2a.resample worker -> its profile.
    # max_p above what the budget allows so a broken alias (unknown step ->
    # max_p) would give a different answer than the aliased profile.
    budget = parse_memory('16G')
    assert resolve('detect-stuck.resample', 100, budget, 0, _FAKE) == 60
    assert resolve('detect-stuck.resample', 100, budget, 0, _FAKE) == \
        resolve('stage2a.resample', 100, budget, 0, _FAKE)
    assert resolve('detect-stuck.plots', 100, budget, 0, _FAKE) == \
        resolve('stage2a.plots', 100, budget, 0, _FAKE)


# -- policy -------------------------------------------------------------------

def test_policy_defaults_to_fifteen_percent_margin():
    p = MemoryPolicy(4, '16G', profiles=_FAKE)
    assert p.max_p == 4
    assert p.budget == parse_memory('16G')
    assert p.margin == parse_margin('15%', p.budget)
    assert p.margin_text == '15%'


def test_policy_parses_string_and_numeric_forms():
    # string budget/margin go through parse_memory / parse_margin
    assert MemoryPolicy(4, '16G', '25%', _FAKE).margin == 4 * GB
    assert MemoryPolicy(4, '16G', '2G', _FAKE).margin == 2 * GB
    assert MemoryPolicy(4, '16G', '512M', _FAKE).margin == 512 * MB
    assert MemoryPolicy(4, '16G', '0%', _FAKE).margin == 0
    # a bare numeric budget/margin reads as GB (no suffix)
    assert MemoryPolicy(4, 16, profiles=_FAKE).budget == 16 * GB
    assert MemoryPolicy(4, 16, 2, _FAKE).margin == 2 * GB


def test_policy_max_p_is_at_least_one():
    assert MemoryPolicy(0, '16G', profiles=_FAKE).max_p == 1
    assert MemoryPolicy(-3, '16G', profiles=_FAKE).max_p == 1


def test_policy_workers_resolves_and_logs(capsys):
    p = MemoryPolicy(8, '16G', profiles=_FAKE)
    assert p.workers('fake.mid') == 6
    out = capsys.readouterr().out
    assert 'fake.mid: 6 workers' in out and '16G budget' in out


def test_policy_workers_warns_once_across_calls(capsys):
    p = MemoryPolicy(8, '16G', profiles=_FAKE)
    assert p.workers('fake.big') == 1
    assert p.workers('fake.big') == 1
    assert capsys.readouterr().out.count('WARNING') == 1


def test_policy_invalid_budget_raises():
    with pytest.raises(ValueError):
        MemoryPolicy(4, '16MB', profiles=_FAKE)


# -- call-site seam -----------------------------------------------------------

def test_workers_for_none_policy_is_untouched():
    # no budget -> exactly today's behavior, whatever -p is
    for p in (1, 4, 16):
        assert workers_for('fake.mid', p, None) == p


def test_workers_for_with_policy_resolves():
    policy = MemoryPolicy(8, '16G', profiles=_FAKE)
    assert workers_for('fake.mid', 8, policy) == 6


def test_workers_for_site_n_processes_stays_the_ceiling():
    # A roomy budget must not lift a site above the n_processes it was given,
    # even when the policy was built with a larger -p (programmatic callers).
    policy = MemoryPolicy(16, '256G', '0%', _FAKE)
    assert workers_for('fake.mid', 2, policy) == 2
    assert workers_for('fake.tiny', 1, policy) == 1
    # ... nor above the policy's own -p when the site passes more
    assert workers_for('fake.tiny', 64, policy) == 16
    # unmeasured steps honor the smaller ceiling too
    assert workers_for('never.measured', 3, policy) == 3


# -- size-fit basis ------------------------------------------------------------

def test_resolve_size_fit_replaces_worst_case_when_size_known():
    budget = parse_memory('64G')
    small = int(0.147 * GB)   # PRISM-class uncal: line ~7.4G
    big = int(3.967 * GB)     # worst config: line ~25.8G
    # static worst case (~26.9G) would allow 2 workers at 64G, no margin
    assert resolve('fake.scaled', 64, budget, 0, _FAKE_SCALED) == 2
    # with the size the fit prices the actual task: 8 workers for PRISM-class
    assert resolve('fake.scaled', 64, budget, 0, _FAKE_SCALED,
                   input_bytes=small) == 8
    # ... and 2 for the worst config, same as static
    assert resolve('fake.scaled', 64, budget, 0, _FAKE_SCALED,
                   input_bytes=big) == 2


def test_resolve_size_fit_ignored_without_size_or_scale_block():
    budget = parse_memory('64G')
    # no size -> worst case even for a scaled step
    assert resolve('fake.scaled', 64, budget, 0, _FAKE_SCALED,
                   input_bytes=None) == 2
    # a step with no scale block ignores the size it is given
    assert resolve('fake.mid', 64, budget, 0, _FAKE_SCALED,
                   input_bytes=int(0.147 * GB)) == \
        resolve('fake.mid', 64, budget, 0, _FAKE_SCALED)


def test_size_fit_pad_lifts_the_estimate():
    padded = {'fake.scaled': {
        'per_task_mb': 27574,
        'scale': {'intercept_mb': 6837.9, 'slope_mb_per_gib': 4929.1,
                  'pad_mb': 1180}}}
    budget = parse_memory('64G')
    big = int(3.967 * GB)
    # 0% margin at 53G: the bare line (~25.8G) admits 2 workers, but the
    # measured 3.967 GiB peak is ~26.9G; the padded envelope admits 1
    assert resolve('fake.scaled', 64, parse_memory('53G'), 0, _FAKE_SCALED,
                   input_bytes=big) == 2
    assert resolve('fake.scaled', 64, parse_memory('53G'), 0, padded,
                   input_bytes=big) == 1
    # PRISM-class at 64G: line ~7.4G -> 8, envelope ~8.5G -> 7
    small = int(0.147 * GB)
    assert resolve('fake.scaled', 64, budget, 0, padded,
                   input_bytes=small) == 7


def test_workers_for_size_fit_selects_scale_basis(capsys):
    policy = MemoryPolicy(64, '64G', '0%', _FAKE_SCALED)
    assert workers_for('fake.scaled', 64, policy,
                       input_bytes=int(0.147 * GB)) == 8
    assert '(size fit)' in capsys.readouterr().out


# -- shipped profiles ---------------------------------------------------------

def test_shipped_profiles_load_and_have_the_expected_shape():
    profiles = load_profiles(memory.PROFILES_FILE)
    assert 'stage1.detector1' in profiles
    assert 'stage3.combine' in profiles
    for step, entry in profiles.items():
        assert isinstance(entry['per_task_mb'], int) and entry['per_task_mb'] > 0


def test_shipped_detector1_is_the_binding_constraint():
    profiles = load_profiles(memory.PROFILES_FILE)
    biggest = max(profiles.items(), key=lambda kv: kv[1]['per_task_mb'])
    assert biggest[0] == 'stage1.detector1'


def test_resolve_with_shipped_profiles_realistic_budget(capsys):
    # 32G budget - 15% default = 27.2G effective; detector1 ~26.9G -> 1 worker
    budget = parse_memory('32G')
    profiles = load_profiles(memory.PROFILES_FILE)
    margin = parse_margin(memory.DEFAULT_MARGIN, budget)
    n = resolve('stage1.detector1', 8, budget, margin, profiles)
    assert n == 1
    # a light step parallelizes under the same budget
    light = resolve('stage2a.stamp', 8, budget, margin, profiles)
    assert light > 1


def test_shipped_detector1_scale_is_the_old_era_fit():
    profiles = load_profiles(memory.PROFILES_FILE)
    scale = profiles['stage1.detector1']['scale']
    assert scale['intercept_mb'] == pytest.approx(6837.9, abs=0.5)
    assert scale['slope_mb_per_gib'] == pytest.approx(4929.1, abs=0.5)
    assert scale['r2'] > 0.97
    assert scale['n_fit_points'] == 20
    assert scale['input_gib_range'] == [0.147, 3.967]
    # new-era programs (smaller darks) are excluded from the fit
    assert set(scale['excluded_programs']) == {'ember', 'daje', 'spurs'}
    assert 'old-era' in scale['fit_era']


def test_shipped_detector1_envelope_covers_every_fit_point():
    # The estimate resolve() divides by must never undercut a measured task.
    scale = load_profiles(memory.PROFILES_FILE)['stage1.detector1']['scale']
    assert scale['pad_mb'] > 0
    profiles = {'s': {'per_task_mb': 1, 'scale': scale}}
    for gib, peak_mb in scale['points']:
        est, basis = memory._estimate('s', profiles, int(gib * 2 ** 30))
        assert basis == 'scale'
        # int() truncation in _estimate costs < 1 MiB
        assert est / MB >= peak_mb - 1


def test_resolve_shipped_detector1_size_fit_at_64g():
    budget = parse_memory('64G')
    profiles = load_profiles(memory.PROFILES_FILE)
    margin = parse_margin(memory.DEFAULT_MARGIN, budget)  # 9.6G -> 54.4G eff
    # PRISM-class uncal: envelope ~8.5G -> 6 workers (static would give 2)
    assert resolve('stage1.detector1', 128, budget, margin, profiles,
                   input_bytes=int(0.147 * GB)) == 6
    # worst config: envelope ~26.9G -> 2 workers
    assert resolve('stage1.detector1', 128, budget, margin, profiles,
                   input_bytes=int(3.967 * GB)) == 2
    # no size known: static worst case backstops
    assert resolve('stage1.detector1', 128, budget, margin, profiles) == 2


def test_missing_profile_file_degrades_to_unmeasured(tmp_path, capsys):
    got = memory._read_profiles(str(tmp_path / 'nope.json'))
    assert got == {}
    assert 'WARNING' in capsys.readouterr().out