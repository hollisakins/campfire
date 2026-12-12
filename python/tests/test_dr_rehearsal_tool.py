"""The pure parts of the local release rehearsal (scripts/dr_rehearsal): how it
finds the local stack and what it refuses. No stack is needed."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[2] / 'scripts' / 'dr_rehearsal'


def _load(name):
    spec = importlib.util.spec_from_file_location(f'dr_rehearsal_{name}', TOOL / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module      # dataclasses look their module up by name
    spec.loader.exec_module(module)
    return module


stack = _load('stack')

LOCAL = {'API_URL': 'http://127.0.0.1:54321', 'DB_URL': 'postgresql://postgres:postgres@127.0.0.1:54322/postgres',
         'ANON_KEY': 'anon', 'SERVICE_ROLE_KEY': 'service', 'STORAGE_S3_URL': 'http://127.0.0.1:54321/storage/v1/s3',
         'S3_PROTOCOL_ACCESS_KEY_ID': 'id', 'S3_PROTOCOL_ACCESS_KEY_SECRET': 'secret', 'S3_PROTOCOL_REGION': 'local'}


def test_status_is_read_as_json_or_as_assignments():
    as_json = 'notice\n' + json.dumps(LOCAL) + '\nA new version of Supabase CLI is available\n'
    as_lines = '\n'.join(f'{k}="{v}"' for k, v in LOCAL.items()) + '\nStopped services: [x]\n'
    assert stack.parse_status(as_json) == LOCAL
    assert stack.parse_status(as_lines) == LOCAL
    assert stack.parse_status('supabase is not running\n') == {}


def test_a_local_stack_is_accepted_and_its_keys_stay_out_of_its_repr():
    s = stack.stack_from(LOCAL)
    assert s.api_url == 'http://127.0.0.1:54321' and s.s3_region == 'local'
    assert 'service' not in repr(s) and 'secret' not in repr(s) and 'postgres:postgres' not in repr(s)


@pytest.mark.parametrize('key, value', [
    ('DB_URL', 'postgresql://postgres:pw@db.campfire-jwst.org:5432/postgres'),
    ('API_URL', 'https://campfire-api.hollisakins.com'),
    ('STORAGE_S3_URL', 'https://osn.example.org'),
])
def test_anything_not_on_this_machine_is_refused(key, value):
    with pytest.raises(stack.StackError, match='not this machine'):
        stack.stack_from({**LOCAL, key: value})


def test_a_stack_that_is_not_running_is_an_error_naming_what_is_missing():
    with pytest.raises(stack.StackError, match='SERVICE_ROLE_KEY'):
        stack.stack_from({k: v for k, v in LOCAL.items() if k != 'SERVICE_ROLE_KEY'})


def test_sidecars_go_where_the_portal_reads_them():
    rehearse = _load('rehearse')
    synth = _load('synth')
    path = 'spectra/glass/glass_prism_clear_320085_spec.fits'
    lines = 'data/products/nirspec/glass/glass_prism_clear_320085_lines.json'
    # the line fit is registered on OSN under its canonical key; the others are read at the spectrum's own path
    assert rehearse.sidecar_keys(path, {lines}) == [
        'spectra/glass/glass_prism_clear_320085_spec.json', 'spectra/glass/glass_prism_clear_320085_spec_1d.json',
        'spectra/glass/glass_prism_clear_320085_zfit.json', lines]
    body = json.loads(synth.spectrum_sidecar('spectra/glass/glass_prism_clear_320085_zfit.json'))
    assert {'redshift', 'z_grid', 'chi2_grid'} <= set(body)
    with pytest.raises(ValueError):
        synth.spectrum_sidecar('spectra/glass/glass_prism_clear_320085_spec.fits')


def test_the_env_file_is_never_written_inside_the_repository(tmp_path):
    for inside in (stack.REPO / 'web' / '.env.local', stack.REPO / 'local.env', stack.REPO):
        with pytest.raises(stack.StackError, match='inside the repository'):
            stack.outside_repo(inside)
    assert stack.outside_repo(tmp_path / 'local.env') == (tmp_path / 'local.env').resolve()
