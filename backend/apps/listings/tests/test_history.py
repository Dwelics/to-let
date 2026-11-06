"""History is append-only (P3-I04 acceptance; docs/lifecycle-v1.md §9).

The database itself refuses UPDATE and DELETE on AvailabilityEvent and AuditLog, even from raw
SQL. Only a retention clean-up inside allow_history_deletion() may delete.
"""

import pytest
from django.db import IntegrityError, connection, transaction

from apps.core import audit
from apps.core.models import AuditLog
from apps.listings import lifecycle
from apps.listings.models import AvailabilityEvent, AvailabilityState, ConfirmationSource
from apps.listings.tests.factories import make_listing

pytestmark = pytest.mark.django_db

RAW_UPDATE = {
    AvailabilityEvent: "UPDATE listings_availabilityevent SET created_at = now() WHERE id = %s",
    AuditLog: "UPDATE core_auditlog SET created_at = now() WHERE id = %s",
}


@pytest.fixture
def history(admin_user):
    """One availability event and one audit row."""
    listing = make_listing()
    lifecycle.confirm_availability(
        listing,
        by=admin_user,
        source=ConfirmationSource.OWNER_CALL,
        state=AvailabilityState.AVAILABLE_NOW,
    )
    return AvailabilityEvent.objects.get(), AuditLog.objects.get()


def blocked(change) -> None:
    with pytest.raises(IntegrityError, match="append-only"), transaction.atomic():
        change()


@pytest.mark.parametrize("table", ["availability event", "audit log"])
def test_history_rows_cannot_be_edited_or_deleted(history, table):
    row = history[0] if table == "availability event" else history[1]
    model = type(row)

    def raw_update():
        with connection.cursor() as cursor:
            cursor.execute(RAW_UPDATE[model], [row.pk])

    blocked(lambda: row.save())
    blocked(lambda: model.objects.filter(pk=row.pk).update(created_at=row.created_at))
    blocked(raw_update)
    blocked(lambda: model.objects.filter(pk=row.pk).delete())


def test_a_retention_clean_up_may_delete_but_only_inside_the_switch(history):
    event, audit_row = history

    with audit.allow_history_deletion():
        AvailabilityEvent.objects.filter(pk=event.pk).delete()
        blocked(lambda: AuditLog.objects.filter(pk=audit_row.pk).update(reason="x"))

    assert not AvailabilityEvent.objects.filter(pk=event.pk).exists()
    blocked(lambda: AuditLog.objects.filter(pk=audit_row.pk).delete())  # switched off again


def test_an_error_inside_the_switch_leaves_it_off(history):
    _, audit_row = history

    with pytest.raises(RuntimeError, match="clean-up failed"), audit.allow_history_deletion():
        raise RuntimeError("clean-up failed")

    blocked(lambda: AuditLog.objects.filter(pk=audit_row.pk).delete())
