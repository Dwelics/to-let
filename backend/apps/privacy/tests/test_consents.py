"""Consent records: per-channel owner consent (D-19, D-26), kept as proof when withdrawn."""

from datetime import timedelta

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.listings.tests.factories import make_listing
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord

pytestmark = pytest.mark.django_db

CALL = ConsentPurpose.CONTACT_CALL


def record(**fields) -> ConsentRecord:
    values = {"method": ConsentMethod.VERBAL_PHONE, "notice_version": "owner-call-v1"}
    values.update(fields)
    return ConsentRecord.objects.create(**values)


def test_lister_consent_is_per_channel_and_active_until_withdrawn():
    lister = make_listing().lister
    consent = record(lister=lister, purpose=CALL)

    assert lister.has_active_consent(CALL)
    assert not lister.has_active_consent(ConsentPurpose.CONTACT_WHATSAPP)

    consent.withdraw()

    assert not lister.has_active_consent(CALL)
    assert ConsentRecord.objects.filter(pk=consent.pk).exists()  # kept as proof


def test_media_consent_for_one_listing():
    listing = make_listing()
    record(lister=listing.lister, listing=listing, purpose=ConsentPurpose.MEDIA_CAPTURE)

    assert listing.consents.active().filter(purpose=ConsentPurpose.MEDIA_CAPTURE).count() == 1


def test_owner_agrees_to_the_weekly_whatsapp_check():
    # WhatsApp needs the owner's opt-in before our weekly "still free?" message (D-37).
    lister = make_listing().lister
    record(lister=lister, purpose=ConsentPurpose.OWNER_UPDATES)

    assert lister.has_active_consent(ConsentPurpose.OWNER_UPDATES)
    assert not lister.has_active_consent(ConsentPurpose.CONTACT_WHATSAPP)


def test_user_accepts_the_privacy_notice(django_user_model):
    user = django_user_model.objects.create_user(username="seeker", password="x" * 12)
    record(user=user, purpose=ConsentPurpose.PRIVACY_NOTICE, method=ConsentMethod.IN_APP)

    assert user.consents.active().count() == 1


INVALID_CONSENTS = {
    "no subject": lambda user, lister, listing: {"purpose": CALL},
    "two subjects": lambda user, lister, listing: {
        "user": user,
        "lister": lister,
        "purpose": ConsentPurpose.PRIVACY_NOTICE,
    },
    "call consent from a user": lambda user, lister, listing: {"user": user, "purpose": CALL},
    "weekly-check consent from a user": lambda user, lister, listing: {
        "user": user,
        "purpose": ConsentPurpose.OWNER_UPDATES,
    },
    "media consent without a listing": lambda user, lister, listing: {
        "lister": lister,
        "purpose": ConsentPurpose.MEDIA_CAPTURE,
    },
    "withdrawn before granted": lambda user, lister, listing: {
        "lister": lister,
        "purpose": CALL,
        "granted_at": timezone.now(),
        "withdrawn_at": timezone.now() - timedelta(days=1),
    },
}


@pytest.mark.parametrize("case", INVALID_CONSENTS)
def test_database_rejects_invalid_consents(case, django_user_model):
    user = django_user_model.objects.create_user(username="someone", password="x" * 12)
    listing = make_listing()

    with pytest.raises(IntegrityError), transaction.atomic():
        record(**INVALID_CONSENTS[case](user, listing.lister, listing))
