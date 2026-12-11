"""Output tile grids as plain FITS tangent-plane WCS.

A tile is fully specified in ``fields.toml`` by a tangent point, a rotation, and
``crpix`` / ``naxis`` at a pixel scale (see ``Field.get_tile_wcs``). The NIRCam
route turns those numbers into a gwcs through ``stcal`` using a JWST exposure as
a template. :class:`TileGrid` builds the same tangent plane as an
``astropy.wcs.WCS`` from the numbers alone, so an instrument without JWST
datamodels can drizzle onto the identical grid.

The rotation convention is the one ``Field._compute_corners_from_wcs`` documents
and the JWST resample step uses: position angle of the output +y axis, measured
east of north.

**Windows.** A grid can be a window on a larger one (:meth:`TileGrid.window`):
the same tangent plane, with pixel ``(0, 0)`` at an integer ``origin`` of the
parent. A window's pixel coordinates are the parent's minus that integer, a
subtraction floating point does exactly for any point on or near the window.
So two windows of one parent give the same input pixel the same position, bit
for bit, wherever they overlap, and a drizzle onto one is a cut-out of a
drizzle onto the other (``imaging/blocks.py``).
"""

from dataclasses import dataclass
from functools import cached_property

import numpy as np


@dataclass(frozen=True)
class TileGrid:
    """One output tile at one pixel scale.

    ``crpix`` is **0-indexed** (what ``Field.get_tile_wcs`` returns), ``shape``
    is ``(nx, ny)``, ``pixel_scale`` is in arcsec, ``rotation`` in degrees.
    ``origin`` is ``(0, 0)`` except for a window (:meth:`window`): the
    integer pixel of the grid ``crpix`` belongs to at which this one starts.
    """
    crval: tuple
    crpix: tuple
    shape: tuple
    rotation: float
    pixel_scale: float
    origin: tuple = (0, 0)

    def __post_init__(self):
        if any(int(o) != o for o in self.origin):
            raise ValueError(f'TileGrid: origin must be integers, not '
                             f'{self.origin!r}')

    def window(self, x0, y0, nx, ny):
        """The ``nx`` x ``ny`` grid starting at this grid's pixel
        ``(x0, y0)`` (integers; module docstring)."""
        if any(int(v) != v for v in (x0, y0, nx, ny)):
            raise ValueError(f'TileGrid.window: integers are needed, not '
                             f'{(x0, y0, nx, ny)!r}')
        return TileGrid(crval=self.crval, crpix=self.crpix,
                        shape=(int(nx), int(ny)), rotation=self.rotation,
                        pixel_scale=self.pixel_scale,
                        origin=(int(self.origin[0]) + int(x0),
                                int(self.origin[1]) + int(y0)))

    @property
    def array_shape(self):
        nx, ny = self.shape
        return (int(ny), int(nx))

    @cached_property
    def wcs(self):
        """The grid's own FITS WCS (``CRPIX`` less the origin)."""
        return self._wcs(self.origin)

    @cached_property
    def _parent_wcs(self):
        return self._wcs((0, 0))

    def _wcs(self, origin):
        from astropy.wcs import WCS

        scale = float(self.pixel_scale) / 3600.0
        theta = np.radians(float(self.rotation))
        cos_t, sin_t = np.cos(theta), np.sin(theta)
        w = WCS(naxis=2)
        w.wcs.crpix = [self.crpix[0] - origin[0] + 1.0,
                       self.crpix[1] - origin[1] + 1.0]
        w.wcs.crval = [float(self.crval[0]), float(self.crval[1])]
        # 180, as gwcs and the Roman sky map have it. astropy's default is the
        # same except at a tangent point on the north pole, where it is 0 and
        # turns the grid by 180 degrees (the sky cells of region 135p90).
        w.wcs.lonpole = 180.0
        w.wcs.ctype = ['RA---TAN', 'DEC--TAN']
        w.wcs.cunit = ['deg', 'deg']
        w.wcs.cd = np.array([[-scale * cos_t, scale * sin_t],
                             [scale * sin_t, scale * cos_t]])
        w.wcs.radesys = 'ICRS'
        nx, ny = self.shape
        w.pixel_shape = (int(nx), int(ny))
        return w

    def world_to_pixel(self, ra, dec):
        """``(ra, dec)`` in degrees to 0-indexed output pixel ``(x, y)``. A
        window's are the parent's less its origin (module docstring)."""
        if tuple(self.origin) == (0, 0):
            return self.wcs.all_world2pix(ra, dec, 0)
        x, y = self._parent_wcs.all_world2pix(ra, dec, 0)
        return x - float(self.origin[0]), y - float(self.origin[1])

    def pixel_to_world(self, x, y):
        """0-indexed output pixel ``(x, y)`` to ``(ra, dec)`` in degrees."""
        if tuple(self.origin) == (0, 0):
            return self.wcs.all_pix2world(x, y, 0)
        return self._parent_wcs.all_pix2world(
            np.asarray(x, float) + float(self.origin[0]),
            np.asarray(y, float) + float(self.origin[1]), 0)

    def header(self):
        """FITS WCS cards of the grid, 1-indexed CRPIX.

        The scale is written the way a NIRCam mosaic writes it: ``CDELT1`` =
        ``CDELT2`` = the pixel scale in degrees and all four ``PCi_j`` (the
        rotation, with the sign of the RA axis in ``PC1_1``), so that the
        mosaics of every instrument on a tile carry the same cards.
        """
        header = self.wcs.to_header()
        scale = float(self.pixel_scale) / 3600.0
        theta = np.radians(float(self.rotation))
        cos_t, sin_t = float(np.cos(theta)), float(np.sin(theta))
        for key in ('CD1_1', 'CD1_2', 'CD2_1', 'CD2_2'):
            header.remove(key, ignore_missing=True)
        cards = (('CDELT1', scale), ('CDELT2', scale), ('PC1_1', -cos_t),
                 ('PC1_2', sin_t), ('PC2_1', sin_t), ('PC2_2', cos_t))
        for key, value in cards:
            header[key] = value + 0.0          # no negative zero
        return header

    def footprint_sregion(self):
        """``S_REGION``-style polygon of the tile outline."""
        nx, ny = self.shape
        xs = np.array([-0.5, nx - 0.5, nx - 0.5, -0.5])
        ys = np.array([-0.5, -0.5, ny - 0.5, ny - 0.5])
        ra, dec = self.pixel_to_world(xs, ys)
        return 'POLYGON ICRS ' + ' '.join(
            f'{a:.9f} {d:.9f}' for a, d in zip(ra, dec))
