"""Build a FitsGL tile-pyramid dataset for a NIRCam field (epic #337, Phase 2).

`campfire fitsgl build` gathers a field's native (rotated) mosaics — **no
reprojection** — generates a `fitsgl.toml` programmatically, and calls the FitsGL
producer (`fitsgl.build.build_dataset`) as a library. Two shapes:

- **fiducial composite** (default): each filter becomes one FitsGL band whose input
  is the LIST of that filter's fiducial-tile mosaics (the SP8 pre-tiled path);
  `[build].shared_grid` co-grids the filters so they RGB-composite.

A dataset has a reference pixel scale (``--pixel-scale``, 30 mas by default) and a
band is built at its own: a filter with no mosaic at the reference scale (MIRI and
WFC3/IR are combined at 60 mas) joins at the finest scale it has that is 2, 4, ...
times coarser. FitsGL stores each band at its own scale and composites bands whose
grids nest by upsampling the coarser one at draw time, so nothing is resampled
here. A multi-tile band whose tiles are not on one pixel lattice cannot be placed
without resampling and is left out, with a warning.
- **single tile** (`--tile`): each filter band's input is that one tile's mosaic —
  the only path for off-grid tiles (e.g. PRIMER) that can't join the composite.

The module is split into a **pure** layer (`select_mosaics` / `group_bands` /
`derive_viewer` / `build_fitsgl_toml` — no FitsGL, unit-testable in CI) and an
**orchestration** layer (`run_build`) that defers the `import fitsgl` so the base
client stays lean and the extra's absence surfaces as a pointed install hint.
"""

from __future__ import annotations

import math
import os
import re
import sys
from pathlib import Path

import click
import toml

# Prefer the split single-HDU SCI image; fall back to the combined i2d cube
# (FitsGL's build_pyramid auto-selects the first 2D image HDU, so a multi-extension
# _i2d.fits resolves to SCI too). Other extensions (err/wht/srcmask) are not images
# FitsGL should tile.
_EXTENSION_PREFERENCE = ('sci', 'i2d')

# Default display knobs (mirrored into fitsgl.toml [build]/[viewer]).
_QUANTIZE_LEVEL = 8      # RICE Q=8 — ~0.03% lossy display pyramid (design §7)
_TILE_SIZE = 256


# ---------------------------------------------------------------------------
# Pure layer (no fitsgl import; unit-tested without real data)
# ---------------------------------------------------------------------------

def select_field_mosaics(field, *, pixel_scale, tiles=None):
    """The mosaics of every imaging instrument on this machine for a field.

    The tiles are the field's, shared by its instruments, so another
    instrument's mosaic of a tile is on the pixel grid of the NIRCam mosaic of
    that tile and joins the dataset as one more band. Runs :func:`select_mosaics`
    per instrument with a products directory here (in registry order) and
    concatenates; each dict carries its ``instrument``. A band is named after
    its filter alone, so the same filter name under two instruments is refused
    rather than merged into one band.
    Returns ``[]`` when no instrument has products for the field.
    """
    from campfire.deploy.nircam import (
        _discover_filters, _resolve_imaging_dirs, imaging_profile, instruments_on_disk,
    )

    out, owner = [], {}
    for instrument in instruments_on_disk(field):
        dirs = _resolve_imaging_dirs(instrument, field)
        filters = _discover_filters(dirs)
        if not filters:
            continue
        for m in select_mosaics(dirs, field, filters, pixel_scale=pixel_scale,
                                tiles=tiles, profile=imaging_profile(instrument)):
            other = owner.setdefault(m['filter'], instrument)
            if other != instrument:
                raise click.ClickException(
                    f"field '{field}' has {m['filter']} mosaics from both {other} "
                    f"and {instrument}; a map band is named after its filter, so "
                    f"the two cannot share a dataset")
            out.append(m)
    return _drop_split_lattice_bands(out)


