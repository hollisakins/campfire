"""
Observation dataclass: NIRSpec observation configuration and workspace management.
"""

import os
import re
import glob
import shutil
import toml
import numpy as np
from dataclasses import dataclass, field
from typing import FrozenSet, List, Optional
from textwrap import dedent
from astropy.io import fits
from astropy.table import Table

from campfire_layout import (
    Scope,
    dir_for,
    raw_dir as layout_raw_dir,
    reference_dir as layout_reference_dir,
)
from campfire_pipeline.common.io import log
from campfire_pipeline.nirspec.source_selection import KEYS as SOURCE_KEYS, SourceSelection

# Default slitlet assumed when a file is missing the NOD_TYPE keyword.
# Some Cycle 1 programs do not write NOD_TYPE; the canonical format is
# "N-SHUTTER-SLITLET", so a 3-shutter slitlet is "3-SHUTTER-SLITLET".
DEFAULT_NOD_TYPE = '3-SHUTTER-SLITLET'

# Defaults assumed when a file is missing the dither point-count keywords
# (issue #415). Same Cycle 1 blind spot as NOD_TYPE above: PRIDTPTS only
# entered the jwst core schema in 0.18.2 (2021-01, PR #5618) — which also
# renamed SUBPXPNS to SUBPXPTS — and SDP kept writing SUBPXPTS = 0 for some
# NIRSpec modes until Build 9.0 (SDP 2022.4). 1 primary and 1 subpixel dither
# point means "no dithering beyond the nod pattern", which is what these
# programs actually did. The jwst association rules make the same assumption:
# they read subpxpts through `sources=["subpxpns", "subpxpts"]` and treat
# missing / null / zero alike (rules_level2_base.nrs_fss_nods_overlap).
DEFAULT_PRIMARY_DITHER_POINTS = 3
DEFAULT_SUBPIXEL_DITHER_POINTS = 1

# NIRSpec spectroscopic exposure types the pipeline can reduce. MSA (MOS) is
# the original mode; standalone fixed-slit (NRS_FIXEDSLIT) is handled via the
# jwst native fixed-slit path (no MSA metadata file). Used to filter raw uncals
# in glob(check_exp_type=True).
SUPPORTED_EXP_TYPES = ('NRS_MSASPEC', 'NRS_FIXEDSLIT')

# An observation is reduced in one mode, set by ``mode`` in observations.toml:
# 'msa' (the default; also standalone fixed slits) or 'ifu'. The mode decides
# which raw exposures belong to it and which stages apply.
MODE_EXP_TYPES = {'msa': SUPPORTED_EXP_TYPES, 'ifu': ('NRS_IFU',)}


def read_nod_type(hdr, filename):
    """Read NOD_TYPE from a primary header, defaulting if missing.

    Some Cycle 1 programs do not write the NOD_TYPE keyword. When it is
    absent we assume a 3-shutter slitlet (`DEFAULT_NOD_TYPE`) and emit a
    warning so the assumption is visible.

    Parameters
    ----------
    hdr : astropy.io.fits.Header
        Primary header to read from.
    filename : str
        File path or name, used only for the warning message.

    Returns
    -------
    str
        The NOD_TYPE value, or `DEFAULT_NOD_TYPE` if the keyword is absent.
    """
    if 'NOD_TYPE' in hdr:
        return hdr['NOD_TYPE']
    # Fixed-slit exposures don't use MSA shutter slitlets and routinely omit
    # NOD_TYPE. Fall back to the dither pattern type (e.g. '3-POINT-NOD')
    # instead of the MSA slitlet default — and don't warn, since absence is
    # expected for this mode.
    if str(hdr.get('EXP_TYPE', '')).upper() == 'NRS_FIXEDSLIT':
        return hdr.get('PATTTYPE', 'FIXED-SLIT-NOD')
    log(f"WARNING: NOD_TYPE keyword missing from {os.path.basename(filename)}; "
        f"assuming {DEFAULT_NOD_TYPE}")
    return DEFAULT_NOD_TYPE


def _read_dither_points(hdr, filename, keywords, default, label):
    """Read a positive integer dither point-count from a primary header.

    Shared backend for :func:`read_primary_dither_points` and
    :func:`read_subpixel_dither_points`. Tries each name in *keywords* in
    order and returns the first that parses as a positive integer; a keyword
    that is absent, non-numeric, or <= 0 is skipped. Zero is rejected rather
    than trusted because SDP wrote SUBPXPTS = 0 for some NIRSpec modes until
    Build 9.0, and a zero point-count is never physically meaningful.

    Returns *default* (with a warning naming the file) when nothing usable is
    found.
    """
    for keyword in keywords:
        if keyword not in hdr:
            continue
        try:
            value = int(hdr[keyword])
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    log(f"WARNING: no usable {label} keyword ({'/'.join(keywords)}) in "
        f"{os.path.basename(filename)}; assuming {default}")
    return default


