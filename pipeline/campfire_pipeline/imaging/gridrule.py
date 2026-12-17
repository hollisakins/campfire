"""A grid made by rule: square-stepped tiles on one tangent plane.

``fields.toml`` declares the plane and the tile size; the rule names the
tiles and places them::

    [cosmos.tiling.cos]
    scheme = 1
    tangent_point = [150.1163, 2.2010]
    rotation = 0                    # optional
    pixel_scale = "30mas"
    naxis = [20000, 20000]
    overlap = 400

**Scheme 1.** With ``N = naxis`` and ``S = N - overlap`` (the step), tile
``(ix, iy)`` has, at the grid's pixel scale and in FITS 1-indexed pixels, ::

    crpix = N/2 + 0.5 - S * (ix - 50, iy - 50)

and is named ``<grid>x<ix>y<iy>`` with two-digit indices. So the tangent
point is the center of tile ``x50y50``, at a pixel corner, and the grid has
no declared extent: a tile exists when it is named. Indices run 00 to 99.

A changed rule is a new scheme number, never a change to an existing one:
mosaics are named by tile, so a name must keep meaning the same pixels.

**Nesting.** A tile at a coarser scale is an exact binning of the tile at
the grid's scale when the pixel edges coincide, which needs ``N/2`` and ``S``
to be multiples of the binning. The loader requires that for 2 and 4 (60 and
120 mas from 30), and :meth:`GridRule.check_scale` refuses any other scale
at which the tiles would not sit on whole pixels.
"""

import re
from dataclasses import dataclass
from fractions import Fraction

SCHEMES = (1,)
CENTER = 50
INDEX_MAX = 99
NEST = (2, 4)
RULE_KEYS = {'scheme', 'tangent_point', 'rotation', 'pixel_scale', 'naxis',
             'overlap'}

_SCALE_RE = re.compile(r'^(\d+)mas$')
_GRID_NAME_RE = re.compile(r'^[A-Za-z][A-Za-z0-9]*$')
_TILES_RE = re.compile(
    r'^(?P<grid>[A-Za-z][A-Za-z0-9]*)'
    r'x(?P<x0>\d\d)(?:-(?P<x1>\d\d))?y(?P<y0>\d\d)(?:-(?P<y1>\d\d))?$')


@dataclass(frozen=True)
class GridRule:
    """One grid by rule. ``naxis`` and ``overlap`` are ``(x, y)`` in pixels
    of ``pixel_scale`` (``'30mas'``)."""
    name: str
    scheme: int
    tangent_point: tuple
    rotation: float
    pixel_scale: str
    naxis: tuple
    overlap: tuple

    @property
    def step(self):
        return tuple(n - o for n, o in zip(self.naxis, self.overlap))

    @property
    def central_tile(self):
        return self.tile_name(CENTER, CENTER)

    def tile_name(self, ix, iy):
        return f'{self.name}x{int(ix):02d}y{int(iy):02d}'

    def index(self, tile):
        """``(ix, iy)`` of *tile*, or ``None`` if it is not one tile of this
        grid."""
        m = _TILES_RE.match(str(tile))
        if not m or m['grid'] != self.name or m['x1'] or m['y1']:
            return None
        return int(m['x0']), int(m['y0'])

    def names(self, tile):
        """True if *tile* is one tile of this grid, or a range of them."""
        m = _TILES_RE.match(str(tile))
        return bool(m and m['grid'] == self.name)

    def expand(self, name):
        """The tile names *name* gives, in x then y order: ``cosx50y50`` is
        one tile, ``cosx49-51y50-52`` the nine of that block (inclusive)."""
        m = _TILES_RE.match(str(name))
        if not m or m['grid'] != self.name:
            raise ValueError(f"'{name}' is not a tile or range of grid "
                             f"'{self.name}' (e.g. {self.central_tile}, "
                             f"{self.name}x49-51y50-52)")
        xs = (int(m['x0']), int(m['x1'] or m['x0']))
        ys = (int(m['y0']), int(m['y1'] or m['y0']))
        if xs[1] < xs[0] or ys[1] < ys[0]:
            raise ValueError(f"'{name}': a range runs low to high")
        return [self.tile_name(ix, iy)
                for ix in range(xs[0], xs[1] + 1)
                for iy in range(ys[0], ys[1] + 1)]

    def crpix(self, ix, iy):
        """FITS 1-indexed ``crpix`` of tile ``(ix, iy)`` at the grid's
        pixel scale."""
        return [n / 2 + 0.5 - s * (i - CENTER)
                for n, s, i in zip(self.naxis, self.step, (ix, iy))]

    def tile(self, tile):
        """*tile* as a ``fields.toml`` tile table: ``tangent_point``,
        ``rotation`` and one grid at the rule's pixel scale."""
        index = self.index(tile)
        if index is None:
            raise ValueError(f"'{tile}' is not a tile of grid '{self.name}' "
                             f"(e.g. {self.central_tile})")
        return {
            'tangent_point': list(self.tangent_point),
            'rotation': self.rotation,
            self.pixel_scale: {'crpix': self.crpix(*index),
                               'naxis': list(self.naxis)},
        }

    def check_scale(self, pixel_scale):
        """``None`` if the grid's tiles sit on whole pixels at *pixel_scale*
        (``'60mas'``), with their edges on the pixel edges of the grid's own
        scale; else a sentence saying why not."""
        ratio = (Fraction(_mas(self.pixel_scale))
                 / Fraction(_mas(pixel_scale)))
        for axis, (n, s) in zip('xy', zip(self.naxis, self.step)):
            if (Fraction(n, 2) * ratio).denominator != 1:
                return (f"half a tile ({n // 2} px of {self.pixel_scale} in "
                        f"{axis}) is not a whole number of {pixel_scale} "
                        "pixels")
            if (s * ratio).denominator != 1:
                return (f"the tile step ({s} px of {self.pixel_scale} in "
                        f"{axis}) is not a whole number of {pixel_scale} "
                        "pixels")
        return None


