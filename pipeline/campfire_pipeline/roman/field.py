"""Roman WFI view of a field in ``fields.toml``.

As for MIRI, the field's ``tiling`` holds the grids and tiles, and the
instrument's exposures and step overrides live in its own table::

    [hlwas.romanwfi]
    filters = ["f158", "f129"]
    files = ["r00342*"]          # r<5-digit program>, then any part of the name
    skip = []

    [hlwas.romanwfi.align]       # optional: see roman/orchestrate.py
    enabled = true
    absolute = "hlwas_gaia.ecsv"

    [hlwas.tiling.main]          # a grid, shared with the other instruments
    tangent_point = [9.6, -45.2]
    [hlwas.tiling.main.tiles.t1.60mas]
    crpix = [...]
    naxis = [...]

A field can instead have a grid on a projection region of the Roman sky map
(a field named after a region, ``261p72``, has it without a ``tiling``)::

    [nep.tiling.cells]
    skymap = "roman"
    region = "261p72"

Its tiles are then the region's sky cells, named relatively on the command
line (``--tiles x68y60``, or a block ``x66-70y58-62``; ``Field.resolve_tiles``).

File names are the archive's: ``r<program:5><plan:2><pass:3><segment:3>``
``<observation:3><visit:3>_<exposure:4>_wfi<NN>``.

**Which files are the field's** (:meth:`RomanField.get_l2_files`): those on
disk, anywhere under ``raw/romanwfi/`` (``roman/disk_index.py`` finds them by
name), that match a `files` glob and no `skip` glob, are science imaging
(``WFI_IMAGE``, so wavefront-sensing exposures drop out), and touch the
field's region when it has one. How a file was downloaded doesn't matter. A
glob need not name a program; ``files = ["*"]`` takes everything that
overlaps, and is accepted only on a field with a region. MAST is never
queried here: ``cfpipe romanwfi download --field`` brings the files up to date.

:class:`RomanField` is the shared :class:`~campfire_pipeline.imaging.field.Field`
reading that table; file selection, flag files, epochs and tile geometry
are inherited. It aligns to a catalog in the field's NIRCam ``astrom_cats``
directory, so the instruments of a field share one; its alignment is kept
with the field, in ``reference/romanwfi/<field>/align/`` (``roman/align.py``),
never on the shared exposures.
"""

import os
import re
from dataclasses import dataclass, field as dc_field
from fnmatch import fnmatchcase
from typing import ClassVar, Optional

from campfire_layout import Scope, dir_for

from campfire_pipeline.imaging.field import Field
from campfire_pipeline.roman.constants import INSTRUMENT

# A canonical exposure file (roman/exposure.py canonical_name).
_CANONICAL_RE = re.compile(r'^r\d{19}_\d{4}_wfi\d{2}\.fits$')

# Steps that write the shared canonical exposure (roman/orchestrate.py).
PROCESS_STEPS = frozenset({'ingest', 'bkg', 'detect', 'preview'})

KNOWN_STEPS = frozenset({
    'ingest', 'bkg', 'detect', 'preview', 'align', 'apply_mask', 'outlier',
    'resample',
})