def read_primary_dither_points(hdr, filename):
    """Read PRIDTPTS from a primary header, defaulting if missing (issue #415).

    Parameters
    ----------
    hdr : astropy.io.fits.Header
        Primary header to read from.
    filename : str
        File path or name, used only for the warning message.

    Returns
    -------
    int
        The number of primary dither points, or
        `DEFAULT_PRIMARY_DITHER_POINTS` if the keyword is absent or unusable.
    """
    return _read_dither_points(hdr, filename, ('PRIDTPTS',),
                               DEFAULT_PRIMARY_DITHER_POINTS,
                               'primary dither points')


def read_subpixel_dither_points(hdr, filename):
    """Read SUBPXPTS from a primary header, defaulting if missing (issue #415).

    Falls back to the pre-2021 spelling ``SUBPXPNS`` before defaulting, so
    programs ingested before the jwst 0.18.2 rename still yield their real
    value instead of the assumed one.

    Parameters
    ----------
    hdr : astropy.io.fits.Header
        Primary header to read from.
    filename : str
        File path or name, used only for the warning message.

    Returns
    -------
    int
        The number of subpixel dither points, or
        `DEFAULT_SUBPIXEL_DITHER_POINTS` if neither keyword is usable.
    """
    return _read_dither_points(hdr, filename, ('SUBPXPTS', 'SUBPXPNS'),
                               DEFAULT_SUBPIXEL_DITHER_POINTS,
                               'subpixel dither points')


def _validate_program_slug(obs_name, program_slug):
    """Best-effort check that observations.toml ``program`` is a real slug.

    A program *name*/slug mix-up is otherwise baked into the ECSV metadata
    here and only surfaces much later at deploy time as a cryptic Supabase
    RLS error. Validation requires programs.toml; its absence is not an error
    (the pipeline is usable without it).
    """
    from campfire_pipeline.config import resolve_programs_file

    try:
        programs_file = resolve_programs_file()
    except FileNotFoundError:
        return

    with open(programs_file, 'r') as f:
        programs = toml.load(f)

    if program_slug in programs:
        return

    matches = [
        slug for slug, info in programs.items()
        if str(info.get('program_name', '')).lower() == str(program_slug).lower()
    ]
    hint = (
        f" '{program_slug}' is the program_name of slug '{matches[0]}' — use "
        f"the slug, not the name." if matches else ''
    )
    known = ', '.join(sorted(programs)) or '(none)'
    raise ValueError(
        f"Observation '{obs_name}': program '{program_slug}' is not a slug in "
        f"{programs_file}.{hint} Program slugs are the [section] keys in "
        f"programs.toml; known slugs: {known}."
    )


def _check_aperture(obs_name, target):
    """A target's aperture is a circle (``radius``) or an ellipse (``a``,
    ``b``, optional ``pa``), in arcsec and degrees east of north; neither
    means the default circle."""
    where = f"Observation '{obs_name}', target {target['id']}"
    ellipse = [k for k in ('a', 'b', 'pa') if k in target]
    if 'radius' in target and ellipse:
        raise ValueError(f"{where}: give radius or a/b/pa, not both")
    if ellipse and not ('a' in target and 'b' in target):
        raise ValueError(f"{where}: an elliptical aperture needs both a and b")
    for k in ('radius', 'a', 'b'):
        if k in target and not float(target[k]) > 0:
            raise ValueError(f"{where}: {k} must be positive (arcsec)")


def _check_point_source(obs_name, target):
    """``point_source = true`` needs an aperture that has a correction."""
    from campfire_pipeline.nirspec.ifu import apcorr, extract
    where = f"Observation '{obs_name}', target {target['id']}"
    if not isinstance(target.get('point_source', False), bool):
        raise ValueError(f"{where}: point_source must be true or false")
    if target.get('point_source'):
        a, b, _ = extract.aperture(target, 0.25)
        if not apcorr.supported(a, b):
            raise ValueError(f"{where}: point_source needs {apcorr.SUPPORTED}")


def _parse_targets(obs_name, entries):
    """Validate an observation's ``[[<obs>.targets]]`` tables."""
    targets, seen = [], set()
    for entry in entries:
        missing = [k for k in ('id', 'ra', 'dec') if k not in entry]
        if missing:
            raise ValueError(f"Observation '{obs_name}': a target is missing {missing}")
        target = dict(entry)
        if isinstance(target['id'], bool) or not isinstance(target['id'], int):
            raise ValueError(
                f"Observation '{obs_name}': target id {target['id']!r} is not an integer")
        if target['id'] in seen:
            raise ValueError(f"Observation '{obs_name}': target id {target['id']} is repeated")
        seen.add(target['id'])
        target['ra'], target['dec'] = float(target['ra']), float(target['dec'])
        _check_aperture(obs_name, target)
        _check_point_source(obs_name, target)
        targets.append(target)
    return targets


