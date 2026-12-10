#!/usr/bin/env python3
"""Build ``campfire_pipeline/data/memory_profiles.json`` from the campaign records.

Phase 2 of the NIRSpec memory-limits plan. Reads every JSONL written by
``measure_nirspec_memory.py`` under ``<lab>/*/results/`` — Run A
(``<obs>.jsonl``, stage1 + stage2a samples over all four observations) and Run
B (``runB-*.jsonl``, stage2b + stage3 on an owner-approved source sample of two
observations) — and writes the static per-step profile table the ``-mem``
budget resolves against (Phase 3):

    n_workers = min(max_p, max(1, floor((budget - margin) / per_task_mb)))

Per step:

    per_task_mb   worst observed successful-task peak, worker floor included,
                  rounded up — the number resolve() divides the effective
                  budget by; conservative by construction;
    base_mb       minimum observed task peak (the lightest task): for light
                  steps essentially the worker preload baseline, for heavy
                  steps the floor of the step's tasks; context for log lines,
                  not budget arithmetic;
    scale         optional linear peak-vs-input-size fit, only for steps whose
                  peak genuinely tracks input size (stage1.detector1). Fitted
                  on the old-era programs only (owner, 2026-12-09): the dark
                  reference files set the baseline (6.8 GB for older programs,
                  3.4 GB for newer), so the fit covers the higher track and
                  over-predicts new-era usage by ~3.4 GiB - safe direction;
    plus task/failed counts, observation and campaign coverage, and the
    jwst/stcal/crds pins the numbers were measured under.

Failed tasks are excluded from peaks and counted. The pins make a stale file
visible: re-measure and re-run this builder when jwst/stcal change (no CI
guard — the file carries its own measurement metadata).

Usage:
    python pipeline/scripts/build_memory_profiles.py \
        [--lab /home/ataylor/campfire-memory-lab] \
        [--out pipeline/campfire_pipeline/data/memory_profiles.json]
"""

import argparse
import glob
import json
import math
import os
import sys

LAB_DEFAULT = '/home/ataylor/campfire-memory-lab'
REPO = os.path.abspath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), '..', '..'))
OUT_DEFAULT = os.path.join(REPO, 'pipeline', 'campfire_pipeline', 'data',
                           'memory_profiles.json')

# Plan-table order; steps with no data are simply absent, and any step found
# in the records but not listed here is appended in sorted order.
_STEP_ORDER = [
    'stage1.detector1', 'stage1.bkgsub',
    'stage2a.spec2', 'stage2a.fix_units', 'stage2a.resample', 'stage2a.plots',
    'stage2a.stuck', 'stage2a.stamp',
    'stage2b.bkgsub', 'stage2b.stamp', 'stage2b.plots',
    'stage3.spec3', 'stage3.optext', 'stage3.combine',
]

# What one task of each step consumes (the profile's 'input' field).
_STEP_INPUT = {
    'stage1.detector1': 'one uncal file (Detector1Pipeline)',
    'stage1.bkgsub': 'one rate file (background subtraction)',
    'stage2a.spec2': 'one rate file (Spec2Pipeline)',
    'stage2a.fix_units': 'one canonical row (unit fix)',
    'stage2a.resample': 'one canonical row (s2d resample)',
    'stage2a.plots': 'one source (stage2a plots)',
    'stage2a.stuck': 'one source (stuck-shutter analysis)',
    'stage2a.stamp': 'one canonical row (CFEXPGRP exp-group stamping)',
    'stage2b.bkgsub': 'one background-subtraction group (2-3 nod canonicals)',
    'stage2b.stamp': 'one canonical row (CFEXPGRP exp-group stamping)',
    'stage2b.plots': 'one source (bkgsub plots)',
    'stage3.spec3': 'one source x grating (Spec3Pipeline + 2d spectra)',
    'stage3.optext': 'one source x grating (optimal extraction)',
    'stage3.combine': 'one source x grating (combines its exp-group spectra)',
}

# Steps whose peak tracks input-file size: fit peak_mb ~ intercept + slope *
# input_gib. File size is a proxy for the cube (geometry matters too), so the
# fit is an estimate only — per_task_mb remains the fallback budget input.
_SCALED_STEPS = {'stage1.detector1': 'uncal file'}

# Owner finding (2026-12-09): the stage1 baseline is set by the NIRSpec dark
# reference files — 6.8 GB for older programs vs 3.4 GB for newer ones — which
# splits detector1 peaks into two tracks ~3.4 GiB apart at the same input size.
# The scale fit is therefore restricted to the old-era programs (the higher
# track); the fit then over-predicts new-era usage by ~3 GiB, a safe direction.
# Keyed by raw-tree program id (the label prefix jw0<pid>). per_task_mb stays
# the all-points worst case either way.
_OLD_ERA_PIDS = {'1914': 'aurora', '1810': 'bluejay', '2561': 'uncover',
                 '6368': 'capers'}
