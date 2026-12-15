"""macOS workers load jemalloc when the environment has it."""
import os

from campfire_pipeline.common import parallel


def _prefix(tmp_path, with_lib=True):
    lib = tmp_path / 'lib'
    lib.mkdir()
    if with_lib:
        (lib / 'libjemalloc.2.dylib').write_bytes(b'')
    return str(tmp_path)


def test_sets_the_library_on_macos(tmp_path):
    env = {}
    lib = parallel.enable_jemalloc_for_workers(env, 'darwin', _prefix(tmp_path))
    assert lib == os.path.join(str(tmp_path), 'lib', 'libjemalloc.2.dylib')
    assert env['DYLD_INSERT_LIBRARIES'] == lib


def test_nothing_off_macos(tmp_path):
    env = {}
    assert parallel.enable_jemalloc_for_workers(env, 'linux', _prefix(tmp_path)) is None
    assert env == {}


def test_nothing_without_the_library(tmp_path):
    env = {}
    assert parallel.enable_jemalloc_for_workers(
        env, 'darwin', _prefix(tmp_path, with_lib=False)) is None
    assert env == {}


def test_opt_out_and_existing_setting_are_respected(tmp_path):
    prefix = _prefix(tmp_path)
    env = {'CAMPFIRE_JEMALLOC': '0'}
    assert parallel.enable_jemalloc_for_workers(env, 'darwin', prefix) is None
    assert 'DYLD_INSERT_LIBRARIES' not in env
    env = {'DYLD_INSERT_LIBRARIES': '/other/lib.dylib'}
    assert parallel.enable_jemalloc_for_workers(env, 'darwin', prefix) is None
    assert env['DYLD_INSERT_LIBRARIES'] == '/other/lib.dylib'
