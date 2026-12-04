"""Read settings from environment variables.

Everything that differs between laptops, staging and production comes from the
environment, so secrets never live in the repository. A missing required
variable stops startup with a clear message instead of failing later.
"""

from __future__ import annotations

import json
import os

from django.core.exceptions import ImproperlyConfigured

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def env_str(name: str, default: str | None = None) -> str:
    """Return the variable as text. Without a default the variable is required."""
    value = os.environ.get(name)
    if value is not None:
        return value
    if default is None:
        raise ImproperlyConfigured(
            f"Set the {name} environment variable (see .env.example in the repository root)."
        )
    return default


def env_bool(name: str, *, default: bool) -> bool:
    """Return true/false. Accepts 1/0, true/false, yes/no, on/off (any case)."""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ImproperlyConfigured(f"{name} must be true or false, got {raw!r}.")


def env_int(name: str, *, default: int) -> int:
    """Return a whole number."""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ImproperlyConfigured(f"{name} must be a whole number, got {raw!r}.") from exc


def env_list(name: str, *, default: list[str] | None = None) -> list[str]:
    """Return a comma-separated list, with spaces and empty items removed."""
    raw = os.environ.get(name)
    if raw is None:
        return list(default or [])
    return [item.strip() for item in raw.split(",") if item.strip()]


def env_json(name: str, *, default: object) -> object:
    """Return a JSON value (an object, a list, ...). Empty or missing = the default."""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        # The position only: the value itself may hold something private.
        raise ImproperlyConfigured(
            f"{name} must be JSON ({exc.msg} at line {exc.lineno}, column {exc.colno})."
        ) from exc
