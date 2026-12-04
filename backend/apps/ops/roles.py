"""Staff roles = Django groups, defined here in code (ADR-0006 §2.1).

`sync_roles` runs after every `migrate` and makes each group hold exactly these permissions,
so a role can't drift by hand-editing in the admin: change it here, in a reviewed commit.
Give a teammate a role by ticking the group on their user page. Superusers can do everything.

Least privilege (plan §13.9):
- Field team: captures To-Let boards — homes, listers, listings, consents; sends to review;
  records what the owner says (available, rented, pause, withdraw). Sees phones, addresses and
  pins (they call and visit), each "Show" logged.
- Reviewer: reviews and holds listings, records verification checks, opens originals and board
  photos (logged). Can't edit listing details: asks for a correction instead.
- Ops admin: both, plus removals (fraud, duplicates), staff accounts, ending app logins and
  reading the audit log (who saw which phone, address or pin).
"""

from __future__ import annotations

import logging

from django.contrib.auth.models import Group, Permission

logger = logging.getLogger(__name__)

FIELD_TEAM = "Field team"
REVIEWER = "Reviewer"
OPS_ADMIN = "Ops admin"

_SEE_LISTINGS = frozenset(
    {
        "listings.view_locality",
        "listings.view_home",
        "listings.view_lister",
        "listings.view_listing",
        "media.view_listingmedia",
        "privacy.view_consentrecord",
        "ops.view_verificationrecord",
    }
)
_FIELD_TEAM = _SEE_LISTINGS | {
    "listings.add_home",
    "listings.change_home",
    "listings.view_home_address",
    "listings.view_home_location",
    "listings.add_lister",
    "listings.change_lister",
    "listings.view_lister_phone",
    "listings.add_listing",
    "listings.change_listing",
    "listings.submit_listing",
    "listings.update_availability",
    "privacy.add_consentrecord",
    "privacy.change_consentrecord",
    # Owners who asked us to call them (P4-I15): the team calls back and visits.
    "inbox.view_ownerlead",
    "inbox.change_ownerlead",
    "inbox.view_ownerlead_phone",
    # The daily phone round of homes to confirm (P4-I06).
    "inbox.view_hometoconfirm",
    "inbox.change_hometoconfirm",
}
_REVIEWER = _SEE_LISTINGS | {
    "listings.review_listing",
    "listings.update_availability",
    "listings.hold_listing",
    "listings.view_lister_phone",
    "listings.view_home_address",
    "listings.view_home_location",
    "media.view_private_media",
    "ops.add_verificationrecord",
    "ops.view_reviewqueuelisting",
    "inbox.view_hometoconfirm",
    "inbox.change_hometoconfirm",
}
_OPS_ADMIN = (
    _FIELD_TEAM
    | _REVIEWER
    | {
        "listings.remove_listing",
        "listings.add_locality",
        "listings.change_locality",
        "accounts.add_user",
        "accounts.view_user",
        "accounts.change_user",
        "accounts.view_user_phone",
        "accounts.manage_app_sessions",
        "accounts.view_appsession",
        # Phone login locks (P3-I12): see them and unlock a caller's number (audited).
        "accounts.view_loginlock",
        "accounts.unlock_phone_login",
        "auth.view_group",
        "core.view_auditlog",
        # The messages the worker sends (P3-I08): read-only, never a phone number.
        "outbox.view_outboxmessage",
        # "Tell me when one comes" (P4-I14): matched by hand in the pilot; and who saw which
        # home's number (P4-I04). Read-only; a seeker's phone stays behind the logged "Show".
        "seeker.view_savedsearch",
        "seeker.view_contactreveal",
        # Reports about homes (P4-I08): the queue, and closing a report.
        "inbox.view_report",
        "inbox.change_report",
        # The pilot's numbers (P4-I10).
        "ops.view_pilotnumbers",
        # Homes posted on the website (ADR-0011): read-only; posters' strikes and standing
        # (unblock a person who wrote to us, with a note; audited).
        "posting.view_post",
        "posting.view_contributor",
        "posting.change_contributor",
    }
)

ROLES: dict[str, frozenset[str]] = {
    FIELD_TEAM: frozenset(_FIELD_TEAM),
    REVIEWER: frozenset(_REVIEWER),
    OPS_ADMIN: frozenset(_OPS_ADMIN),
}


def sync_roles(**kwargs) -> None:
    """Create the groups and set exactly the permissions above (safe to run again)."""
    for role, names in ROLES.items():
        group, _ = Group.objects.get_or_create(name=role)
        permissions = [_permission(name) for name in sorted(names)]
        group.permissions.set([p for p in permissions if p is not None])


def _permission(name: str) -> Permission | None:
    app_label, codename = name.split(".")
    permission = Permission.objects.filter(
        content_type__app_label=app_label, codename=codename
    ).first()
    if permission is None:  # e.g. a migration of that app isn't applied yet
        logger.warning("Role permission %s doesn't exist (yet); skipped.", name)
    return permission