def nest_level(pixel_scale, reference):
    """``k`` when ``pixel_scale`` is ``2^k`` times ``reference`` (``k >= 0``), else
    None. Both are the string form, e.g. ``nest_level('60mas', '30mas') == 1``."""
    try:
        ratio = float(pixel_scale.removesuffix('mas')) / float(reference.removesuffix('mas'))
    except (AttributeError, ValueError, ZeroDivisionError):
        return None
    if ratio < 1:
        return None
    k = round(math.log2(ratio))
    return k if abs(ratio - 2 ** k) < 1e-9 else None


def _crpix(path):
    """``(CRPIX1, CRPIX2)`` of a mosaic's first 2D image HDU, or None if unreadable."""
    from astropy.io import fits
    try:
        with fits.open(path) as hdul:
            for hdu in hdul:
                if int(hdu.header.get('NAXIS', 0)) >= 2:
                    return float(hdu.header['CRPIX1']), float(hdu.header['CRPIX2'])
    except Exception:
        pass
    return None


def _drop_split_lattice_bands(mosaics):
    """Leave out a multi-tile band whose tiles are not on one pixel lattice.

    FitsGL places a band's tiles by whole-pixel offsets and refuses the dataset
    when a tile sits a fraction of a pixel off the others (a grid whose tiles
    are an odd number of fine pixels apart, taken at twice the scale). One such
    band would otherwise fail the whole field's build. An unreadable header
    keeps the band: FitsGL then reports it.
    """
    by_filter: dict[str, list] = {}
    for m in mosaics:
        by_filter.setdefault(m['filter'], []).append(m)
    dropped = set()
    for filt, group in by_filter.items():
        if len(group) < 2:
            continue
        refs = [_crpix(m['path']) for m in group]
        if any(r is None for r in refs):
            continue
        x0, y0 = refs[0]
        if any(abs((x - x0) - round(x - x0)) > 1e-3 or abs((y - y0) - round(y - y0)) > 1e-3
               for x, y in refs[1:]):
            dropped.add(filt)
            click.echo(
                f"  Warning: leaving {filt} ({group[0]['pixel_scale']}) out of the map: "
                f"its tiles are not on one pixel lattice.", err=True)
    return [m for m in mosaics if m['filter'] not in dropped]


def select_mosaics(dirs, field, filters, *, pixel_scale, tiles=None, profile=None):
    """Discover the mosaics to feed FitsGL for a field.

    Wraps :func:`campfire.deploy.nircam.discover_mosaics` and keeps one mosaic per
    (filter, tile): full-field mosaics whose tile is in ``tiles`` (when given), at
    one scale per filter. ``pixel_scale`` (the string form, e.g. ``'30mas'``) is
    the dataset's reference scale: a filter is taken at the finest scale it has
    that is the reference or 2, 4, ... times coarser (:func:`nest_level`), so
    every tile of a band shares a scale and each dict's ``pixel_scale`` is the
    band's own.
    Within a (filter, tile) the science image is chosen by
    :data:`_EXTENSION_PREFERENCE` (``sci`` then ``i2d``). Returns the underlying
    ``discover_mosaics`` dicts unchanged — ``{path, filter, tile, pixel_scale, epoch,
    extension, storage_key, instrument}`` (``storage_key`` is consumed by the deploy
    source-hash path, so keep it on the passthrough). ``profile`` is the
    instrument's ``ImagingProfile`` (NIRCam when omitted); ``dirs`` are that
    instrument's. :func:`select_field_mosaics` is the every-instrument form.
    """
    from campfire.deploy.nircam import discover_mosaics

    tileset = set(tiles) if tiles is not None else None
    best: dict[tuple[str, str], dict] = {}
    level: dict[str, int] = {}  # filter -> nest level of the mosaics kept so far
    for m in discover_mosaics(dirs, field, filters, profile):
        # Skip epoch subset mosaics (`cfpipe nircam combine --epoch`): they share a
        # (filter, tile) with the full-field mosaic but cover only part of it, so
        # they'd yield an incomplete map. `epoch == ''` is the full-field mosaic —
        # the only input the map pyramid should ever use.
        if m.get('epoch'):
            continue
        k = nest_level(m['pixel_scale'], pixel_scale)
        if k is None:
            continue
        if tileset is not None and m['tile'] not in tileset:
            continue
        if m['extension'] not in _EXTENSION_PREFERENCE:
            continue
        held = level.get(m['filter'])
        if held is not None and k > held:
            continue
        if held is None or k < held:  # a finer scale replaces the filter's coarser tiles
            level[m['filter']] = k
            for stale in [key for key in best if key[0] == m['filter']]:
                del best[stale]
        key = (m['filter'], m['tile'])
        incumbent = best.get(key)
        if incumbent is None or _extension_rank(m['extension']) < _extension_rank(
            incumbent['extension']
        ):
            best[key] = m
    return list(best.values())


