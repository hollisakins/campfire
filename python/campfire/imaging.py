"""
Imaging utilities for CAMPFIRE NIRCam cutouts with shutter overlays.

Uses matplotlib for vector rendering of shutter geometry over raster cutouts.
Produces publication-quality figures that can be exported as PDF or high-DPI PNG.

Usage
-----
>>> import matplotlib.pyplot as plt
>>> from campfire import Campfire
>>> from campfire.imaging import plot_cutout
>>>
>>> cf = Campfire()
>>> path = cf.get_cutout('J100024.09+021412.6', fov=3.2)
>>> result = cf.get_shutters('J100024.09+021412.6', fov=3.2)
>>>
>>> fig, ax = plt.subplots(figsize=(5, 5))
>>> plot_cutout(path, shutters=result, target_names={'cosmos_ddt_66964'}, fov=3.2, ax=ax)
>>> fig.savefig('cutout.pdf')  # vector output
"""

import math
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple, Union

# Fallback MSA shutter dimensions, used when a shutter dict omits the
# per-aperture aperture_width_arcsec / aperture_height_arcsec fields.
SHUTTER_WIDTH_ARCSEC = 0.22
SHUTTER_HEIGHT_ARCSEC = 0.46

# Default shutter style per category.
# "marker" controls shape: "box" (full rectangle) or "corners" (L-shaped corner marks).
DEFAULT_SHUTTER_STYLE: Dict[str, Dict[str, Union[str, float, Tuple]]] = {
    "target": {
        "facecolor": (0, 1, 0, 0.2),
        "edgecolor": "#00ff00",
        "linewidth": 1.0,
        "linestyle": "-",
        "marker": "box",
    },
    "other": {
        "facecolor": (0.67, 0.67, 0.67, 0.15),
        "edgecolor": "#cccccc",
        "linewidth": 0.8,
        "linestyle": "-",
        "marker": "box",
    },
    "stuck_closed": {
        "facecolor": "none",
        "edgecolor": "#ef4444",
        "linewidth": 1.5,
        "linestyle": "--",
        "marker": "box",
    },
}


def _draw_shutter_box(ax, cx, cy, w, h, angle, style, shape="rect"):
    """Draw a full shutter rectangle, or the ellipse of an IFU aperture."""
    import matplotlib.patches as mpatches

    patch_style = {k: v for k, v in style.items() if k != "marker"}
    if shape == "ellipse":
        patch = mpatches.Ellipse((cx, cy), w, h, angle=angle, **patch_style)
    else:
        patch = mpatches.Rectangle(
            (cx - w / 2, cy - h / 2), w, h,
            angle=angle,
            rotation_point="center",
            **patch_style,
        )
    ax.add_patch(patch)


def _draw_shutter_corners(ax, cx, cy, w, h, angle, style):
    """Draw L-shaped corner marks at the four corners of a shutter."""
    import numpy as np

    # Corner tick length as fraction of shutter dimensions
    tw = w * 0.35
    th = h * 0.25

    # Four corners (unrotated, centered at origin)
    corners = [
        # (corner_x, corner_y, dx_tick, dy_tick) — two line segments per corner
        (-w/2, -h/2, (tw, 0), (0, th)),    # bottom-left
        ( w/2, -h/2, (-tw, 0), (0, th)),   # bottom-right
        (-w/2,  h/2, (tw, 0), (0, -th)),   # top-left
        ( w/2,  h/2, (-tw, 0), (0, -th)),  # top-right
    ]

    rad = np.radians(angle)
    cos_a, sin_a = np.cos(rad), np.sin(rad)

    color = style.get("edgecolor", "white")
    lw = style.get("linewidth", 1.0)

    for corner_x, corner_y, (dx1, dy1), (dx2, dy2) in corners:
        # Rotate corner and tick endpoints around center
        def rot(x, y):
            return cx + x * cos_a - y * sin_a, cy + x * sin_a + y * cos_a

        x0, y0 = rot(corner_x, corner_y)
        x1, y1 = rot(corner_x + dx1, corner_y + dy1)
        x2, y2 = rot(corner_x + dx2, corner_y + dy2)

        ax.plot([x1, x0, x2], [y1, y0, y2], color=color, linewidth=lw,
                solid_capstyle="butt", solid_joinstyle="miter")


