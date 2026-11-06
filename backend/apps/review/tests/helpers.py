"""Test helpers for the review screen (P3-I11). TEST DATA ONLY."""

from __future__ import annotations

from rest_framework.test import APIClient

from apps.listings import lifecycle
from apps.listings.models import Bhk, Listing, PublicationState
from apps.listings.tests.factories import HSR_POINT, make_home, make_listing_in


def client_for(user) -> APIClient:
    client = APIClient()
    client.force_login(user)
    return client


def sent_home(area, by, *, point=HSR_POINT, bhk=Bhk.BHK2, **fields) -> Listing:
    """A complete home our teammate `by` captured and sent to review, as the team app does
    (lifecycle.submit writes the 'sent' audit row the queue orders by)."""
    home = make_home(locality=area, location=point, bhk=bhk)
    listing = make_listing_in(PublicationState.DRAFT, home=home, created_by=by, **fields)
    lifecycle.submit(listing, by=by)
    return listing


def home_url(listing: Listing, action: str = "") -> str:
    return f"/api/v1/review/homes/{listing.public_id}" + (f"/{action}" if action else "")