_NEW_ERA_PIDS = {'7076': 'ember', '9645': 'daje', '9214': 'spurs'}


def _pid_of(label):
    """Program id from a JWST uncal/rate label ('jw01914002001_...' -> '1914')."""
    if not label or not label.startswith('jw'):
        return None
    return label[2:7].lstrip('0')

# Budgeted steps with no campaign data yet (plan section 3); the resolver
# falls back for these. zfit and summary are serial and out of scope entirely.
_NOT_MEASURED = {
    'detect-stuck.resample': 'same worker function as stage2a.resample; the '
                             'standalone detect-stuck command was not run in '
                             'the campaign',
    'detect-stuck.plots': 'same worker function as stage2a.plots; the '
                          'standalone detect-stuck command was not run in the '
                          'campaign',
    'linefit.fit': 'raw multiprocessing.Pool today; measured in Run C after '
                   'its migration onto dispatch',
}


def _collect(lab):
    """Read every campaign JSONL under *lab*.

    Returns ``(step_data, campaigns)`` where *step_data* maps step id ->
    aggregated record lists and *campaigns* maps campaign name -> file/stage/
    observation/timestamp metadata. Campaign is the filename stem before the
    first ``-`` for ``run*`` files (runB-pass1 -> runB), else ``runA``.
    """
    step_data = {}
    campaigns = {}
    paths = sorted(glob.glob(os.path.join(lab, '*', 'results', '*.jsonl')))
    if not paths:
        raise SystemExit(f'no campaign JSONL files under {lab}/*/results/')

    for path in paths:
        base = os.path.basename(path)
        if base.startswith('run'):
            campaign = base.split('-', 1)[0]
        elif 'stage1-retest' in path:
            campaign = 'retest'
        else:
            campaign = 'runA'
        camp = campaigns.setdefault(campaign, {
            'files': [], 'stages': set(), 'observations': set(),
            'metas': [], 'timestamps': [],
        })
        camp['files'].append(
            f'{os.path.basename(os.path.dirname(os.path.dirname(path)))}/{base}')
        meta = None
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                ts = rec.get('timestamp')
                if ts:
                    camp['timestamps'].append(ts)
                rtype = rec.get('type')
                if rtype == 'run_meta':
                    meta = rec
                    camp['stages'].add(rec.get('stages') or '?')
                    camp['observations'].add(rec.get('obs') or '?')
                    camp['metas'].append(rec)
                elif rtype == 'task':
                    step = rec.get('step') or '?'
                    d = step_data.setdefault(step, {
                        'peaks': [], 'failed': [], 'no_peak': 0,
                        'obs': set(), 'campaigns': set(), 'sizes': [],
                    })
                    d['campaigns'].add(campaign)
                    d['obs'].add((meta or {}).get('obs') or '?')
                    if not rec.get('ok'):
                        d['failed'].append({
                            'obs': (meta or {}).get('obs'),
                            'error': (rec.get('error') or '?')[:100],
                        })
                        continue
                    kb = rec.get('peak_rss_kb') or -1
                    if kb <= 0:
                        d['no_peak'] += 1
                        continue
                    d['peaks'].append(kb)
                    total_bytes = sum((rec.get('sizes') or {}).values())
                    if total_bytes > 0:
                        d['sizes'].append((total_bytes, kb,
                                           rec.get('label') or ''))
    return step_data, campaigns


def _median(sorted_vals):
    n = len(sorted_vals)
    mid = n // 2
    if n % 2:
        return sorted_vals[mid]
    return (sorted_vals[mid - 1] + sorted_vals[mid]) / 2


def _linfit(xs, ys):
    """Least-squares y ~ a + b*x; returns (a, b, r2) or None."""
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    a = my - b * mx
    ss_res = sum((y - (a + b * x)) ** 2 for x, y in zip(xs, ys))
    ss_tot = sum((y - my) ** 2 for y in ys)
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else None
    return a, b, r2


def _r1(x):
    return round(x, 1)


def _envelope_pad(points, a, b):
    """Largest positive residual of *points* about ``a + b*x``, rounded up (MiB).

    The fit is a mean line, so roughly half its points sit above it; the
    resolver divides the budget by the estimate, so a line below a measured
    task can start one worker more than fits. Adding this pad to the intercept
    gives the parallel envelope that covers every measured fit point. Computed
    from the shipped (rounded) points and coefficients, so it is reproducible
    from the profile file alone.
    """
    worst = max(y - (a + b * x) for x, y in points)
    return max(0, math.ceil(worst))