def plot_cutout(
    image_path: Union[str, Path],
    shutters: Optional[Union[List[dict], dict]] = None,
    target_names: Optional[Iterable[str]] = None,
    fov: float = 5.0,
    center_ra: Optional[float] = None,
    center_dec: Optional[float] = None,
    ax=None,
    shutter_style: Optional[Dict[str, dict]] = None,
    scalebar: bool = True,
    scalebar_length: Optional[float] = None,
):
    """Plot a cutout image with optional vector shutter overlay.

    Plots onto the provided axes, or ``plt.gca()`` if none given.
    The caller is responsible for figure creation and display.

    Parameters
    ----------
    image_path : str or Path
        Path to the PNG cutout image (from ``Campfire.get_cutout()``).
    shutters : list of dict or dict, optional
        Either the full result dict from ``Campfire.get_shutters()``
        (with ``shutters`` and ``meta`` keys — center_ra/center_dec
        are extracted automatically), or a plain list of shutter dicts.
    target_names : iterable of str, optional
        Names of the current object's member targets: their shutters are
        highlighted (each shutter names its target, ``target_name``).
    fov : float, optional
        Field of view in arcseconds (must match the cutout). Default 5.
    center_ra : float, optional
        RA of the cutout center in degrees. Auto-extracted from
        ``shutters['meta']`` if the full result dict is passed.
    center_dec : float, optional
        Dec of the cutout center in degrees. Auto-extracted from
        ``shutters['meta']`` if the full result dict is passed.
    ax : matplotlib.axes.Axes, optional
        Axes to plot on. If None, uses ``plt.gca()``.
    shutter_style : dict, optional
        Per-category style overrides. Keys: ``'target'``, ``'other'``,
        ``'stuck_closed'``. Values are dicts with any of: ``facecolor``,
        ``edgecolor``, ``linewidth``, ``linestyle``, ``marker``
        (``'box'`` or ``'corners'``). Partial overrides are merged with
        defaults.
    scalebar : bool, optional
        Draw a scalebar (default True).
    scalebar_length : float, optional
        Scalebar length in arcseconds. Defaults to a round value ~1/5 of FOV.

    Returns
    -------
    matplotlib.axes.Axes
        The axes with the plot.

    Examples
    --------
    >>> import matplotlib.pyplot as plt
    >>> fig, ax = plt.subplots(figsize=(5, 5))
    >>> plot_cutout('cutout.png', fov=3.2, ax=ax)
    >>> fig.savefig('figure.pdf')

    >>> # Corner markers instead of full boxes:
    >>> plot_cutout(path, shutters=result, target_names={'obs_123'}, fov=3.2, ax=ax,
    ...            shutter_style={"target": {"marker": "corners"}})
    """
    try:
        import matplotlib.pyplot as plt
        import matplotlib.image as mpimg
    except ImportError as exc:
        raise ImportError(
            "plot_cutout requires matplotlib. "
            "Install it with: pip install matplotlib"
        ) from exc

    # Unpack full get_shutters() result dict if passed
    shutter_list: Optional[List[dict]] = None
    if isinstance(shutters, dict) and "shutters" in shutters:
        meta = shutters.get("meta", {})
        if center_ra is None:
            center_ra = meta.get("center_ra")
        if center_dec is None:
            center_dec = meta.get("center_dec")
        shutter_list = shutters["shutters"]
    elif isinstance(shutters, list):
        shutter_list = shutters

    image = mpimg.imread(str(image_path))
    half = fov / 2

    if ax is None:
        ax = plt.gca()

    # Display image with arcsecond extent (0,0) at center
    ax.imshow(
        image,
        extent=[-half, half, -half, half],
        origin="upper",
        interpolation="nearest",
    )

    # Render shutters as vector patches
    if shutter_list and center_ra is not None and center_dec is not None:
        styles = {
            k: {**v, **(shutter_style or {}).get(k, {})}
            for k, v in DEFAULT_SHUTTER_STYLE.items()
        }
        cos_dec = math.cos(math.radians(center_dec))
        targets = set(target_names) if target_names is not None else set()

        for shutter in shutter_list:
            # Offset from center in arcseconds
            dra = (shutter["ra"] - center_ra) * cos_dec * 3600
            ddec = (shutter["dec"] - center_dec) * 3600

            # Pixel coordinates: +X = East = -RA, +Y = up = +Dec
            cx = -dra
            cy = ddec

            # Skip if outside FOV (with padding)
            if abs(cx) > half + 1 or abs(cy) > half + 1:
                continue

            is_target = bool(targets) and shutter.get("target_name") in targets
            is_stuck = shutter.get("shutter_state") == "stuck_closed"

            if is_stuck:
                style = styles["stuck_closed"]
            elif is_target:
                style = styles["target"]
            else:
                style = styles["other"]

            # SVG uses rotate(-PA) with +Y down; matplotlib has +Y up,
            # so the sign flips to +PA
            angle = shutter["position_angle"]

            # Per-aperture dimensions: fixed slits (e.g. S200A2 = 0.2"x3.2")
            # carry their own size; MSA shutters (and responses predating the
            # aperture columns) fall back to the MSA shutter dimensions.
            w = shutter.get("aperture_width_arcsec", SHUTTER_WIDTH_ARCSEC)
            h = shutter.get("aperture_height_arcsec", SHUTTER_HEIGHT_ARCSEC)
            shape = shutter.get("shape", "rect")
            if shutter.get("shutter_state") == "field":
                # the field of an IFU cube: an outline, never a tint
                style = {**style, "facecolor": "none"}

            marker = style.get("marker", "box")
            if marker == "corners" and shape != "ellipse":
                _draw_shutter_corners(ax, cx, cy, w, h, angle, style)
            else:
                _draw_shutter_box(ax, cx, cy, w, h, angle, style, shape)

    # Draw scalebar
    if scalebar:
        _draw_scalebar(ax, fov, scalebar_length)

    ax.set_xlim(-half, half)
    ax.set_ylim(-half, half)
    ax.set_aspect("equal")
    ax.axis("off")

    return ax


