"""
The imaging instruments, by name.

``get('miri')`` is MIRI's :class:`~campfire_pipeline.imaging.instrument.Instrument`.
A description is imported the first time it is asked for. The name is the one a
field carries (``field.instrument``) and the command group
(``cfpipe <name>``); the package differs for Roman, and HST's holds two.
"""

from importlib import import_module

_PACKAGES = {
    'nircam': 'nircam',
    'miri': 'miri',
    'romanwfi': 'roman',
    'acswfc': 'hst',
    'wfc3ir': 'hst',
}

NAMES = tuple(_PACKAGES)


def get(name):
    try:
        package = _PACKAGES[name]
    except KeyError:
        raise ValueError(
            f"no imaging instrument {name!r}; known: {', '.join(NAMES)}"
        ) from None
    module = import_module(f'campfire_pipeline.{package}.instrument')
    # a package of several instruments (HST) lists them by name
    several = getattr(module, 'INSTRUMENTS', None)
    return several[name] if several else module.INSTRUMENT


def of(field):
    """The instrument of *field* (NIRCam for an object that names none)."""
    return get(getattr(field, 'instrument', 'nircam'))
