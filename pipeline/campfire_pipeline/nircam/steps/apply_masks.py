"""Moved to :mod:`campfire_pipeline.imaging.steps.apply_masks` (shared by every imaging instrument).

This name is an alias of that module (the very same module object), so
existing imports, attribute access and monkeypatching behave as before.
"""
import sys

from campfire_pipeline.imaging.steps import apply_masks as _moved

sys.modules[__name__] = _moved