def band_scales(mosaics):
    """``{filter: pixel_scale}`` of a :func:`select_mosaics` selection."""
    return {m['filter']: m['pixel_scale'] for m in mosaics}


def _extension_rank(ext: str) -> int:
    """Lower is preferred; unknown extensions sort last."""
    try:
        return _EXTENSION_PREFERENCE.index(ext)
    except ValueError:
        return len(_EXTENSION_PREFERENCE)


def group_bands(mosaics, *, single_tile):
    """Group selected mosaics into FitsGL bands keyed by filter.

    Composite ⇒ each filter's value is the LIST of its tile mosaic paths (sorted by
    tile, so band inputs are deterministic). Single-tile ⇒ each filter's value is
    its one mosaic path. Filters with no surviving mosaic are simply absent.
    Returns an ordered dict filter → (Path | list[Path]), filters sorted blue→red
    across instruments (a filter name's number is read in its instrument's units).
    """
    by_filter: dict[str, list] = {}
    for m in mosaics:
        by_filter.setdefault(m['filter'], []).append(m)

    def wavelength(filt):
        return _filter_wavelength(
            filt, by_filter[filt][0].get('instrument') or 'nircam')

    bands: dict[str, object] = {}
    for filt in sorted(by_filter, key=wavelength):
        entries = sorted(by_filter[filt], key=lambda m: str(m['tile']))
        paths = [Path(m['path']) for m in entries]
        if single_tile:
            # A single-tile build should have exactly one mosaic per filter; if a
            # filter somehow has more, keep the first (deterministic) rather than
            # silently building a bogus multi-input band.
            bands[filt] = paths[0]
        else:
            bands[filt] = paths
    return bands


