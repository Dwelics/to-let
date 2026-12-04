"""Settings every test starts from."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _demo_mode_off(settings):
    """Demo mode off unless a test turns it on: docker-compose.yml turns it on for the laptop
    (TOLET_DEMO=1), and tests must not depend on that (ADR-0010 D-55)."""
    settings.DEMO_MODE = False
