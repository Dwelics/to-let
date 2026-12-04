"""The demo's staff accounts (ADR-0010 D-55): one per kind of teammate, signed in with one tap
on /demo/. They have no usable password (so they can't sign in anywhere else, and stay locked
when demo mode is turned off) and exactly the role a real teammate of that kind has.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings
from django.contrib.auth.models import Group

from apps.accounts.models import User
from apps.ops.roles import FIELD_TEAM, OPS_ADMIN, REVIEWER, sync_roles


@dataclass(frozen=True)
class DemoRole:
    username: str
    group: str
    words: str  # the copy-deck key of the card's title
    screen: str  # where the one tap leads


ROLES: dict[str, DemoRole] = {
    "field": DemoRole("demo-field-team", FIELD_TEAM, "demo.field.title", "/team/"),
    "reviewer": DemoRole("demo-reviewer", REVIEWER, "demo.reviewer.title", "/review/"),
    "office": DemoRole("demo-back-office", OPS_ADMIN, "demo.office.title", ""),
}


def screen_of(role: str) -> str:
    """Where a role's one tap leads (the back office's address comes from settings)."""
    return ROLES[role].screen or "/" + settings.ADMIN_URL


def demo_staff(role: str) -> User:
    """The demo account of this role, made the first time; its role and its unusable password
    are set again every time (nobody can have changed them into something else)."""
    spec = ROLES[role]
    user, _ = User.objects.get_or_create(
        username=spec.username, defaults={"is_staff": True, "is_active": True}
    )
    user.set_unusable_password()
    user.is_staff, user.is_active, user.is_superuser = True, True, False
    user.save()
    group = Group.objects.filter(name=spec.group).first()
    if group is None:  # the roles are made after migrate; a fresh test database may lack them
        sync_roles()
        group = Group.objects.get(name=spec.group)
    user.groups.set([group])
    user.user_permissions.clear()
    return user
