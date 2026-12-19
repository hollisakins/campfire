"""model/model.json and what scripts/sync_model.py generates from it stay in step.

supabase/schemas/catalog.sql and python/campfire/model.json are generated from
the model file; a stale copy means the catalog views, their self-description
and the package's model no longer say the same thing. With a local database,
its catalog.model_* views are compared with the file too.
"""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

from ._localdb import requires_local_db, run_sql

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts' / 'sync_model.py'


def _load():
    spec = importlib.util.spec_from_file_location('sync_model', SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_generated_files_are_current():
    r = subprocess.run([sys.executable, str(SCRIPT), '--check'], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, f'{r.stderr.strip()}\nrun `python scripts/sync_model.py` and commit the result'


def test_package_mirror_is_the_model():
    mod = _load()
    mirror = json.loads(mod.PY_MIRROR.read_text())
    mirror.pop('_generated')
    assert mirror == json.loads(mod.MODEL.read_text())


@requires_local_db
def test_database_model_views_match_the_file():
    mod = _load()
    r = run_sql('\\pset tuples_only on\n\\pset format unaligned\n' + mod.DB_QUERY + ';\n', timeout=60)
    assert r.returncode == 0, r.stderr
    got = json.loads([line for line in r.stdout.splitlines() if line.startswith('{')][0])
    assert mod.db_differences(mod.load_model(), got) == []


@requires_local_db
def test_spectra_sync_carries_every_model_column():
    """`campfire sync` mirrors spectra from get_spectra_for_sync, and a model
    column missing from its payload is mirrored as NULL without complaint."""
    from campfire import model
    r = run_sql(
        '\\pset tuples_only on\n\\pset format unaligned\n'
        "SELECT jsonb_agg(DISTINCT k) FROM public.get_spectra_for_sync("
        "ARRAY(SELECT program_slug FROM programs), NULL, NULL, 50, false, true, NULL) g, "
        "jsonb_array_elements(g.spectra) e, jsonb_object_keys(e) k;\n",
        timeout=60,
    )
    assert r.returncode == 0, r.stderr
    keys = set(json.loads([line for line in r.stdout.splitlines() if line.startswith('[')][0]))
    assert keys, 'the seed has no spectra to sync'
    assert [c for c in model.column_names('spectra') if c not in keys] == []
