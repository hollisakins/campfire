"""Which sources of an MSA observation are reduced (``observations.toml``).

A mask often holds many more sources than anyone wants spectra of, and each one
costs as much to reduce as a target. Two optional keys of an observation limit
the sources, for every stage and every rerun:

``source_ids``
    The only sources to reduce.
``exclude_source_ids``
    Sources not to reduce, also when ``source_ids`` names them.

Either is a list of IDs, or a range ``{ min = 99000 }`` / ``{ min = 1, max = 99 }``
(both ends included), or a list of ranges. ``--source-ids`` picks among the
sources these keys allow and never adds to them, so that a rerun cannot bring an
excluded source back.

An excluded source is treated as if the mask did not hold it: a target that
shares its light with one is extracted rather than dropped as its duplicate
(``MetaFile.duplicate_sources``). Files an earlier run made of an excluded source
stay on disk; the summary leaves them out, and so does the ``campfire`` client
when it publishes, which reads the same keys (``campfire.deploy.config``).
"""

from dataclasses import dataclass
from math import inf
from typing import Optional, Tuple

import numpy as np

KEYS = ('source_ids', 'exclude_source_ids')


def _is_id(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_range(where, table):
    unknown = sorted(set(table) - {'min', 'max'})
    if unknown or not table:
        raise ValueError(f"{where}: a range has min, max or both"
                         + (f", not {', '.join(unknown)}" if unknown else ''))
    if not all(_is_id(v) for v in table.values()):
        raise ValueError(f"{where}: min and max must be integers")
    low, high = table.get('min', -inf), table.get('max', inf)
    if low > high:
        raise ValueError(f"{where}: min {low} is above max {high}")
    return low, high


def _parse(where, value):
    """The value of one key as a tuple of ``(first, last)`` ranges."""
    entries = value if isinstance(value, list) else [value]
    ranges = []
    for entry in entries:
        if isinstance(entry, dict):
            ranges.append(_parse_range(where, entry))
        elif _is_id(entry):
            ranges.append((entry, entry))
        else:
            raise ValueError(f"{where}: {entry!r} is neither an integer ID nor a "
                             f"range like {{ min = 99000 }}")
    return tuple(ranges)


def _within(ids, ranges):
    found = np.zeros(ids.shape, dtype=bool)
    for low, high in ranges:
        found |= (ids >= low) & (ids <= high)
    return found


def _label(ranges, most=5):
    def one(low, high):
        if low == high:
            return str(low)
        if high == inf:
            return f'{low} and up'
        return f'up to {high}' if low == -inf else f'{low} to {high}'
    text = ', '.join(one(*r) for r in ranges[:most])
    return text + (f' and {len(ranges) - most} more' if len(ranges) > most else '')


@dataclass(frozen=True)
class SourceSelection:
    """The sources to reduce; the default is all of them. ``sid in selection``
    and :meth:`mask` test IDs, and it is true when it leaves anything out."""

    only: Optional[Tuple[tuple, ...]] = None    # None: no source_ids key
    excluded: Tuple[tuple, ...] = ()

    @classmethod
    def from_config(cls, obs_name, section):
        """The selection of an ``observations.toml`` section."""
        only, excluded = (
            _parse(f"Observation '{obs_name}', {key}", section[key]) if key in section else None
            for key in KEYS)
        if only == ():
            raise ValueError(f"Observation '{obs_name}', source_ids: the list is empty; "
                             f"remove the key to reduce every source")
        return cls(only, excluded or ())

    def __bool__(self):
        return self.only is not None or bool(self.excluded)

    def mask(self, source_ids):
        """Boolean array: which of *source_ids* are reduced."""
        ids = np.asarray(source_ids)
        keep = np.ones(ids.shape, dtype=bool) if self.only is None else _within(ids, self.only)
        return keep & ~_within(ids, self.excluded)

    def __contains__(self, source_id):
        return bool(self.mask(int(source_id)))

    def __str__(self):
        parts = [] if self.only is None else [f'only {_label(self.only)}']
        if self.excluded:
            parts.append(f'not {_label(self.excluded)}')
        return '; '.join(parts) or 'all'
