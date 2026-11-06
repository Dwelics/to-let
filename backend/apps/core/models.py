"""Shared models: abstract helpers, plus the append-only audit log."""

from __future__ import annotations

from typing import ClassVar

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.utils import timezone

from apps.core import crypto
from apps.core.phone import normalize_indian_phone
from apps.core.pii import INTERNAL, PERSONAL, PrivacyClass


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class PhoneHashMixin:
    """For models with an encrypted `phone` and a searchable `phone_hash`.

    On every save: normalise the phone to +91XXXXXXXXXX and refresh its keyed hash, so a
    number written as "098765 43210" or "+91 98765-43210" is found by the same lookup.
    """

    def save(self, *args, **kwargs):
        if self.phone:
            self.phone = normalize_indian_phone(self.phone)
            self.phone_hash = crypto.pii_hash(self.phone)
        else:
            self.phone = None
            self.phone_hash = None
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "phone" in update_fields:
            kwargs["update_fields"] = {*update_fields, "phone_hash"}
        super().save(*args, **kwargs)

    @classmethod
    def hash_for(cls, raw_phone: str) -> str:
        """Return the lookup hash for a phone number typed in any common format."""
        return crypto.pii_hash(normalize_indian_phone(raw_phone))


class AuditLog(models.Model):
    """Who changed what, when and why (plan §13.9; docs/lifecycle-v1.md §9).

    Append-only: a database trigger refuses UPDATE and DELETE (migration core/0001). Write rows
    with apps.core.audit.record(). Never put SENSITIVE values (phones, addresses) in `changes`.
    """

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="Empty = the system (a timer or a webhook).",
    )
    action = models.CharField(max_length=60, help_text="For example 'listing.approve'.")
    target_type = models.CharField(max_length=60, help_text="For example 'listings.listing'.")
    target_id = models.CharField(max_length=40)
    changes = models.JSONField(default=dict, blank=True, encoder=DjangoJSONEncoder)
    reason = models.CharField(max_length=30, blank=True)
    note = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "actor": PERSONAL,
        "action": INTERNAL,
        "target_type": INTERNAL,
        "target_id": INTERNAL,
        "changes": INTERNAL,
        "reason": INTERNAL,
        "note": PERSONAL,
        "created_at": INTERNAL,
    }

    class Meta:
        indexes = (
            models.Index(
                fields=["target_type", "target_id", "created_at"], name="audit_target_idx"
            ),
        )

    def __str__(self) -> str:
        return f"{self.action} on {self.target_type} {self.target_id}"