def _draw_scalebar(ax, fov: float, length: Optional[float] = None):
    """Draw a scalebar in the lower-right corner."""
    import matplotlib.patheffects as pe

    if length is None:
        # Pick a round value ~1/5 of FOV
        target = fov / 5
        for candidate in [0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0]:
            if candidate >= target * 0.5:
                length = candidate
                break
        else:
            length = target

    half = fov / 2
    margin = fov * 0.05
    y = -half + margin
    x_right = half - margin
    x_left = x_right - length

    ax.plot(
        [x_left, x_right], [y, y],
        color="white", linewidth=2, solid_capstyle="butt",
    )
    # Endcaps
    cap_h = fov * 0.015
    for x in [x_left, x_right]:
        ax.plot(
            [x, x], [y - cap_h, y + cap_h],
            color="white", linewidth=1.5, solid_capstyle="butt",
        )

    label = f'{length:.1f}"' if length < 1 else f'{length:.0f}"'
    ax.text(
        (x_left + x_right) / 2, y + fov * 0.03, label,
        color="white", fontsize=8, ha="center", va="bottom",
        fontweight="bold",
        path_effects=[pe.withStroke(linewidth=2, foreground="black")],
    )


def _ds9_shape(s: dict) -> str:
    """One region: a DS9 ``ellipse`` (semi-axes) or ``box`` (full sides), both
    turned by the position angle so the second axis lies along it."""
    w = s.get("aperture_width_arcsec")
    h = s.get("aperture_height_arcsec")
    w = SHUTTER_WIDTH_ARCSEC if w is None else float(w)
    h = SHUTTER_HEIGHT_ARCSEC if h is None else float(h)
    at = f"{s['ra']:.7f},{s['dec']:.7f}"
    pa = f"{s['position_angle']:.4f}"
    if s.get("shape") == "ellipse":
        return f'ellipse({at},{round(w / 2, 4):g}",{round(h / 2, 4):g}",{pa})'
    return f'box({at},{round(w, 4):g}",{round(h, 4):g}",{pa})'


