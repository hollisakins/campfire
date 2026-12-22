"""The NIRCam per-exposure step table names modules that exist.

The orchestrator imports each step lazily by its module path, so a moved or
removed module fails only when a run reaches that step.
"""
import importlib.util

from campfire_pipeline.nircam import orchestrate


def test_every_per_exposure_step_module_exists():
    for step, (module, _func, _key) in orchestrate._PER_EXPOSURE_STEPS.items():
        assert importlib.util.find_spec(module) is not None, (step, module)
