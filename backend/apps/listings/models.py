"""Listings data model v1 (P2-D05 → P3-I02). Field-by-field reference: docs/data-model-v1.md.

The physical unit is called `Home` (plan §13.5 sketch said "Property"): a field named
`property` would hide Python's built-in `property` decorator inside the Listing class.

House rules for every money field: whole rupees; NULL = "not known yet, show 'Ask owner'";
0 = "none". Choices marked provisional are finalised by P2-D03 (lifecycle) and P2-D04 (trust).
Never add religion, caste or community fields or filters (D-07).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import ClassVar

from django.conf import settings
from django.contrib.gis.db import models
from django.contrib.postgres.fields import ArrayField
from django.contrib.postgres.indexes import GistIndex
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db.models import Q
from django.utils import timezone

from apps.core.choices import Language
from apps.core.fields import ChoiceArrayField, EncryptedTextField
from apps.core.ids import new_public_id
from apps.core.models import PhoneHashMixin, TimeStampedModel
from apps.core.phone import mask_phone, validate_indian_phone
from apps.core.pii import INTERNAL, PERSONAL, PUBLIC, SENSITIVE, PrivacyClass
from apps.geo.masking import masked_point
from apps.geo.queries import PublicGeoQuerySet
from apps.listings.freshness import CONFIRMATION_VALID

# --- Choices --------------------------------------------------------------------------


class HomeType(models.TextChoices):
    HOUSE_PORTION = "house_portion", "Portion / floor of an independent house"
    INDEPENDENT_HOUSE = "independent_house", "Whole independent house"
    APARTMENT = "apartment", "Apartment / flat"
    VILLA = "villa", "Villa"
    PLOT = "plot", "Plot / land"
    OTHER = "other", "Other"


class Bhk(models.TextChoices):
    RK1 = "1rk", "1 RK"
    BHK1 = "1bhk", "1 BHK"
    BHK2 = "2bhk", "2 BHK"
    BHK3 = "3bhk", "3 BHK"
    BHK4_PLUS = "4bhk_plus", "4+ BHK"
    NONE = "none", "No rooms (a plot)"


class WaterSource(models.TextChoices):
    MUNICIPAL = "municipal", "Cauvery / BWSSB (municipal)"
    BOREWELL = "borewell", "Borewell"
    TANKER = "tanker", "Tanker"
    OTHER = "other", "Other"


class ListingType(models.TextChoices):
    RENT = "rent", "Rent"
    LEASE = "lease", "Lease (bhogya)"
    SALE = "sale", "Sale"  # D-68: flats, houses, villas and plots for sale


class ListerRole(models.TextChoices):
    OWNER = "owner", "Owner"
    BROKER = "broker", "Broker"
    CARETAKER = "caretaker", "Caretaker / family member"


class Source(models.TextChoices):
    TO_LET_BOARD = "to_let_board", "To-Let board (found by our team)"
    OWNER_SELF = "owner_self", "Owner listed directly"
    # A tenant moving out or a neighbour shared it; shown only after the owner's own yes
    # from the owner's own number (ADR-0011 D-61, D-62).
    SHARED = "shared", "Shared by a tenant or neighbour"
    BROKER = "broker", "Broker"
    REFERRAL = "referral", "Referral"
    OTHER = "other", "Other"
    # Drawn sample homes of demo mode (D-57): shown only while settings.DEMO_MODE is on.
    DEMO = "demo", "Demo home (sample)"


class Furnishing(models.TextChoices):
    UNFURNISHED = "unfurnished", "Unfurnished"
    SEMI = "semi", "Semi-furnished"
    FULL = "full", "Fully furnished"


class TenantType(models.TextChoices):
    """Who the owner accepts. Never religion, caste or community (D-07)."""

    FAMILY = "family", "Family"
    BACHELOR_MEN = "bachelor_men", "Bachelor men"
    BACHELOR_WOMEN = "bachelor_women", "Bachelor women"


class FoodPreference(models.TextChoices):
    """Display wording is provisional until P1-R01 / Q-14 (D-20)."""

    ANY = "any", "No food rule"
    VEGETARIAN_ONLY = "vegetarian_only", "Vegetarian only"


class VisitTime(models.TextChoices):
    """When people may come to see the home (F1-14; words: copy deck `visit.*`)."""

    MORNING = "morning", "Morning"
    EVENING = "evening", "Evening"
    WEEKENDS = "weekends", "Weekends"
    CALL_FIRST = "call_first", "Call first"


class KeysWith(models.TextChoices):
    OWNER = "owner", "Owner"
    CURRENT_TENANT = "current_tenant", "Current tenant"
    NEIGHBOUR = "neighbour", "Neighbour"
    CARETAKER = "caretaker", "Caretaker"
    OTHER = "other", "Other"


class PublicationState(models.TextChoices):
    """Who can see the listing. Final in docs/lifecycle-v1.md §2.1; changed only by
    apps/listings/lifecycle.py."""

    DRAFT = "draft", "Draft"
    SUBMITTED = "submitted", "Submitted"
    IN_REVIEW = "in_review", "In review"
    NEEDS_CORRECTION = "needs_correction", "Needs correction"
    REJECTED = "rejected", "Rejected"
    PUBLISHED = "published", "Published"
    PAUSED = "paused", "Paused"
    EXPIRED = "expired", "Expired"
    CLOSED_RENTED = "closed_rented", "Closed (rented)"
    REMOVED = "removed", "Removed"


# A home can have only one listing that is not in one of these states.
CLOSED_PUBLICATION_STATES = (
    PublicationState.REJECTED,
    PublicationState.CLOSED_RENTED,
    PublicationState.REMOVED,
)


class AvailabilityState(models.TextChoices):
    """Is the home free, as last reported. Final in docs/lifecycle-v1.md §2.2."""

    UNKNOWN = "unknown", "Unknown (not confirmed yet)"
    AVAILABLE_NOW = "available_now", "Available now"
    AVAILABLE_FROM = "available_from", "Available from a date"
    OCCUPIED_UNTIL = "occupied_until", "Occupied until a date"
    TEMPORARILY_UNAVAILABLE = "temporarily_unavailable", "Temporarily unavailable"
    RENTED = "rented", "Rented"
    VERIFICATION_REQUIRED = "verification_required", "Needs a fresh confirmation"


# The "available" states: the home can be rented now or from a known date.
AVAILABLE_STATES = (
    AvailabilityState.AVAILABLE_NOW,
    AvailabilityState.AVAILABLE_FROM,
    AvailabilityState.OCCUPIED_UNTIL,
)


class ConfirmationSource(models.TextChoices):
    OWNER_CALL = "owner_call", "Owner, on a phone call"
    OWNER_WHATSAPP = "owner_whatsapp", "Owner, on WhatsApp"
    OWNER_APP = "owner_app", "Owner, in the app or website"
    FIELD_VISIT = "field_visit", "Our team, on a visit"
    SEEKER_OUTCOME = "seeker_outcome", "A seeker who contacted the owner"
    OPS_CALL = "ops_call", "Our team, on a call"


SYSTEM_SOURCE = "system"
EVENT_SOURCE_CHOICES = [*ConfirmationSource.choices, (SYSTEM_SOURCE, "Automatic (timer)")]


class StateReason(models.TextChoices):
    """Why a listing is in its current state (docs/lifecycle-v1.md §10)."""

    # Needs correction
    MISSING_DETAILS = "missing_details", "Missing details"
    MEDIA_PROBLEM = "media_problem", "Photos or videos need redoing"
    PRICE_OR_TERMS = "price_or_terms", "Price or terms unclear"
    WORDING = "wording", "Wording must change (e.g. discriminatory text)"
    # Rejected
    NOT_AVAILABLE = "not_available", "Not available"
    OUT_OF_AREA = "out_of_area", "Outside the areas we cover"
    BAIT_OR_FAKE = "bait_or_fake", "Bait or fake listing"
    DISCRIMINATORY = "discriminatory", "Discriminatory listing"
    DUPLICATE = "duplicate", "Duplicate of another listing"
    LISTER_UNREACHABLE = "lister_unreachable", "Lister could not be reached"
    # Paused
    OWNER_REQUEST = "owner_request", "Paused by the owner"
    OPS_HOLD = "ops_hold", "Held by our team"
    REPORT_MONEY_ASKED = "report_money_asked", "Report: money asked before a visit"
    RENTED_OUTCOMES = "rented_outcomes", "Two seekers said it is already rented"
    # Expired
    NO_CONFIRMATION = "no_confirmation", "No confirmation for 21 days"
    # Removed
    OWNER_WITHDREW = "owner_withdrew", "The owner withdrew it"
    NOT_OWNER_CLAIM = "not_owner_claim", "Someone said: this is my home, not theirs"
    FRAUD = "fraud", "Fraud"
    POLICY_VIOLATION = "policy_violation", "Breaks the listing policy"
    OTHER = "other", "Other"


class AvailabilityEventKind(models.TextChoices):
    CONFIRMED = "confirmed", "Confirmed available"
    RENTED = "rented", "Said to be rented"
    TEMPORARILY_UNAVAILABLE = "temporarily_unavailable", "Paused by the owner"
    UNCONFIRMED = "unconfirmed", "No recent confirmation"


class VerificationLevel(models.TextChoices):
    """Highest evidence-ladder step reached (plan §9.5). Provisional until P2-D04."""

    NONE = "none", "None yet"
    OWNER_CALLBACK = "l1_owner_callback", "L1 — owner call-back done"
    DOCUMENT_CHECKED = "l2_document_checked", "L2 — ownership document checked"
    FIELD_VISIT = "l3_field_visit", "L3 — visited by our team"


# --- Models ---------------------------------------------------------------------------


class Locality(TimeStampedModel):
    """A named area such as "HSR Layout Sector 2". Boundaries come from OpenStreetMap through
    `manage.py load_localities` (apps/geo/data, ODbL; ADR-0005)."""

    name = models.CharField(max_length=80)
    slug = models.SlugField(max_length=80, unique=True)
    city = models.CharField(max_length=40, default="Bengaluru")
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    aliases = ArrayField(
        models.CharField(max_length=80),
        default=list,
        blank=True,
        help_text="Other names people search for, for example 'HSR'.",
    )
    boundary = models.MultiPolygonField(geography=True, null=True, blank=True)
    # Bengaluru's areas (D-68, `manage.py load_areas`, OpenStreetMap): most have a point and a
    # PIN code but no drawn boundary.
    name_kn = models.CharField(max_length=80, blank=True, help_text="The name in Kannada.")
    pincode = models.CharField(
        max_length=6, blank=True, db_index=True, help_text="The area's PIN code."
    )
    district = models.CharField(max_length=40, blank=True)
    state = models.CharField(max_length=60, blank=True, help_text="The state or union territory.")
    kind = models.CharField(
        max_length=20,
        blank=True,
        help_text="OpenStreetMap's kind of place: suburb, neighbourhood, quarter, town, village.",
    )
    point = models.PointField(
        geography=True,
        null=True,
        blank=True,
        help_text="A public point in the area: 'near this area' searches measure from here.",
    )
    # Every name, Kannada name, other name, the slug's words and the PIN code, lower case, each
    # with a space before it: the place box finds " kora" in the database (D-69, all of India).
    search_text = models.TextField(blank=True, editable=False)
    is_active = models.BooleanField(default=True)

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "created_at": INTERNAL,
        "updated_at": INTERNAL,
        "name": PUBLIC,
        "slug": PUBLIC,
        "city": PUBLIC,
        "parent": PUBLIC,
        "aliases": PUBLIC,
        "boundary": PUBLIC,
        "name_kn": PUBLIC,
        "pincode": PUBLIC,
        "district": PUBLIC,
        "state": PUBLIC,
        "kind": PUBLIC,
        "point": PUBLIC,
        "search_text": PUBLIC,
        "is_active": INTERNAL,
    }

    def save(self, *args, **kwargs) -> None:
        from apps.geo.geocoding import search_text_of  # it imports this module

        self.search_text = search_text_of(self)
        fields = kwargs.get("update_fields")
        if fields is not None:
            kwargs["update_fields"] = {*fields, "search_text"}
        super().save(*args, **kwargs)

    def label(self, lang: str = "en") -> str:
        """The name people read: the Kannada one on a Kannada page when we have it."""
        return self.name_kn if lang == "kn" and self.name_kn else self.name

    def centre(self):
        """The point "near this area" measures from: the stored point, else a point inside the
        drawn boundary, else None."""
        if self.point is not None:
            return self.point
        return self.boundary.point_on_surface if self.boundary is not None else None

    class Meta:
        ordering = ("name",)
        verbose_name_plural = "localities"

    def __str__(self) -> str:
        return self.name


class Home(TimeStampedModel):
    """The physical home (a house portion, a flat...). It can be listed again over the years."""

    locality = models.ForeignKey(Locality, on_delete=models.PROTECT, related_name="homes")
    home_type = models.CharField(max_length=20, choices=HomeType.choices)
    bhk = models.CharField(max_length=10, choices=Bhk.choices)
    floor_number = models.SmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(-2), MaxValueValidator(60)],
        help_text="0 = ground floor, -1 = basement.",
    )
    total_floors = models.PositiveSmallIntegerField(null=True, blank=True)
    area_sqft = models.PositiveIntegerField(null=True, blank=True)
    bathrooms = models.PositiveSmallIntegerField(null=True, blank=True)
    building_name = models.CharField(
        max_length=120, blank=True, help_text="Staff only in v1: a name can pinpoint the home."
    )
    pincode = models.CharField(
        max_length=6,
        blank=True,
        db_index=True,
        help_text="The home's PIN code, as the poster typed it (D-69); else its area's.",
    )
    address = EncryptedTextField(
        null=True,
        blank=True,
        plaintext_max_length=300,
        help_text="Exact address. Encrypted. Shown to a seeker only after a visit is accepted.",
    )
    location = models.PointField(
        geography=True,
        null=True,
        blank=True,
        help_text="Exact map pin. Never public (ADR-0002 exception: needed for radius search).",
    )
    # Computed by PostgreSQL from `location`, never written by code (apps/geo/masking.py).
    public_point = models.GeneratedField(
        expression=masked_point("location"),
        output_field=models.PointField(geography=True, srid=4326),
        db_persist=True,
        help_text="Approximate point shown publicly: the centre of the ~500 m grid cell that "
        "holds the map pin. Computed by the database (ADR-0005).",
    )
    water_sources = ChoiceArrayField(
        models.CharField(max_length=20, choices=WaterSource.choices),
        null=True,
        blank=True,
        help_text="Leave empty if not known yet (shown as 'Ask owner').",
    )
    water_24x7 = models.BooleanField(null=True, blank=True)
    water_note = models.CharField(max_length=160, blank=True)
    has_bike_parking = models.BooleanField(null=True, blank=True)
    has_car_parking = models.BooleanField(null=True, blank=True)

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "created_at": INTERNAL,
        "updated_at": INTERNAL,
        "locality": PUBLIC,
        "home_type": PUBLIC,
        "bhk": PUBLIC,
        "floor_number": PUBLIC,
        "total_floors": PUBLIC,
        "area_sqft": PUBLIC,
        "bathrooms": PUBLIC,
        "building_name": INTERNAL,
        "pincode": PUBLIC,
        "address": SENSITIVE,
        "location": SENSITIVE,
        "public_point": PUBLIC,
        "water_sources": PUBLIC,
        "water_24x7": PUBLIC,
        "water_note": PUBLIC,
        "has_bike_parking": PUBLIC,
        "has_car_parking": PUBLIC,
    }

    class Meta:
        # Who may see the exact address and pin: the roles in apps/ops/roles.py (P3-I07).
        permissions = (
            ("view_home_address", "Can see exact addresses"),
            ("view_home_location", "Can see exact map pins"),
        )
        # `location` keeps its automatic GiST index; a generated column needs an explicit one.
        indexes = (GistIndex(fields=["public_point"], name="home_public_point_gist"),)
        constraints = (
            models.CheckConstraint(
                condition=Q(water_sources__isnull=True) | Q(water_sources__len__gte=1),
                name="home_water_sources_not_empty",
            ),
        )

    def __str__(self) -> str:
        return f"{self.get_bhk_display()} {self.get_home_type_display()} in {self.locality}"

    def clean(self) -> None:
        """Staff forms: the map pin must lie in the chosen locality (the public sees the
        locality, so a wrong one misleads seekers)."""
        super().clean()
        from apps.geo.localities import pin_problem  # here, not at the top: it imports this module

        problem = pin_problem(self)
        if problem:
            raise ValidationError({"location": problem})


class Lister(PhoneHashMixin, TimeStampedModel):
    """The person a seeker talks to: owner, broker or caretaker.

    The field team creates listers from To-Let boards (D-19). One row per phone number
    (`phone_hash` is unique), so the same owner is never duplicated. A lister may later
    claim the record with their own account (`user`).
    """

    display_name = models.CharField(max_length=80, blank=True)
    phone = EncryptedTextField(
        plaintext_max_length=20,
        validators=[validate_indian_phone],
        help_text="Saved as +91XXXXXXXXXX. Encrypted. Revealed only with consent (D-19, D-26).",
    )
    phone_hash = models.CharField(max_length=64, unique=True, editable=False)
    preferred_language = models.CharField(
        max_length=2, choices=Language.choices, default=Language.ENGLISH
    )
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="lister_profile",
    )
    staff_notes = models.TextField(
        blank=True, help_text="Staff only, for example 'prefers calls after 6 pm'."
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "created_at": INTERNAL,
        "updated_at": INTERNAL,
        "display_name": PERSONAL,
        "phone": SENSITIVE,
        "phone_hash": PERSONAL,
        "preferred_language": PERSONAL,
        "user": PERSONAL,
        "staff_notes": PERSONAL,
        "created_by": INTERNAL,
    }

    class Meta:
        permissions = (("view_lister_phone", "Can see owners' full phone numbers"),)

    def __str__(self) -> str:
        return f"{self.display_name or 'Lister'} ({mask_phone(self.phone)})"

    def has_active_consent(self, purpose: str) -> bool:
        """True if this lister currently agrees to `purpose` (see apps.privacy)."""
        return self.consents.active().filter(purpose=purpose).exists()


@dataclass(frozen=True)
class UpfrontCost:
    """Money needed to move in, from the parts we know. `missing` = parts to ask the owner."""

    known_total: int
    missing: tuple[str, ...]

    @property
    def is_complete(self) -> bool:
        return not self.missing


class ListingQuerySet(PublicGeoQuerySet):
    """`near`, `inside`, `in_locality` and `nearest_first` (apps/geo/queries.py) use only the
    home's masked public point, never the exact pin."""

    public_point_path = "home__public_point"
    locality_path = "home__locality"

    def confirmed_available(self, now: datetime | None = None) -> ListingQuerySet:
        """What search shows (docs/lifecycle-v1.md §5): published, available, and confirmed
        within CONFIRMATION_VALID. The age check is in the query itself, so a late timer job
        never shows a stale home. VAL adds media quality (P3-I05) and reports (P4-I08)."""
        now = now or timezone.now()
        return self.filter(
            publication_state=PublicationState.PUBLISHED,
            availability_state__in=AVAILABLE_STATES,
            last_confirmed_at__gt=now - CONFIRMATION_VALID,
        )

    def for_seekers(self, now: datetime | None = None) -> ListingQuerySet:
        """What a seeker may open: `confirmed_available()`, minus a broker's home whose fee we
        don't know (D-47: who lists and the fee are on every card and page; 0 = no fee is a
        known fee), and the drawn demo homes unless demo mode is on (D-57). The home's page
        (P4-I01) and search (P4-I02) both start here."""
        shown = self.confirmed_available(now).exclude(
            lister_role=ListerRole.BROKER, brokerage_amount__isnull=True
        )
        return shown if settings.DEMO_MODE else shown.exclude(source=Source.DEMO)


