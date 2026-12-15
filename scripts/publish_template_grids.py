#!/usr/bin/env python3
"""Build zfit's default template grids and publish them for download.

    python scripts/publish_template_grids.py [--dry-run]

Run it in the PR that changes what the grids contain: the continuum SEDs,
SFHZ_GRID_VERSION, SFHZ_STELLAR_FILE or a [nirspec.template_grids.*] entry of
config_default.toml (anything that changes a grid's fingerprint).
pipeline/tests/test_zfit_templates.py fails until it has run.

It builds every default grid (which needs bagpipes with the stellar grids
SFHZ_STELLAR_FILE names), uploads them as assets of a GitHub Release tagged
templates-<id>, where <id> is a hash of the grids' fingerprints, and writes
pipeline/campfire_pipeline/data/template_grids.json with each grid's URL and
SHA-256. Commit that file. The tag points at HEAD, which must be pushed.

A release that already exists is never changed: its assets are checked
against what was just built, and the run stops if they differ. Releases
published here are marked not-latest, so the repository's latest release
stays a pipeline one.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import tomllib

REPO = 'hollisakins/campfire'
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, 'pipeline', 'campfire_pipeline', 'data')


def sh(*args, check=True):
    return subprocess.run(args, check=check, capture_output=True, text=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--dry-run', action='store_true',
                        help='Build and report, but upload and write nothing.')
    args = parser.parse_args()

    sys.path[:0] = [os.path.join(ROOT, 'pipeline'), os.path.join(ROOT, 'layout')]
    from campfire_pipeline.nirspec import templates as T

    with open(os.path.join(DATA, 'config_default.toml'), 'rb') as f:
        grid_configs = tomllib.load(f)['nirspec']['template_grids']

    head = sh('git', '-C', ROOT, 'rev-parse', 'HEAD').stdout.strip()
    if not args.dry_run and not sh('git', '-C', ROOT, 'branch', '-r', '--contains',
                                   head).stdout.strip():
        sys.exit(f"HEAD {head[:8]} is not pushed; push it first (the tag points at it)")

    work = tempfile.mkdtemp(prefix='template-grids-')
    grids = []
    for name, grid_config in grid_configs.items():
        spec = T.sfhz_grid_spec(grid_config)
        fingerprint = T.sfhz_fingerprint(spec)
        asset = f"sfhz_{name}_{fingerprint[:12]}.pickle"
        path = os.path.join(work, asset)
        print(f"=== building '{name}' ({fingerprint[:12]})")
        T.make_sfhz_template_grid(**spec, output_file=path)
        grids.append({'name': name, 'fingerprint': fingerprint, 'asset': asset,
                      'path': path, 'sha256': sha256(path),
                      'bytes': os.path.getsize(path)})

    set_id = hashlib.sha256(
        ''.join(sorted(g['fingerprint'] for g in grids)).encode()).hexdigest()[:12]
    tag = f"templates-{set_id}"
    base = f"https://github.com/{REPO}/releases/download/{tag}"

    existing = sh('gh', 'release', 'view', tag, '--repo', REPO, '--json', 'assets',
                  check=False)
    if existing.returncode == 0:
        assets = {a['name']: a for a in json.loads(existing.stdout)['assets']}
        for g in grids:
            a = assets.get(g['asset'])
            if a is None:
                sys.exit(f"release {tag} exists without {g['asset']}; investigate by hand")
            digest = (a.get('digest') or '').removeprefix('sha256:')
            if digest and digest != g['sha256']:
                sys.exit(f"{g['asset']} in release {tag} differs from the grid just "
                         "built: the build isn't reproducible here (another bagpipes?)")
        print(f"release {tag} already exists with these grids")
    elif args.dry_run:
        print(f"would create release {tag} at {head[:8]} with "
              + ', '.join(g['asset'] for g in grids))
    else:
        notes = os.path.join(work, 'notes.md')
        with open(notes, 'w') as f:
            f.write(f"Template grids for `cfpipe nirspec zfit`, built from "
                    f"{T.SFHZ_STELLAR_FILE} by `scripts/publish_template_grids.py` "
                    f"at {head[:8]}. `cfpipe` downloads them by fingerprint and "
                    "checks their SHA-256 (`campfire_pipeline/data/"
                    "template_grids.json`).\n\n| grid | fingerprint | SHA-256 |\n"
                    "|---|---|---|\n")
            for g in grids:
                f.write(f"| {g['name']} | `{g['fingerprint']}` | `{g['sha256']}` |\n")
        sh('gh', 'release', 'create', tag, '--repo', REPO, '--target', head,
           '--title', f"zfit template grids {set_id}", '--notes-file', notes,
           '--latest=false', *[g['path'] for g in grids])
        print(f"created release {tag}")

    published = {
        'release': tag,
        'stellar_file': T.SFHZ_STELLAR_FILE,
        'grids': {g['fingerprint']: {'name': g['name'], 'url': f"{base}/{g['asset']}",
                                     'sha256': g['sha256'], 'bytes': g['bytes']}
                  for g in grids},
    }
    for g in grids:
        print(f"{g['name']:>7}  {g['bytes'] / 1e6:6.1f} MB  {g['sha256'][:16]}")
    if args.dry_run:
        print(f"would write {os.path.relpath(T.PUBLISHED_GRIDS_FILE, ROOT)}")
        return
    with open(T.PUBLISHED_GRIDS_FILE, 'w') as f:
        json.dump(published, f, indent=2)
        f.write('\n')
    print(f"wrote {os.path.relpath(T.PUBLISHED_GRIDS_FILE, ROOT)}; commit it")


if __name__ == '__main__':
    main()
