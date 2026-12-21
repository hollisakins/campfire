"""Shutter overlays: a shutter names its target (``target_name``) and sits at
``ra`` / ``dec``; the object's member targets are the ones highlighted."""
import numpy as np

from campfire.imaging import shutters_to_ds9_region


def _shutter(target_name, source_id, ra, state="open"):
    return {"target_name": target_name, "source_id": source_id, "ra": ra, "dec": -30.0,
            "position_angle": 45.0, "shutter_idx": 1, "dither_id": 0, "shutter_state": state,
            "observation": target_name.rsplit("_", 1)[0]}


RESULT = {"shutters": [_shutter("obs_b_7", 7, 3.5001), _shutter("obs_a_1028", 1028, 3.5),
                       _shutter("obs_a_1028", 1028, 3.5002, state="stuck_closed")],
          "meta": {"center_ra": 3.5, "center_dec": -30.0}}


def test_member_targets_are_drawn_green_and_listed_first():
    text = shutters_to_ds9_region(RESULT, target_names=np.array(["obs_a_1028", "obs_c_9"]),
                                  object_name="J001402.86-302218.7")
    lines = text.splitlines()
    assert "# Target object: J001402.86-302218.7" in lines
    slitlets = [l for l in lines if l.startswith("# Slitlet")]
    assert slitlets[0].endswith("-> target obs_a_1028 (member spectrum)")
    assert slitlets[1].endswith("-> target obs_b_7")
    boxes = [l for l in lines if l.startswith("box(")]
    assert boxes[0].startswith("box(3.5000000,-30.0000000,") and "color=green" in boxes[0]
    assert "color=red dash=1" in boxes[1]          # stuck closed, member or not
    assert "color=white" in boxes[2]


def test_without_member_targets_nothing_is_highlighted():
    text = shutters_to_ds9_region(RESULT["shutters"])
    assert "member spectrum" not in text and "color=green" not in text
    assert "# Target object" not in text


def test_each_region_has_its_own_size_and_an_ifu_aperture_is_an_ellipse():
    ifu = [{**_shutter("obs_g_1", 1, 53.0), "shutter_idx": 0, "shutter_state": "source", "shape": "ellipse",
            "aperture_width_arcsec": 0.4, "aperture_height_arcsec": 0.8},
           {**_shutter("obs_g_1", 1, 53.0), "shutter_state": "field", "shape": "rect",
            "aperture_width_arcsec": 3.93, "aperture_height_arcsec": 4.0273}]
    text = shutters_to_ds9_region(ifu + RESULT["shutters"][:1], target_names=["obs_g_1"])
    regions = [l.split(" #")[0] for l in text.splitlines() if l.startswith(("box(", "ellipse("))]
    assert regions == ['ellipse(53.0000000,-30.0000000,0.2",0.4",45.0000)',
                       'box(53.0000000,-30.0000000,3.93",4.0273",45.0000)',
                       'box(3.5001000,-30.0000000,0.22",0.46",45.0000)']   # a row without a size: an MSA shutter
    assert "Shutter dimensions" not in text
