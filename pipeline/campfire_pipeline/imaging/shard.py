"""A run cut into shards: ``--shard K/N`` on ``process`` and ``combine``.

A phase works through a list of units in a fixed order: the exposures of a
filter for ``process``, and for ``combine`` the field's work units, which are
the blocks of a Roman region field's sky cells and a NIRCam or MIRI field's
tiles.
Shard K of N is every N-th unit, starting at the K-th. The N shards share no
unit and together hold them all, so N jobs given the same N and K = 1 ... N
do the phase once between them, and can run at the same time.

A shard never changes what is made. An exposure's outlier flags follow from
the selection, not from the unit that asks (``steps/outlier.py``), and every
unit is drizzled on its tiles' own grid. What a shard needs from an earlier
phase it checks and does not make: a ``combine`` shard stops when an
exposure it needs is not processed or aligned, or (for a field of tiles,
whose flag files the shards share and so never write) when a flag file or
the outlier flags of its exposures are not current.

Shards are balanced by count, not by work: a unit at the edge of a field
has fewer exposures.
"""


def parse_shard(text):
    """``(k, n)`` of ``'k/n'`` (``--shard 3/40``: the third of forty), or
    ``None`` for no shard."""
    if not text:
        return None
    try:
        k, n = (int(v) for v in str(text).split('/'))
    except ValueError:
        raise ValueError(
            f"shard '{text}': give it as K/N, e.g. 3/40") from None
    if not 1 <= k <= n:
        raise ValueError(f"shard '{text}': K runs from 1 to N")
    return k, n


def take(units, shard):
    """The units of *shard* ``(k, n)``: every n-th of *units*, starting at
    the k-th. All of them without a shard. *units* must be in an order
    every job agrees on."""
    units = list(units)
    if shard is None:
        return units
    k, n = shard
    return units[k - 1::n]


def shard_option(f):
    """``--shard K/N`` (``imaging/shard.py``)."""
    import click
    return click.option(
        '--shard', default=None, metavar='K/N',
        help='Only for a run on several nodes; one job needs none. Do the '
             'K-th of N shares of the work: the shares have nothing in '
             'common, so the N jobs can run at once.')(f)
