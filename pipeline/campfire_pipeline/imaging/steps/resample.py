"""
resample: drizzle-combine canonical exposures into mosaic tiles.

Per-tile ensemble step. Selects exposures whose footprints intersect each
tile polygon and drizzles them (``nircam/drizzle.py``) into ``_i2d.fits``
mosaic tiles in ``field.filter_dir(filter)`` — the same flat directory that
holds the canonical exposures, split-extension files, and manifests for that
(field, filter) pair.

Input source is
``field.get_exposure_files(filter, with_step='CFP_OUT', work=True)`` — only
exposures that have completed outlier detection are eligible to be drizzled.
The exposures are read as the combine sees them: with the masks and the
bad-pixel and outlier flags of their flag files (``nircam/flags.py``). A
mosaic's manifest records each input's flag-file token, so it is rebuilt when
the flags change.

The ``jwst`` (``Image3Pipeline``) implementation was retired;
``[nircam.resample].implementation = "jwst"`` is an error.

Mosaic outputs: ``CMPFRTIM`` / ``CMPFRVER`` stamping on the primary header,
optional 2D background subtraction via ``SubtractBackground``, and optional
extension splitting into ``_sci/_err/_wht/_srcmask/_exp`` files. The mosaic
basename is version-free (epic #261, N2 / D3) — one canonical name per
``(field, filter, tile, pixel_scale)`` — so there is no ``_latest_`` alias.
"""

import json
import os
import shutil
from types import SimpleNamespace

from astropy.io import fits
from shapely.geometry import Polygon

from campfire_pipeline.common.io import log
from campfire_pipeline.imaging.geometry import select_overlapping_files


_OFF_GRID_WARNED = set()


def _warn_off_grid(field, tiles, pixel_scale_str):
    """Say, once per grid and pixel scale, which tiles of a grid by list do
    not share one pixel grid at this scale (``Field.off_grid_tiles``). Each
    tile is still correct alone; a grid by rule cannot get here."""
    grid_of = getattr(field, 'grid_of', None)
    if grid_of is None:              # a field with no grids
        return
    for grid in dict.fromkeys(grid_of(t) for t in tiles):
        key = (field.name, grid, pixel_scale_str)
        if grid is None or key in _OFF_GRID_WARNED:
            continue
        _OFF_GRID_WARNED.add(key)
        try:
            off = field.off_grid_tiles(grid, pixel_scale_str)
        except ValueError:
            continue
        if not off:
            continue
        log('!' * 72)
        log(f"WARNING: grid '{grid}' of field '{field.name}' is not one "
            f"pixel grid at {pixel_scale_str}.")
        log(f"  {len(off)} tile(s) sit a fraction of a pixel from "
            f"'{field.grids[grid]['tiles'][0]}': "
            + ', '.join(f'{t} ({dx:+.2f}, {dy:+.2f})'
                        for t, (dx, dy) in off.items()))
        log("  Each mosaic is correct alone, but these tiles cannot be cut "
            "from or added to the others without resampling.")
        log('!' * 72)


def _resolve_pixel_scale(value):
    """Return ``(scale_arcsec_float, scale_str)`` from a config value."""
    if isinstance(value, str):
        assert value.endswith('mas')
        return float(value[:-3]) / 1000, str(value)
    # The label is the scale to the nearest mas: 0.0599894" is "60mas".
    if value > 1:
        return float(value) / 1000, f'{int(round(value))}mas'
    return float(value), f'{int(round(value * 1000))}mas'


# An epoch tile whose inputs are exactly the full-field mosaic's would drizzle
# to the same pixels, so instead of a second copy it is written as an *alias*:
# each product file below is a relative symlink to the full mosaic's file, and
# the epoch manifest is a copy of the full one carrying ``alias_of``. Deploy
# indexes the alias under the full mosaic's storage key (one object, two
# nircam_images rows), so the epoch stays listed without duplicating data.
# The pre-bkgsub snapshot and the bkgsub diagnostic are reducer-side files and
# are not linked.
ALIAS_SUFFIXES = ('_i2d.fits', '_sci.fits', '_err.fits', '_wht.fits',
                  '_srcmask.fits', '_exp.fits', '_thumb.png', '_quicklook.png')
_UNLINKED_SUFFIXES = ('_i2d_before_bkgsub.fits', '_bkgsub.png')


def _clear_alias(outdir, name):
    """Remove an epoch alias (its symlinks and alias manifest), if any.

    Must run before drizzling into ``name``: writing through a symlinked i2d
    would overwrite the full-field mosaic. Real files are left alone.
    """
    from campfire_pipeline.imaging.manifest import load_manifest

    for suffix in ALIAS_SUFFIXES:
        path = os.path.join(outdir, f'{name}{suffix}')
        if os.path.islink(path):
            os.remove(path)
    manifest_path = os.path.join(outdir, f'{name}_manifest.json')
    m = load_manifest(manifest_path)
    if m is not None and m.get('alias_of'):
        os.remove(manifest_path)


