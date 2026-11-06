"""The append-only audit log and history tables (docs/lifecycle-v1.md §9).

- record(): write one AuditLog row.
- history_for(): the audit rows of one object, oldest first.
- allow_history_deletion(): the ONLY way to delete rows from the append-only tables (for
  retention clean-up jobs). Updates are never allowed. The database enforces both with a
  trigger (function tolet_append_only, migration core/0001).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from django.db import connection, models, transaction

from apps.core.models import AuditLog


def record(
    *,
    actor,
    action: str,
    target: models.Model,
    changes: dict | None = None,
    reason: str = "",
    note: str = "",
) -> AuditLog:
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        target_type=target._meta.label_lower,
        target_id=str(target.pk),
        changes=changes or {},
        reason=reason,
        note=note,
    )


def history_for(target: models.Model) -> models.QuerySet[AuditLog]:
    return AuditLog.objects.filter(
        target_type=target._meta.label_lower, target_id=str(target.pk)
    ).order_by("created_at", "pk")


@contextmanager
def allow_history_deletion() -> Iterator[None]:
    """Let the code inside delete history rows (retention clean-up only). Cannot be undone.

    The trigger checks the transaction-local setting `tolet.allow_history_delete`.
    """
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SET LOCAL tolet.allow_history_delete = 'on'")
        yield
        # On success, switch it off at once (SET LOCAL would last until the OUTER transaction
        # ends). On an error, the rollback of this block cancels the SET LOCAL by itself.
        cursor.execute("SET LOCAL tolet.allow_history_delete = 'off'")
