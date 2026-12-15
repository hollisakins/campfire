"""edge: flag everything outside the imager and Lyot fields, and their outer
rows and columns.

Per-exposure step. Pixels outside the regions the later steps reduce
(``constants.regions``) are flagged ``DO_NOT_USE``: the reference mask leaves
a few hundred of them usable on the full array (a strip beside the Lyot
field), and they would reach the mosaic with their background still in.

A margin can also be flagged ``DO_NOT_USE``: ``[miri.edge] rows`` at the
top and bottom of each region and ``columns`` at its left and right. 0 (the
default) flags nothing: the outermost rows carry a detector residual the
super-background does not fully remove, but after it only the top few rows
at the longest wavelengths keep any, and they still add more coverage than
noise (measurements in ``config_default.toml``).

NIRCam's ``edge`` step walks inward from each edge while the row or column
mean stands out; that test needs a flat frame, and here the residual is far
below the noise of a single row, so the margin is a parameter instead.

Changes ``DQ`` only. Stamps ``CFP_EDGE`` with the margins.
"""

import os

import numpy as np

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import atomic_save, log
from campfire_pipeline.miri import constants


def edge_mask(shape, subarray, rows, columns, lyot_rows=0, lyot_columns=0):
    """True on the margin of each region of the array; the Lyot field's
    margin is the larger of the two settings."""
    m = np.zeros(shape, bool)
    for rs, cs in constants.regions(shape, subarray):
        r0, r1 = rs.start, rs.stop
        c0, c1 = cs.start, cs.stop
        rows_, columns_ = rows, columns
        if (rs, cs) == constants.LYOT:
            rows = max(rows_, lyot_rows)
            columns = max(columns_, lyot_columns)
        if rows > 0:
            m[r0:r0 + rows, c0:c1] = True
            m[r1 - rows:r1, c0:c1] = True
        if columns > 0:
            m[r0:r1, c0:c0 + columns] = True
            m[r0:r1, c1 - columns:c1] = True
        rows, columns = rows_, columns_
    return m


def unreduced_mask(shape, subarray):
    """True outside every region the background steps reduce."""
    return ~constants.region_mask(shape, subarray)


def edge_step(exposure_file, field, step_config, overwrite=False, status=None):
    """Flag the edge margin of one canonical exposure."""
    rootname = os.path.basename(exposure_file).removesuffix('.fits')
    if cfp.should_skip(exposure_file, 'CFP_EDGE', rootname,
                       'edge', status, overwrite):
        return

    from jwst.datamodels import ImageModel, dqflags

    rows = int(step_config.get('rows', 0))
    columns = int(step_config.get('columns', 0))
    lyot_rows = int(step_config.get('lyot_rows', 0))
    lyot_columns = int(step_config.get('lyot_columns', 0))
    with ImageModel(exposure_file) as model:
        subarray = model.meta.subarray.name
        m = (edge_mask(model.data.shape, subarray, rows, columns,
                       lyot_rows, lyot_columns)
             | unreduced_mask(model.data.shape, subarray))
        model.dq[m] |= dqflags.pixel['DO_NOT_USE']
        atomic_save(model, exposure_file, header_updates=cfp.format(
            keyset=cfp.MIRI, CFP_EDGE=f'rows={rows}, columns={columns}, '
                     f'lyot_rows={lyot_rows}, lyot_columns={lyot_columns}'))
    log(f"Edges flagged (rows={rows}, columns={columns}, lyot_rows="
        f"{lyot_rows}, lyot_columns={lyot_columns}): {rootname}")