def _same_outlier_flags(paths, epoch_flags, base_flags):
    """Whether each exposure's outlier flags for an epoch were derived from
    what the full field's were: the same digest of the exposures it was
    compared with (``OUTSET``) under the same config."""
    from campfire_pipeline.common import cfp
    from campfire_pipeline.imaging import flags as _flags
    cards = (_flags.SET_CARD, cfp.hash_key('CFP_OUT'))
    for path in paths:
        own = _flags.read_header(epoch_flags, path) or {}
        full = _flags.read_header(base_flags, path) or {}
        if any(own.get(card) != full.get(card) for card in cards):
            return False
    return True


def _write_alias(outdir, name, full_name, epoch, epoch_def=None):
    """Point epoch mosaic ``name`` at the full-field mosaic ``full_name``.

    Replaces whatever the epoch slot held (a previous alias, or an epoch
    mosaic drizzled from the same inputs before aliasing existed).

    The alias manifest is the full mosaic's with its own name, ``epoch`` and
    ``alias_of``. Under schema 2 it also names its own files (``outputs``: the
    links, with the sizes of what they point at) and carries the epoch's
    definition (``epoch_def``) in ``tile_def``; ``identity`` stays the full
    mosaic's, since the two are one mosaic.
    """
    from campfire_pipeline.imaging.manifest import load_manifest, write_manifest

    for suffix in ALIAS_SUFFIXES + _UNLINKED_SUFFIXES:
        path = os.path.join(outdir, f'{name}{suffix}')
        if os.path.lexists(path):
            os.remove(path)
        target = f'{full_name}{suffix}'
        if (suffix in ALIAS_SUFFIXES
                and os.path.exists(os.path.join(outdir, target))):
            os.symlink(target, path)
    manifest = load_manifest(os.path.join(outdir, f'{full_name}_manifest.json'))
    manifest.update({'mosaic_name': name, 'epoch': epoch, 'alias_of': full_name})
    if manifest.get('schema', 1) >= 2:
        manifest['outputs'] = [
            {**out, 'filename': name + out['filename'][len(full_name):]}
            for out in manifest.get('outputs') or []
            if out.get('filename', '').startswith(full_name)
            and os.path.lexists(os.path.join(
                outdir, name + out['filename'][len(full_name):]))]
        if epoch_def is not None:
            manifest['tile_def'] = {**(manifest.get('tile_def') or {}),
                                    'epoch': json.loads(json.dumps(
                                        epoch_def, default=str))}
    write_manifest(manifest, os.path.join(outdir, f'{name}_manifest.json'))


def _drizzle_tile_via_campfire(
    selected_files,
    output_path,
    *,
    crpix,
    crval,
    shape,
    rotation,
    pixel_scale,
    resample_cfg,
    reduction_version,
    flags_dir=None,
):
    """Drizzle ``selected_files`` to ``output_path`` (``nircam/drizzle.py``).

    Produces an i2d at ``output_path`` with SCI/ERR/WHT/CON extensions and
    ``CMPFRTIM`` / ``CMPFRVER`` stamped on the primary header.
    """
    from campfire_pipeline.imaging.drizzle import drizzle_tile

    drizzle_tile(
        selected_files,
        output_path,
        crpix=crpix,
        crval=crval,
        shape=shape,
        rotation=rotation,
        pixel_scale=pixel_scale,
        pixfrac=resample_cfg.get('pixfrac', 1.0),
        kernel=resample_cfg.get('kernel', 'square'),
        weight_type=resample_cfg.get('weight_type', 'ivm'),
        good_bits=resample_cfg.get('good_bits', '~DO_NOT_USE'),
        blendheaders=resample_cfg.get('blendheaders', True),
        reduction_version=reduction_version,
        compress_context=resample_cfg.get('compress_context', True),
        write_context=resample_cfg.get('write_context', True),
        flags_dir=flags_dir,
    )