@dataclass
class Observation:
    name: str
    field: str
    program: str
    program_id: int
    data_subdir: str
    files: List[str]
    gratings: List[str] = field(default_factory=list)
    stage_overrides: dict = field(default_factory=dict)
    config_groups: dict = field(default_factory=dict)
    manual_masks: dict = field(default_factory=dict)
    mode: str = 'msa'
    # IFU targets: prior positions written by hand, each a dict with an
    # integer ``id`` unique in the observation, ``ra``, ``dec`` (deg) and
    # optional keys (``name``, ``catalog_id``, ``mask_radius``,
    # ``point_source``, and the extraction aperture: ``radius`` or ``a``,
    # ``b``, ``pa``).
    targets: List[dict] = field(default_factory=list)
    # MSA sources to reduce (source_ids / exclude_source_ids)
    sources: SourceSelection = SourceSelection()

    directories_setup: bool = False

    # Grating/filter selection (issue #446), set by select_modes(); None means
    # no restriction on that axis. Lower-case names, matched case-insensitively
    # against the GRATING / FILTER primary-header keywords.
    selected_gratings: Optional[FrozenSet[str]] = None
    selected_filters: Optional[FrozenSet[str]] = None

    @classmethod
    def load(cls, name, observations_file=None):
        from campfire_pipeline.config import resolve_observations_file

        observations_file = resolve_observations_file(observations_file)
        with open(observations_file, 'r') as f:
            observations_config = toml.load(f)

        if name not in observations_config:
            raise ValueError(f"Observation '{name}' not found in {observations_file}")

        obs = observations_config[name]

        field_name = obs['field']
        program_slug = obs['program']
        _validate_program_slug(name, program_slug)
        data_subdir = obs['data_subdir']
        gratings = obs.get('gratings', [])
        mode = str(obs.get('mode', 'msa')).lower()
        if mode not in MODE_EXP_TYPES:
            raise ValueError(
                f"Observation '{name}': mode '{mode}' is not one of {sorted(MODE_EXP_TYPES)}")
        targets = _parse_targets(name, obs.get('targets', []))
        sources = SourceSelection.from_config(name, obs)
        if sources and mode != 'msa':
            raise ValueError(f"Observation '{name}': {' and '.join(SOURCE_KEYS)} are for MSA "
                             f"observations; an {mode.upper()} observation reduces its targets")

        files = obs['files']
        if isinstance(files, str):
            files = [files]
        elif isinstance(files, list):
            pass
        else:
            raise TypeError

        if 'program_id' in obs:
            program_id = int(obs['program_id'])
        else:
            # Extract program ID from JWST filename pattern: jw<ppppp>...
            assert files[0].startswith('jw')
            program_id = int(files[0][2:7])

        # Capture per-observation stage config overrides. 'line_fitting' is the
        # post-inspection emission-line stage ([<obs>.line_fitting], read by
        # cfpipe nirspec linefit via obs.stage_overrides).
        stage_overrides = {}
        for key in ['stage1', 'stage2', 'stage3', 'line_fitting']:
            if key in obs and isinstance(obs[key], dict):
                stage_overrides[key] = obs[key]

        # Parse config_groups: list-of-lists → flat dict mapping each config to group label
        # e.g. [['04101','06101'], ['07101','09101']]
        # becomes {'04101': '04101', '06101': '04101', '07101': '07101', '09101': '07101'}
        config_groups = {}
        for group in obs.get('config_groups', []):
            label = group[0]
            for cfg in group:
                config_groups[cfg] = label

        # Manual masks are NOT read from observations.toml anymore (design §3.5):
        # they live as .reg files under reference/nirspec/<obs>/masks/, populated by
        # `campfire deploy nirspec pull-rate-masks` (web) or local mask editing, and
        # loaded into self.manual_masks in setup_workspace_directory (the reference
        # dir isn't known until then). Left empty here.
        return cls(
            name=name,
            field=field_name,
            program=program_slug,
            program_id=program_id,
            data_subdir=data_subdir,
            files=files,
            gratings=gratings,
            stage_overrides=stage_overrides,
            config_groups=config_groups,
            mode=mode,
            targets=targets,
            sources=sources,
        )

    def setup_workspace_directory(self, data_dir, product_dir, overwrite=False):
        """
        Create working directories for an observation.

        Parameters:
        -----------
        overwrite : bool
            Whether to overwrite existing workspace

        Returns:
        --------
        str : Path to the workspace directory
        """
        # Issue #213 (PR-2): the instrument-parity layout (#212 PR-4) is now
        # resolved through the single shared layout contract (campfire_layout),
        # the one authority shared with the deploy/download client. ``product_dir``
        # and ``data_dir`` are ``$CAMPFIRE_ROOT/{products,raw}``; their parent is
        # the data root the contract anchors on (reference/ shares that root).
        scope = Scope(obs=self.name)
        root = os.path.dirname(os.path.abspath(product_dir))
        self.workspace_dir = str(dir_for('nirspec_spec', scope, root=root))
        self.reference_dir = str(layout_reference_dir('nirspec', scope, root=root))

        # Create workspace directory
        if os.path.exists(self.workspace_dir) and overwrite:
            log(f"Removing existing workspace: {self.workspace_dir}")
            shutil.rmtree(self.workspace_dir)

        if not os.path.exists(self.workspace_dir):
            os.makedirs(self.workspace_dir, exist_ok=True)
            log(f"Created workspace directory: {self.workspace_dir}")
        os.makedirs(self.reference_dir, exist_ok=True)

        self.raw_dir = str(layout_raw_dir(
            'nirspec', Scope(data_subdir=self.data_subdir),
            root=os.path.dirname(os.path.abspath(data_dir))))
        self.rate_files = self.select_files(self.glob('_rate.fits'))

        # Manual masks live under reference/nirspec/<obs>/masks/*.reg (design §3.5);
        # load them now that reference_dir is known. Keyed by rate basename (the
        # <exposure_root>_<detector> stem = masks._rate_basename), the same key the
        # stage1/stage2 consumers look up.
        self.manual_masks = self._load_manual_masks_from_reg()

        self.directories_setup = True

    def _load_manual_masks_from_reg(self) -> dict:
        """Read reference/nirspec/<obs>/masks/*.reg into a {basename: reg_string} dict."""
        masks_dir = os.path.join(self.reference_dir, "masks")
        out: dict[str, str] = {}
        if os.path.isdir(masks_dir):
            for fname in sorted(os.listdir(masks_dir)):
                if fname.endswith(".reg"):
                    with open(os.path.join(masks_dir, fname)) as f:
                        out[fname[:-len(".reg")]] = f.read()
        return out

    def discover_raw_files(self):
        """Discover raw uncal files and associated MSA metadata.

        Must be called after setup_workspace_directory. Populates
        self.uncal_files, self.msa_meta_files, and self.rate_files.

        Raises RuntimeError if no raw files are found.
        """
        all_uncal_files = self.glob('_uncal.fits', check_exp_type=True, directory=self.raw_dir)

        if len(all_uncal_files) == 0:
            raise RuntimeError(f"No raw data files found for observation {self.name}!")

        self.uncal_files = self.select_files(all_uncal_files)
        if len(self.uncal_files) == 0:
            raise RuntimeError(
                f"No raw data files for observation {self.name} match "
                f"{self.mode_selection_label()}!"
            )

        msa_meta_files_needed = set()
        for src_file in self.uncal_files:
            # Read MSAMETFL header from uncal file to find associated MSA meta file
            try:
                with fits.open(src_file) as hdul:
                    msametfl = hdul[0].header.get('MSAMETFL', '')
                    if msametfl:
                        # MSAMETFL contains the basename of the MSA meta file
                        msa_meta_files_needed.add(os.path.join(self.raw_dir, msametfl))
                    else:
                        log(f"No MSAMETFL header found in {os.path.basename(src_file)}")
            except Exception as e:
                log(f"Could not read MSAMETFL header from {os.path.basename(src_file)}: {e}")
        self.msa_meta_files = msa_meta_files_needed

        self.rate_files = []
        for uncal_file in self.uncal_files:
            rate_file = uncal_file.replace('_uncal.fits', '_rate.fits').replace(self.raw_dir, self.workspace_dir)
            self.rate_files.append(rate_file)

    def symlink_uncal_files(self, overwrite=False):

        log(self.rate_files)
        if all([os.path.exists(f) for f in self.rate_files]) and not overwrite:
            log('All rate files already exist, and overwrite=False! No new rate files will be generated.')
            return False

        # Symlink uncal files into workspace and track MSA meta files needed
        for src_file in self.uncal_files:
            dst_file = os.path.join(self.workspace_dir, os.path.basename(src_file))
            rate_file = dst_file.replace('_uncal.fits', '_rate.fits')
            if not os.path.exists(dst_file) and (not os.path.exists(rate_file) or overwrite):
                log(f"Linking {os.path.basename(src_file)} to workspace")
                os.symlink(src_file, dst_file)

        for msa_meta_file in self.msa_meta_files:
            dst_msa_meta_file = os.path.join(self.workspace_dir, os.path.basename(msa_meta_file))

            if os.path.exists(msa_meta_file):
                if not os.path.exists(dst_msa_meta_file):
                    log(f"Copying MSA meta file {os.path.basename(msa_meta_file)} to workspace")
                    shutil.copy2(msa_meta_file, dst_msa_meta_file)
                else:
                    log(f"MSA meta file {os.path.basename(msa_meta_file)} already exists in workspace")
            else:
                log(f"MSA meta file not found: {msa_meta_file}")

        return True

    @property
    def stuck_closed_shutters_file(self):
        # reducer-decision state lives under reference/nirspec/<obs>/ (issue #212 PR-4)
        return os.path.join(self.reference_dir, 'stuck_closed_shutters.toml')

    @property
    def bkg_override_file(self):
        return os.path.join(self.reference_dir, 'nodded_background_overrides.toml')

    @property
    def stuck_closed_shutters(self):

        file = os.path.join(self.stuck_closed_shutters_file)
        if not os.path.exists(file):
            log(f'No stuck closed shutter file found, creating blank {file}')
            with open(file, 'w') as f:
                docstring = dedent(f"""
                # vetted stuck closed shutter list for {self.name}
                # format is a table for each "root" file name, which
                # consists of obs/visit/config, e.g. "jw06368001001_03101"
                # the list of stuck closed shutters for a source ID should
                # be given as a key-value pair in the table; for example:
                # [jw06368001001_03101]
                #     12345 = [1,2,3]
                """)
                f.write(docstring)

        data = toml.load(file)

        # Build lists for each column
        roots = []
        source_ids = []
        shutters = []

        for root in data:
            for entry in data[root]:
                roots.append(root)
                source_ids.append(int(entry))
                shutters.append(list(data[root][entry]))

        # Create table from columns
        tab = Table({
            'root': roots,
            'source_id': source_ids,
            'shutters': shutters
        })

        return tab

    @property
    def bkg_overrides(self):

        file = os.path.join(self.bkg_override_file)
        if not os.path.exists(file):
            log(f'No nodded background override found, creating blank {file}')
            with open(file, 'w') as f:
                docstring = dedent(f"""
                # nodded background overrides for {self.name}
                # format is like the stuck closed shutter list, e.g., there's
                # a table for each "root" file name, which
                # consists of obs/visit/config, e.g. "jw06368001001_03101"
                # for each source ID, the background shutters to use for
                # each nod should be given as a key-value pair in the table;
                # for example:""" + """
                # [jw06368001001_03101]
                #     12345 = {3=[1]}
                # (for source 12345, only use nod 1 as background for nod 3)
                #
                # NOTE: nod numbers are the exposure sequence numbers from the
                # FITS filenames (the 3rd underscore-delimited segment), NOT
                # sequential indices. If a TACONFIRM exposure is 00001, the
                # first science nod will be 2, not 1.
                """)
                f.write(docstring)

        data = toml.load(file)
        result = {}
        for root in data:
            result[root] = {}
            for srcid in data[root]:
                result[root][srcid] = {}
                for nod in data[root][srcid]:
                    result[root][srcid][nod] = list(data[root][srcid][nod])

        return result

    @property
    def stuck_closed_shutters_mtime(self):
        """Return the modification time of the vetted stuck closed shutters file.

        Returns
        -------
        float
            Unix timestamp of last modification, suitable for storing in FITS headers
        """
        return os.path.getmtime(self.stuck_closed_shutters_file)

    @property
    def bkg_override_mtime(self):
        """Return the modification time of the nodded background override file.

        Returns
        -------
        float
            Unix timestamp of last modification, suitable for storing in FITS headers
        """
        return os.path.getmtime(self.bkg_override_file)

    # ------------------------------------------------------------------
    # Grating/filter selection (issue #446)
    # ------------------------------------------------------------------

    def select_modes(self, gratings=None, filters=None):
        """Restrict the observation to exposures with these gratings / filters.

        Every stage picks its inputs through :attr:`rate_files`,
        :meth:`discover_raw_files`, :meth:`discover_files` or
        :meth:`select_files`, so setting the selection once confines a whole
        ``run`` (including the stuck-shutter re-run inside stage2a) to the
        chosen settings. Within one axis the values are OR'd, across the two
        axes AND'd; an empty / None axis is unrestricted. Names are
        case-insensitive (``'g395m'`` or ``'G395M'``).

        Call after :meth:`setup_workspace_directory` (it re-filters
        :attr:`rate_files`) and before :meth:`discover_raw_files`.
        """
        self.selected_gratings = (
            frozenset(str(g).strip().lower() for g in gratings) if gratings else None)
        self.selected_filters = (
            frozenset(str(f).strip().lower() for f in filters) if filters else None)
        if self.directories_setup:
            self.rate_files = self.select_files(self.glob('_rate.fits'))

    @property
    def has_mode_selection(self) -> bool:
        return bool(self.selected_gratings) or bool(self.selected_filters)

    def mode_selection_label(self) -> str:
        """Human-readable description of the selection, for log lines."""
        parts = []
        if self.selected_gratings:
            parts.append('grating ' + '|'.join(sorted(self.selected_gratings)))
        if self.selected_filters:
            parts.append('filter ' + '|'.join(sorted(self.selected_filters)))
        return ' and '.join(parts) if parts else 'all gratings/filters'

    def mode_matches(self, grating, filt) -> bool:
        """True iff a (grating, filter) pair passes the current selection."""
        if self.selected_gratings and str(grating).strip().lower() not in self.selected_gratings:
            return False
        if self.selected_filters and str(filt).strip().lower() not in self.selected_filters:
            return False
        return True

    def select_files(self, paths):
        """Keep the exposure files whose GRATING/FILTER headers pass the selection.

        A no-op (no header reads) when nothing is selected.
        """
        paths = list(paths)
        if not self.has_mode_selection:
            return paths
        kept = []
        for p in paths:
            hdr = fits.getheader(p, ext=0)
            if self.mode_matches(hdr.get('GRATING', ''), hdr.get('FILTER', '')):
                kept.append(p)
        return kept

    def available_modes(self):
        """Sorted lower-case (grating, filter) pairs present for this observation.

        Collected from the raw uncals, the workspace rate files and the final
        ``*_spec.fits`` products, whichever exist (call after
        :meth:`setup_workspace_directory`). Used to reject a selection that
        matches nothing, so a typo fails loudly instead of running zero files.
        """
        from campfire_pipeline.metadata.reader import parse_fits_filename

        modes = set()
        exposures = []
        if os.path.isdir(self.raw_dir):
            exposures += self.glob('_uncal.fits', directory=self.raw_dir)
        exposures += self.glob('_rate.fits')
        for p in exposures:
            try:
                hdr = fits.getheader(p, ext=0)
            except OSError:
                continue
            grating, filt = hdr.get('GRATING'), hdr.get('FILTER')
            if grating and filt:
                modes.add((str(grating).strip().lower(), str(filt).strip().lower()))
        for p in glob.glob(os.path.join(self.workspace_dir, '*_spec.fits')):
            try:
                parsed = parse_fits_filename(os.path.basename(p))
            except ValueError:
                continue
            modes.add((parsed['grating'].lower(), parsed['filter'].lower()))
        return sorted(modes)

    def _is_science_exposure(self, path):
        """True if the raw file at *path* is an exposure this mode reduces.

        IFU leakage exposures (``IS_IMPRT``) are left out: they are not
        subtracted yet.
        """
        header = fits.getheader(path)
        if header.get('EXP_TYPE') not in MODE_EXP_TYPES[self.mode]:
            return False
        return not (self.mode == 'ifu' and header.get('IS_IMPRT', False))

    def glob(self, ext, check_exp_type=False, directory=None):
        """
        Search for files in the Observation's workspace directory, matching the Observation file specification and a given extension.
        If directory kwarg is provided, search that directory instead of Observation.workspace_dir.
        Patterns prefixed with '~' are exclusion patterns: matching files are removed from results.
        """
        if directory is None:
            directory = self.workspace_dir

        include_patterns = [p for p in self.files if not p.startswith('~')]
        exclude_patterns = [p[1:] for p in self.files if p.startswith('~')]

        result = []
        for file_pattern in include_patterns:
            pattern_path = os.path.join(directory, file_pattern + ext)
            resulti = glob.glob(pattern_path)

            if check_exp_type:
                result += [r for r in resulti if self._is_science_exposure(r)]
            else:
                result += resulti

        # Remove files matching exclusion patterns
        for exc_pattern in exclude_patterns:
            exc_path = os.path.join(directory, exc_pattern + ext)
            excluded = set(glob.glob(exc_path))
            result = [r for r in result if r not in excluded]

        return sorted(result)

    def discover_files(self, ext='canonical', source_ids='all'):
        """Discover pipeline product files in the workspace directory.

        Parameters
        ----------
        ext : str
            File extension to search for (default ``'canonical'``, issue #212):
            discovers the bare canonical spectrum-exposure files
            ``{root}_{config}_{nod}_{detector}_{source}.fits`` (one per
            exposure x detector x source, replacing the old
            ``_cal``/``_cal_bkgsub``/``_s2d``/``_s2d_bkgsub`` quartet). Legacy
            suffix modes (``'cal'``, ``'cal_bkgsub'``) still work for back-compat.
        source_ids : list or 'all'
            Source IDs to filter by, or 'all' for no filtering. The grating /
            filter selection (:meth:`select_modes`) and the sources of
            ``observations.toml`` (:attr:`sources`) apply on top.

        Returns
        -------
        Table
            Astropy table with columns: path, name, source_id, detector,
            obs, filter, grating, dither_pattern_type, primary_dither_points,
            subpixel_dither_points, total_dither_points, dither_position,
            nod_type, filter_grating, config, nod, root, shutter_id.
        """
        if ext == 'canonical':
            # Bare canonical files end in ``_nrs[12]_<source>.fits``. Globbing
            # every matching .fits and filtering on that suffix cleanly excludes
            # _rate / _spec / _x1d / _msa metafiles and any legacy _cal/_s2d.
            canon_re = re.compile(r'_nrs[12]_\d+\.fits$')
            paths = [p for p in self.glob(ext='.fits')
                     if canon_re.search(os.path.basename(p))]
            if source_ids != 'all':
                sids = {str(s) for s in source_ids}
                paths = [p for p in paths
                         if os.path.basename(p)[:-len('.fits')].split('_')[-1] in sids]
            paths = sorted(paths)
            _source_id = lambda name: int(name[:-len('.fits')].split('_')[-1])
        else:
            paths = self.glob(ext=f'_{ext}.fits')
            if source_ids != 'all':
                new_paths = []
                for source_id in source_ids:
                    new_paths += [p for p in paths if f'_{source_id}_' in p]
                paths = new_paths
            _source_id = lambda name: int(name.replace(f'_{ext}.fits', '').split('_')[-1])
        if self.sources:
            paths = [p for p in paths if _source_id(os.path.basename(p)) in self.sources]

        filt, grat = [], []
        PATTTYPE, PRIDTPTS, PATT_NUM, NUMDTHPT, NOD_TYPE, SUBPXPTS = [], [], [], [], [], []
        SHUTTRID, SHUTSTA = [], []
        kept_paths = []
        for f in paths:
            hdr = fits.getheader(f, ext=0)
            # Grating/filter selection (issue #446). A nod / background group
            # never spans settings (one activity = one grating+filter), so
            # dropping rows here cannot split a group in group_files.
            if not self.mode_matches(hdr['GRATING'], hdr['FILTER']):
                continue
            kept_paths.append(f)
            filt.append(hdr['FILTER'])
            grat.append(hdr['GRATING'])
            PATTTYPE.append(hdr['PATTTYPE'])
            PRIDTPTS.append(read_primary_dither_points(hdr, f))
            PATT_NUM.append(hdr['PATT_NUM'])
            NUMDTHPT.append(hdr['NUMDTHPT'])
            NOD_TYPE.append(read_nod_type(hdr, f))
            SUBPXPTS.append(read_subpixel_dither_points(hdr, f))
            hdr1 = fits.getheader(f, ext=1)
            SHUTTRID.append(hdr1['SHUTTRID'])
            SHUTSTA.append(hdr1.get('SHUTSTA', ''))
        paths = kept_paths

        files = Table()
        files['path'] = paths
        files['name'] = [os.path.basename(f['path']) for f in files]
        files['source_id'] = [_source_id(os.path.basename(p)) for p in paths]
        files['detector'] = ['nrs'+f['name'].split('nrs')[-1][0] for f in files]
        files['obs'] = [f['name'].split('_')[0] for f in files]
        files['filter'] = filt
        files['grating'] = grat
        files['dither_pattern_type'] = PATTTYPE
        files['primary_dither_points'] = PRIDTPTS
        files['subpixel_dither_points'] = SUBPXPTS
        files['total_dither_points'] = NUMDTHPT
        files['dither_position'] = PATT_NUM
        files['nod_type'] = NOD_TYPE
        files['filter_grating'] = [f['grating'].lower()+'_'+f['filter'].lower() for f in files]
        files['config'] = [f['name'].split('_')[1] for f in files]
        files['nod'] = [f['name'].split('_')[2] for f in files]
        files['root'] = ['_'.join(f['name'].split('_')[:2]) for f in files]
        files['shutter_id'] = SHUTTRID
        files['shutter_state'] = SHUTSTA

        # Map configs to group labels for cross-config nod pairing
        files['config_group'] = [self.config_groups.get(f['config'], f['config']) for f in files]

        return files

    @staticmethod
    def group_files(files):
        """Group files into nod patterns for background subtraction.

        Adds columns to *files*:
        - bkg_group: unique integer per background-subtraction group (per-detector)
        - exp_group: groups files from the same exposure across both detectors
        - subpx_dither: sub-pixel dither index

        Parameters
        ----------
        files : Table
            Output of :meth:`discover_files`.

        Returns
        -------
        Table
            Same table with group columns added.
        """
        files['bkg_group'] = -1
        files['exp_group'] = -1
        files['subpx_dither'] = -1
        bkg_group_id = 0
        exp_group_id = 0

        for source_id in np.unique(files['source_id']):
            mask1 = files['source_id'] == source_id

            for observation in np.unique(files['obs'][mask1]):
                mask2 = mask1 & (files['obs'] == observation)

                group_col = 'config_group' if 'config_group' in files.colnames else 'config'
                for config in np.unique(files[group_col][mask2]):
                    mask3 = mask2 & (files[group_col] == config)
                    files3 = files[mask3]

                    root = files3['root'][0]

                    subpx_dither = np.ones(len(files3))

                    if len(files3) == 0:
                        raise Exception(f"No files found for group {root}. Something went wrong!")

                    if files3['dither_pattern_type'][0] == 'NONE':
                        pass

                    elif (files3['dither_pattern_type'][0] == '2-POINT-WITH-NIRCAM-SIZE3') and ('SHUTTER-SLITLET' in files3['nod_type'][0]) and (files3['subpixel_dither_points'][0] == 2):
                        subpx_dither = np.where(np.isin(files3['dither_position'], [1,3,5]), 1, 2)

                    elif (files3['dither_pattern_type'][0] == '2-POINT-WITH-NIRCAM-SIZE2') and ('SHUTTER-SLITLET' in files3['nod_type'][0]) and (files3['subpixel_dither_points'][0] == 2):
                        subpx_dither = np.where(np.isin(files3['dither_position'], [1,3,5]), 1, 2)

                    elif (files3['dither_pattern_type'][0] == '2-POINT-WITH-NIRCAM-SIZE1') and ('SHUTTER-SLITLET' in files3['nod_type'][0]) and (files3['subpixel_dither_points'][0] == 2):
                        subpx_dither = np.where(np.isin(files3['dither_position'], [1,3,5]), 1, 2)

                    elif files3['dither_pattern_type'][0].endswith('-NOD') and files3['subpixel_dither_points'][0] == 1:
                        # NIRSpec fixed-slit along-slit nodding (e.g. 2-POINT-NOD,
                        # 3-POINT-NOD). Without sub-pixel dithering, every nod in
                        # the config is mutually background for the others, so they
                        # all share one bkg_group per detector (subpx_dither stays
                        # 1). Leapfrog subtraction happens in stage2b, which
                        # handles 2/3/5 exposures.
                        pass

                    elif files3['dither_pattern_type'][0].endswith('-NOD') and files3['subpixel_dither_points'][0] > 1:
                        # Fixed-slit nodding with sub-pixel dithers (GO 2426:
                        # 2-POINT-NOD x 4 sub-pixel points, 8 exposures). APT
                        # numbers the positions nod-major, so position p is
                        # sub-pixel point ((p - 1) mod n_subpx) + 1 and each
                        # sub-pixel point holds one exposure per nod: those are
                        # each other's background, as in the plain nod case.
                        n_subpx = int(files3['subpixel_dither_points'][0])
                        n_total = int(files3['total_dither_points'][0])
                        if n_total % n_subpx:
                            raise NotImplementedError(
                                f"{root}: {n_total} dither points is not a multiple of "
                                f"{n_subpx} sub-pixel points")
                        subpx_dither = (np.asarray(files3['dither_position']) - 1) % n_subpx + 1
                        n_nod = n_total // n_subpx
                        for subpx in np.unique(subpx_dither):
                            pos = np.unique(np.asarray(files3['dither_position'])[subpx_dither == subpx])
                            if len(pos) > n_nod:
                                raise RuntimeError(
                                    f"{root}: sub-pixel point {subpx} has positions {list(pos)}, "
                                    f"more than its {n_nod} nods")

                    else:
                        raise NotImplementedError(f"File grouping for dither pattern {files3['dither_pattern_type'][0]} not implemented")

                    for subpx in np.unique(subpx_dither):
                        mask3_indices = np.where(mask3)[0]
                        subpx_indices = mask3_indices[subpx_dither == subpx]

                        files['subpx_dither'][subpx_indices] = int(subpx)
                        files['exp_group'][subpx_indices] = exp_group_id

                        for detector in np.unique(files['detector'][mask3]):
                            det_mask = files['detector'][subpx_indices] == detector
                            files['bkg_group'][subpx_indices[det_mask]] = bkg_group_id
                            bkg_group_id += 1

                        exp_group_id += 1

        # Sanity checks
        if np.any(files['bkg_group'] == -1):
            unassigned = np.sum(files['bkg_group'] == -1)
            raise RuntimeError(f"{unassigned} files were not assigned to a bkg_group!")

        if np.any(files['exp_group'] == -1):
            unassigned = np.sum(files['exp_group'] == -1)
            raise RuntimeError(f"{unassigned} files were not assigned to an exp_group!")

        if np.any(files['subpx_dither'] == -1):
            unassigned = np.sum(files['subpx_dither'] == -1)
            raise RuntimeError(f"{unassigned} files were not assigned a subpx_dither!")

        return files
