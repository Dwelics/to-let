"""The ops console opens for every project model (P3-I02 acceptance: "admin lists work")."""

import pytest
from django.contrib import admin
from django.urls import reverse

from apps.accounts.models import LoginLock
from apps.core.models import AuditLog
from apps.inbox.models import HomeToConfirm, OwnerLead, Report
from apps.listings import lifecycle
from apps.listings.models import AvailabilityState, ConfirmationSource, Lister
from apps.listings.tests.factories import make_lister, make_listing
from apps.media.tests.factories import make_media
from apps.ops.models import PilotNumbers, ReviewQueueListing, VerificationRecord
from apps.outbox.models import OutboxMessage
from apps.posting.models import Contributor, Post
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord
from apps.seeker.models import ContactReveal, SavedSearch

PROJECT_MODELS = [
    model for model in admin.site._registry if model._meta.app_config.name.startswith("apps.")
]

pytestmark = pytest.mark.django_db


@pytest.fixture
def listing():
    listing = make_listing(rent_amount=15000, deposit_amount=100000)
    ConsentRecord.objects.create(
        lister=listing.lister,
        purpose=ConsentPurpose.CONTACT_CALL,
        method=ConsentMethod.VERBAL_PHONE,
        notice_version="owner-call-v1",
    )
    return listing


def admin_url(model, view: str, *args) -> str:
    return reverse(f"admin:{model._meta.app_label}_{model._meta.model_name}_{view}", args=args)


@pytest.mark.parametrize("model", PROJECT_MODELS, ids=lambda model: model._meta.label)
def test_list_and_add_pages_open(admin_client, listing, model):
    assert admin_client.get(admin_url(model, "changelist")).status_code == 200
    # The review queue and the append-only lists have no add page (P3-I07).
    read_only = (
        AuditLog,
        ReviewQueueListing,
        VerificationRecord,
        OutboxMessage,
        LoginLock,
        SavedSearch,
        ContactReveal,
        # Reports and owners' requests come only from the website (P4-I08, P4-I15).
        Report,
        OwnerLead,
        HomeToConfirm,
        PilotNumbers,
        # Homes and their posters come only from the website (ADR-0011).
        Post,
        Contributor,
    )
    expected = 403 if model in read_only else 200
    assert admin_client.get(admin_url(model, "add")).status_code == expected


def test_listing_edit_page_opens(admin_client, listing):
    response = admin_client.get(admin_url(type(listing), "change", listing.pk))

    assert response.status_code == 200


def test_listing_page_shows_history_and_keeps_states_read_only(admin_client, admin_user, listing):
    lifecycle.confirm_availability(
        listing,
        by=admin_user,
        source=ConfirmationSource.OWNER_CALL,
        state=AvailabilityState.AVAILABLE_NOW,
    )

    content = admin_client.get(admin_url(type(listing), "change", listing.pk)).content.decode()

    assert "listing.confirm_availability" in content  # the audit log
    assert "Confirmed available" in content  # the availability history
    assert 'name="publication_state"' not in content  # states change only through lifecycle
    assert 'name="availability_state"' not in content


def test_listing_page_shows_media_but_never_the_gps_point(admin_client, listing):
    media = make_media(listing, capture_gps="12.911600,77.638700", blur_score=20.0)

    content = admin_client.get(admin_url(type(listing), "change", listing.pk)).content.decode()

    assert "public/media/" in content  # the thumbnail link
    # Originals open only through the console's logged link, never a direct storage link.
    assert f"/media/{media.public_id}/original/" in content
    assert "private/originals/" not in content
    assert "blurry" in content
    assert "no pin yet" in content
    assert "12.9116" not in content
    assert "77.6387" not in content


def test_lists_never_show_full_phone_numbers(admin_client, listing):
    content = admin_client.get(admin_url(type(listing.lister), "changelist")).content.decode()

    assert listing.lister.phone not in content
    assert listing.lister.phone[-10:] not in content
    assert "••••••" in content


def test_staff_can_find_a_lister_by_phone_in_any_format(admin_client):
    make_lister(phone="9876543210", display_name="Board owner")
    make_lister(display_name="Someone else")

    response = admin_client.get(admin_url(Lister, "changelist"), {"q": "098765 43210"})
    content = response.content.decode()

    assert "Board owner" in content
    assert "Someone else" not in content


def test_consent_records_cannot_be_deleted_in_the_admin(admin_client, listing):
    consent = listing.lister.consents.get()

    response = admin_client.get(admin_url(ConsentRecord, "delete", consent.pk))

    assert response.status_code == 403