def _step_entry(step, d):
    peaks = sorted(d['peaks'])
    n = len(peaks)
    entry = {
        'per_task_mb': math.ceil(peaks[-1] / 1024),
        'base_mb': peaks[0] // 1024,
        'peak_mb': {
            'min': _r1(peaks[0] / 1024),
            'median': _r1(_median(peaks) / 1024),
            'mean': _r1(sum(peaks) / n / 1024),
            'max': _r1(peaks[-1] / 1024),
        },
        'n_tasks': n,
        'n_failed': len(d['failed']),
        'observations': sorted(d['obs']),
        'campaigns': sorted(d['campaigns']),
        'input': _STEP_INPUT.get(step),
    }
    if d['no_peak']:
        entry['n_no_peak'] = d['no_peak']
    if step in _SCALED_STEPS and d['sizes']:
        # Era-filtered fit (owner, 2026-12-09): only old-era programs enter it
        # (see _OLD_ERA_PIDS); new-era points stay in the coverage fields
        # (per_task_mb etc.) but out of the line.
        fit_pts = sorted((sz / 2**30, kb / 1024)
                         for sz, kb, label in d['sizes']
                         if (_pid_of(label) or '') in _OLD_ERA_PIDS)
        if len(fit_pts) >= 2:
            a, b, r2 = _linfit([p[0] for p in fit_pts], [p[1] for p in fit_pts])
            points = [[round(x, 4), _r1(y)] for x, y in fit_pts]
            entry['scale'] = {
                'model': 'peak_mb ~ intercept_mb + slope_mb_per_gib * input_gib',
                'input': _SCALED_STEPS[step],
                'intercept_mb': _r1(a),
                'slope_mb_per_gib': _r1(b),
                # resolve() prices tasks at intercept + pad + slope*GiB: the
                # mean line lifted to cover every measured fit point.
                'pad_mb': _envelope_pad(points, _r1(a), _r1(b)),
                'r2': round(r2, 4) if r2 is not None else None,
                'n_fit_points': len(fit_pts),
                'fit_era': 'old-era programs: ' +
                           ', '.join(sorted(_OLD_ERA_PIDS.values())),
                'excluded_programs': {slug: pid for pid, slug
                                      in sorted(_NEW_ERA_PIDS.items())},
                'input_gib_range': [round(fit_pts[0][0], 3),
                                    round(fit_pts[-1][0], 3)],
                'points': points,
                'note': 'input-file size is a proxy for the cube: peaks also '
                        'vary with cube geometry (a 0.59 GiB uncal peaked '
                        'lower than a 0.15 GiB one), and readout pattern '
                        'splits the old era (2.075 GiB RAPID sits 1.8 GiB '
                        'below the line, 3.967 GiB RAPID 1.2 above). Adopted '
                        'stage1 budget model when the input size is known '
                        '(owner, 2026-12-09); per_task_mb stays the fallback '
                        'when it is not.',
            }
    return entry


def _pins(metas):
    """Scientific pins - the re-measure trigger: package versions + CRDS
    context. Single block when every campaign ran under the same pins (the
    normal case), else keyed by campaign. Git head / reduction_version are
    per-campaign build provenance and live in the campaign blocks, not here."""
    def key(m):
        return (json.dumps(m.get('packages') or {}, sort_keys=True),
                m.get('crds_context'))

    def block(m):
        pk = m.get('packages') or {}
        out = {name: pk.get(name) for name in (
            'campfire-pipeline', 'campfire-layout', 'jwst', 'stcal', 'crds',
            'numpy', 'scipy', 'astropy', 'stdatamodels', 'spectres', 'numba')}
        out['crds_context'] = m.get('crds_context')
        return out

    metas = [m for m in metas if m]
    if not metas:
        return None
    if len({key(m) for m in metas}) == 1:
        return block(metas[0])
    by_campaign = {}
    for m in metas:
        by_campaign.setdefault(m.get('campaign') or '?', m)
    return {c: block(m) for c, m in sorted(by_campaign.items())}


