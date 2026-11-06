"""Create (or top up) the local .env file from .env.example with random dev secrets.

Usage (from the repository root, on the host):
    python scripts/make_env.py           # creates .env, refuses to overwrite
    python scripts/make_env.py --update  # adds keys that are new in .env.example; keeps old values
    python scripts/make_env.py --force   # replaces .env (old volumes keep the OLD passwords!)

Every value written as "change-me" in .env.example gets a new random value.
Values are letters and digits only, so Docker Compose never mis-reads them.
The script prints which keys it filled, never the secrets themselves.
"""

from __future__ import annotations

import argparse
import secrets
import string
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / ".env.example"
TARGET = ROOT / ".env"
PLACEHOLDER = "change-me"
ALPHABET = string.ascii_letters + string.digits

# Length per key. Django wants a long secret key; S3 access keys are usually 20 characters.
LENGTHS = {
    "DJANGO_SECRET_KEY": 64,
    "S3_ACCESS_KEY_ID": 20,
    "PII_ENCRYPTION_KEYS": 48,
    "PII_HASH_KEY": 48,
}
DEFAULT_LENGTH = 40


def random_value(length: int) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(length))


def _key_of(line: str) -> str | None:
    """Return the variable name of a `KEY=value` line, or None for comments/blank lines."""
    if line.lstrip().startswith("#"):
        return None
    key, sep, _ = line.partition("=")
    return key.strip() if sep else None


def _fill(line: str) -> tuple[str, str | None]:
    """Return the line with a random value if it holds the placeholder, plus the key filled."""
    key = _key_of(line)
    if key and line.partition("=")[2].strip() == PLACEHOLDER:
        return f"{key}={random_value(LENGTHS.get(key, DEFAULT_LENGTH))}", key
    return line, None


def render(example_text: str) -> tuple[str, list[str]]:
    """Return the new .env text and the keys that received random values."""
    lines: list[str] = []
    filled: list[str] = []
    for line in example_text.splitlines():
        new_line, key = _fill(line)
        lines.append(new_line)
        if key:
            filled.append(key)
    return "\n".join(lines) + "\n", filled


def missing_lines(example_text: str, current_text: str) -> tuple[list[str], list[str]]:
    """Return lines for keys that .env.example has but the current .env lacks."""
    present = {_key_of(line) for line in current_text.splitlines()} - {None}
    lines: list[str] = []
    added: list[str] = []
    for line in example_text.splitlines():
        key = _key_of(line)
        if key and key not in present:
            new_line, _ = _fill(line)
            lines.append(new_line)
            added.append(key)
    return lines, added


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--force", action="store_true", help="overwrite an existing .env")
    mode.add_argument("--update", action="store_true", help="add only the keys .env is missing")
    args = parser.parse_args()
    example_text = EXAMPLE.read_text(encoding="utf-8")

    if args.update and TARGET.exists():
        current = TARGET.read_text(encoding="utf-8")
        lines, added = missing_lines(example_text, current)
        if not added:
            print(f"{TARGET.name} already has every key in {EXAMPLE.name} - nothing changed.")
            return 0
        separator = "" if current.endswith("\n") else "\n"
        block = "\n".join(["", "# Added by make_env.py --update", *lines]) + "\n"
        TARGET.write_text(current + separator + block, encoding="utf-8", newline="\n")
        print(f"Added to {TARGET.name}: {', '.join(added)} (existing values untouched)")
        return 0

    if TARGET.exists() and not args.force:
        print(f"{TARGET.name} already exists - nothing changed. Use --update to add new keys.")
        return 1

    text, filled = render(example_text)
    TARGET.write_text(text, encoding="utf-8", newline="\n")
    print(f"Wrote {TARGET} with new random values for: {', '.join(filled)}")
    if args.force:
        print("Note: an existing database/storage volume still uses the OLD passwords.")
        print("Wipe local data with 'docker compose down -v' if containers fail to log in.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
