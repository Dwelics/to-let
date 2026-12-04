"""docker-compose.yml's dev-only defaults are exactly the list in config/dev_defaults.py (D-56).

Production and the demo server refuse the listed values (config/safety.py), so a secret's
default that is missing from the list would slip through to a server. The code runs at /app;
docker-compose.yml mounts itself next to it (/docker-compose.yml) for this test.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from config.dev_defaults import DEV_DEFAULTS

COMPOSE_FILE = Path(__file__).resolve().parents[2] / "docker-compose.yml"
# ${NAME:-default} or ${NAME-default}: the value when NAME is not set (no .env).
DEFAULT = re.compile(r"\$\{(?P<name>[A-Z][A-Z0-9_]*):?-(?P<value>[^}]*)\}")
# Settings whose value must stay private on a server.
SECRET_WORDS = ("SECRET", "PASSWORD", "KEY")


def compose_defaults() -> dict[str, set[str]]:
    assert COMPOSE_FILE.is_file(), (
        f"{COMPOSE_FILE} is missing: run pytest through docker compose (it mounts the file)."
    )
    defaults: dict[str, set[str]] = defaultdict(set)
    for match in DEFAULT.finditer(COMPOSE_FILE.read_text(encoding="utf-8")):
        defaults[match["name"]].add(match["value"])
    return defaults


def test_every_secret_default_in_docker_compose_is_a_listed_dev_default():
    secrets = {
        name: values
        for name, values in compose_defaults().items()
        if any(word in name for word in SECRET_WORDS)
    }

    assert secrets  # the file was read
    for name, values in secrets.items():
        assert values == {DEV_DEFAULTS.get(name)}, f"{name}: add it to config/dev_defaults.py"


def test_every_listed_dev_default_is_the_one_docker_compose_uses():
    defaults = compose_defaults()

    for name, value in DEV_DEFAULTS.items():
        assert defaults.get(name) == {value}, name
