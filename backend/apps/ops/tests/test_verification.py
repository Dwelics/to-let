"""Verification checks (apps/ops/verification.py): the evidence ladder of plan §9.5."""

from __future__ import annotations

import pytest
from django.db import DatabaseError, connection, transaction

from apps.core.models import AuditLog
from apps.listings.models import PublicationState, VerificationLevel
from apps.listings.tests.factories import make_listing_in
from apps.ops import verification
from apps.ops.models import DocumentType, VerificationRecord, VerificationResult
from apps.ops.roles import FIELD_TEAM, REVIEWER
from apps.ops.tests.factories import make_staff
from apps.ops.verification import VerificationError

pytestmark = pytest.mark.django_db

L1, L2, L3 = (
    VerificationLevel.OWNER_CALLBACK,
    VerificationLevel.DOCUMENT_CHECKED,
    VerificationLevel.FIELD_VISIT,
)
PASSED, FAILED = VerificationResult.PASSED, VerificationResult.FAILED


@pytest.fixture
def reviewer():
    return make_staff(REVIEWER)


@pytest.fixture
def listing():
    return make_listing_in(PublicationState.IN_REVIEW)


def check(listing, by, level, result, **fields):
    return verification.record(listing, by=by, level=level, result=result, **fields)


def test_the_level_is_the_highest_passed_check(listing, reviewer):
    first = check(listing, reviewer, L1, PASSED)
    assert listing.verification_level == L1
    assert str(first) == "L1 — owner call-back done: Passed"

    check(listing, reviewer, L3, PASSED, note="Visited; keys with the owner")
    assert listing.verification_level == L3

    check(listing, reviewer, L2, PASSED, document_type=DocumentType.E_KHATA, document_last4="4521")
    check(listing, reviewer, L3, FAILED)  # a failure is a signal for the reviewer, never a drop
    listing.refresh_from_db()
    assert listing.verification_level == L3
    assert listing.verifications.count() == 4


def test_every_check_is_audited_with_the_level_change(listing, reviewer):
    check(listing, reviewer, L1, PASSED, note="Owner confirmed on a call")
    check(listing, reviewer, L1, FAILED)

    logs = list(AuditLog.objects.filter(action="listing.verify").order_by("pk"))
    assert [log.reason for log in logs] == [PASSED, FAILED]
    assert logs[0].changes == {"verification_level": ["none", L1]}
    assert logs[0].actor == reviewer
    assert "Owner confirmed on a call" in logs[0].note
    assert logs[1].changes == {}  # no level change


def test_with_no_passed_check_the_level_stays_none(listing, reviewer):
    check(listing, reviewer, L1, VerificationResult.INCONCLUSIVE)

    assert listing.verification_level == VerificationLevel.NONE
    assert verification.highest_passed(listing) == VerificationLevel.NONE


@pytest.mark.parametrize(
    ("level", "fields", "words"),
    [
        (L2, {}, "verification_l2_pass_names_document"),
        (L1, {"document_type": DocumentType.SALE_DEED}, "verification_document_only_at_l2"),
        (L3, {"document_last4": "1234"}, "verification_document_only_at_l2"),
        ("l9", {}, "not a valid choice"),
    ],
)
def test_bad_checks_are_refused(listing, reviewer, level, fields, words):
    with pytest.raises(VerificationError, match=words) as error:
        check(listing, reviewer, level, PASSED, **fields)

    assert error.value.code == "invalid"
    assert not VerificationRecord.objects.exists()


@pytest.mark.parametrize("who", ["field team", "no role", "inactive", "not staff"])
def test_only_active_staff_with_the_role_may_record(listing, who):
    by = {
        "field team": lambda: make_staff(FIELD_TEAM),
        "no role": lambda: make_staff(),
        "inactive": lambda: make_staff(REVIEWER, is_active=False),
        "not staff": lambda: make_staff(REVIEWER, is_staff=False),
    }[who]()

    with pytest.raises(VerificationError) as error:
        check(listing, by, L1, PASSED)

    assert error.value.code == "no_role"


def test_a_closed_listing_gets_no_more_checks(reviewer):
    listing = make_listing_in(PublicationState.REMOVED)

    with pytest.raises(VerificationError) as error:
        check(listing, reviewer, L1, PASSED)

    assert error.value.code == "closed"


def test_checks_are_append_only_even_for_raw_sql(listing, reviewer):
    record = check(listing, reviewer, L1, PASSED)

    for sql in (
        "UPDATE ops_verificationrecord SET result = 'failed' WHERE id = %s",
        "DELETE FROM ops_verificationrecord WHERE id = %s",
    ):
        with (
            pytest.raises(DatabaseError, match="append-only"),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(sql, [record.pk])

    with pytest.raises(DatabaseError, match="append-only"), transaction.atomic():
        record.delete()
    record.refresh_from_db()
    assert record.result == PASSED