def derive_viewer(rgb_channels, band_filters, trilogy=None, instruments=None):
    """Derive the fitsgl.toml ``[viewer]`` default from CAMPFIRE's RGB config.

    ``rgb_channels`` maps filter → (r, g, b) color weights (from fields.toml
    ``[<field>.rgb.channels]`` or legacy imaging.toml), or ``None`` when no RGB
    config is available. ``band_filters`` is the list of filters that became
    bands. When ≥3 of the RGB config's filters are present, the default is an RGB
    view with ``stretch = "trilogy"``, r/g/b roles assigned to the filter carrying
    the most weight in each channel, and the FULL per-filter weight table emitted
    as ``[viewer.weights]`` — so the viewer opens on the faithful weighted
    composite that mirrors the old PNG tiles, not just a 3-band triple. Weights
    are rescaled by the global max so they land in the knob UI's [0, 1] range
    (only channel ratios matter — the composite normalizes by the weight sum).
    ``trilogy`` (optional dict of noiselum/satpercent/noisesig/noisesig0) passes
    through as ``[viewer.trilogy]``. Otherwise a single-band view on the reddest
    present filter (``instruments`` maps a filter to its instrument, whose units
    its name's number is in). Every filter is a band regardless; this only sets the
    initial view. Nested tables are placed last so the TOML serializes cleanly.
    """
    usable = [f for f in band_filters if rgb_channels and f in rgb_channels]
    if len(usable) > _MAX_COMPOSITE_BANDS:
        # FitsGL caps a composite at 12 bands and its parser rejects a longer
        # [viewer.weights]; keep the strongest contributors (by total weight),
        # preserving wavelength order for the survivors.
        keep = set(sorted(usable, key=lambda f: sum(rgb_channels[f]), reverse=True)
                   [:_MAX_COMPOSITE_BANDS])
        dropped = [f for f in usable if f not in keep]
        usable = [f for f in usable if f in keep]
        click.echo(
            f"Note: the RGB config lists {len(usable) + len(dropped)} filters; "
            f"FitsGL composites cap at {_MAX_COMPOSITE_BANDS} — dropping the "
            f"lowest-weight: {', '.join(dropped)}."
        )
    if len(usable) >= 3:
        pick = lambda ch: max(usable, key=lambda f: rgb_channels[f][ch])
        peak = max((w for f in usable for w in rgb_channels[f]), default=1.0)
        scale = peak if peak > 1.0 else 1.0
        viewer = {
            'default': 'rgb',
            'r': pick(0),
            'g': pick(1),
            'b': pick(2),
            'stretch': 'trilogy',
            'weights': {f: [w / scale for w in rgb_channels[f]] for f in usable},
        }
        if trilogy:
            viewer['trilogy'] = dict(trilogy)
        return viewer
    if not band_filters:
        return {'default': 'single', 'stretch': 'asinh'}
    return {
        'default': 'single',
        'band': _reddest(band_filters, instruments),
        'stretch': 'asinh',
        'colormap': 'gray',
        'north_up': False,
    }


def build_fitsgl_toml(field, *, bands, viewer, pixel_scale, single_tile, tile=None):
    """Assemble the fitsgl.toml structure (a plain dict) for a field/tile build.

    Band ``input`` paths are made **absolute**, so FitsGL's "resolve relative to the
    toml dir" behavior is a no-op and the toml can live anywhere. Dataset name is
    ``<field>`` for the composite and ``<field>__<tile>`` for a single tile (a
    stable R2-prefix/dir identity). Catalog is deferred (a later phase); the seam is
    left as a comment. Returns the dict; the caller serializes it with ``toml``.
    """
    name = f"{field}__{tile}" if single_tile else field
    scope = f"tile {tile}" if single_tile else "fiducial composite"
    band_tables = []
    for filt, inp in bands.items():
        if isinstance(inp, (list, tuple)):
            value = [str(Path(p).resolve()) for p in inp]
        else:
            value = str(Path(inp).resolve())
        band_tables.append({'name': filt, 'label': filt.upper(), 'input': value})

    return {
        'dataset': {
            'name': name,
            'title': f"{field} ({scope}, {pixel_scale})",
            # catalog: deferred to a later phase (NIRSpec export → catalog.csv).
            'bands': band_tables,
        },
        'build': {
            'quantize_level': _QUANTIZE_LEVEL,
            'tile_size': _TILE_SIZE,
            'shared_grid': True,
        },
        'viewer': viewer,
    }


# w, m, n; lp and x are HST's long-pass and extremely wide (F850LP, F350LP, F200LP)
_WAVELEN_RE = re.compile(r'f(\d{3,4})(?:[wmnx]|lp)', re.IGNORECASE)


def _filter_unit_nm(instrument: str) -> int:
    """Nanometers per unit of the number in an instrument's filter names
    (its ``ImagingProfile.filter_unit_nm``; 10, the JWST convention of 0.01
    micron, for an instrument without a profile)."""
    from campfire.deploy.nircam import IMAGING_PROFILES
    profile = IMAGING_PROFILES.get(instrument)
    return profile.filter_unit_nm if profile is not None else 10


