"""Moved to :mod:`campfire_pipeline.imaging.steps.preview` (shared by every imaging instrument).

This name is an alias of that module (the very same module object), so
existing imports, attribute access and monkeypatching behave as before.
"""
import sys

from campfire_pipeline.imaging.steps import preview as _moved

sys.modules[__name__] = _moved
