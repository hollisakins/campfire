"""The product registry — the single declarative table the whole contract reads.

One :class:`ProductSpec` per ``product_type``. Everything else (paths, keys, the
bijection, lifecycle classification) is computed from this table, so adding or
changing a product is a one-line edit here plus a golden-fixture row.

Naming aligns to the planned ``storage_objects.product_type`` enum where one
exists, with clear new names where it does not (the enum is incomplete for real
products — see design §5.1). Products fall into three key tiers:

* **legacy-keyed** — uploaded today under a bare key (``spectra/``, ``rgb/``,
  ``sed/``, ``nircam/exposures/``, ``photometry/``, and tiles). ``legacy_prefix``
  is set; the LEGACY scheme reproduces today's key exactly.
* **reserved** — has a local home but is not in the bucket yet (NIRSpec/NIRCam
  exposure intermediates, all of ``reference/``). ``legacy_prefix`` is ``None``;
  ``storage_key`` returns the CANONICAL form in both schemes (no legacy key to
  preserve), so F1/B2 can adopt it later without a rename.
* **not cloud-backed** — ``bucket is None`` (raw → MAST, cache → regenerable,
  meta/cutouts → CLI-local). No storage key; ``storage_key`` raises.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

from .scope import Instrument, LayoutError, LifecycleClass, Scope

# A subdir/filename builder takes a (validated) Scope and returns a POSIX path
# fragment with no leading or trailing slash.
_Builder = Callable[[Scope], str]


@dataclass(frozen=True)
class ProductSpec:
    name: str
    tree: str                            # top-level: products|reference|raw|cache|tiles|meta|cutouts
    lifecycle: LifecycleClass
    scope_keys: tuple[str, ...]
    subdir: _Builder                     # dir under the tree, e.g. 'nirspec/<obs>'
    instrument: Optional[Instrument] = None
    bucket: Optional[str] = None         # 'data' | 'tiles' | None (not cloud-backed)
    suffix: Optional[str] = None         # filename discriminator for reverse dispatch
    legacy_prefix: Optional[_Builder] = None   # legacy key prefix, or None (reserved)
    filename: Optional[_Builder] = None  # builder for fully-scoped products (tile, photometry)
    mirrored: bool = True                # has a local relpath (False = key-only, e.g. photometry)
    scheme_invariant: bool = False       # key identical across schemes (tiles stay on R2)
    compressed_suffixes: tuple[str, ...] = ()  # filenames ending in these are stored gzipped
    scratch: bool = False                # a remakeable working file: under $CAMPFIRE_SCRATCH when set (paths.base_root)
    #   (cloud key gains '.gz'); the local file stays uncompressed. See design
    #   note in keys.storage_key / bijection.parse_relpath.

    def validate(self, scope: Scope) -> None:
        scope.require(*self.scope_keys)

    def rel_dir(self, scope: Scope) -> str:
        """Local directory relative to ``$CAMPFIRE_ROOT`` (incl. tree segment)."""
        self.validate(scope)
        sub = self.subdir(scope)
        return f"{self.tree}/{sub}" if sub else self.tree

    def resolve_filename(self, scope: Scope, filename: Optional[str]) -> str:
        if filename is not None:
            return filename
        if self.filename is not None:
            return self.filename(scope)
        raise LayoutError(
            f"product '{self.name}' requires an explicit filename "
            f"(it has no scope-derived filename builder)"
        )


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

NS = Instrument.NIRSPEC
NC = Instrument.NIRCAM
MI = Instrument.MIRI
RW = Instrument.ROMANWFI
LC = LifecycleClass

PRODUCTS: dict[str, ProductSpec] = {}


def _register(spec: ProductSpec) -> ProductSpec:
    if spec.name in PRODUCTS:
        raise LayoutError(f"duplicate product_type '{spec.name}'")
    PRODUCTS[spec.name] = spec
    return spec


def _nirspec_obs_dir(s: Scope) -> str:
    return f"nirspec/{s.obs}"


def _nircam_field_filter_dir(s: Scope) -> str:
    return f"nircam/{s.field}/{s.filt}"


def _nircam_field_dir(s: Scope) -> str:
    return f"nircam/{s.field}"


def _miri_field_dir(s: Scope) -> str:
    return f"miri/{s.field}"


def _miri_field_filter_dir(s: Scope) -> str:
    return f"miri/{s.field}/{s.filt}"


def _romanwfi_field_filter_dir(s: Scope) -> str:
    return f"romanwfi/{s.field}/{s.filt}"


# --- NIRSpec products/ (the spectrum family shares products/nirspec/<obs>/) -------

_register(ProductSpec(
    name="nirspec_spec", instrument=NS, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("obs",), subdir=_nirspec_obs_dir,
    suffix="_spec.fits", legacy_prefix=lambda s: f"spectra/{s.obs}",
))
_register(ProductSpec(
    name="spectrum_json", instrument=NS, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("obs",), subdir=_nirspec_obs_dir,
    suffix="_spec.json", legacy_prefix=lambda s: f"spectra/{s.obs}",
))
# 1-D-only sibling of spectrum_json (perf T2-D2, #508): wave/fnu/fnu_err and the
# cross-dispersion profile without the 2-D S/N array (80-95 % of the bytes), so
# the web paints the primary trace before the heatmap payload lands.
_register(ProductSpec(
    name="spectrum_1d_json", instrument=NS, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("obs",), subdir=_nirspec_obs_dir,
    suffix="_spec_1d.json", legacy_prefix=lambda s: f"spectra/{s.obs}",
))
_register(ProductSpec(
    name="zfit", instrument=NS, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("obs",), subdir=_nirspec_obs_dir,
    suffix="_zfit.json", legacy_prefix=lambda s: f"spectra/{s.obs}",
))
# Emission-line fit product (cfpipe nirspec linefit): per-spectrum line fluxes at
# the inspected redshift, written next to the spectrum. New product, so no legacy
# key: reserved canonical form. Its '_lines.fits' suffix must be dispatched before
# the bare-'.fits' spectrum-exposure fallback in bijection._nirspec_obs_product.
_register(ProductSpec(
    name="nirspec_lines", instrument=NS, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("obs",), subdir=_nirspec_obs_dir,
    suffix="_lines.fits", legacy_prefix=None,
))
# JSON sidecar of the line fit (campfire deploy lines): the MODEL extension
# (wave / model / continuum in fnu) and a compact line summary, what the spectrum
# plot's "Lines" overlay fetches — the fourth entry in the web's sidecar
# resolver next to spectrum_json / spectrum_1d_json / zfit. Reserved key.
_register(ProductSpec(
    name="nirspec_lines_json", instrument=NS, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("obs",), subdir=_nirspec_obs_dir,
    suffix="_lines.json", legacy_prefix=None,
))
# The 4->1 canonical spectrum-exposure (#212). A reduction intermediate, not yet
# deployed: reserved key, real local home (bare '<root>_<nrsN>_<source>.fits').
_register(ProductSpec(
    name="nirspec_spectrum_exposure", instrument=NS, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("obs",), subdir=_nirspec_obs_dir,
    suffix=".fits", legacy_prefix=None,
))
# The stage-1 detector rate file ('<root>_<nrsN>_rate.fits'), one tier earlier
# than the spectrum-exposure. A source-independent intermediate deployed to OSN
# so rate-level masks can be reviewed on the web; reserved key, real local home.
# NB: its '_rate.fits' suffix must be dispatched BEFORE the bare-'.fits' fallback
# in bijection._nirspec_obs_product, or it is silently mis-parsed as a
# spectrum-exposure.
_register(ProductSpec(
    name="nirspec_rate", instrument=NS, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("obs",), subdir=_nirspec_obs_dir,
    suffix="_rate.fits", legacy_prefix=None,
))
# Per-object visualizations, keyed by obs (legacy keys live in their own prefixes
# but mirror locally into the obs products dir).
_register(ProductSpec(
    name="rgb", instrument=NS, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("obs",), subdir=_nirspec_obs_dir,
    suffix="_rgb.png", legacy_prefix=lambda s: f"rgb/{s.obs}",
))
_register(ProductSpec(
    name="sed", instrument=NS, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("obs",), subdir=_nirspec_obs_dir,
    suffix="_sed.pdf", legacy_prefix=lambda s: f"sed/{s.obs}",
))

# --- NIRCam products/ -----------------------------------------------------------

# Canonical per-exposure FITS (mutated in place). Reserved key (PNGs are what
# ship today); real local home under products/nircam/<field>/<filter>/.
_register(ProductSpec(
    name="nircam_exposure", instrument=NC, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_nircam_field_filter_dir, suffix=".fits", legacy_prefix=None,
))
_register(ProductSpec(
    name="nircam_exposure_preview", instrument=NC, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_nircam_field_filter_dir, suffix="_preview.png",
    legacy_prefix=lambda s: f"nircam/exposures/{s.field}/{s.filt}",
))
_register(ProductSpec(
    name="nircam_exposure_full", instrument=NC, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_nircam_field_filter_dir, suffix="_full.png",
    legacy_prefix=lambda s: f"nircam/exposures/{s.field}/{s.filt}",
))
# Drizzled mosaic outputs (mosaic_*). Reserved key. The FITS extensions
# (_i2d/_sci/_err/_wht/_srcmask/_exp) are stored gzipped in the cloud
# ('.fits.gz' key) so high-NaN mosaics transfer smaller; the local tree keeps the
# plain '.fits' (pull decompresses). The '_manifest.json' and '_thumb.png'
# siblings are separate products (nircam_mosaic_manifest, nircam_mosaic_thumbnail).
_register(ProductSpec(
    name="nircam_mosaic", instrument=NC, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_nircam_field_filter_dir, suffix=None, legacy_prefix=None,
    compressed_suffixes=(".fits",),
))
# Field-tile RGB (distinct product from the per-object 'rgb' above).
_register(ProductSpec(
    name="nircam_rgb", instrument=NC, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field",), subdir=_nircam_field_dir,
    suffix="_rgb.png", legacy_prefix=None,
))
# Per-(field, filter) exposure-coverage maps. Live in the canonical filter dir
# alongside the mosaics/exposures (products/nircam/<field>/<filter>/), keyed off
# an ``expmap_`` filename prefix; scoped by filt so the registry carries a real
# filter for them like every other per-filter NIRCam product.
_register(ProductSpec(
    name="nircam_expmap", instrument=NC, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_nircam_field_filter_dir, suffix=None, legacy_prefix=None,
))
# The expmap as an image for the web (``expmap_<field>_<filter>.png``; the map
# itself since pipeline 2026-12, a dark figure of it before),
# sibling of the expmap FITS in the filter dir. Prefix-dispatched like the FITS
# (``expmap_``); the ``.png`` extension tells the two apart in the bijection, so
# ``suffix`` stays None (there is no clean filename suffix to dispatch on).
_register(ProductSpec(
    name="nircam_expmap_plot", instrument=NC, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_nircam_field_filter_dir, suffix=None, legacy_prefix=None,
))
# Per-mosaic science thumbnail (``mosaic_..._thumb.png``), sibling of the mosaic
# FITS. Suffix-dispatched on ``_thumb.png`` (matched before the ``mosaic`` prefix).
_register(ProductSpec(
    name="nircam_mosaic_thumbnail", instrument=NC, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_nircam_field_filter_dir, suffix="_thumb.png", legacy_prefix=None,
))
# Mosaic quick-look (``<mosaic>_quicklook.png``): the larger rendition of the
# thumbnail pair (long side ~4k, for the web popup). A distinct suffix on
# purpose — ``_preview.png``/``_full.png`` in this directory already mean the
# per-exposure triage PNGs.
_register(ProductSpec(
    name="nircam_mosaic_quicklook", instrument=NC, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_nircam_field_filter_dir, suffix="_quicklook.png", legacy_prefix=None,
))
# Mosaic manifest (``mosaic_..._manifest.json``): what a mosaic was built from
# (inputs, resolved config, software, alignment), sibling of the mosaic FITS.
# Deployed with its mosaic and a member of the field's releases. Dispatched on
# the ``mosaic`` prefix AND the ``_manifest.json`` ending, before the plain
# ``mosaic`` prefix: the ending alone would also claim the outlier step's
# ``outlier_<visit>_manifest.json`` in the same directory, which is not a
# product. So ``suffix`` stays None (no clean suffix to dispatch on).
_register(ProductSpec(
    name="nircam_mosaic_manifest", instrument=NC, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_nircam_field_filter_dir, suffix=None, legacy_prefix=None,
))
# The astrometric reference catalog a field's mosaics were aligned to, as the
# pipeline used it: a copy written into the field root as
# ``astrom_cat_<catalog filename>`` (the input stays under
# reference/.../astrom_cats, kind nircam_astrom_cat, which is user state and
# never released). Field-scoped; dispatched on the ``astrom_cat_`` prefix.
_register(ProductSpec(
    name="nircam_align_catalog", instrument=NC, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field",), subdir=_nircam_field_dir,
    suffix=None, legacy_prefix=None,
))
# Field layout plot (``<field>_layout.png``): stacked-filter coverage + tile
# outlines. Field-scoped, in the field root beside nircam_rgb; the landing-page
# preview. Suffix-dispatched on ``_layout.png``.
_register(ProductSpec(
    name="nircam_layout", instrument=NC, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field",), subdir=_nircam_field_dir,
    suffix="_layout.png", legacy_prefix=None,
))

# --- MIRI imaging products/ -----------------------------------------------------
#
# Same shape as the NIRCam products of the same name, under
# products/miri/<field>/<filter>/, and dispatched the same way.
_register(ProductSpec(
    name="miri_exposure", instrument=MI, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_miri_field_filter_dir, suffix=".fits", legacy_prefix=None,
))
_register(ProductSpec(
    name="miri_exposure_preview", instrument=MI, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_miri_field_filter_dir, suffix="_preview.png", legacy_prefix=None,
))
_register(ProductSpec(
    name="miri_exposure_full", instrument=MI, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_miri_field_filter_dir, suffix="_full.png", legacy_prefix=None,
))
_register(ProductSpec(
    name="miri_mosaic", instrument=MI, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_miri_field_filter_dir, suffix=None, legacy_prefix=None,
    compressed_suffixes=(".fits",),
))
_register(ProductSpec(
    name="miri_mosaic_thumbnail", instrument=MI, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_miri_field_filter_dir, suffix="_thumb.png", legacy_prefix=None,
))
_register(ProductSpec(
    name="miri_mosaic_quicklook", instrument=MI, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_miri_field_filter_dir, suffix="_quicklook.png", legacy_prefix=None,
))
_register(ProductSpec(
    name="miri_expmap", instrument=MI, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_miri_field_filter_dir, suffix=None, legacy_prefix=None,
))
_register(ProductSpec(
    name="miri_expmap_plot", instrument=MI, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_miri_field_filter_dir, suffix=None, legacy_prefix=None,
))
# What a MIRI mosaic was built from, as for NIRCam: its manifest beside it, and
# the copy of the reference catalog its exposures were aligned to in the field
# root (products/miri/<field>/). Dispatched by hand, like the NIRCam ones.
_register(ProductSpec(
    name="miri_mosaic_manifest", instrument=MI, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_miri_field_filter_dir, suffix=None, legacy_prefix=None,
))
_register(ProductSpec(
    name="miri_align_catalog", instrument=MI, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field",), subdir=_miri_field_dir,
    suffix=None, legacy_prefix=None,
))
_register(ProductSpec(
    name="miri_layout", instrument=MI, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field",), subdir=_miri_field_dir,
    suffix="_layout.png", legacy_prefix=None,
))

# --- Roman WFI imaging products/ -------------------------------------------------
#
# Canonical exposures are processed once and shared by every field and sky
# cell they touch, so they live in one tree keyed like raw/:
# products/romanwfi/exposures/<pid>/<filter>/. Each field's own products
# (mosaics) stay under products/romanwfi/<field>/<filter>/, so ``exposures``
# is not a field name. Local only for now (``bucket=None``): nothing publishes
# Roman products yet. Giving one a bucket also means listing it in the
# ``storage_objects`` product-type CHECK (``python/tests/test_registry.py``).
# The exposures are working files, never published: ``process`` makes them
# again from the Level 2 files, so they go under $CAMPFIRE_SCRATCH when it is
# set (``scratch=True``) and count as regenerable.
ROMANWFI_EXPOSURES_DIR = "exposures"


def _romanwfi_exposure_dir(s: Scope) -> str:
    return f"romanwfi/{ROMANWFI_EXPOSURES_DIR}/{s.pid}/{s.filt}"


_register(ProductSpec(
    name="romanwfi_exposure", instrument=RW, tree="products", bucket=None,
    lifecycle=LC.REGENERABLE, scope_keys=("pid", "filt"), scratch=True,
    subdir=_romanwfi_exposure_dir, suffix=".fits", legacy_prefix=None,
))
_register(ProductSpec(
    name="romanwfi_exposure_preview", instrument=RW, tree="products", bucket=None,
    lifecycle=LC.REGENERABLE, scope_keys=("pid", "filt"), scratch=True,
    subdir=_romanwfi_exposure_dir, suffix="_preview.png", legacy_prefix=None,
))
_register(ProductSpec(
    name="romanwfi_exposure_full", instrument=RW, tree="products", bucket=None,
    lifecycle=LC.REGENERABLE, scope_keys=("pid", "filt"), scratch=True,
    subdir=_romanwfi_exposure_dir, suffix="_full.png", legacy_prefix=None,
))
# What an exposure's detections are, kept where a scratch purge does not
# reach (``scratch=False``): the align phase and a run's planning read them
# without the exposure (``roman/sources.py``).
_register(ProductSpec(
    name="romanwfi_exposure_sources", instrument=RW, tree="products", bucket=None,
    lifecycle=LC.REGENERABLE, scope_keys=("pid", "filt"),
    subdir=_romanwfi_exposure_dir, suffix="_cat.fits", legacy_prefix=None,
))
_register(ProductSpec(
    name="romanwfi_mosaic", instrument=RW, tree="products", bucket=None,
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_romanwfi_field_filter_dir, suffix=None, legacy_prefix=None,
    compressed_suffixes=(".fits",),
))
_register(ProductSpec(
    name="romanwfi_mosaic_thumbnail", instrument=RW, tree="products", bucket=None,
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_romanwfi_field_filter_dir, suffix="_thumb.png", legacy_prefix=None,
))
_register(ProductSpec(
    name="romanwfi_mosaic_quicklook", instrument=RW, tree="products", bucket=None,
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
    subdir=_romanwfi_field_filter_dir, suffix="_quicklook.png", legacy_prefix=None,
))

# --- HST imaging products/ (ACS/WFC, WFC3/IR) -----------------------------------
#
# Each HST detector is an instrument with MIRI's shape and MIRI's products:
# exposures, mosaics, exposure maps and manifests of a field under
# products/<instrument>/<field>/<filter>/, the layout plot and the alignment
# catalog in the field root. Dispatched as MIRI's are.
HST = (Instrument.ACSWFC, Instrument.WFC3IR)

for _inst in HST:
    _hst_dir = (lambda s, _i=_inst.value: f"{_i}/{s.field}/{s.filt}")
    _hst_field_dir = (lambda s, _i=_inst.value: f"{_i}/{s.field}")
    for _kind, _suffix in (("exposure", ".fits"),
                           ("exposure_preview", "_preview.png"),
                           ("exposure_full", "_full.png"),
                           ("mosaic_thumbnail", "_thumb.png"),
                           ("mosaic_quicklook", "_quicklook.png"),
                           ("expmap", None),
                           ("expmap_plot", None),
                           ("mosaic_manifest", None)):
        _register(ProductSpec(
            name=f"{_inst.value}_{_kind}", instrument=_inst, tree="products",
            bucket="data", lifecycle=LC.CLOUD_PRODUCT,
            scope_keys=("field", "filt"), subdir=_hst_dir, suffix=_suffix,
            legacy_prefix=None,
        ))
    _register(ProductSpec(
        name=f"{_inst.value}_mosaic", instrument=_inst, tree="products",
        bucket="data", lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt"),
        subdir=_hst_dir, suffix=None, legacy_prefix=None,
        compressed_suffixes=(".fits",),
    ))
    _register(ProductSpec(
        name=f"{_inst.value}_align_catalog", instrument=_inst, tree="products",
        bucket="data", lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field",),
        subdir=_hst_field_dir, suffix=None, legacy_prefix=None,
    ))
    _register(ProductSpec(
        name=f"{_inst.value}_layout", instrument=_inst, tree="products",
        bucket="data", lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field",),
        subdir=_hst_field_dir, suffix="_layout.png", legacy_prefix=None,
    ))

# --- Map tiles (separate 'tiles' bucket, scheme-invariant, stays on R2) ---------

_register(ProductSpec(
    name="tile", instrument=NC, tree="tiles", bucket="tiles",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "filt", "zoom", "x", "y"),
    subdir=lambda s: f"{s.field}/{s.filt}/{s.zoom}/{s.x}",
    filename=lambda s: f"{s.y}.png", suffix=".png",
    legacy_prefix=lambda s: f"{s.field}/{s.filt}/{s.zoom}/{s.x}",
    scheme_invariant=True,
))

# --- Photometry (key-only: generated at deploy, no durable local home) ----------

_register(ProductSpec(
    name="photometry_pz", instrument=None, tree="products", bucket="data",
    lifecycle=LC.CLOUD_PRODUCT, scope_keys=("field", "object_id"),
    subdir=lambda s: f"photometry/{s.field}",
    filename=lambda s: f"{s.object_id}_pz.json", suffix="_pz.json",
    legacy_prefix=lambda s: f"photometry/{s.field}", mirrored=False,
))

# --- Metadata (Postgres-resident / CLI-local; no storage key) -------------------

for _name, _suffix in (
    ("summary", "_summary.ecsv"),
    ("pointings", "_pointings.ecsv"),
    ("shutters", "_shutters.ecsv"),
    ("nirspec_config", "_config.toml"),
):
    _register(ProductSpec(
        name=_name, instrument=NS, tree="products", bucket=None,
        lifecycle=LC.CLOUD_PRODUCT, scope_keys=("obs",), subdir=_nirspec_obs_dir,
        suffix=_suffix, filename=(lambda s, _sfx=_suffix: f"{s.obs}{_sfx}"),
    ))

# --- reducer-decision reference state (user-state; reserved cloud key) -----------

_register(ProductSpec(
    name="nirspec_manual_mask", instrument=NS, tree="products", bucket="data",
    lifecycle=LC.USER_STATE, scope_keys=("obs",),
    subdir=lambda s: f"nirspec/{s.obs}/manual_masks", suffix=".reg",
    legacy_prefix=None,
))
_register(ProductSpec(
    name="nirspec_stuck_shutters", instrument=NS, tree="reference", bucket="data",
    lifecycle=LC.USER_STATE, scope_keys=("obs",), subdir=_nirspec_obs_dir,
    suffix="stuck_closed_shutters.toml",
    filename=lambda s: "stuck_closed_shutters.toml", legacy_prefix=None,
))
_register(ProductSpec(
    name="nirspec_bkg_override", instrument=NS, tree="reference", bucket="data",
    lifecycle=LC.USER_STATE, scope_keys=("obs",), subdir=_nirspec_obs_dir,
    suffix="nodded_background_overrides.toml",
    filename=lambda s: "nodded_background_overrides.toml", legacy_prefix=None,
))
# Inspected redshifts pulled from the portal (objects.redshift / redshift_quality),
# read by cfpipe nirspec linefit. Regenerated by `campfire pull`; DB-authoritative.
_register(ProductSpec(
    name="nirspec_redshifts", instrument=NS, tree="reference", bucket="data",
    lifecycle=LC.USER_STATE, scope_keys=("obs",), subdir=_nirspec_obs_dir,
    suffix="redshifts.toml",
    filename=lambda s: "redshifts.toml", legacy_prefix=None,
))
_register(ProductSpec(
    name="nircam_mask", instrument=NC, tree="reference", bucket="data",
    lifecycle=LC.USER_STATE, scope_keys=("field",),
    subdir=lambda s: f"nircam/{s.field}/masks", legacy_prefix=None,
))
_register(ProductSpec(
    name="nircam_astrom_cat", instrument=NC, tree="reference", bucket="data",
    lifecycle=LC.USER_STATE, scope_keys=("field",),
    subdir=lambda s: f"nircam/{s.field}/astrom_cats", legacy_prefix=None,
))
_register(ProductSpec(
    name="nircam_bad_pixel", instrument=NC, tree="reference", bucket="data",
    lifecycle=LC.USER_STATE, scope_keys=("field",),
    subdir=lambda s: f"nircam/{s.field}/bad_pixels", legacy_prefix=None,
))

_register(ProductSpec(
    name="miri_mask", instrument=MI, tree="reference", bucket="data",
    lifecycle=LC.USER_STATE, scope_keys=("field",),
    subdir=lambda s: f"miri/{s.field}/masks", legacy_prefix=None,
))
# Super-background templates and warm-pixel masks, one file per filter and
# epoch, with the manifest of the exposures each was built from.
_register(ProductSpec(
    name="miri_superbg", instrument=MI, tree="reference", bucket="data",
    lifecycle=LC.USER_STATE, scope_keys=("field",),
    subdir=lambda s: f"miri/{s.field}/superbg", legacy_prefix=None,
))

_register(ProductSpec(
    name="romanwfi_mask", instrument=RW, tree="reference", bucket=None,
    lifecycle=LC.USER_STATE, scope_keys=("field",),
    subdir=lambda s: f"romanwfi/{s.field}/masks", legacy_prefix=None,
))
# The WCS corrections a Roman field's align gives its exposures, one map table
# per filter (``<field>_<filter>_maps.ecsv``; the tie method adds its unit and
# detector tables). Kept with the field: the canonical exposures are shared.
_register(ProductSpec(
    name="romanwfi_align", instrument=RW, tree="reference", bucket=None,
    lifecycle=LC.USER_STATE, scope_keys=("field",),
    subdir=lambda s: f"romanwfi/{s.field}/align", legacy_prefix=None,
))

for _inst in HST:
    _register(ProductSpec(
        name=f"{_inst.value}_mask", instrument=_inst, tree="reference",
        bucket="data", lifecycle=LC.USER_STATE, scope_keys=("field",),
        subdir=(lambda s, _i=_inst.value: f"{_i}/{s.field}/masks"),
        legacy_prefix=None,
    ))

# --- shared calibration references (detector/filter-scoped, deduped by hash) -----

_register(ProductSpec(
    name="nircam_flat", instrument=NC, tree="reference", bucket="data",
    lifecycle=LC.SHARED_CALIBRATION, scope_keys=(),
    subdir=lambda s: "nircam/shared/flats", legacy_prefix=None,
))
_register(ProductSpec(
    name="nircam_wisp", instrument=NC, tree="reference", bucket="data",
    lifecycle=LC.SHARED_CALIBRATION, scope_keys=(),
    subdir=lambda s: "nircam/shared/wisps", legacy_prefix=None,
))

# --- raw (external/MAST; not cloud-backed) --------------------------------------

_register(ProductSpec(
    name="raw_nirspec", instrument=NS, tree="raw", bucket=None,
    lifecycle=LC.EXTERNAL_MAST, scope_keys=("data_subdir",),
    subdir=lambda s: f"nirspec/{s.data_subdir}",
))
_register(ProductSpec(
    name="raw_nircam", instrument=NC, tree="raw", bucket=None,
    lifecycle=LC.EXTERNAL_MAST, scope_keys=("pid", "filt"),
    subdir=lambda s: f"nircam/{s.pid}/{s.filt}",
))
_register(ProductSpec(
    name="raw_miri", instrument=MI, tree="raw", bucket=None,
    lifecycle=LC.EXTERNAL_MAST, scope_keys=("pid", "filt"),
    subdir=lambda s: f"miri/{s.pid}/{s.filt}",
))
# Level 2 exposures (``*_cal.asdf``) of the Roman archive, by program and filter.
_register(ProductSpec(
    name="raw_romanwfi", instrument=RW, tree="raw", bucket=None,
    lifecycle=LC.EXTERNAL_MAST, scope_keys=("pid", "filt"),
    subdir=lambda s: f"romanwfi/{s.pid}/{s.filt}",
))
# HST raw files, by program and filter. An HST file name carries its program
# as a three-character code and no proposal number, so ``pid`` is that code
# (``raw/acswfc/czg/f814w/jczgn1biq_raw.fits``).
for _inst in HST:
    _register(ProductSpec(
        name=f"raw_{_inst.value}", instrument=_inst, tree="raw", bucket=None,
        lifecycle=LC.EXTERNAL_MAST, scope_keys=("pid", "filt"),
        subdir=(lambda s, _i=_inst.value: f"{_i}/{s.pid}/{s.filt}"),
    ))


# ---------------------------------------------------------------------------
# Lookup helpers
# ---------------------------------------------------------------------------

def get(product_type: str) -> ProductSpec:
    try:
        return PRODUCTS[product_type]
    except KeyError:
        raise LayoutError(
            f"unknown product_type '{product_type}'. "
            f"Known: {sorted(PRODUCTS)}"
        ) from None


def is_archivable(product_type: str) -> bool:
    """True for products that can live under ``archive/`` (and so in a release).

    A mirrored, cloud-backed product on the **data** bucket: NIRSpec finals and
    sidecars, NIRCam mosaics. Tiles are mirrored cloud products too, but they
    live on the tiles bucket (the sole R2 exception) and are never archived
    per object; key-only products (photometry) have no relpath to archive;
    summaries and the like are cloud-lifecycle but not cloud-backed.
    """
    spec = PRODUCTS.get(product_type)
    return bool(spec) and spec.bucket == "data" and spec.mirrored \
        and spec.lifecycle is LifecycleClass.CLOUD_PRODUCT