def _filter_wavelength(name: str, instrument: str = 'nircam') -> tuple:
    """Sort key: approximate central wavelength (nm) from a filter name.

    The number in a name is read in its instrument's units: NIRCam ``f150w`` →
    1500, ``f444w`` → 4440. The FitsGL producer has the exact pivots
    (fitsgl.bands); this only orders bands for the generated toml and picks the
    default single-band view. Unparseable names sort last, then alphabetically,
    so order is always deterministic.
    """
    m = _WAVELEN_RE.search(name or '')
    if not m:
        return (1, 0.0, name or '')
    return (0, int(m.group(1)) * _filter_unit_nm(instrument), name)


def _reddest(band_filters, instruments=None):
    """The longest-wavelength filter present (the default single-band view).
    ``instruments`` maps a filter to its instrument (NIRCam when absent)."""
    instruments = instruments or {}
    return max(band_filters,
               key=lambda f: _filter_wavelength(f, instruments.get(f, 'nircam')))


# ---------------------------------------------------------------------------
# Orchestration (imports the deploy primitives + defers `import fitsgl`)
# ---------------------------------------------------------------------------

def resolve_fitsgl_dir(out_dir=None) -> Path:
    """Resolve the local dataset output root: ``--out-dir`` or ``$CAMPFIRE_ROOT/fitsgl``."""
    if out_dir:
        return Path(out_dir)
    root = os.environ.get('CAMPFIRE_ROOT')
    if root:
        return Path(root) / 'fitsgl'
    click.echo("Error: no output directory. Use --out-dir <path> or set $CAMPFIRE_ROOT.")
    sys.exit(1)


def resolve_fiducial_tiles(field, *, pixel_scale='30mas'):
    """The tiles a field composite is made of: those of the field's default
    grid (fields.toml ``[<field>.tiling]``), which share one tangent plane.

    Read through the pipeline when it is installed (it checks the tiling);
    otherwise straight from ``$CAMPFIRE_ROOT/config/fields.toml`` (deploy
    machines needn't carry the pipeline). A grid by rule has the tiles built
    on it, from the field's tiling record. ``[]`` when the default grid has
    no tiles; the caller errors with guidance.
    """
    try:
        from campfire_pipeline.nircam.field import Field
    except ImportError:
        return _fiducial_tiles_from_toml(field)
    return Field.load(field).fiducial_tile_set(pixel_scale=pixel_scale)


def _fields_toml_table(field):
    """The ``[<field>]`` table from ``$CAMPFIRE_ROOT/config/fields.toml``, or ``None``."""
    from campfire.deploy.fields import read_fields_file
    root = os.environ.get('CAMPFIRE_ROOT')
    if not root:
        return None
    path = Path(root) / 'config' / 'fields.toml'
    if not path.is_file():
        return None
    table = read_fields_file(path).get(field)
    return table if isinstance(table, dict) else None


def _fiducial_tiles_from_toml(field):
    """Fallback: the default grid's tiles straight from fields.toml."""
    from campfire.deploy.fields import default_grid_tiles
    return default_grid_tiles(_fields_toml_table(field) or {}, field)


# fields.toml [<field>.nircam.rgb] stretch keys → fitsgl [viewer.trilogy] knobs. Same
# names pass through; campfire's legacy `noisesig` (black-point multiplier in the
# old PNG stretch) maps onto fitsgl's `noisesig` — the algorithms are cousins,
# not twins, so treat the value as a starting point and tune in fields.toml.
_TRILOGY_KNOBS = ('noiselum', 'satpercent', 'noisesig', 'noisesig0')

# FitsGL's composite cap (fitsgl-core MAX_BANDS / fitsgl-py MAX_COMPOSITE_BANDS):
# a longer [viewer.weights] is rejected by the producer's parser.
_MAX_COMPOSITE_BANDS = 12


def _knobs_from_block(block):
    """The trilogy knob dict carried by an rgb config block, or ``None``."""
    knobs = {}
    for key in _TRILOGY_KNOBS:
        v = block.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            knobs[key] = float(v)
    return knobs or None


