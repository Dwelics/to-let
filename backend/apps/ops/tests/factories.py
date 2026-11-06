"""Test helpers for staff users. TEST DATA ONLY."""

from __future__ import annotations

import itertools

from django.contrib.auth.models import Group

from apps.accounts.models import User
from apps.ops.roles import FIELD_TEAM, OPS_ADMIN, REVIEWER

_sequence = itertools.count(1)
ALL_ROLES = (FIELD_TEAM, REVIEWER, OPS_ADMIN)


def make_staff(*roles: str, **fields) -> User:
    """A staff member (password "x" * 12) in the given role groups; no role if none given."""
    values = {"username": f"staff-{next(_sequence)}", "is_staff": True}
    values.update(fields)
    user = User.objects.create_user(password="x" * 12, **values)
    user.groups.set(Group.objects.filter(name__in=roles))
    return user