def resample_step(filtname, exposure_files, field, step_config,
                  reduction_version, overwrite=False, tiles=None, epoch=None,
                  n_threads=1, provenance=None):
    """Drizzle-combine canonical exposure files into mosaic tiles.

    Parameters
    ----------
    filtname : str
    exposure_files : list of str
        Canonical exposure paths (``CFP_OUT`` already stamped). When ``epoch``
        is set these have already been narrowed to the epoch's subset by the
        caller (see :meth:`Field.get_exposure_files`).
    field : Field
    step_config : dict
        ``[nircam.resample]`` (legacy ``[nircam.stage3.resample]``).
    reduction_version : str
        Campfire reduction version stamped onto each mosaic primary header
        as ``CMPFRVER``.
    overwrite : bool
    tiles : str, list of str, or None
        Tile name(s) to drizzle. ``None`` (the default) resamples the tiles
        of the field's default grid (``tilingrecord.grid_tiles``). Tile
        selection is a runtime CLI parameter (``--tiles``),
        not a config key — passing a subset only limits which mosaics are
        built; each tile is drizzled from the same exposure set it would use
        in a whole-field run.
    epoch : str, optional
        Epoch name (fields.toml ``[<field>.<instrument>.epochs.<name>]``) for a subset
        mosaic. Appended as a trailing filename segment and recorded in the
        manifest. ``None`` (the default) builds the full-field mosaics with no
        epoch segment.
    n_threads : int
        Worker threads for the mosaic background subtraction (the CLI's
        ``--processes``; tiles are drizzled one at a time, so the cores are
        free). Does not change pixels.
    provenance : dict, optional
        Run-level facts for the mosaic manifest (resolved config, config
        hashes, alignment catalog, exclusions, combine flags); see
        :func:`manifest.create_manifest`. ``alignment`` may be a callable
        taking a mosaic's input files: it is resolved per tile, from the
        exposures that tile is built from.
    """
    from campfire_pipeline.imaging.manifest import (
        BKGSUB_PIXEL_DEFAULTS, MOSAIC_BKGSUB_KEY, bkgsub_stamp_value,
        build_mosaic_name, check_config_changed, check_inputs_changed,
        create_manifest, load_manifest, record_empty, record_outputs,
        write_manifest,
    )

    pixel_scale, pixel_scale_str = _resolve_pixel_scale(
        step_config.get('pixel_scale', '60mas'),
    )
    mode = step_config.get('mode', 'tile')
    if mode != 'tile':
        raise NotImplementedError(f"resample mode {mode!r} not supported")

    from campfire_pipeline.imaging import tilingrecord
    if tiles is None:
        # No tiles named: the field's default grid.
        tiles = tilingrecord.grid_tiles(field)
        if not tiles and getattr(field, 'grids', None):
            raise ValueError(tilingrecord.no_tiles_message(field))
    elif isinstance(tiles, str):
        tiles = [tiles]
    _warn_off_grid(field, tiles, pixel_scale_str)
    # Tile names must still mean the pixels their mosaics were built on. A
    # tile joins the record below, once it is known to have exposures.
    tilingrecord.check(field, tiles, add=False)

    from campfire_pipeline.imaging import flags as _flags
    flags_dir = _flags.for_epoch(field.filter_dir(filtname, work=True), epoch)

    default_scale = (pixel_scale, pixel_scale_str)
    # Sky cells of an instrument read through an exposure adapter (Roman WFI)
    # are drizzled in blocks (``imaging/blocks.py``): each tile below is
    # planned, the cells to build are held back, and each block of them is
    # drizzled once and its cells finished.
    from campfire_pipeline.imaging.exposure import adapter_for
    chip_inputs = bool(exposure_files) and (
        adapter_for(exposure_files[0]) is not None)
    footprints = {}

    def plan(tile):
        """What to do for *tile*, or None when there is nothing to do."""
        # a Roman sky cell is always 55 mas, whatever the instrument's scale
        forced = field.tile_pixel_scale(tile)
        pixel_scale, pixel_scale_str = (
            _resolve_pixel_scale(forced) if forced else default_scale)
        in_block = bool(forced) and chip_inputs
        log(f"resample: tile {tile}, {filtname}, {pixel_scale_str}")

        mosaic_name = build_mosaic_name(
            filtname, field.name, pixel_scale_str, tile, epoch=epoch,
            template=step_config.get('mosaic_name'),
        )
        mosaic_outdir = field.filter_dir(filtname)
        mosaic_file = os.path.join(mosaic_outdir, f'{mosaic_name}_i2d.fits')
        manifest_path = os.path.join(
            mosaic_outdir, f'{mosaic_name}_manifest.json',
        )

        log(f"  mosaic → {mosaic_file}")

        if in_block:
            # a little beyond the cell, so that the inputs of a cell do not
            # depend on the block it is drizzled in
            from campfire_pipeline.imaging.blocks import cell_sky_polygon
            tile_polygon = Polygon(cell_sky_polygon(tile))
            # many cells share the exposures: each footprint is read once
            selected = select_overlapping_files(
                exposure_files, tile_polygon, cache=footprints)
        else:
            tile_polygon = Polygon(field.get_tile_corners(tile))
            selected = select_overlapping_files(exposure_files, tile_polygon)
        if not selected:
            log(f"  no exposures overlap {tile}; skipping")
            return None
        tilingrecord.check(field, [tile])

        # A sky cell keeps its separate files alone unless the config says
        # otherwise (keep_i2d, keep_pre_bkgsub): the i2d holds the same
        # planes again, and a survey has a great many cells. The i2d is
        # removed last (finish), so a cell without one is complete when its
        # science, error and weight files are there (an i2d left means the
        # build was interrupted, and it is finished from that i2d); with one
        # of them missing and no i2d to cut it from, it is drizzled again.
        def keeps(key):
            value = step_config.get(key)
            return (not in_block) if value is None else bool(value)
        keep_i2d = keeps('keep_i2d')
        if not keep_i2d and not step_config.get('split_extensions', True):
            raise ValueError(
                "resample: keep_i2d = false needs split_extensions = true "
                "(the separate files are then all a mosaic has)")

        def has_mosaic(name):
            base = os.path.join(mosaic_outdir, name)
            return os.path.exists(f'{base}_i2d.fits') or (
                not keep_i2d and all(
                    os.path.exists(f'{base}{suffix}')
                    for suffix in ('_sci.fits', '_err.fits', '_wht.fits')))

        if epoch:
            full_name = build_mosaic_name(
                filtname, field.name, pixel_scale_str, tile,
                template=step_config.get('mosaic_name'),
            )
            full_manifest = os.path.join(
                mosaic_outdir, f'{full_name}_manifest.json')
            # Compare by name first: on a partial epoch check_inputs_changed
            # would hash every input only to report the difference.
            full_inputs = (load_manifest(full_manifest) or {}).get('inputs', [])
            same_names = ({i['filename'] for i in full_inputs}
                          == {os.path.basename(f) for f in selected})
            # ... and the epoch's outlier flags must be the full field's:
            # derived from the same exposures (an exposure of the tile can
            # be compared with one outside it that the epoch leaves out)
            base_flags = field.filter_dir(filtname, work=True)
            if same_names and not _same_outlier_flags(
                    selected, flags_dir, base_flags):
                log(f"  epoch {epoch} has every {tile} exposure, with "
                    f"outlier flags of its own; drizzling it")
                same_names = False
            if same_names:
                # against the full field's own flags, which it was made with
                stale, _ = check_inputs_changed(
                    full_manifest, selected, flags_dir=base_flags)
                stale = stale or check_config_changed(
                    full_manifest, {'resample': step_config}, pixel_scale_str)
                if stale or not has_mosaic(full_name):
                    log(f"  epoch {epoch} has every {tile} exposure, but the "
                        f"full-field mosaic is missing or stale; run combine "
                        f"without --epoch first. Skipping")
                    return None
                _write_alias(mosaic_outdir, mosaic_name, full_name, epoch,
                             epoch_def=getattr(field, 'epochs', {}).get(epoch))
                log(f"  epoch {epoch} has every {tile} exposure; linked to "
                    f"{full_name}")
                return None
            # Not (or no longer) an alias: drop the links before drizzling,
            # so the drizzle can't write through them into the full mosaic.
            _clear_alias(mosaic_outdir, mosaic_name)

        # a sky cell left without files for too little sky (finish) is
        # built too: its inputs are compared like any other's
        built = has_mosaic(mosaic_name) or (
            in_block and bool(
                (load_manifest(manifest_path) or {}).get('empty')))

        # Decide if we need to rebuild
        needs_rebuild = overwrite
        if not needs_rebuild and not built:
            needs_rebuild = True
            log(f"  mosaic does not exist; building")
        if not needs_rebuild:
            inputs_changed, reasons = check_inputs_changed(
                manifest_path, selected, flags_dir=flags_dir,
            )
            cfg_changed = check_config_changed(
                manifest_path, {'resample': step_config}, pixel_scale_str,
            )
            if inputs_changed or cfg_changed:
                needs_rebuild = True
                all_reasons = list(reasons) if inputs_changed else []
                if cfg_changed:
                    all_reasons.append('processing config changed')
                log(f"  tile {tile} stale: {'; '.join(all_reasons)}")
            else:
                log(f"  tile {tile} up-to-date "
                    f"({len(selected)} inputs unchanged); skipping")
                # the inputs were compared and hold: the manifest then
                # carries today's plan token, so the planner agrees
                token = (provenance or {}).get('plan_token')
                token = token(tile) if callable(token) else token
                if token is not None:
                    manifest = load_manifest(manifest_path)
                    if manifest.get('plan_token') != token:
                        manifest['plan_token'] = token
                        write_manifest(manifest, manifest_path)

        return SimpleNamespace(
            tile=tile, pixel_scale=pixel_scale,
            pixel_scale_str=pixel_scale_str, mosaic_name=mosaic_name,
            mosaic_outdir=mosaic_outdir, mosaic_file=mosaic_file,
            manifest_path=manifest_path, selected=selected,
            needs_rebuild=needs_rebuild, in_block=in_block,
            keep_i2d=keep_i2d, keep_pre_bkgsub=keeps('keep_pre_bkgsub'))

    def tile_wcs(job):
        # looked up only for a tile that is drizzled
        return field.get_tile_wcs(job.tile, pixel_scale=job.pixel_scale_str)

    def drizzle_one(job):
        """Drizzle one tile by itself."""
        log(f"  drizzling {len(job.selected)} exposures")
        crpix, crval, shape, rotation = tile_wcs(job)
        _drizzle_tile_via_campfire(
            job.selected,
            job.mosaic_file,
            crpix=crpix,
            crval=crval,
            shape=shape,
            rotation=rotation,
            pixel_scale=job.pixel_scale,
            resample_cfg=step_config,
            reduction_version=reduction_version,
            flags_dir=flags_dir,
        )

    def record(job, inputs=None):
        """The epoch stamp and the manifest of a mosaic just drizzled, from
        *inputs* (default: every exposure selected for it)."""
        inputs = job.selected if inputs is None else inputs
        # Stamp epoch provenance onto the drizzled i2d (the drizzle
        # already stamps CMPFRVER/CMPFRTIM). Empty for a
        # full-field mosaic so normal outputs are unaffected.
        if epoch:
            with fits.open(job.mosaic_file, mode='update') as hdul:
                hdul[0].header['CFEPOCH'] = (
                    epoch, 'CAMPFIRE epoch (exposure subset) name',
                )

        tile_provenance = dict(provenance or {})
        if callable(tile_provenance.get('alignment')):
            tile_provenance['alignment'] = tile_provenance['alignment'](inputs)
        if callable(tile_provenance.get('plan_token')):
            tile_provenance['plan_token'] = tile_provenance['plan_token'](
                job.tile)
        manifest = create_manifest(
            job.mosaic_name, field, filtname, job.tile, job.pixel_scale_str,
            inputs, {'resample': step_config}, epoch=epoch,
            flags_dir=flags_dir,
            reduction_version=reduction_version,
            tile_wcs=tile_wcs(job),
            provenance=tile_provenance,
        )
        write_manifest(manifest, job.manifest_path)

    def too_little_sky(job, outputs):
        """Whether a sky cell just drizzled has too little usable sky to be
        finished; if so it is left without files, and its manifest says why.

        The floor is ``min_sky_boxes`` boxes of the background's ring-median
        fit (``ring_clip_box_size``) with at least 10% usable pixels each,
        the share that fit asks of a box (``imaging.bkgsub.sky_boxes``). An
        edge cell with a few stray pixels of an input that grazes it has
        none, and the background fit would fail on it; a cell half empty
        has about 1,250, of 2,500 in a cell. The default, 25, is 1% of a
        cell. Only sky cells: a field's own tiles are what was asked for.
        0 keeps every cell. Not in the config hash: changing it rebuilds
        nothing, and does not revisit a finished cell.
        """
        from campfire_pipeline.imaging.bkgsub import sky_boxes
        floor = int(step_config.get('min_sky_boxes', 25))
        if floor <= 0:
            return False
        box = int(step_config.get('ring_clip_box_size',
                                  BKGSUB_PIXEL_DEFAULTS['ring_clip_box_size']))
        with fits.open(job.mosaic_file) as hdul:
            n_boxes, n_pixels = sky_boxes(hdul['SCI'].data, hdul['WHT'].data,
                                          box=box)
            size = hdul['SCI'].data.size
        if n_boxes >= floor:
            return False
        log(f"  {job.mosaic_name}: {n_pixels} usable pixel(s) of {size}, "
            f"{n_boxes} usable {box}-pixel box(es), fewer than "
            f"min_sky_boxes = {floor}: left without files")
        for path in outputs + [job.mosaic_file.replace(
                '_i2d.fits', '_i2d_before_bkgsub.fits')]:
            if os.path.exists(path):
                os.remove(path)
        record_empty(job.manifest_path, {
            'reason': 'too little usable sky',
            'usable_pixels': n_pixels, 'pixels': size,
            'sky_boxes': n_boxes, 'box': box, 'min_sky_boxes': floor})
        return True

    def finish(job):
        """Everything after the drizzle: the background, the separate
        extension files, the plots."""
        tile, mosaic_name = job.tile, job.mosaic_name
        mosaic_outdir, mosaic_file = job.mosaic_outdir, job.mosaic_file
        manifest_path, needs_rebuild = job.manifest_path, job.needs_rebuild

        outputs = [os.path.join(mosaic_outdir, f'{mosaic_name}{suffix}')
                   for suffix in ('_i2d.fits', '_sci.fits', '_err.fits',
                                  '_wht.fits', '_srcmask.fits', '_exp.fits',
                                  '_thumb.png', '_quicklook.png')]
        # A manifest that lists no files is of a build that did not finish:
        # it is written right after the drizzle, and its files are recorded
        # last. The separate files on disk may then be an earlier build's.
        previous = {} if needs_rebuild else (load_manifest(manifest_path)
                                             or {})
        unfinished = (previous.get('outputs') == []
                      and not previous.get('empty'))

        if not needs_rebuild and not os.path.exists(mosaic_file):
            # complete, its i2d removed (keep_i2d = false); only the record
            # of its files may be missing (interrupted after the removal)
            if unfinished:
                record_outputs(manifest_path, outputs)
            return

        if (job.in_block and (needs_rebuild or unfinished)
                and too_little_sky(job, outputs)):
            return

        if step_config.get('background_subtract', True):
            from campfire_pipeline.imaging.bkgsub import SubtractBackground

            pre_bkg = mosaic_file.replace('_i2d.fits', '_i2d_before_bkgsub.fits')
            stamp_card = (
                bkgsub_stamp_value(step_config),
                'campfire: mosaic bkgsub (alg ver, params hash)',
            )

            # The CFP_BKGS primary-header stamp on the i2d — not the existence
            # of the _i2d_before_bkgsub.fits snapshot — is the record that the
            # on-disk pixels are already background-subtracted (issue #427):
            # deriving bkgsub_done from the snapshot made a deleted snapshot
            # silently subtract the background a second time. The snapshot is
            # a rollback convenience copy, deletable once its mosaic carries
            # the stamp.
            if needs_rebuild:
                bkgsub_done = False  # freshly drizzled, stamp gone with it
            else:
                with fits.open(mosaic_file) as hdul:
                    bkgsub_done = MOSAIC_BKGSUB_KEY in hdul[0].header
                    has_srcmask = 'SRCMASK' in hdul
                if not bkgsub_done and os.path.exists(pre_bkg):
                    # No stamp but a snapshot on disk: either a legacy mosaic
                    # subtracted before the stamp existed, or a rollback where
                    # the snapshot was copied over the i2d (restoring
                    # unsubtracted pixels) with the snapshot left in place.
                    # SubtractBackground always appends a SRCMASK extension
                    # and the snapshot (copied from the pre-subtraction
                    # drizzle output) never carries one, so SRCMASK presence
                    # tells the two apart.
                    if has_srcmask:
                        # Legacy subtracted mosaic. The manifest config check
                        # passed to get here, so the current bkgsub settings
                        # are the ones that produced it — backfill the stamp
                        # so the snapshot becomes deletable from now on.
                        bkgsub_done = True
                        log(f"  backfilling {MOSAIC_BKGSUB_KEY} stamp on "
                            f"pre-stamp mosaic {os.path.basename(mosaic_file)}")
                        with fits.open(mosaic_file, mode='update') as hdul:
                            hdul[0].header[MOSAIC_BKGSUB_KEY] = stamp_card
                    else:
                        log("  snapshot present but i2d has no SRCMASK — "
                            "restored pre-bkgsub data; re-running bkgsub")

            if not bkgsub_done:
                if os.path.exists(pre_bkg):
                    os.remove(pre_bkg)

                # Pixel-affecting settings and their defaults come from the
                # manifest's BKGSUB_PIXEL_DEFAULTS — the same dict the tile
                # config hash iterates — so nothing applied here can change
                # mosaic pixels without also marking existing tiles stale.
                bkg = SubtractBackground(
                    **{k: step_config.get(k, d)
                       for k, d in BKGSUB_PIXEL_DEFAULTS.items()},
                    wht_aware=step_config.get('wht_aware', True),
                    # Pixel-neutral runtime options: forwarded here rather
                    # than through BKGSUB_PIXEL_DEFAULTS, so they stay out of
                    # the tile config hash.
                    crop_to_coverage=step_config.get('crop_to_coverage', True),
                    n_threads=max(int(n_threads), 1),
                    suffix='bkgsub',
                    replace_sci=True,
                )
                bkg.call(mosaic_file)

                # Stamp the subtracted output *before* it is renamed into
                # place, so stamp and pixels land together atomically and the
                # pre-bkgsub snapshot (copied from the un-stamped input) never
                # carries the stamp.
                with fits.open(bkg.outfile, mode='update') as hdul:
                    hdul[0].header[MOSAIC_BKGSUB_KEY] = stamp_card

                if job.keep_pre_bkgsub:
                    log(f"  copying input → {os.path.basename(pre_bkg)}")
                    shutil.copy2(mosaic_file, pre_bkg)
                else:
                    log("  not snapshotting the pre-bkgsub mosaic "
                        "(keep_pre_bkgsub)")

                log(f"  renaming {os.path.basename(bkg.outfile)} → "
                    f"{os.path.basename(mosaic_file)}")
                shutil.move(bkg.outfile, mosaic_file)
            else:
                log(f"  skipping background subtraction "
                    f"for {os.path.basename(mosaic_file)}")

        # No post-drizzle "SCI=NaN where WHT=0" pass is needed: the drizzle
        # uses fillval='NaN', so uncovered / fully-masked pixels are
        # already NaN, and bkgsub preserves that (it masks isnan(sci) before
        # fitting and subtracts elementwise, so NaN - background = NaN).

        split_enabled = step_config.get('split_extensions', True)

        # Recover from a prior run that produced the i2d but failed (or was
        # interrupted) before writing the separated extension files. Since
        # splitting only reads from the existing i2d, we can re-split without
        # re-drizzling. needs_rebuild stays False, so bkgsub and the NaN-fill
        # (both already baked into the on-disk i2d) are not redone.
        missing_extensions = False
        if split_enabled and not needs_rebuild and os.path.exists(mosaic_file):
            base = os.path.basename(mosaic_file)
            required = ('_sci.fits', '_err.fits', '_wht.fits')
            missing_extensions = any(
                not os.path.exists(os.path.join(
                    mosaic_outdir, base.replace('_i2d.fits', suffix)))
                for suffix in required
            )
            if not missing_extensions:
                # SRCMASK / EXPTIME are only expected when the i2d carries them
                # (the exposure maps are absent from i2ds drizzled before them).
                optional = [(ext, os.path.join(
                                mosaic_outdir, base.replace('_i2d.fits', suffix)))
                            for ext, suffix in (('SRCMASK', '_srcmask.fits'),
                                                ('EXPTIME', '_exp.fits'))]
                absent = [ext for ext, path in optional
                          if not os.path.exists(path)]
                if absent:
                    with fits.open(mosaic_file) as hdul:
                        missing_extensions = any(ext in hdul for ext in absent)
            if missing_extensions:
                log(f"  {mosaic_name} i2d present but split extensions "
                    f"missing; re-splitting")

        if unfinished and split_enabled and os.path.exists(mosaic_file):
            log(f"  {mosaic_name} was not finished; writing its separate "
                f"files again")
        do_split = (needs_rebuild or missing_extensions
                    or unfinished) and split_enabled
        do_plot = (needs_rebuild or unfinished) and step_config.get('plot',
                                                                    True)

        if do_split or do_plot:
            with fits.open(mosaic_file) as hdul:
                sci = hdul['SCI'].data.copy()
                hdr = hdul['SCI'].header.copy()
                err = hdul['ERR'].data.copy() if do_split else None
                wht = hdul['WHT'].data.copy() if do_split else None
                srcmask = (hdul['SRCMASK'].data.copy()
                           if do_split and 'SRCMASK' in hdul else None)
                exp_planes = exp_hdr = None
                if do_split and 'EXPTIME' in hdul and 'NEXP' in hdul:
                    exp_planes = (hdul['EXPTIME'].data.copy(),
                                  hdul['NEXP'].data.copy())
                    exp_hdr = hdul['NEXP'].header.copy()

        if do_split:
            log("  splitting extensions")
            base = os.path.basename(mosaic_file)
            fits.PrimaryHDU(data=sci, header=hdr).writeto(
                os.path.join(mosaic_outdir,
                             base.replace('_i2d.fits', '_sci.fits')),
                overwrite=True,
            )
            hdr.update({'EXTNAME': 'ERR'})
            fits.PrimaryHDU(data=err, header=hdr).writeto(
                os.path.join(mosaic_outdir,
                             base.replace('_i2d.fits', '_err.fits')),
                overwrite=True,
            )
            hdr.update({'EXTNAME': 'WHT'})
            fits.PrimaryHDU(data=wht, header=hdr).writeto(
                os.path.join(mosaic_outdir,
                             base.replace('_i2d.fits', '_wht.fits')),
                overwrite=True,
            )

            if srcmask is not None:
                hdr.update({'EXTNAME': 'SRCMASK'})
                fits.PrimaryHDU(data=srcmask, header=hdr).writeto(
                    os.path.join(
                        mosaic_outdir,
                        base.replace('_i2d.fits', '_srcmask.fits'),
                    ),
                    overwrite=True,
                )
            else:
                log(f"  {mosaic_name} has no SRCMASK extension")

            if exp_planes is not None:
                from campfire_pipeline.imaging.mosaic_exp import write_exp_file
                write_exp_file(
                    os.path.join(mosaic_outdir,
                                 base.replace('_i2d.fits', '_exp.fits')),
                    *exp_planes, exp_hdr, src=exp_hdr['EXPSRC'],
                    ninputs=exp_hdr['NINPUTS'], nused=exp_hdr.get('NUSED'),
                )
            else:
                log(f"  {mosaic_name} has no EXPTIME/NEXP extensions "
                    f"(`cfpipe nircam mosaic-exp` backfills _exp.fits)")

        if do_plot:
            from campfire_pipeline.imaging.plots import (
                plot_mosaic_bkgsub, plot_mosaic_thumbnail,
            )
            downsample = int(step_config.get('plot_downsample', 4))

            # Thumbnail pair: a small table rendition + a large quick-look
            # for the web popup, both size-capped (see plot_mosaic_thumbnail).
            thumb_png = mosaic_file.replace('_i2d.fits', '_thumb.png')
            plot_mosaic_thumbnail(
                sci, thumb_png,
                max_dim=int(step_config.get('thumbnail_max_dim', 500)),
            )
            log(f"  saved {os.path.basename(thumb_png)}")

            quicklook_png = mosaic_file.replace('_i2d.fits', '_quicklook.png')
            plot_mosaic_thumbnail(
                sci, quicklook_png,
                max_dim=int(step_config.get('quicklook_max_dim', 4096)),
            )
            log(f"  saved {os.path.basename(quicklook_png)}")

            if step_config.get('background_subtract', True):
                pre_bkg_path = mosaic_file.replace(
                    '_i2d.fits', '_i2d_before_bkgsub.fits',
                )
                if os.path.exists(pre_bkg_path):
                    sci_before_arr = fits.getdata(pre_bkg_path, extname='SCI')
                    bg_model = sci_before_arr - sci
                    bkg_png = mosaic_file.replace('_i2d.fits', '_bkgsub.png')
                    plot_mosaic_bkgsub(
                        sci_before_arr, sci, bg_model,
                        save_file=bkg_png, downsample=downsample,
                        title=mosaic_name,
                    )
                    log(f"  saved {os.path.basename(bkg_png)}")

        if not job.keep_i2d and all(
                os.path.exists(mosaic_file.replace('_i2d.fits', suffix))
                for suffix in ('_sci.fits', '_err.fits', '_wht.fits')):
            # last, so an interrupted run still finds the i2d to finish from
            os.remove(mosaic_file)
            log(f"  removed {os.path.basename(mosaic_file)} (keep_i2d): the "
                f"separate files hold its planes")

        # Record what this tile's resample left on disk (the manifest was
        # written right after the drizzle, before bkgsub and the split).
        if needs_rebuild or do_split or unfinished:
            record_outputs(manifest_path, outputs)

        # The `version` axis is retired (epic #261, N2 / D3): the mosaic basename
        # is now the single canonical name per (field, filter, tile, pixel_scale),
        # so the old `_latest_` symlink farm that aliased a versioned output has no
        # target to point at and is gone. Readers (rgb, refcat, deploy) resolve the
        # direct version-free name.

    held = {}
    for tile in tiles:
        job = plan(tile)
        if job is None:
            continue
        if job.needs_rebuild and job.in_block:
            held[tile] = job
            continue
        if job.needs_rebuild:
            drizzle_one(job)
            record(job)
        finish(job)
    if held:
        _resample_blocks(held, exposure_files, step_config, reduction_version,
                         flags_dir, record, finish, processes=n_threads)


