"""``imaging/`` and ``common/`` do not import an imaging instrument's package.

Instruments depend on the shared packages, never the reverse
(``imaging/__init__.py``). A lazy import inside a function breaks that as much
as one at module top, so every ``import`` statement is read from the source.
"""

import ast
from pathlib import Path

import campfire_pipeline

_ROOT = Path(campfire_pipeline.__file__).parent
_INSTRUMENTS = ('nircam', 'miri', 'roman')      # the imaging instruments

# ``common/query.py`` reads NIRCam's filter lists to sort a download by channel.
_KNOWN = {('common/query.py', 'campfire_pipeline.nircam.constants')}


def _imports(path):
    tree = ast.parse(path.read_text(), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            yield node.module
            for alias in node.names:
                yield f'{node.module}.{alias.name}'


def _instrument_imports(package):
    found = set()
    for path in sorted((_ROOT / package).rglob('*.py')):
        rel = path.relative_to(_ROOT).as_posix()
        for name in _imports(path):
            parts = name.split('.')
            if (len(parts) > 1 and parts[0] == 'campfire_pipeline'
                    and parts[1] in _INSTRUMENTS):
                found.add((rel, '.'.join(parts[:3])))
    return found


def test_imaging_imports_no_instrument_package():
    assert _instrument_imports('imaging') == set()


def test_common_imports_no_instrument_package_but_the_known_one():
    assert _instrument_imports('common') - _KNOWN == set()


# What MIRI and Roman still take from NIRCam: the functions that run a step
# chain, and the command-line helpers. Both go when each instrument is one
# description run by shared code; nothing may be added here.
_STILL_FROM_NIRCAM = {
    ('miri/cli.py', 'campfire_pipeline.nircam.cli'),
    ('miri/orchestrate.py', 'campfire_pipeline.nircam.orchestrate'),
    ('roman/cli.py', 'campfire_pipeline.nircam.cli'),
    ('roman/orchestrate.py', 'campfire_pipeline.nircam.orchestrate'),
}


def test_miri_and_roman_import_nircam_only_for_the_runners_and_the_cli():
    found = {(rel, name) for package in ('miri', 'roman')
             for rel, name in _instrument_imports(package)
             if name.split('.')[1] == 'nircam' and name.count('.') == 2}
    assert found == _STILL_FROM_NIRCAM