def _rgb_config_from_fields_toml(field):
    """``(channels, knobs)`` from fields.toml ``[<field>.nircam.rgb]``, or ``(None, None)``.

    The same block ``cfpipe nircam rgb`` consumes: ``channels`` (filter → [r,g,b]
    weights) plus the stretch knobs (noiselum/satpercent/noisesig[0]). Pure TOML —
    no mosaic files are resolved, so this works on any machine that can see
    fields.toml. Filter keys are lowercased to match the discovered band names;
    malformed weight entries are skipped.
    """
    table = _fields_toml_table(field)
    block = ((table or {}).get('nircam') or {}).get('rgb') or {}
    raw = block.get('channels')
    if not isinstance(raw, dict):
        return None, None
    out = {}
    for filt, weights in raw.items():
        try:
            r, g, b = (float(x) for x in weights)
        except (TypeError, ValueError):
            click.echo(
                f"Warning: [{field}.rgb.channels.{filt}] is not a 3-element "
                f"[r,g,b] list — skipping that filter."
            )
            continue
        out[str(filt).lower()] = (r, g, b)
    if not out:
        return None, None
    return out, _knobs_from_block(block)


def _rgb_config_from_imaging_toml(field):
    """Legacy: ``(channels, knobs)`` via imaging.toml, or ``(None, None)``.

    PNG-tile-era path kept for fields not yet migrated to fields.toml. Note
    ``get_rgb_configs`` resolves mosaic file globs on the local filesystem and
    drops filters whose files are missing — prefer ``[<field>.nircam.rgb]`` in
    fields.toml, which has no filesystem dependency.
    """
    try:
        from campfire.deploy.config import resolve_imaging_config
        from campfire.deploy.tiles_engine import get_rgb_configs, load_imaging_config

        path = resolve_imaging_config()
        if path is None:
            return None, None
        rgbs = get_rgb_configs(load_imaging_config(path), fields=[field])
        if not rgbs:
            return None, None
        channels = {
            filt: tuple(float(x) for x in info['color'])
            for filt, info in rgbs[0].filter_channels.items()
        }
        knobs = _knobs_from_block({
            'noiselum': rgbs[0].noiselum,
            'satpercent': rgbs[0].satpercent,
            'noisesig': rgbs[0].noisesig,
        })
        return channels, knobs
    except Exception:
        return None, None


def _load_rgb_config(field):
    """``(channels, knobs)`` for the default view, or ``(None, None)``.

    Sources, in order: fields.toml ``[<field>.nircam.rgb]`` (preferred), then the legacy
    imaging.toml. Always says which source won — or why none did — so a
    single-band fallback is never silent (the failure mode that shipped EGS
    with a single-band default).
    """
    channels, knobs = _rgb_config_from_fields_toml(field)
    if channels:
        click.echo(
            f"RGB default view from fields.toml [{field}.nircam.rgb]: "
            f"{len(channels)} filter(s)."
        )
        return channels, knobs
    channels, knobs = _rgb_config_from_imaging_toml(field)
    if channels:
        click.echo(
            f"RGB default view from legacy imaging.toml [{field}.nircam.rgb]: "
            f"{len(channels)} filter(s). Consider moving this block to "
            f"fields.toml [{field}.nircam.rgb]."
        )
        return channels, knobs
    click.echo(
        f"Note: no RGB config for '{field}' — the dataset will open in a "
        f"single-band view. Add [{field}.rgb.channels] (filter → [r,g,b] "
        f"weights) to $CAMPFIRE_ROOT/config/fields.toml to set an RGB default."
    )
    return None, None