@dataclass
class RomanField(Field):
    instrument: ClassVar[str] = INSTRUMENT
    known_steps: ClassVar[frozenset] = KNOWN_STEPS
    pid_re: ClassVar = re.compile(r'r(\d{5})')
    pid_hint: ClassVar[str] = "'rNNNNN' (r and the 5-digit program)"
    file_prefix: ClassVar[str] = 'r'
    raw_suffix: ClassVar[str] = '_cal.asdf'

    # The disk index, read once per field object (roman/disk_index.py).
    _l2_rows: Optional[dict] = dc_field(default=None, repr=False)

    @classmethod
    def _check_globs(cls, name, key, patterns, region):
        """Roman files are found by name, not by program directory, so a
        glob need not name a program (checked in :meth:`load`)."""

    @classmethod
    def load(cls, name, fields_file=None):
        """:meth:`Field.load`, then what a Roman field needs:

        * a `files` glob that names no program (``*``) takes everything that
          overlaps the field, so the field needs a region or tiles to limit
          it;
        * the process steps (ingest, bkg, preview) write the canonical
          exposures, which every field shares, so a field can't override
          their settings (set them in ``[romanwfi.<step>]``);
        * ``exposures`` is the shared exposure tree, not a field name."""
        from campfire_layout.products import ROMANWFI_EXPOSURES_DIR
        f = super().load(name, fields_file)
        if name == ROMANWFI_EXPOSURES_DIR:
            raise ValueError(f"'{name}' can't be a Roman field name: "
                             f"products/romanwfi/{name}/ holds the shared "
                             "exposures.")
        bare = [p for p in f.files if not cls.pid_re.match(p)]
        if bare and f.region is None and not f.tiles:
            raise ValueError(
                f"Field '{name}': `files` entries that don't start with "
                f"{cls.pid_hint} ({bare}) need a grid on the Roman sky map "
                "(a `region`) or tiles to limit them.")
        shared = sorted(PROCESS_STEPS & set(f.step_overrides))
        if shared:
            raise ValueError(
                f"Field '{name}': [{name}.{INSTRUMENT}.{shared[0]}] can't be "
                f"set per field: the {', '.join(shared)} step(s) write the "
                "canonical exposures, which every field shares. Set them in "
                f"[{INSTRUMENT}.<step>] in your config.")
        return f

    def l2_index(self, processes=1):
        """``{name: row}`` of every Level 2 file on disk
        (:func:`~campfire_pipeline.roman.disk_index.scan`, reading files the
        index doesn't hold in *processes* workers), read once."""
        if self._l2_rows is None:
            if self.raw_root is None:
                raise RuntimeError("setup_workspace() must be called first")
            from campfire_pipeline.common.io import log
            from campfire_pipeline.roman import disk_index
            self._l2_rows = disk_index.scan(self.raw_root, log=log,
                                            processes=processes)
            bad = sorted(r['path'] for r in self._l2_rows.values()
                         if r['exposure_type'] == disk_index.UNREADABLE)
            if bad:
                shown = '\n  '.join(bad[:10]) + (
                    f'\n  ... and {len(bad) - 10} more' if len(bad) > 10
                    else '')
                log(f'WARNING: {len(bad)} Level 2 file(s) cannot be read and '
                    f'are left out:\n  {shown}\nRe-download them with '
                    f'`cfpipe romanwfi download --field '
                    f'{self.name}`, which replaces unreadable files.')
        return self._l2_rows

    #: The block a :meth:`block_view` is scoped to (``roman/plan.py``).
    _job = None

    def block_view(self, block):
        """A copy of this field scoped to one block of its cells
        (``plan.Block``), for a combine job that runs beside others.

        The view's exposures are the block's alone: those the outlier pass
        compares (``block.compared``), and with ``tiles`` its inputs. Its
        combine work directory is the block's own, so jobs running at once
        write no file in common: each derives the flags of the exposures it
        uses, which are the same whichever block asks
        (``nircam.steps.outlier``). Mosaics and manifests go where the
        field's go; a cell belongs to one block.
        """
        import copy
        view = copy.copy(self)
        view._job = block
        view.__dict__.pop('_l2_memo', None)
        return view

    def plan_tokens(self, config, filter_name):
        """For the manifests of a region field's cells: a function giving a
        tile's plan token (``plan.cell_tokens``), or ``None`` for a tile that
        has none. Computed on first use, once per run.

        The token says a cell holds everything the planner counts for it, so
        a cell gets one only when the exposures of its block are all there:
        processed, and in the map table when the field aligns. A combine run
        without them (a plain ``combine`` after a scratch purge and a partial
        ``process``) builds the cell from what it finds, and with no token
        the planner keeps listing it until it is built from all of them. A
        block job has checked this already (``orchestrate.run_block``).
        """
        if not self.region:
            return None
        memo = {}

        def token(tile):
            if 'tokens' not in memo:
                from campfire_pipeline.roman import plan
                memo['tokens'] = plan.cell_tokens(self, config, filter_name)
                memo['complete'] = self._complete_cells(config, filter_name)
            if tile not in memo['complete']:
                return None
            return memo['tokens'].get(tile)
        return token

    def _complete_cells(self, config, filter_name):
        """The covered cells whose block's exposures are all processed, and
        aligned when the field aligns (:meth:`plan_tokens`)."""
        if self._job is not None:
            return set(self._job.cells)
        from campfire_pipeline.roman import plan
        maps = self.tie_maps(filter_name) if self.align_enabled else None
        complete = set()
        for block in plan.config_blocks(self, config, filter_name):
            if plan.missing_exposures(self, block):
                continue
            if maps is not None and any(
                    os.path.basename(self.exposure_path(p)) not in maps
                    for p in block.compared):
                continue
            complete.update(block.cells)
        return complete

    def filter_dir(self, filter_name, work=False):
        """The field's own products directory for a filter (mosaics,
        manifests), or with *work* its combine work directory (a block
        view's: a directory of its own under it). Not where its exposures
        are: they are shared (:meth:`exposure_path`)."""
        if work and self._job is not None and not self.scratch_dir:
            return os.path.join(super().filter_dir(filter_name, work=True),
                                'blocks', self._job.name)
        if work or self.scratch_dir:
            return super().filter_dir(filter_name, work=work)
        if self.products_dir is None:
            raise RuntimeError("setup_workspace() must be called first")
        return str(dir_for('romanwfi_mosaic',
                           Scope(field=self.name, filt=filter_name),
                           root=self.campfire_root))

    def exposure_path(self, name, filter_name=None):
        """Canonical exposure path of a Level 2 file or canonical name, in
        the shared tree ``products/romanwfi/exposures/<pid>/<filter>/``, under
        ``$CAMPFIRE_SCRATCH`` when it is set (``campfire_layout.base_root``).
        *filter_name* is needed only for a canonical name (it has none)."""
        from campfire_pipeline.roman.exposure import (
            canonical_name, parse_l2_name,
        )
        base = os.path.basename(str(name))
        parts = parse_l2_name(base)
        if parts is not None:
            base, filter_name = canonical_name(base), parts['filter']
        elif not base.endswith('.fits'):
            base += '.fits'
        if filter_name is None:
            raise ValueError(f'{name}: no filter to place it by')
        scope = Scope(pid=str(int(base[1:6])), filt=filter_name.lower())
        return os.path.join(str(dir_for('romanwfi_exposure', scope,
                                        root=self.campfire_root)), base)

    def _exposure_candidates(self, filter_name):
        """The canonical exposures of the field's Level 2 files
        (:meth:`get_l2_files`) that exist: the shared tree holds every
        field's, so membership comes from the Level 2 files, not a glob. A
        scratch view (:meth:`Field.scratch_view`) globs its own links."""
        if self.scratch_dir:
            return [p for p in super()._exposure_candidates(filter_name)
                    if _CANONICAL_RE.match(os.path.basename(p))]
        paths = (self.exposure_path(f) for f in self.get_l2_files(filter_name))
        return [p for p in paths if os.path.exists(p)]

    def get_exposure_path(self, rootname, filter_name, work=False):
        if work or self.scratch_dir:
            return super().get_exposure_path(rootname, filter_name, work=work)
        return self.exposure_path(rootname, filter_name)

    def get_exposure_files(self, filter_name, skip=None, with_step=None,
                           status=None, work=False, tiles=None, epoch=None):
        """As the base, but a block view answers *tiles* with the block's
        inputs (``plan.cell_coverage``: within the resample's margin of a
        cell), not by the cells' bare outlines."""
        if self._job is None or not tiles:
            return super().get_exposure_files(
                filter_name, skip=skip, with_step=with_step, status=status,
                work=work, tiles=tiles, epoch=epoch)
        inputs = {self.exposure_path(p) for p in self._job.inputs}
        return [f for f in super().get_exposure_files(
            filter_name, skip=skip, with_step=with_step, status=status,
            work=work, epoch=epoch) if f in inputs]

    def inventory_rows(self):
        """The inventory rows (``imaging/inventory.py``) of every Level 2
        file on disk, from the disk index: selected when the field's
        ``files``, ``skip`` and region take it (:meth:`_field_l2_files`)."""
        from shapely.geometry import Polygon

        from campfire_pipeline.imaging.inventory import Exposure
        from campfire_pipeline.roman import download
        from campfire_pipeline.roman.disk_index import SUFFIX
        from campfire_pipeline.roman.exposure import parse_l2_name

        selected = {p for filt in self.filters
                    for p in self._field_l2_files(filt)}
        rows = []
        for name, row in sorted(self.l2_index().items()):
            parts = parse_l2_name(name + SUFFIX)
            if parts is None:
                continue
            corners = download.footprint(row['footprint'])
            rows.append(Exposure(
                name=name, filter=parts['filter'],
                program=str(parts['program']).lstrip('0') or '0',
                path=row['path'], selected=row['path'] in selected,
                footprint=Polygon(corners) if corners else None))
        return rows

    def archive_search(self, area):
        from campfire_pipeline.roman import download
        return download.search_area(area)

    def native_pixel_scale(self, filter_name):
        return 0.11

    def outlier_grid(self, filter_name):
        # the pass stacks on the sky map's projection regions
        return None

    def align_catalog(self, align_cfg):
        # the field's own catalog, which has a default name (roman/refcat.py)
        from campfire_pipeline.roman import refcat
        path = refcat.catalog_path(self, align_cfg)
        if not os.path.exists(path):
            raise FileNotFoundError(path)
        return path

    def canonical_path(self, exposure):
        from campfire_pipeline.roman.disk_index import SUFFIX
        return self.exposure_path(exposure.name + SUFFIX)

    def get_l2_files(self, filter_name, skip=None, tiles=None):
        """The field's Level 2 files of one filter (:meth:`_field_l2_files`);
        a block view's are the block's: what its inputs are compared with,
        or with *tiles* its inputs."""
        if self._job is None:
            return self._field_l2_files(filter_name, skip=skip, tiles=tiles)
        keep = set(self._job.inputs if tiles else self._job.compared)
        return [f for f in self._field_l2_files(filter_name, skip=skip)
                if f in keep]

    def _field_l2_files(self, filter_name, skip=None, tiles=None):
        """The field's Level 2 files (``*_cal.asdf``) of one filter: on disk
        anywhere under ``raw/romanwfi/``, matching a `files` glob and no
        `skip` glob, science imaging (``WFI_IMAGE``), and touching the
        field's region when it has one and the named *tiles* when given
        (footprints from the disk index)."""
        from campfire_pipeline.roman import download
        from campfire_pipeline.roman.disk_index import SUFFIX
        from campfire_pipeline.roman.exposure import parse_l2_name

        globs = [p if p.endswith('*') else p + '*' for p in self.files]
        skips = [p if p.endswith('*') else p + '*' for p in
                 (list(self.skip)
                  + list(self.excluded_exposures.get(filter_name, []))
                  + list(skip or []))]
        rows = self.l2_index()
        # exposure lookups ask this often; the answer depends only on these
        key = (id(rows), filter_name.lower(), tuple(globs), tuple(skips),
               tuple(tiles or ()))
        memo = self.__dict__.setdefault('_l2_memo', {})
        if key in memo:
            return list(memo[key])
        areas = self.membership_areas()
        tile_areas = [self._tile_area(t) for t in tiles] if tiles else None
        out = []
        for name, row in rows.items():
            parts = parse_l2_name(name + SUFFIX)
            if parts is None or parts['filter'] != filter_name.lower():
                continue
            if not any(fnmatchcase(name, g) for g in globs):
                continue
            if any(fnmatchcase(name, g) for g in skips):
                continue
            if row['exposure_type'] != download.IMAGING_EXPOSURE_TYPE:
                continue
            if areas and not download.touches(row['footprint'], areas):
                continue
            if tile_areas and not download.touches(row['footprint'],
                                                   tile_areas):
                continue
            out.append(row['path'])
        memo[key] = sorted(out)
        return list(memo[key])

    def stale_field_exposures(self, filter_name):
        """Canonical exposures left in the field's own directory from before
        exposures were shared (``products/romanwfi/<field>/<filter>/``):
        nothing reads them now."""
        d = self.filter_dir(filter_name)
        if not os.path.isdir(d):
            return []
        return sorted(os.path.join(d, n) for n in os.listdir(d)
                      if _CANONICAL_RE.match(n))

    def membership_areas(self):
        """The sky the field's Level 2 files must touch: its region (padded
        by one cell) when it has one, else its tiles, else anywhere (None).
        Computed once."""
        if getattr(self, '_areas', None) is None:
            from campfire_pipeline.roman import download
            if self.region:
                self._areas = [download.region_area(self.region)]
            elif self.tiles:
                self._areas = [self._tile_area(t) for t in self.tiles]
            else:
                self._areas = []
        return self._areas or None

    # alignment: the field's maps, kept with the field (roman/align.py) -----
    def tie_maps(self, filter_name):
        """``{exposure basename: map}``: the WCS corrections the field's last
        align gave its exposures of *filter_name*."""
        from campfire_pipeline.roman import tie
        path = tie.maps_path(self, filter_name)
        try:
            stamp = os.stat(path).st_mtime_ns
        except FileNotFoundError:
            return {}
        memo = self.__dict__.setdefault('_tie_memo', {})
        if memo.get(filter_name, (None,))[0] != stamp:
            memo[filter_name] = (stamp, tie.read_maps(self, filter_name))
        return memo[filter_name][1]

    #: Whether the resolved configuration enables the field's align; the
    #: orchestrator sets it before the combine (``roman.orchestrate``). The
    #: field's own override decides when nothing has set it.
    _align_enabled = None

    @property
    def align_enabled(self):
        if self._align_enabled is not None:
            return self._align_enabled
        return bool((self.step_overrides.get('align') or {}).get('enabled',
                                                                 True))

    def has_alignment(self, path, header):
        filt = str(header.get('FILTER', '') or '').lower()
        return os.path.basename(path) in self.tie_maps(filt)

    def prepare_flags(self, filter_name, status=None, overwrite=False,
                      exclude_not_aligned=False, fuse_spike=False,
                      wcs_maps=None, **kwargs):
        """NIRCam's gate into the combine. When the field aligns, each
        exposure's flag file carries its map from the field's align, which
        the combine applies in memory; with *exclude_not_aligned* an exposure
        the map table does not list is left out."""
        if wcs_maps is None:
            aligned = exclude_not_aligned or self.align_enabled
            wcs_maps = self.tie_maps(filter_name) if aligned else {}
        self._combine_maps = wcs_maps
        self._warm_digests(filter_name, fuse_spike=fuse_spike,
                           everything=overwrite,
                           reset=kwargs.get('reset', ()))
        kept = super().prepare_flags(
            filter_name, status=status, overwrite=overwrite,
            exclude_not_aligned=exclude_not_aligned, fuse_spike=fuse_spike,
            wcs_maps=wcs_maps, **kwargs)
        self._apply_masks(filter_name, kept)
        if status is not None:
            status.load_flags(kept, self.flags_dir(filter_name,
                                                   kwargs.get('epoch')))
        return kept

    #: Worker processes of the running combine (``orchestrate.run_combine``).
    _processes = 1

    def _warm_digests(self, filter_name, fuse_spike=False, everything=False,
                      reset=()):
        """Before the flag files are made: the content digest of every
        exposure that needs one (``flags.needs_digest``), computed on the
        combine's worker processes and kept in the field's work directory
        for its other blocks and later runs (``manifest.use_digest_cache``).
        A new flag file takes it from there (``flags.ensure``)."""
        import time

        from campfire_pipeline.common.io import log
        from campfire_pipeline.imaging import flags as _flags
        from campfire_pipeline.imaging import manifest
        manifest.use_digest_cache(os.path.join(
            super().filter_dir(filter_name, work=True), 'digests'))
        work = self.filter_dir(filter_name, work=True)
        reset = set(reset)
        t0 = time.time()
        canon = self.get_exposure_files(filter_name)
        need = [p for p in canon
                if everything or os.path.basename(p) in reset
                or _flags.needs_digest(work, p, fuse_spike)]
        done = _flags.warm_digests(need, processes=self._processes)
        log(f"flags: {len(need)} of {len(canon)} exposure(s) of "
            f"{filter_name} need a flag file made or checked; {done} "
            f"digest(s) computed, the others were kept "
            f"({time.time() - t0:.0f} s)")

    #: The field's user masks go to its flag files, not to the exposures,
    #: which every field shares (``nircam.orchestrate`` skips ``apply_mask``).
    MASKS_IN_FLAGS = True

    def _apply_masks(self, filter_name, exposures):
        """Bring the ``MASK`` plane of each exposure's flag file in line with
        its region file under the field's mask directory
        (``imaging.flags.write_mask``)."""
        from campfire_pipeline.common.io import log
        from campfire_pipeline.imaging import flags as _flags
        from campfire_pipeline.imaging.steps import apply_masks as _am
        work = self.filter_dir(filter_name, work=True)
        changed = 0
        for path in exposures:
            reg = _am.reg_file_for(path, self.mask_dir)
            current = _am.reg_hash(reg)
            if current == _flags.mask_reg(work, path):
                continue
            mask = None
            if current is not None:
                from astropy.io import fits
                from regions import Regions
                shape = fits.getheader(path, 'SCI')
                shape = (int(shape['NAXIS2']), int(shape['NAXIS1']))
                mask = _am._rasterize_regions(
                    Regions.read(reg), _am._exposure_fits_wcs(path), shape,
                    reg_file=reg).astype(bool)
            _flags.write_mask(work, path, mask, current)
            changed += 1
        if changed:
            log(f"combine: user masks of {changed} exposure(s) of "
                f"{filter_name} updated in the field's flag files")

    def _quarantine_not_aligned(self, canon, work_dir):
        from campfire_pipeline.common.io import log
        from campfire_pipeline.imaging import flags as _flags
        maps = getattr(self, '_combine_maps', None) or {}
        kept = [p for p in canon if os.path.basename(p) in maps]
        left = [p for p in canon if os.path.basename(p) not in maps]
        for p in left:
            _flags.remove(work_dir, p)
        if left:
            log(f"combine: {len(left)} exposure(s) are not in the field's map "
                f"table and are left out of the mosaic. Run `cfpipe romanwfi align "
                f"--field {self.name}`, or `combine --include-unaligned`.")
        return kept

    def _tile_area(self, tile_name):
        """A tile as ``download.resolve_target`` gives an area."""
        from shapely.geometry import Polygon

        from campfire_pipeline.roman import download
        # projected about the tile's own tangent point (corner RAs can't be
        # averaged across RA 0)
        ra0, dec0 = self._tile(tile_name).get('tangent_point',
                                              self.tangent_point)
        corners = self.get_tile_corners(tile_name)
        return (float(ra0), float(dec0),
                Polygon(download._project(corners, ra0, dec0)))

    def _setup_reference_dirs(self, scope, campfire_root):
        self.mask_dir = str(dir_for('romanwfi_mask', scope, root=campfire_root))
        self.align_dir = str(dir_for('romanwfi_align', scope,
                                     root=campfire_root))
        # One reference catalog per field, shared with NIRCam and MIRI.
        self.refcat_dir = str(dir_for('nircam_astrom_cat', scope,
                                      root=campfire_root))
        # No Roman equivalents: stacked bad-pixel masks, wisp templates,
        # custom flats.
        self.bad_pixel_dir = None
        self.wisp_dir = None
        self.flats_dir = None
        self.shared_reference_dir = None
        for d in (self.mask_dir, self.align_dir, self.refcat_dir):
            os.makedirs(d, exist_ok=True)

    def is_sw_filter(self, filter_name):
        return False

    def is_lw_filter(self, filter_name):
        return False
