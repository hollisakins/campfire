"""
What an imaging instrument is to the shared code: one description.

An :class:`Instrument` names the instrument and lists its steps in the order
they run, in two phases (``process`` on single exposures, ``combine`` on a
field's selection). A :class:`Step` says everything the shared code needs to
know about a step without running it:

- ``card``: the header card it stamps on an exposure it has done
  (``common/cfp.py``); ``None`` for a step that stamps none (``resample``
  stamps the mosaic).
- ``hashed``: the step has settings that change pixels, so it also stamps a
  hash of them and an exposure made under other settings is redone
  (``config.py``, "Imaging config hashes").
- ``enabled_default``: for a step a config can switch off with ``enabled``,
  what the step does when the config does not say. ``None`` for a step that
  always runs.
- ``hash_with``: other steps' sections the step also runs with, which join its
  hash: ``'bkg'`` (the whole section) or ``'bkg.mask'`` (one key of it).
- ``crds``: the step reads CRDS reference files, which are fetched before it
  is dispatched to worker processes.

The descriptions themselves are each instrument's (``<package>/instrument.py``)
and are found by name through ``campfire_pipeline.instruments``. They import
nothing but this module, so reading one costs nothing.
"""

import dataclasses


@dataclasses.dataclass(frozen=True)
class Step:
    name: str
    card: str = None
    hashed: bool = False
    enabled_default: bool = None
    hash_with: tuple = ()
    crds: bool = False

    def __post_init__(self):
        object.__setattr__(self, 'hash_with', tuple(self.hash_with))
        if (self.enabled_default is not None or self.hash_with) \
                and not self.hashed:
            raise ValueError(
                f"step {self.name!r}: enabled_default and hash_with are read "
                f"for the config hash, so the step must be hashed")
        if self.hashed and self.card is None:
            raise ValueError(
                f"step {self.name!r} is hashed but stamps no card to pair "
                f"the hash with")

    @property
    def hash_sections(self):
        """``hash_with`` as ``(step, key or None)`` pairs."""
        return [tuple(entry.split('.', 1)) if '.' in entry else (entry, None)
                for entry in self.hash_with]


# The align phase sits between process and combine and is run by its own
# function, not as a step of either chain; this is the card it stamps.
ALIGN_CARD = ('align', 'CFP_ALGN')


@dataclasses.dataclass(frozen=True)
class Instrument:
    name: str
    process: tuple
    combine: tuple

    def __post_init__(self):
        object.__setattr__(self, 'process', tuple(self.process))
        object.__setattr__(self, 'combine', tuple(self.combine))
        names = [s.name for s in self.steps]
        repeated = sorted({n for n in names if names.count(n) > 1})
        if repeated:
            raise ValueError(
                f"instrument {self.name!r} lists a step twice: {repeated}")
        cards = [s.card for s in self.steps if s.card is not None]
        repeated = sorted({c for c in cards if cards.count(c) > 1})
        if repeated:
            raise ValueError(
                f"instrument {self.name!r} has two steps stamping the same "
                f"card: {repeated}")
        known = set(names)
        for step in self.steps:
            for other, _ in step.hash_sections:
                if other not in known:
                    raise ValueError(
                        f"step {step.name!r} of {self.name!r} is hashed with "
                        f"{other!r}, which is not one of its steps")

    @property
    def steps(self):
        return self.process + self.combine

    def step(self, name):
        for step in self.steps:
            if step.name == name:
                return step
        raise KeyError(f"instrument {self.name!r} has no step {name!r}")

    @property
    def process_cards(self):
        """``[(step name, card)]`` of the process phase, in order."""
        return [(s.name, s.card) for s in self.process]

    @property
    def combine_cards(self):
        """``[(step name, card)]`` of the combine phase, in order."""
        return [(s.name, s.card) for s in self.combine]

    @property
    def cards(self):
        """Every step's ``(name, card)`` in the order of a full reduction,
        ``align`` between the two phases."""
        return self.process_cards + [ALIGN_CARD] + self.combine_cards

    @property
    def step_names(self):
        """Every name a single-step run accepts."""
        return [s.name for s in self.steps] + [ALIGN_CARD[0]]

    @property
    def crds_steps(self):
        return frozenset(s.name for s in self.steps if s.crds)