class Listing(TimeStampedModel):
    """One offer to rent or lease a home, with its costs, rules and freshness.

    The state fields change only through apps/listings/lifecycle.py, which also writes the
    history (AvailabilityEvent, AuditLog). Spec: docs/lifecycle-v1.md.
    """

    public_id = models.CharField(max_length=12, unique=True, default=new_public_id, editable=False)
    home = models.ForeignKey(Home, on_delete=models.PROTECT, related_name="listings")
    lister = models.ForeignKey(
        Lister, null=True, blank=True, on_delete=models.PROTECT, related_name="listings"
    )
    lister_role = models.CharField(
        max_length=10, choices=ListerRole.choices, default=ListerRole.OWNER
    )
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.TO_LET_BOARD)
    board_spotted_on = models.DateField(
        null=True, blank=True, help_text="When our team saw the To-Let board."
    )
    listing_type = models.CharField(
        max_length=5, choices=ListingType.choices, default=ListingType.RENT
    )

    # Money: whole rupees. NULL = not known yet ("Ask owner"); 0 = none.
    rent_amount = models.PositiveIntegerField(
        null=True, blank=True, help_text="Monthly rent. For a lease, only for lease-cum-rent."
    )
    lease_amount = models.PositiveIntegerField(
        null=True, blank=True, help_text="Lump sum for a lease (bhogya), refundable at the end."
    )
    sale_amount = models.PositiveIntegerField(
        null=True, blank=True, help_text="The price of a home for sale, in rupees (D-68)."
    )
    lease_term_months = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(120)]
    )
    deposit_amount = models.PositiveIntegerField(null=True, blank=True)
    maintenance_amount = models.PositiveIntegerField(
        null=True, blank=True, help_text="Per month. 0 = included / none."
    )
    brokerage_amount = models.PositiveIntegerField(
        null=True, blank=True, help_text="One-time broker fee. Only when the lister is a broker."
    )
    painting_charge_amount = models.PositiveIntegerField(
        null=True, blank=True, help_text="Deducted from the deposit when the tenant leaves."
    )
    other_charges_amount = models.PositiveIntegerField(
        null=True, blank=True, help_text="Other one-time charges before moving in."
    )
    other_charges_note = models.CharField(max_length=200, blank=True)
    notice_period_months = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MaxValueValidator(12)]
    )
    lock_in_months = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MaxValueValidator(36)]
    )

    # The home and its rules. Empty/NULL = not known yet ("Ask owner").
    furnishing = models.CharField(max_length=12, choices=Furnishing.choices, blank=True)
    tenant_types = ChoiceArrayField(
        models.CharField(max_length=20, choices=TenantType.choices),
        null=True,
        blank=True,
        help_text="Who the owner accepts. Leave empty if not known yet.",
    )
    food_preference = models.CharField(max_length=20, choices=FoodPreference.choices, blank=True)
    pets_allowed = models.BooleanField(null=True, blank=True)
    max_occupants = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MaxValueValidator(20)],
        help_text="Most people allowed. 0 = no limit (D-28: 0 = none, here no rule); "
        "empty = not known yet ('Ask owner').",
    )
    rules_note = models.CharField(
        max_length=300, blank=True, help_text="Moderated. No religion, caste or community (D-07)."
    )

    # Availability and how to view (D-20).
    available_from = models.DateField(null=True, blank=True)
    occupied_until = models.DateField(null=True, blank=True)
    viewing_keys_with = models.CharField(max_length=20, choices=KeysWith.choices, blank=True)
    viewing_hours_note = models.CharField(
        max_length=120, blank=True, help_text="For example 'Evenings after 6, weekends'."
    )
    viewing_times = ChoiceArrayField(
        models.CharField(max_length=12, choices=VisitTime.choices),
        null=True,
        blank=True,
        help_text="Best times to visit, as tapped on the call (F1-14). Empty = not known yet.",
    )
    description = models.TextField(blank=True)
    field_note = models.CharField(
        max_length=500,
        blank=True,
        help_text="Our teammate's note from the call or the visit, for the reviewer only. "
        "Never shown to the public; a reviewer turns facts into the fields above.",
    )

    # Lifecycle (docs/lifecycle-v1.md) and trust (provisional: P2-D04).
    publication_state = models.CharField(
        max_length=20, choices=PublicationState.choices, default=PublicationState.DRAFT
    )
    availability_state = models.CharField(
        max_length=30, choices=AvailabilityState.choices, default=AvailabilityState.UNKNOWN
    )
    state_reason = models.CharField(
        max_length=30,
        choices=StateReason.choices,
        blank=True,
        help_text="Why the listing is in its current state (for example who paused it).",
    )
    state_changed_at = models.DateTimeField(
        null=True, blank=True, help_text="When the publication state last changed."
    )
    last_confirmed_at = models.DateTimeField(null=True, blank=True)
    last_confirmed_source = models.CharField(
        max_length=20, choices=ConfirmationSource.choices, blank=True
    )
    verification_level = models.CharField(
        max_length=30, choices=VerificationLevel.choices, default=VerificationLevel.NONE
    )
    published_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="The team member who captured the listing.",
    )
    # The phone app's own id for a draft (ADR-0007): the same answers sent twice change nothing.
    client_ref = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    # Premium (D-68): until then the home is shown first, with a "Featured" tag. Set by staff.
    featured_until = models.DateTimeField(
        null=True, blank=True, help_text="Premium: shown first, marked Featured, until then."
    )

    objects = ListingQuerySet.as_manager()

    def is_featured(self, now=None) -> bool:
        return self.featured_until is not None and self.featured_until > (now or timezone.now())

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "created_at": INTERNAL,
        "updated_at": INTERNAL,
        "public_id": PUBLIC,
        "home": INTERNAL,
        "lister": INTERNAL,
        "lister_role": PUBLIC,
        "source": PUBLIC,
        "board_spotted_on": INTERNAL,
        "listing_type": PUBLIC,
        "rent_amount": PUBLIC,
        "lease_amount": PUBLIC,
        "sale_amount": PUBLIC,
        "lease_term_months": PUBLIC,
        "deposit_amount": PUBLIC,
        "maintenance_amount": PUBLIC,
        "brokerage_amount": PUBLIC,
        "painting_charge_amount": PUBLIC,
        "other_charges_amount": PUBLIC,
        "other_charges_note": PUBLIC,
        "notice_period_months": PUBLIC,
        "lock_in_months": PUBLIC,
        "furnishing": PUBLIC,
        "tenant_types": PUBLIC,
        "food_preference": PUBLIC,
        "pets_allowed": PUBLIC,
        "max_occupants": PUBLIC,
        "rules_note": PUBLIC,
        "available_from": PUBLIC,
        "occupied_until": PUBLIC,
        "viewing_keys_with": PUBLIC,
        "viewing_hours_note": PUBLIC,
        "viewing_times": PUBLIC,
        "description": PUBLIC,
        # Free text by our team: it may name people ("the owner's son shows it"), so staff only.
        "field_note": PERSONAL,
        "publication_state": INTERNAL,
        "availability_state": PUBLIC,
        "state_reason": INTERNAL,
        "state_changed_at": INTERNAL,
        "last_confirmed_at": PUBLIC,
        "last_confirmed_source": PUBLIC,
        "verification_level": PUBLIC,
        "published_at": PUBLIC,
        "created_by": INTERNAL,
        "client_ref": INTERNAL,
        "featured_until": PUBLIC,
    }

    class Meta:
        # What each staff role may do (apps/ops/roles.py; checked in lifecycle.py, P3-I07).
        permissions = (
            ("submit_listing", "Can send listings to review"),
            ("review_listing", "Can review listings (start, approve, correct, reject)"),
            (
                "update_availability",
                "Can record availability and the owner's wishes (confirm, rented, pause, withdraw)",
            ),
            ("hold_listing", "Can put published listings on hold and resume them"),
            ("remove_listing", "Can remove listings (fraud, duplicate, policy)"),
        )
        indexes = (
            models.Index(
                fields=["publication_state", "availability_state"], name="listing_state_idx"
            ),
            models.Index(fields=["listing_type", "rent_amount"], name="listing_rent_idx"),
            models.Index(fields=["listing_type", "lease_amount"], name="listing_lease_idx"),
            models.Index(fields=["listing_type", "sale_amount"], name="listing_sale_idx"),
        )
        constraints = (
            # Careful with NULL: in SQL "NULL > 0" is unknown, which a CHECK lets through,
            # so "required" rules also say IS NOT NULL explicitly.
            models.CheckConstraint(
                condition=~Q(listing_type=ListingType.RENT) | Q(lease_amount__isnull=True),
                name="listing_rent_has_no_lease_amount",
            ),
            models.CheckConstraint(
                condition=~Q(listing_type=ListingType.LEASE) | Q(deposit_amount__isnull=True),
                name="listing_lease_has_no_separate_deposit",
            ),
            models.CheckConstraint(
                condition=Q(publication_state=PublicationState.DRAFT)
                | ~Q(listing_type=ListingType.RENT)
                | Q(rent_amount__isnull=False, rent_amount__gt=0),
                name="listing_rent_amount_required_after_draft",
            ),
            models.CheckConstraint(
                condition=Q(publication_state=PublicationState.DRAFT)
                | ~Q(listing_type=ListingType.LEASE)
                | Q(lease_amount__isnull=False, lease_amount__gt=0),
                name="listing_lease_amount_required_after_draft",
            ),
            models.CheckConstraint(
                condition=Q(publication_state=PublicationState.DRAFT)
                | ~Q(listing_type=ListingType.SALE)
                | Q(sale_amount__isnull=False, sale_amount__gt=0),
                name="listing_sale_amount_required_after_draft",
            ),
            # A home for sale has a price, not rent terms (D-68).
            models.CheckConstraint(
                condition=~Q(listing_type=ListingType.SALE)
                | Q(deposit_amount__isnull=True, lease_amount__isnull=True),
                name="listing_sale_has_no_rent_terms",
            ),
            models.CheckConstraint(
                condition=Q(publication_state=PublicationState.DRAFT) | Q(lister__isnull=False),
                name="listing_lister_required_after_draft",
            ),
            models.CheckConstraint(
                condition=Q(max_occupants__isnull=True)
                | Q(max_occupants__gte=0, max_occupants__lte=20),
                name="listing_max_occupants_0_to_20",
            ),
            models.CheckConstraint(
                condition=Q(notice_period_months__isnull=True) | Q(notice_period_months__lte=12),
                name="listing_notice_at_most_12_months",
            ),
            models.CheckConstraint(
                condition=Q(lock_in_months__isnull=True) | Q(lock_in_months__lte=36),
                name="listing_lock_in_at_most_36_months",
            ),
            models.CheckConstraint(
                condition=Q(tenant_types__isnull=True) | Q(tenant_types__len__gte=1),
                name="listing_tenant_types_not_empty",
            ),
            models.CheckConstraint(
                condition=Q(viewing_times__isnull=True) | Q(viewing_times__len__gte=1),
                name="listing_viewing_times_not_empty",
            ),
            models.UniqueConstraint(
                fields=["home"],
                condition=~Q(publication_state__in=CLOSED_PUBLICATION_STATES),
                name="listing_one_open_per_home",
            ),
            # Lifecycle rules (docs/lifecycle-v1.md §2).
            models.CheckConstraint(
                condition=~Q(availability_state=AvailabilityState.AVAILABLE_FROM)
                | Q(available_from__isnull=False),
                name="listing_available_from_has_date",
            ),
            models.CheckConstraint(
                condition=~Q(availability_state=AvailabilityState.OCCUPIED_UNTIL)
                | Q(occupied_until__isnull=False),
                name="listing_occupied_until_has_date",
            ),
            models.CheckConstraint(
                condition=Q(
                    availability_state=AvailabilityState.RENTED,
                    publication_state=PublicationState.CLOSED_RENTED,
                )
                | (
                    ~Q(availability_state=AvailabilityState.RENTED)
                    & ~Q(publication_state=PublicationState.CLOSED_RENTED)
                ),
                name="listing_rented_means_closed",
            ),
            models.CheckConstraint(
                condition=~Q(publication_state=PublicationState.PUBLISHED)
                | Q(published_at__isnull=False),
                name="listing_published_has_date",
            ),
        )

    def __str__(self) -> str:
        return f"{self.public_id} · {self.get_listing_type_display()}"

    @property
    def deposit_months(self) -> Decimal | None:
        """Deposit in months of rent, for the "max deposit months" filter (rent only)."""
        if self.listing_type != ListingType.RENT or not self.rent_amount:
            return None
        if self.deposit_amount is None:
            return None
        return (Decimal(self.deposit_amount) / Decimal(self.rent_amount)).quantize(Decimal("0.1"))

    def upfront_cost(self) -> UpfrontCost:
        """Move-in cost card: what a tenant pays before moving in (painting is paid on leaving)."""
        parts: dict[str, int | None] = {}
        if self.listing_type == ListingType.RENT:
            parts["rent_amount"] = self.rent_amount
            parts["deposit_amount"] = self.deposit_amount
            parts["maintenance_amount"] = self.maintenance_amount
        elif self.listing_type == ListingType.SALE:
            parts["sale_amount"] = self.sale_amount
        else:
            parts["lease_amount"] = self.lease_amount
            if self.rent_amount is not None:  # lease-cum-rent
                parts["rent_amount"] = self.rent_amount
        if self.lister_role == ListerRole.BROKER:
            parts["brokerage_amount"] = self.brokerage_amount
        parts["other_charges_amount"] = self.other_charges_amount
        known_total = sum(value for value in parts.values() if value is not None)
        missing = tuple(name for name, value in parts.items() if value is None)
        return UpfrontCost(known_total=known_total, missing=missing)