def run_build(field, *, pixel_scale='30mas', tile=None, processes=None,
              overwrite=False, out_dir=None):
    """Build one field's FitsGL dataset and return its directory.

    Composite (``tile=None``) uses the field's fiducial set; ``tile`` builds a
    single-tile standalone dataset. Writes a generated ``fitsgl.toml`` next to the
    output, then calls FitsGL's ``build_dataset``. ``overwrite=False`` keeps
    FitsGL's resumable per-band reuse (a re-run skips finished bands); pass
    ``overwrite=True`` after a mosaic's pixels change, since reuse keys on a band's
    presence, not its input content.
    """
    from campfire.deploy.nircam import instruments_on_disk

    instruments = instruments_on_disk(field)
    if not instruments:
        click.echo(f"Error: no reduced imaging products for field '{field}' under "
                   f"$CAMPFIRE_ROOT/products/.")
        sys.exit(1)

    single_tile = tile is not None
    if single_tile:
        tileset = [tile]
    else:
        tileset = resolve_fiducial_tiles(field, pixel_scale=pixel_scale)
        if not tileset:
            click.echo(
                f"Error: the default grid of field '{field}' has no tiles in "
                f"fields.toml ([{field}.tiling]). Build a single tile with "
                f"--tile <name>."
            )
            sys.exit(1)

    # Every imaging instrument's mosaics of these tiles: they share the grid.
    mosaics = select_field_mosaics(field, pixel_scale=pixel_scale, tiles=tileset)
    bands = group_bands(mosaics, single_tile=single_tile)
    band_instrument = {m['filter']: m.get('instrument') or 'nircam' for m in mosaics}
    scales = band_scales(mosaics)
    if not bands:
        click.echo(
            f"Error: no {pixel_scale} (or 2x, 4x, ... coarser) mosaics found for "
            f"{'tile ' + tile if single_tile else 'tiles ' + ', '.join(tileset)}. "
            f"Reduce/combine them first, or pick another --pixel-scale."
        )
        sys.exit(1)

    n_inputs = sum(len(v) if isinstance(v, list) else 1 for v in bands.values())
    click.echo(
        f"Building FitsGL {'tile ' + tile if single_tile else 'composite'} for "
        f"'{field}' at {pixel_scale}: {len(bands)} band(s) / {n_inputs} mosaic(s)."
    )
    for instrument in instruments:
        own = [f for f in bands if band_instrument[f] == instrument]
        if own:
            at = ', '.join(sorted({scales[f] for f in own}))
            click.echo(f"  {instrument} ({at}): {', '.join(own)}")

    rgb_channels, trilogy_knobs = _load_rgb_config(field)
    viewer = derive_viewer(rgb_channels, list(bands), trilogy=trilogy_knobs,
                           instruments=band_instrument)
    if rgb_channels and viewer.get('default') != 'rgb':
        usable = sorted(f for f in bands if f in rgb_channels)
        click.echo(
            f"Note: only {len(usable)} of the RGB config's filters are among the "
            f"built bands (need 3) — defaulting to single-band {viewer.get('band')}."
        )
    toml_dict = build_fitsgl_toml(
        field, bands=bands, viewer=viewer, pixel_scale=pixel_scale,
        single_tile=single_tile, tile=tile,
    )

    out_root = resolve_fitsgl_dir(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    toml_path = out_root / f"{toml_dict['dataset']['name']}.toml"
    toml_path.write_text(toml.dumps(toml_dict))

    try:
        from fitsgl.build import build_dataset
        from fitsgl.config import load_config
    except ImportError:
        click.echo("FitsGL producer not installed. Run: pip install 'campfire-jwst[fitsgl]'")
        sys.exit(1)

    cfg = load_config(toml_path)
    result = build_dataset(
        cfg, out_root=out_root, processes=processes, verify=True,
        with_site=True, overwrite=overwrite,
        on_progress=lambda msg: click.echo(f"  {msg}"),
    )
    click.echo(f"\n✓ Built {result.dataset_dir}")
    click.echo(f"  Serve it:  fitsgl serve {result.dataset_dir}")
    click.echo(f"  Then open /prototype/fitsgl and paste a band manifest.json URL.")
    return result.dataset_dir
