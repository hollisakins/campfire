"""The process phase of one exposure in one pass.

``ingest -> bkg -> detect -> preview`` as separate steps read and wrote the
canonical exposure (351 MB for a WFI detector) once each, and every save wrote
it twice: measured on one exposure, 1.2 GB read and 1.4 GB written, where one
pass needs the Level 2 file read (136 MB of its 215) and the canonical written
once. On a file system that reads 100 MB/s (Corral, from TACC's compute nodes)
that difference is the run time.

:func:`process_exposure` runs the steps an exposure still needs on one
exposure in memory: from its Level 2 file when it must be ingested, else from
its canonical file, and writes it once, each step's stamp in the same write.
The steps stay what they are on their own (``ingest.build``,
``bkg.bkg_model``, ``detect.detect``, ``nircam.steps.preview.render``), and
``cfpipe romanwfi <step>`` still runs one of them.
"""

import os

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import atomic_save, log

#: The process steps, in the order they run.
STEPS = ('ingest', 'bkg', 'detect', 'preview')


def process_exposure(l2_file, steps, field, configs, reduction_version='unknown'):
    """Run *steps* (of :data:`STEPS`) on the exposure of *l2_file* and write
    it once. *configs* holds each step's config by name. Returns the
    canonical path."""
    from campfire_pipeline.imaging.steps import preview
    from campfire_pipeline.roman.exposure import Model
    from campfire_pipeline.roman import sources
    from campfire_pipeline.roman.steps import bkg, detect, ingest

    steps = [s for s in STEPS if s in set(steps)]
    out = field.exposure_path(l2_file)
    rootname = os.path.basename(out).removesuffix('.fits')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    updates, extra = {}, []
    if 'ingest' in steps:
        hdul, summary = ingest.build(l2_file, reduction_version=reduction_version)
        updates.update(cfp.format(keyset=cfp.ROMANWFI, CFP_ING=summary))
        model = Model(out, hdul=hdul)
    else:
        model = Model(out)
    with model:
        if 'bkg' in steps:
            u, e, _, _ = bkg.bkg_model(model, configs['bkg'],
                                       detect_config=configs['detect'])
            updates.update(u)
            extra.extend(e)
        elif 'detect' in steps:
            hdu, cards = detect.detect(model, configs['detect'])
            updates.update(cards)
            extra.append(hdu)
        if 'preview' in steps:
            thumb, full = preview.preview_paths(out)
            kind = preview.render(model.data, model.err, thumb, full,
                                  configs['preview'])
            if model.primary.get('CFP_PREV') != kind or len(steps) > 1:
                updates.update(cfp.format(keyset=cfp.ROMANWFI, CFP_PREV=kind))
        if updates or extra:
            atomic_save(model, out, header_updates=updates, extra_hdus=extra)
    if {'bkg', 'detect'} & set(steps):
        # the detections, also where a scratch purge leaves them
        sources.sync(field, out)
    log(f"process [{', '.join(steps)}] done: {rootname}")
    return out