def _resample_blocks(jobs, exposure_files, step_config, reduction_version,
                     flags_dir, record, finish, processes=1):
    """Drizzle the sky cells of *jobs* (``{cell: job}``) in blocks
    (``imaging/blocks.py``), finishing each block's cells before the next
    block is drizzled.

    A block's inputs are those of its cells, in the order of
    *exposure_files*: every block then accumulates a pixel's inputs in the
    same order, which is what makes a cell independent of its block.
    """
    from campfire_pipeline.imaging import blocks, skycells
    from campfire_pipeline.imaging.exposure import open_detectors

    size = int(step_config.get('block_cells', 4))
    pixfrac = step_config.get('pixfrac', 1.0)
    kernel = step_config.get('kernel', 'square')
    weight_type = step_config.get('weight_type', 'ivm')
    if step_config.get('write_context', True):
        log("resample: sky cells are written without a context image (the "
            "INPUTS table and the manifest list a cell's inputs)")
    groups = blocks.group_cells(list(jobs), size)
    failed = []
    for n, names in enumerate(groups, start=1):
        wanted = set()
        for name in names:
            wanted.update(jobs[name].selected)
        inputs = [f for f in exposure_files if f in wanted]
        windows = [blocks.cell_window(name) for name in names]
        log(f"resample: block {n}/{len(groups)}: {', '.join(names)} "
            f"({len(inputs)} exposures, "
            f"{blocks.block_bytes(windows) / 2 ** 30:.1f} GiB of arrays)")
        chips = open_detectors(inputs, flags_dir=flags_dir,
                           good_bits=step_config.get('good_bits',
                                                     '~DO_NOT_USE'))
        prefix = skycells.cell_origin(names[0])[0]
        results = blocks.drizzle_block(
            chips, skycells.region_grid(prefix), windows, pixfrac=pixfrac,
            kernel=kernel, weight_type=weight_type, processes=processes)
        # the manifests record a hash of every input's pixels: a read of
        # each, shared out here unless an earlier step or run left them
        from campfire_pipeline.imaging import flags as _flags
        _flags.warm_digests(inputs, processes=processes, content=False)
        for name, result in zip(names, results):
            job = jobs[name]
            blocks.write_cell(result, job.mosaic_file,
                              reduction_version=reduction_version,
                              pixfrac=pixfrac, kernel=kernel,
                              weight_type=weight_type)
            log(f"  wrote {os.path.basename(job.mosaic_file)} "
                f"({len(result.chips)} contributing chips)")
            record(job)
        # the loop's own name still holds views of the block's arrays:
        # release them all before the cells are finished and the next block
        # is allocated
        del results, result, chips
        for name in names:
            # one cell that cannot be finished must not leave the block's
            # others unfinished: they are, and the block fails at the end
            try:
                finish(jobs[name])
            except Exception as exc:  # noqa: BLE001 — reported, then raised
                import traceback
                # the message alone: the exception's traceback holds the
                # frames, and so the full-size arrays, of the failed cell
                trace = traceback.format_exc()
                log(f"  {name}: could not be finished ({type(exc).__name__}: "
                    f"{exc}); finishing the block's other cells\n{trace}")
                failed.append(f"{name} ({type(exc).__name__}: {exc})")
                del exc
    if failed:
        raise RuntimeError(
            f"resample: {len(failed)} cell(s) could not be finished: "
            f"{'; '.join(failed)}")
