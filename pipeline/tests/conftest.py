"""Shared test setup."""

import pytest


@pytest.fixture(autouse=True)
def _no_scratch_from_the_environment(monkeypatch):
    """``$CAMPFIRE_SCRATCH`` moves Roman's shared exposures out of
    ``$CAMPFIRE_ROOT`` (``campfire_layout.base_root``), so a test that
    writes one under a temporary root would write into the caller's real
    scratch tree instead. No test inherits it; one that needs it sets it."""
    monkeypatch.delenv('CAMPFIRE_SCRATCH', raising=False)