def main():
    ap = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    ap.add_argument('--lab', default=LAB_DEFAULT,
                    help='measurement lab root holding <obs>/results/*.jsonl')
    ap.add_argument('--out', default=OUT_DEFAULT,
                    help='profile JSON to write (package data)')
    args = ap.parse_args()

    step_data, campaigns = _collect(args.lab)

    # campaign metadata blocks
    camp_out = {}
    for name in sorted(campaigns):
        c = campaigns[name]
        metas = c['metas']
        block = {
            'files': sorted(c['files']),
            'stages': sorted(c['stages']),
            'observations': sorted(c['observations']),
            'window': [min(c['timestamps']), max(c['timestamps'])]
            if c['timestamps'] else None,
            'reduction_versions': sorted({m.get('reduction_version')
                                          for m in metas
                                          if m.get('reduction_version')}),
            'git_heads': sorted({(m.get('git') or {}).get('head')
                                 for m in metas
                                 if (m.get('git') or {}).get('head')}),
        }
        if name == 'runB':
            block['note'] = ('stage2b/stage3 measured on an owner-approved '
                             'source sample (8 sources per observation), not '
                             'the full source set; per-task peaks are '
                             'unbiased by the sampling, coverage of rare '
                             'source sizes is limited')
        camp_out[name] = block

    all_metas = [m for c in campaigns.values() for m in c['metas']]
    for m in all_metas:
        m['campaign'] = next(n for n, c in campaigns.items() if m in c['metas'])

    # steps, in plan order then any extras
    ordered = [s for s in _STEP_ORDER if s in step_data]
    ordered += sorted(s for s in step_data if s not in _STEP_ORDER)
    steps_out = {}
    for step in ordered:
        if step.startswith('UNMAPPED.'):
            print(f'WARNING: skipping unmapped step {step}', file=sys.stderr)
            continue
        if not step_data[step]['peaks']:
            print(f'WARNING: step {step} has no successful task peaks',
                  file=sys.stderr)
            continue
        steps_out[step] = _step_entry(step, step_data[step])
    for missing in _STEP_ORDER:
        if missing not in steps_out:
            print(f'WARNING: planned step {missing} has no campaign data',
                  file=sys.stderr)

    machine = {}
    if all_metas:
        m = max(all_metas, key=lambda m: m.get('timestamp') or '')
        machine = {'platform': m.get('platform'), 'python': m.get('python'),
                   'cpu_count': m.get('cpu_count')}

    profile = {
        'schema_version': 1,
        'generated_by': 'pipeline/scripts/build_memory_profiles.py',
        'units': 'MiB (1024-based; the kernel reports VmHWM in KiB)',
        'how_to_read': {
            'resolve': 'n_workers = min(max_p, max(1, floor((budget - '
                       'margin) / per_task_mb))); if per_task_mb exceeds the '
                       'effective budget, warn and run the step serial',
            'per_task_mb': 'worst observed successful-task peak including the '
                           'worker floor, rounded up; the number resolve() '
                           'divides the effective budget by',
            'base_mb': 'minimum observed task peak for the step - the least '
                       'memory any of its tasks occupied. For light steps that '
                       'is essentially the ~82 MiB worker preload baseline; for '
                       'heavy steps it is the lightest task, well above the '
                       'baseline. Context for log lines, not budget arithmetic',
        },
        'measurement': {
            'method': 'measure_nirspec_memory.py runs each real stage task '
                      'alone in a fresh forkserver worker (processes=1, '
                      'maxtasksperchild=1) and records that worker\'s '
                      'kernel-tracked peak RSS (VmHWM); one task per worker, '
                      'so each peak belongs to exactly one task and includes '
                      'the preload baseline as in production',
            'campaigns': camp_out,
            'pins': _pins(all_metas),
            'machine': machine,
            'caveats': [
                'Peaks are the task worker\'s kernel-tracked VmHWM, measured '
                'on Linux with the production forkserver start method; the '
                'preload baseline (~82 MiB worker floor) is included in '
                'every peak, as in production.',
                'Failed tasks are excluded from peaks and counted in '
                'n_failed. The five Run A stage2a.plots crashes are the known '
                'degenerate-data bug (ZScaleInterval on a fully masked '
                'source), out of scope per owner.',
                'Measured on Linux only. macOS workers spawn and re-import '
                'per task, so their floor is higher than these numbers for '
                'light steps; the profiles are a Linux-validated starting '
                'point there, not a guarantee.',
                'Re-measure and re-run this builder when the jwst/stcal/crds '
                'pins change; the pins block makes a stale file visible. No '
                'CI guard.',
            ],
        },
        'steps': steps_out,
        'not_measured': _NOT_MEASURED,
    }

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, 'w') as f:
        json.dump(profile, f, indent=2)
        f.write('\n')

    print(f'wrote {args.out}')
    print(f"  steps: {len(steps_out)}  "
          f"campaigns: {', '.join(sorted(camp_out))}")
    print(f"  {'step':<22} {'n':>4} {'fail':>4} {'per_task':>9} {'base':>6}")
    for step, e in steps_out.items():
        print(f"  {step:<22} {e['n_tasks']:>4} {e['n_failed']:>4} "
              f"{e['per_task_mb']:>8} MB {e['base_mb']:>5} MB")


if __name__ == '__main__':
    main()