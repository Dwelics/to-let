"""Templates know whether demo mode is on (the "Demo · sample homes" ribbon, ADR-0010 D-55)."""

from __future__ import annotations

from django.conf import settings
from django.http import HttpRequest


def demo(request: HttpRequest) -> dict:
    return {"demo_mode": settings.DEMO_MODE}
