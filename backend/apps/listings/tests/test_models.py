"""Listings data model v1: the rules the database itself enforces, plus derived values."""

from decimal import Decimal

import pytest
from django.contrib.gis.geos import Point
from django.contrib.gis.measure import D
from django.core.exceptions import FieldError, ValidationError
from django.db import IntegrityError, connection, transaction

from apps.core.ids import PUBLIC_ID_ALPHABET
from apps.listings.models import (
    AvailabilityState,
    Home,
    Lister,
    ListerRole,
    Listing,
    ListingType,
    PublicationState,
    TenantType,
    UpfrontCost,
    WaterSource,
)
from apps.listings.tests.factories import make_home, make_lister, make_listing

pytestmark = pytest.mark.django_db


def stored_value(sql: str, pk: int):
    """Read one raw column value, bypassing Django (to see what is really in the database)."""
    with connection.cursor() as cursor:
        cursor.execute(sql, [pk])
        return cursor.fetchone()[0]


class TestLister:
    def test_phone_is_normalised_and_hashed(self):
        lister = make_lister(phone="098765 43210")
        lister.refresh_from_db()

        assert lister.phone == "+919876543210"
        assert lister.phone_hash == Lister.hash_for("+91 98765-43210")

    def test_phone_is_encrypted_in_the_database(self):
        lister = make_lister(phone="9876543210")

        stored = stored_value("SELECT phone FROM listings_lister WHERE id = %s", lister.pk)

        assert "9876543210" not in stored
        assert stored.startswith("gAAAAA")  # a Fernet token

    def test_same_number_in_another_format_is_a_duplicate(self):
        make_lister(phone="9876543210")

        with pytest.raises(IntegrityError), transaction.atomic():
            make_lister(phone="+91 98765 43210")

    def test_encrypted_phone_cannot_be_filtered_directly(self):
        with pytest.raises(FieldError):
            list(Lister.objects.filter(phone="+919876543210"))

    def test_lookup_by_phone_uses_the_hash(self):
        lister = make_lister(phone="9876543210")

        assert Lister.objects.get(phone_hash=Lister.hash_for("09876543210")) == lister

    def test_invalid_phone_is_rejected(self):
        with pytest.raises(ValidationError):
            make_lister(phone="12345")

    def test_str_masks_the_phone(self):
        lister = make_lister(phone="9876543210", display_name="Board owner")

        assert str(lister) == "Board owner (+91 ••••••3210)"


class TestHome:
    def test_address_is_encrypted_and_reads_back(self):
        home = make_home(address="Test address 1, Test Road")

        stored = stored_value("SELECT address FROM listings_home WHERE id = %s", home.pk)
        home.refresh_from_db()

        assert "Test Road" not in stored
        assert home.address == "Test address 1, Test Road"

    def test_blank_optional_encrypted_value_is_stored_as_null(self):
        home = make_home(address="")

        assert stored_value("SELECT address FROM listings_home WHERE id = %s", home.pk) is None
        assert Home.objects.filter(pk=home.pk, address__isnull=True).exists()

    def test_radius_search_on_the_exact_location(self):
        near = make_home(location=Point(77.6400, 12.9120, srid=4326))
        make_home(location=Point(77.7500, 12.9700, srid=4326))  # about 13 km away

        centre = Point(77.6390, 12.9115, srid=4326)
        found = Home.objects.filter(location__dwithin=(centre, D(m=1000)))

        assert list(found) == [near]

    def test_filter_by_water_and_parking(self):
        good = make_home(
            water_sources=[WaterSource.MUNICIPAL, WaterSource.BOREWELL], has_car_parking=True
        )
        make_home(water_sources=[WaterSource.TANKER], has_car_parking=True)
        make_home(water_sources=None, has_car_parking=None)

        found = Home.objects.filter(
            water_sources__contains=[WaterSource.MUNICIPAL], has_car_parking=True
        )

        assert list(found) == [good]

    def test_empty_water_list_is_rejected_use_null_for_unknown(self):
        with pytest.raises(IntegrityError), transaction.atomic():
            make_home(water_sources=[])