class AvailabilityEvent(models.Model):
    """One piece of availability evidence for a listing (docs/lifecycle-v1.md §9).

    Append-only: a database trigger refuses UPDATE and DELETE (migration listings/0002).
    Written only by apps/listings/lifecycle.py. Feeds "last confirmed", the
    historical-availability view and the freshness metrics (plan §18.2).
    """

    listing = models.ForeignKey(
        Listing,
        on_delete=models.PROTECT,
        related_name="availability_events",
        # Covered by avail_event_listing_idx (listing, occurred_at): no second index.
        db_index=False,
    )
    kind = models.CharField(max_length=30, choices=AvailabilityEventKind.choices)
    source = models.CharField(max_length=20, choices=EVENT_SOURCE_CHOICES)
    availability_state = models.CharField(
        max_length=30,
        choices=AvailabilityState.choices,
        help_text="The listing's availability after this event.",
    )
    available_from = models.DateField(null=True, blank=True)
    occupied_until = models.DateField(null=True, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="Who reported it. Empty = the system, or the owner on WhatsApp.",
    )
    occurred_at = models.DateTimeField(default=timezone.now)
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "listing": INTERNAL,
        "kind": PUBLIC,
        "source": PUBLIC,
        "availability_state": PUBLIC,
        "available_from": PUBLIC,
        "occupied_until": PUBLIC,
        "actor": PERSONAL,
        "occurred_at": PUBLIC,
        "note": PERSONAL,
        "created_at": INTERNAL,
    }

    class Meta:
        indexes = (models.Index(fields=["listing", "occurred_at"], name="avail_event_listing_idx"),)

    def __str__(self) -> str:
        return f"{self.get_kind_display()} ({self.get_source_display()})"


class ListingViewDay(models.Model):
    """How many people opened a home's page (or watched it on Watch) on one day (D-68): the eye
    on the home and on the owner's page. A count only: no person, no address, no cookie id.
    The same visitor counts once a day (a cookie of their own browser keeps the homes seen)."""

    listing = models.ForeignKey(Listing, on_delete=models.CASCADE, related_name="view_days")
    day = models.DateField(help_text="The day in India.")
    views = models.PositiveIntegerField(default=0)

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "listing": INTERNAL,
        "day": INTERNAL,
        "views": PUBLIC,
    }

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("listing", "day"), name="listing_view_day_once"),
        )

    def __str__(self) -> str:
        return f"{self.views} views of {self.listing_id} on {self.day}"
