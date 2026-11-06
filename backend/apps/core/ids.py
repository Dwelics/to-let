"""Public identifiers for URLs and APIs.

Internal numeric IDs are never shown publicly: counting 1, 2, 3... would let anyone scrape
every listing. Public IDs are random and avoid look-alike characters (0/o, 1/l/i).
"""

from __future__ import annotations

import secrets

PUBLIC_ID_ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"
PUBLIC_ID_LENGTH = 10


def new_public_id() -> str:
    """Return a random 10-character ID (31**10, about 8 * 10**14 possibilities)."""
    return "".join(secrets.choice(PUBLIC_ID_ALPHABET) for _ in range(PUBLIC_ID_LENGTH))
