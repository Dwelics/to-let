"""Staff roles (apps/ops/roles.py): defined in code, synced after migrate, least privilege."""

from __future__ import annotations

import logging

import pytest
from django.contrib.auth.models import Group, Permission

from apps.ops import roles
from apps.ops.roles import FIELD_TEAM, OPS_ADMIN, REVIEWER, ROLES, sync_roles

pytestmark = pytest.mark.django_db


def held(role: str) -> set[str]:
    group = Group.objects.get(name=role)
    return {f"{p.content_type.app_label}.{p.codename}" for p in group.permissions.all()}


def test_every_role_permission_exists():
    for role, names in ROLES.items():
        for name in names:
            app_label, codename = name.split(".")
            assert Permission.objects.filter(
                content_type__app_label=app_label, codename=codename
            ).exists(), f"{role}: {name} doesn't exist"


def test_after_migrate_each_group_holds_exactly_its_permissions():
    for role, names in ROLES.items():
        assert held(role) == set(names)


def test_the_roles_sync_at_the_last_app_that_migrate_tells(monkeypatch):
    # migrate sends post_migrate only to apps with models; the last INSTALLED_APP may have none
    # (apps.seeker): found in P4-I01, when no group existed on a fresh test database.
    from django.core.management import call_command

    from apps.ops.apps import last_app_with_models

    # Since P4-I08 the last app with models is apps.inbox (apps.demo after it has none); the rule
    # still holds if it loses them.
    assert last_app_with_models().label == "inbox"  # its permissions are in the roles
    Group.objects.filter(name__in=ROLES).delete()

    call_command("migrate", verbosity=0)  # nothing to apply: only the signals run

    assert Group.objects.filter(name__in=ROLES).count() == len(ROLES)
    assert held(REVIEWER) == set(ROLES[REVIEWER])


def test_sync_undoes_hand_edits_and_can_run_again():
    group = Group.objects.get(name=FIELD_TEAM)
    group.permissions.remove(Permission.objects.get(codename="submit_listing"))
    group.permissions.add(Permission.objects.get(codename="remove_listing"))

    sync_roles()
    sync_roles()

    assert held(FIELD_TEAM) == set(ROLES[FIELD_TEAM])
    assert Group.objects.filter(name__in=ROLES).count() == 3


def test_a_missing_permission_is_skipped_with_a_warning(monkeypatch, caplog):
    monkeypatch.setitem(ROLES, "Test role", frozenset({"listings.no_such_permission"}))

    with caplog.at_level(logging.WARNING, logger=roles.__name__):
        sync_roles()

    assert "listings.no_such_permission" in caplog.text
    assert held("Test role") == set()


class TestLeastPrivilege:
    def test_no_role_can_delete_listings_homes_listers_or_history(self):
        for names in ROLES.values():
            assert not [n for n in names if ".delete_" in n]

    def test_the_field_team_captures_but_does_not_review_remove_or_open_private_media(self):
        names = ROLES[FIELD_TEAM]
        assert {"listings.submit_listing", "listings.view_lister_phone"} <= names
        assert not names & {
            "listings.review_listing",
            "listings.remove_listing",
            "listings.hold_listing",
            "media.view_private_media",
            "ops.add_verificationrecord",
        }

    def test_reviewers_review_but_do_not_edit_details_or_remove(self):
        names = ROLES[REVIEWER]
        assert {"listings.review_listing", "media.view_private_media"} <= names
        assert not names & {
            "listings.change_listing",
            "listings.change_home",
            "listings.change_lister",
            "listings.remove_listing",
            "listings.submit_listing",
        }

    def test_ops_admins_have_both_roles_plus_removal_and_accounts(self):
        names = ROLES[OPS_ADMIN]
        assert ROLES[FIELD_TEAM] | ROLES[REVIEWER] <= names
        assert {"listings.remove_listing", "accounts.manage_app_sessions"} <= names
        assert "accounts.delete_user" not in names