class TestListingRules:
    def test_a_draft_needs_almost_nothing(self):
        listing = make_listing(rent_amount=None, lister=None)

        assert listing.publication_state == PublicationState.DRAFT
        assert len(listing.public_id) == 10
        assert set(listing.public_id) <= set(PUBLIC_ID_ALPHABET)

    def test_submitted_rent_listing_is_valid(self):
        assert make_listing(publication_state=PublicationState.SUBMITTED).pk

    def test_lease_cum_rent_is_allowed(self):
        listing = make_listing(
            listing_type=ListingType.LEASE,
            lease_amount=500000,
            rent_amount=3000,
            publication_state=PublicationState.SUBMITTED,
        )
        assert listing.pk

    @pytest.mark.parametrize(
        "fields",
        [
            pytest.param(
                {"rent_amount": None, "publication_state": PublicationState.SUBMITTED},
                id="rent amount missing after draft",
            ),
            pytest.param(
                {"rent_amount": 0, "publication_state": PublicationState.SUBMITTED},
                id="rent amount zero after draft",
            ),
            pytest.param(
                {
                    "listing_type": ListingType.LEASE,
                    "rent_amount": None,
                    "publication_state": PublicationState.SUBMITTED,
                },
                id="lease amount missing after draft",
            ),
            pytest.param({"lease_amount": 500000}, id="rent listing with a lease amount"),
            pytest.param(
                {
                    "listing_type": ListingType.LEASE,
                    "rent_amount": None,
                    "lease_amount": 500000,
                    "deposit_amount": 10000,
                },
                id="lease with a separate deposit",
            ),
            pytest.param(
                {"lister": None, "publication_state": PublicationState.SUBMITTED},
                id="no lister after draft",
            ),
            pytest.param({"max_occupants": 25}, id="25 occupants"),
            pytest.param({"max_occupants": -1}, id="negative occupants"),
            pytest.param({"notice_period_months": 13}, id="13-month notice"),
            pytest.param({"lock_in_months": 40}, id="40-month lock-in"),
            pytest.param({"tenant_types": []}, id="empty tenant list"),
            pytest.param({"viewing_times": []}, id="empty visit times"),
            # Lifecycle rules (P3-I04, docs/lifecycle-v1.md §2)
            pytest.param(
                {"availability_state": AvailabilityState.AVAILABLE_FROM},
                id="available from without a date",
            ),
            pytest.param(
                {"availability_state": AvailabilityState.OCCUPIED_UNTIL},
                id="occupied until without a date",
            ),
            pytest.param(
                {"availability_state": AvailabilityState.RENTED}, id="rented but still open"
            ),
            pytest.param(
                {"publication_state": PublicationState.CLOSED_RENTED},
                id="closed as rented without rented availability",
            ),
            pytest.param(
                {"publication_state": PublicationState.PUBLISHED},
                id="published without a publish date",
            ),
        ],
    )
    def test_database_rejects_inconsistent_listings(self, fields):
        with pytest.raises(IntegrityError), transaction.atomic():
            make_listing(**fields)

    def test_zero_occupants_means_no_limit_and_is_allowed(self):
        # D-28: 0 = none, here "no rule on how many people" (F1-09 "No limit"); NULL = Ask owner.
        listing = make_listing(max_occupants=0, viewing_times=["evening", "weekends"])

        listing.refresh_from_db()
        assert (listing.max_occupants, listing.viewing_times) == (0, ["evening", "weekends"])

    def test_only_one_open_listing_per_home(self):
        home = make_home()
        make_listing(home=home)

        with pytest.raises(IntegrityError), transaction.atomic():
            make_listing(home=home)

    def test_a_home_can_be_listed_again_after_it_is_rented(self):
        home = make_home()
        # Since P3-I04 the DB requires "rented" availability together with closed_rented.
        make_listing(
            home=home,
            publication_state=PublicationState.CLOSED_RENTED,
            availability_state=AvailabilityState.RENTED,
        )

        assert make_listing(home=home).pk

    def test_public_ids_are_unique(self):
        ids = {make_listing().public_id for _ in range(20)}

        assert len(ids) == 20

    def test_filter_by_allowed_tenant_type(self):
        make_listing(tenant_types=[TenantType.FAMILY])
        anyone = make_listing(
            tenant_types=[TenantType.FAMILY, TenantType.BACHELOR_MEN, TenantType.BACHELOR_WOMEN]
        )
        make_listing(tenant_types=None)  # not known yet

        found = Listing.objects.filter(tenant_types__contains=[TenantType.BACHELOR_MEN])

        assert list(found) == [anyone]


class TestMoneyHelpers:
    def test_deposit_months(self):
        listing = Listing(listing_type=ListingType.RENT, rent_amount=15000, deposit_amount=100000)

        assert listing.deposit_months == Decimal("6.7")

    def test_deposit_months_is_unknown_without_both_amounts_or_for_a_lease(self):
        assert Listing(listing_type=ListingType.RENT, rent_amount=15000).deposit_months is None
        assert Listing(listing_type=ListingType.LEASE, lease_amount=500000).deposit_months is None

    def test_upfront_cost_for_rent(self):
        listing = Listing(
            listing_type=ListingType.RENT,
            rent_amount=15000,
            deposit_amount=100000,
            maintenance_amount=1000,
            other_charges_amount=0,
            painting_charge_amount=20000,  # paid on leaving, so not upfront
        )

        assert listing.upfront_cost() == UpfrontCost(known_total=116000, missing=())

    def test_upfront_cost_names_what_to_ask_the_owner(self):
        listing = Listing(
            listing_type=ListingType.RENT, rent_amount=15000, lister_role=ListerRole.BROKER
        )
        cost = listing.upfront_cost()

        assert cost.known_total == 15000
        assert not cost.is_complete
        assert cost.missing == (
            "deposit_amount",
            "maintenance_amount",
            "brokerage_amount",
            "other_charges_amount",
        )

    def test_upfront_cost_for_lease_cum_rent(self):
        listing = Listing(
            listing_type=ListingType.LEASE,
            lease_amount=500000,
            rent_amount=3000,
            other_charges_amount=0,
        )

        assert listing.upfront_cost() == UpfrontCost(known_total=503000, missing=())