def shutters_to_ds9_region(
    shutters: Union[List[dict], dict],
    target_names: Optional[Iterable[str]] = None,
    object_name: Optional[str] = None,
) -> str:
    """Serialize NIRSpec shutter geometry as a DS9 region file (fk5).

    Each shutter becomes an fk5 ``box`` of its aperture's size (the NIRSpec
    MSA open area, 0.22" x 0.46", when a row has none), and an IFU extraction
    aperture (``shape == 'ellipse'``) an ``ellipse``. Shutters are grouped by
    ``(observation, source_id)`` — the natural slitlet — with a header
    comment naming the corresponding member target (``{observation}_{source_id}``).

    Parameters
    ----------
    shutters : list of dict or dict
        Either the full ``Campfire.get_shutters()`` result or its bare
        ``shutters`` list. Each entry needs ``ra``, ``dec``,
        ``position_angle``, ``observation``, ``source_id``, ``target_name``,
        ``shutter_idx``, ``dither_id``, ``shutter_state``.
    target_names : iterable of str, optional
        Names of the object's member targets: their slitlets are drawn
        green; everything else is drawn grey. Stuck-closed shutters are
        always red dashed.
    object_name : str, optional
        The object's name, written in the header comment.
    """
    if isinstance(shutters, dict) and "shutters" in shutters:
        shutter_list = shutters["shutters"]
    else:
        shutter_list = shutters

    # Group by (observation, source_id) — the slitlet
    groups: Dict[Tuple[str, int], List[dict]] = {}
    for s in shutter_list:
        key = (s.get("observation", ""), int(s.get("source_id", 0)))
        groups.setdefault(key, []).append(s)

    # Order slitlets: member shutters first (if member targets are named),
    # then by observation/source_id for determinism.
    members = set(target_names) if target_names is not None else set()

    def _is_member(key: Tuple[str, int]) -> bool:
        return any(s.get("target_name") in members for s in groups[key])

    ordered_keys = sorted(
        groups.keys(),
        key=lambda k: (not _is_member(k), k[0], k[1]),
    )

    lines: List[str] = [
        "# Region file format: DS9 version 4.1",
        "# Generated by CAMPFIRE (campfire.imaging.shutters_to_ds9_region)",
    ]
    if object_name is not None:
        lines.append(f"# Target object: {object_name}")
    lines.append(
        'global font="helvetica 9 normal roman" select=1 highlite=1 '
        "edit=1 move=1 delete=1 include=1 fixed=0"
    )
    lines.append("fk5")

    for key in ordered_keys:
        obs, src = key
        target_name = f"{obs}_{src}" if obs else str(src)
        member = _is_member(key)
        group = groups[key]
        n_open = sum(1 for s in group if s.get("shutter_state") != "stuck_closed")
        marker = "(member spectrum)" if member else ""
        lines.append("")
        lines.append(
            f"# Slitlet observation={obs} source_id={src} "
            f"-> target {target_name} {marker}".rstrip()
        )
        lines.append(f"#   shutters: {len(group)} ({n_open} open)")

        for s in group:
            ra = s["ra"]
            dec = s["dec"]
            pa = s["position_angle"]
            state = s.get("shutter_state", "open")
            is_stuck = state == "stuck_closed"
            if is_stuck:
                color = "red"
                dash = " dash=1"
            elif member:
                color = "green"
                dash = ""
            else:
                color = "white"
                dash = ""
            text = (
                f"dither={s.get('dither_id', 0)} "
                f"idx={s.get('shutter_idx', 0)} state={state}"
            )
            lines.append(f"{_ds9_shape(s)} # color={color}{dash} text={{{text}}}")

    lines.append("")
    return "\n".join(lines)