def _mas(pixel_scale):
    m = _SCALE_RE.match(str(pixel_scale))
    if not m or int(m.group(1)) <= 0:
        raise ValueError(
            f"pixel_scale must look like 'NNmas' (got {pixel_scale!r})")
    return int(m.group(1))


def _pair(value, what, at):
    """*value* as two integers: a pair, or one number for both axes."""
    pair = value if isinstance(value, (list, tuple)) else [value, value]
    if len(pair) != 2 or not all(
            isinstance(v, int) and not isinstance(v, bool) for v in pair):
        raise ValueError(f"{at}.{what} = {value!r}; it is one or two whole "
                         "numbers of pixels.")
    return tuple(pair)


def parse(field, grid, table):
    """The :class:`GridRule` of ``[<field>.tiling.<grid>]``, a table with a
    ``scheme``. ``ValueError`` says what is missing or does not nest."""
    at = f"[{field}.tiling.{grid}]"
    head = f"Field '{field}': {at}"
    unknown = sorted(set(table) - RULE_KEYS)
    if unknown:
        hint = (" A grid by rule names its own tiles; list tiles in a grid "
                "of their own." if 'tiles' in unknown else "")
        raise ValueError(f"{head} is a grid by rule and has unknown key(s) "
                         f"{unknown}. Known: {sorted(RULE_KEYS)}.{hint}")
    if table['scheme'] not in SCHEMES or isinstance(table['scheme'], bool):
        raise ValueError(
            f"{head}.scheme = {table['scheme']!r}; this pipeline knows "
            f"scheme(s) {', '.join(str(s) for s in SCHEMES)}.")
    if not _GRID_NAME_RE.match(grid):
        raise ValueError(
            f"{head}: a grid by rule names its tiles '{grid}x50y50', so its "
            "name is letters and digits, starting with a letter.")
    missing = sorted({'tangent_point', 'pixel_scale', 'naxis', 'overlap'}
                     - set(table))
    if missing:
        raise ValueError(f"{head} is a grid by rule and needs {missing}.")
    try:
        _mas(table['pixel_scale'])
    except ValueError as e:
        raise ValueError(f"{head}: {e}") from None
    naxis = _pair(table['naxis'], 'naxis', head)
    overlap = _pair(table['overlap'], 'overlap', head)
    for axis, n, o in zip('xy', naxis, overlap):
        if n <= 0 or not 0 <= o < n:
            raise ValueError(
                f"{head}: naxis = {n} and overlap = {o} in {axis}; a tile "
                "has a size and an overlap smaller than it.")
        step = n - o
        if n % (2 * max(NEST)) or step % max(NEST):
            raise ValueError(
                f"{head}: naxis = {n} and overlap = {o} in {axis} do not "
                f"nest. Half a tile ({n / 2:g}) and the step ({step}) must "
                f"both be multiples of {max(NEST)}, so the tiles are exact "
                "binnings of each other at 2 and 4 times the pixel scale.")
    return GridRule(
        name=grid, scheme=int(table['scheme']),
        tangent_point=tuple(table['tangent_point']),
        rotation=table.get('rotation', 0),
        pixel_scale=str(table['pixel_scale']), naxis=naxis, overlap=overlap)
