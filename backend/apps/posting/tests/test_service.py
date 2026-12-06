"""Post a home (ADR-0011): who may post, the owner's own yes, strikes and rewards, the automatic
checks and the timer. TEST DATA ONLY."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts import deletion
from apps.core.models import AuditLog
from apps.listings import lifecycle
from apps.listings.models import (
    AvailabilityState,
    Bhk,
    ConfirmationSource,
    Lister,
    Listing,
    ListingType,
    PublicationState,
    Source,
    StateReason,
)
from apps.listings.tests.factories import HSR_POINT, make_home, make_listing_in
from apps.media.models import MediaKind, MediaStatus
from apps.media.tests.factories import make_media
from apps.ops.roles import OPS_ADMIN, REVIEWER
from apps.ops.tests.factories import make_staff
from apps.outbox import messages
from apps.outbox.models import MessageStatus, OutboxMessage
from apps.outbox.senders import MemorySender
from apps.outbox.service import INDIA, send_due
from apps.posting import checks, service
from apps.posting.models import (
    CODE_LETTERS,
    AnswerVia,
    Contributor,
    OwnerAnswer,
    Post,
    Relation,
    Standing,
)
from apps.posting.tests.helpers import (
    LAT,
    LNG,
    OWNER_DIGITS,
    OWNER_PHONE,
    add_photos,
    basics,
    fingerprints,
    owner_post,
    person,
    sent_shared,
)
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord
from apps.seeker import contact
from apps.seeker.contact import DailyLimitError

pytestmark = pytest.mark.django_db


def state(post: Post) -> str:
    return Listing.objects.get(pk=post.listing_id).publication_state


def standing_of(user) -> Contributor:
    return Contributor.objects.get(user=user)


def active_purposes(listing: Listing) -> set[str]:
    return set(
        ConsentRecord.objects.active().filter(listing=listing).values_list("purpose", flat=True)
    )


def daytime_tomorrow():
    """10 am in India tomorrow: never in the outbox's quiet hours, and after every message."""
    return (timezone.now() + timedelta(days=1)).astimezone(INDIA).replace(hour=10, minute=0)


# --- Who may post --------------------------------------------------------------------------


def test_only_a_signed_in_person_who_is_not_staff_or_blocked_may_post(area):
    assert service.why_not(None) == "sign_in"
    assert service.why_not(make_staff(REVIEWER)) == "staff"
    someone = person()
    assert service.why_not(someone) is None

    Contributor.objects.create(user=someone, standing=Standing.BLOCKED)

    assert service.why_not(someone) == "blocked"
    with pytest.raises(service.PostError) as stopped:
        service.start(someone, basics())
    assert (stopped.value.code, stopped.value.status) == ("blocked", 403)


def test_three_unfinished_posts_at_most(area):
    someone = person()
    for _ in range(service.MAX_OPEN_POSTS):
        service.start(someone, basics())

    assert service.why_not(someone) == "too_many_open"


def test_five_posts_a_day_at_most_even_when_closed(area):
    someone = person()
    for _ in range(service.MAX_POSTS_PER_DAY):
        post = service.start(someone, basics())
        Listing.objects.filter(pk=post.listing_id).update(
            publication_state=PublicationState.REMOVED
        )

    assert service.why_not(someone) == "too_many_today"
    Post.objects.filter(poster=someone).update(created_at=timezone.now() - timedelta(days=2))
    assert service.why_not(someone) is None


# --- Start: the home's basics ----------------------------------------------------------------


def test_the_basics_are_checked():
    wrong = service.check_basics(
        service.Basics(
            relation="landlord",
            home_type="castle",
            bhk="9bhk",
            listing_type="auction",  # sale is a choice since D-68
            amount=0,
            deposit=-1,
            furnishing="gold",
            tenant_types=("pets",),
            available_from=timezone.localdate() - timedelta(days=1),
        )
    )

    assert wrong == {
        "relation": "choose",
        "home_type": "choose",
        "bhk": "choose",
        "listing_type": "choose",
        "amount": "amount",
        "deposit": "amount",
        "furnishing": "choose",
        "tenant_types": "choose",
        "available_from": "date_past",
        "place": "place",
    }
    assert service.check_basics(basics()) == {}


def test_the_owner_posts_their_own_home_as_its_lister(area):
    owner = person("9123456780")

    post = service.start(owner, basics(Relation.OWNER))

    listing = post.listing
    assert listing.publication_state == PublicationState.DRAFT
    assert listing.source == Source.OWNER_SELF
    assert listing.created_by == owner
    assert listing.lister.user == owner
    assert listing.lister.phone_hash == owner.phone_hash
    assert listing.home.locality == area
    assert (listing.home.location.x, listing.home.location.y) == (LNG, LAT)
    assert (listing.rent_amount, listing.deposit_amount, listing.lease_amount) == (
        18000,
        50000,
        None,
    )
    assert post.place_by_phone is True
    assert standing_of(owner).phone_hash == owner.phone_hash
    assert AuditLog.objects.filter(action="posting.start", target_id=str(listing.pk)).exists()


def test_one_owner_number_is_one_lister(area):
    owner = person()
    first = service.start(owner, basics(Relation.OWNER))
    second = service.start(owner, basics(Relation.OWNER, bhk=Bhk.BHK3))

    assert first.listing.lister_id == second.listing.lister_id
    assert Lister.objects.filter(phone_hash=owner.phone_hash).count() == 1


def test_a_neighbour_shares_a_home_without_an_owner_yet(area):
    post = service.start(person(), basics(Relation.NEIGHBOUR))

    listing = post.listing
    assert listing.source == Source.SHARED
    assert listing.lister is None
    assert listing.board_spotted_on == timezone.localdate()
    assert post.shared
    assert not post.waiting_for_owner


def test_a_lease_keeps_its_amount_as_the_lease(area):
    post = service.start(person(), basics(listing_type=ListingType.LEASE, amount=800000))

    listing = post.listing
    assert (listing.lease_amount, listing.rent_amount, listing.deposit_amount) == (
        800000,
        None,
        None,
    )


def test_the_place_from_the_area_list_is_the_areas_middle(area):
    post = service.start(person(), basics(lat=None, lng=None, area=area.slug))

    assert post.place_by_phone is False
    assert area.boundary.contains(post.listing.home.location)


def test_a_home_outside_our_areas_is_refused(area):
    with pytest.raises(service.PostError) as far:
        service.start(person(), basics(lat=13.2, lng=77.7))
    assert far.value.code == "out_of_area"

    with pytest.raises(service.PostError) as unknown:
        service.start(person(), basics(lat=None, lng=None, area="nowhere"))
    assert unknown.value.code == "out_of_area"
    assert not Listing.objects.exists()


# --- The owner's number ----------------------------------------------------------------------


def test_the_owners_number_makes_the_lister(area):
    post = service.start(person(), basics(Relation.TENANT))

    service.set_owner_number(post, "+91 96123 45678", name="  Ramesh  ")

    lister = Listing.objects.get(pk=post.listing_id).lister
    assert lister.phone_hash == Lister.hash_for("+919612345678")
    assert lister.display_name == "Ramesh"
    assert lister.user is None


def test_an_owner_already_known_keeps_their_name(area):
    known = Lister.objects.create(phone=OWNER_PHONE, display_name="Lakshmi")
    post = service.start(person(), basics(Relation.TENANT))

    service.set_owner_number(post, OWNER_PHONE, name="Someone else")

    assert Listing.objects.get(pk=post.listing_id).lister == known
    known.refresh_from_db()
    assert known.display_name == "Lakshmi"


@pytest.mark.parametrize(("raw", "code"), [("12345", "phone"), ("own", "own_number")])
def test_a_wrong_owner_number_is_refused(area, raw, code):
    poster = person("9811100011")
    post = service.start(poster, basics(Relation.TENANT))

    with pytest.raises(service.PostError) as wrong:
        service.set_owner_number(post, "9811100011" if raw == "own" else raw)

    assert wrong.value.code == code


def test_an_owners_own_post_has_no_owner_number_to_give(area):
    post = service.start(person(), basics(Relation.OWNER))

    with pytest.raises(service.PostError) as wrong:
        service.set_owner_number(post, OWNER_PHONE)

    assert wrong.value.code == "not_shared"


# --- What Send needs ---------------------------------------------------------------------------


def test_send_needs_the_video_and_for_a_neighbour_the_board(area):
    post = service.start(person(), basics(Relation.NEIGHBOUR))

    assert service.what_is_missing(post) == ["video", "board", "owner_number"]
    with pytest.raises(service.PostError) as missing:
        service.send(post)
    assert (missing.value.code, missing.value.status) == ("missing_video", 409)

    make_media(post.listing, kind=MediaKind.CLIP, status=MediaStatus.UPLOADED)
    assert service.what_is_missing(post) == ["board", "owner_number"]


def test_a_failed_video_does_not_count(area):
    post = service.start(person(), basics(Relation.OWNER))
    make_media(post.listing, kind=MediaKind.CLIP, status=MediaStatus.FAILED, failure_code="corrupt")

    assert service.what_is_missing(post) == ["video"]


# --- The owner sends their own home -------------------------------------------------------------


def test_the_owners_home_is_shown_at_once_when_nothing_looks_wrong(area):
    post = owner_post()

    service.send(post)

    post.refresh_from_db()
    listing = post.listing
    listing.refresh_from_db()
    assert listing.publication_state == PublicationState.PUBLISHED
    assert listing.availability_state == AvailabilityState.AVAILABLE_NOW
    assert listing.last_confirmed_source == ConfirmationSource.OWNER_APP
    assert post.problems == []
    assert post.checked_at is not None
    assert post.code is None  # the owner's own post needs no yes from anyone
    assert active_purposes(listing) == {ConsentPurpose.CONTACT_CALL, ConsentPurpose.OWNER_UPDATES}
    assert set(
        ConsentRecord.objects.filter(listing=listing).values_list("method", "recorded_by")
    ) == {(ConsentMethod.IN_APP, post.poster_id)}
    person_ = standing_of(post.poster)
    assert (person_.homes_shown, person_.extra_numbers) == (1, 0)  # extra numbers: shared only
    assert post.rewarded


def test_the_owner_chooses_whatsapp_chats_and_the_weekly_question(area):
    post = owner_post()

    service.send(post, whatsapp_chat=True, weekly=False)

    assert active_purposes(post.listing) == {
        ConsentPurpose.CONTACT_CALL,
        ConsentPurpose.CONTACT_WHATSAPP,
    }


def test_the_owner_must_let_people_call(area):
    post = owner_post()

    with pytest.raises(service.PostError) as refused:
        service.send(post, show_number=False)

    assert refused.value.code == "show_number"
    post.refresh_from_db()
    assert post.sent_at is None
    assert state(post) == PublicationState.DRAFT


def test_a_home_free_from_a_later_date_says_so(area):
    later = timezone.localdate() + timedelta(days=20)
    post = owner_post(available_from=later)

    service.send(post)

    listing = Listing.objects.get(pk=post.listing_id)
    assert listing.publication_state == PublicationState.PUBLISHED
    assert listing.availability_state == AvailabilityState.AVAILABLE_FROM
    assert listing.available_from == later


def test_send_twice_changes_nothing(area):
    post = owner_post()
    service.send(post)
    sent_at = Post.objects.get(pk=post.pk).sent_at

    service.send(post)

    assert Post.objects.get(pk=post.pk).sent_at == sent_at
    assert standing_of(post.poster).homes_shown == 1


def test_a_failure_while_moving_on_keeps_the_send_and_the_timer_tries_again(area, monkeypatch):
    post = owner_post()

    def broken(post):
        raise RuntimeError("the storage is down")

    monkeypatch.setattr("apps.posting.frames.photos_from_video", broken)
    service.send(post)

    post.refresh_from_db()
    assert post.sent_at is not None
    assert state(post) == PublicationState.DRAFT

    monkeypatch.undo()
    assert service.run_timers() == {"advanced": 1, "reminded": 0, "closed": 0}
    assert state(post) == PublicationState.PUBLISHED


# --- A shared home waits for the owner's own yes (D-62) ----------------------------------------


def test_a_shared_home_asks_the_owner_with_a_code(area):
    post = sent_shared()

    assert state(post) == PublicationState.DRAFT
    assert post.waiting_for_owner
    assert len(post.code) == 4
    assert set(post.code) <= set(CODE_LETTERS)
    assert post.asked_at is not None
    asked = OutboxMessage.objects.get(listing=post.listing)
    assert asked.template == messages.OWNER_SHARED
    assert asked.lister.phone_hash == Lister.hash_for("+91" + OWNER_PHONE)
    assert asked.params == {
        "bhk": "2 BHK",
        "area": "HSR Sector 2",
        "code": post.code,
        "lang": "en",
    }
    assert not post.rewarded


def test_the_owners_question_is_sent_only_while_nobody_answered(area, settings):
    settings.OUTBOX_SENDER_BACKEND = "apps.outbox.senders.MemorySender"
    MemorySender.sent = []
    MemorySender.fail_with = None
    waiting = sent_shared()
    answered = sent_shared(owner_phone="9612300000")
    service.answer_from_button(answered, messages.NOT_FREE)

    send_due(now=daytime_tomorrow())

    assert OutboxMessage.objects.get(listing=waiting.listing).status == MessageStatus.SENT
    cancelled = OutboxMessage.objects.get(listing=answered.listing)
    assert (cancelled.status, cancelled.last_error) == (MessageStatus.CANCELLED, "answered")
    assert len(MemorySender.sent) == 1


def test_yes_and_the_code_from_the_owners_own_number_shows_the_home(area):
    post = sent_shared()

    outcome = service.answer_from_whatsapp(OWNER_DIGITS, f"YES {post.code}")

    assert outcome == "shown"
    post.refresh_from_db()
    assert (post.owner_answer, post.owner_answered_via) == (
        OwnerAnswer.YES,
        AnswerVia.WHATSAPP_TEXT,
    )
    listing = Listing.objects.get(pk=post.listing_id)
    assert listing.publication_state == PublicationState.PUBLISHED
    assert listing.last_confirmed_source == ConfirmationSource.OWNER_WHATSAPP
    assert active_purposes(listing) == {
        ConsentPurpose.MEDIA_CAPTURE,  # the poster's video and photos may be shown
        ConsentPurpose.CONTACT_CALL,
        ConsentPurpose.OWNER_UPDATES,
    }
    assert set(ConsentRecord.objects.filter(listing=listing).values_list("method", flat=True)) == {
        ConsentMethod.WHATSAPP
    }
    poster = standing_of(post.poster)
    assert (poster.homes_shown, poster.extra_numbers) == (1, service.REWARD_NUMBERS)


@pytest.mark.parametrize("said", ["yes {code}", "  Haudu, {code}!", "ಹೌದು {code}", "OK {code}"])
def test_the_yes_may_be_written_many_ways(area, said):
    post = sent_shared()

    outcome = service.answer_from_whatsapp(OWNER_DIGITS, said.format(code=post.code.lower()))

    assert outcome == "shown"


def test_the_code_from_any_other_number_never_counts(area):
    post = sent_shared()

    assert service.answer_from_whatsapp("919999999999", f"YES {post.code}") == "wrong_number"
    assert service.answer_from_whatsapp(OWNER_DIGITS, "YES ZZZZ") == "unknown_code"
    assert service.answer_from_whatsapp(OWNER_DIGITS, "Hello, is it free?") is None

    assert state(post) == PublicationState.DRAFT
    assert Post.objects.get(pk=post.pk).waiting_for_owner
    assert AuditLog.objects.filter(action="posting.wrong_number").count() == 1


def test_the_poster_cannot_say_yes_for_the_owner(area):
    poster = person("9811122200")
    post = sent_shared(user=poster)

    assert service.answer_from_whatsapp("919811122200", f"YES {post.code}") == "wrong_number"


def test_a_second_answer_changes_nothing(area):
    post = sent_shared()
    service.answer_from_whatsapp(OWNER_DIGITS, f"YES {post.code}")

    assert service.answer_from_button(post, messages.NOT_MINE) == "already"
    assert standing_of(post.poster).strikes == 0


def test_not_free_closes_the_home_without_a_strike(area):
    post = sent_shared()

    assert service.answer_from_button(post, messages.NOT_FREE) == "closed"

    listing = Listing.objects.get(pk=post.listing_id)
    assert (listing.publication_state, listing.state_reason) == (
        PublicationState.REMOVED,
        StateReason.NOT_AVAILABLE,
    )
    assert standing_of(post.poster).strikes == 0
    assert not active_purposes(listing)


def test_not_my_home_closes_it_with_a_strike(area):
    post = sent_shared()

    assert service.answer_from_button(post, messages.NOT_MINE) == "closed"

    listing = Listing.objects.get(pk=post.listing_id)
    assert listing.state_reason == StateReason.NOT_OWNER_CLAIM
    poster = standing_of(post.poster)
    assert (poster.strikes, poster.standing) == (1, Standing.GOOD)


def test_a_button_we_never_sent_is_ignored(area):
    post = sent_shared()

    assert service.answer_from_button(post, "maybe") == "ignored"
    assert Post.objects.get(pk=post.pk).waiting_for_owner


def test_a_neighbours_home_is_shown_after_the_owners_yes(area):
    post = sent_shared(Relation.NEIGHBOUR)

    assert service.answer_from_button(post, messages.SHOW_IT) == "shown"
    assert state(post) == PublicationState.PUBLISHED


def test_the_share_text_has_the_code_and_our_number(area):
    post = sent_shared()

    text = service.share_text(post, "en", "918000000000")

    assert post.code in text
    assert f"https://wa.me/918000000000?text=YES%20{post.code}" in text
    assert "2 BHK" in text
    assert "HSR Sector 2" in text


# --- Strikes, standing and rewards (D-65, D-66) ------------------------------------------------


def test_two_strikes_send_every_post_to_a_person_three_stop_posting(area):
    poster = person()
    for _ in range(2):
        service.answer_from_button(sent_shared(user=poster), messages.NOT_MINE)

    assert standing_of(poster).standing == Standing.CHECKED
    post = owner_post(user=poster)
    service.send(post)
    assert state(post) == PublicationState.SUBMITTED
    assert Post.objects.get(pk=post.pk).problems == ["poster_checked"]

    service.strike(poster, 1, "A test.")
    assert standing_of(poster).standing == Standing.BLOCKED
    assert service.why_not(poster) == "blocked"


def test_a_blocked_number_stays_blocked_on_a_new_account(area):
    blocked = person("9876501234")
    Contributor.objects.create(
        user=blocked, phone_hash=blocked.phone_hash, standing=Standing.BLOCKED, strikes=3
    )

    deletion.delete_account(blocked)
    again = person("9876501234")

    assert service.why_not(again) == "blocked"


def test_a_good_posters_number_is_forgotten_with_the_account(area):
    poster = person("9876501235")
    service.start(poster, basics())

    deletion.delete_account(poster)

    assert standing_of(poster).phone_hash == ""
    assert service.why_not(person("9876501235")) is None


def test_a_reviewers_approval_gives_the_reward(area):
    poster = person()
    Contributor.objects.create(
        user=poster, phone_hash=poster.phone_hash, strikes=2, standing=Standing.CHECKED
    )
    post = sent_shared(user=poster)
    service.answer_from_button(post, messages.SHOW_IT)
    assert state(post) == PublicationState.SUBMITTED
    reviewer = make_staff(REVIEWER)
    listing = Listing.objects.get(pk=post.listing_id)

    lifecycle.start_review(listing, by=reviewer)
    lifecycle.approve(listing, by=reviewer)

    assert Post.objects.get(pk=post.pk).rewarded
    assert standing_of(poster).extra_numbers == service.REWARD_NUMBERS


def test_a_fake_home_found_by_a_reviewer_gives_strikes(area):
    poster = person()
    Contributor.objects.create(user=poster, phone_hash=poster.phone_hash, strikes=1)
    post = owner_post(user=poster)
    Contributor.objects.filter(user=poster).update(standing=Standing.CHECKED)
    service.send(post)
    reviewer = make_staff(REVIEWER)
    listing = Listing.objects.get(pk=post.listing_id)
    lifecycle.start_review(listing, by=reviewer)

    lifecycle.reject(listing, by=reviewer, reason=StateReason.BAIT_OR_FAKE)

    assert (standing_of(poster).strikes, standing_of(poster).standing) == (3, Standing.BLOCKED)


def test_a_shown_shared_home_taken_down_as_fraud_takes_the_reward_back(area):
    post = sent_shared()
    service.answer_from_button(post, messages.SHOW_IT)
    assert standing_of(post.poster).extra_numbers == service.REWARD_NUMBERS

    listing = Listing.objects.get(pk=post.listing_id)
    lifecycle.remove(listing, by=make_staff(OPS_ADMIN), reason=StateReason.FRAUD)

    poster = standing_of(post.poster)
    assert (poster.strikes, poster.standing, poster.extra_numbers) == (2, Standing.CHECKED, 0)


def test_an_owners_second_copy_of_their_own_home_is_no_strike(area):
    post = owner_post()
    service.send(post)

    listing = Listing.objects.get(pk=post.listing_id)
    lifecycle.remove(listing, by=make_staff(OPS_ADMIN), reason=StateReason.DUPLICATE)

    assert standing_of(post.poster).strikes == 0


def test_extra_numbers_let_a_poster_see_more_owners_today(area, settings):
    settings.SEEKER_NUMBERS_PER_DAY = 1
    seeker = person()
    Contributor.objects.create(user=seeker, phone_hash=seeker.phone_hash, extra_numbers=1)
    homes = []
    for _ in range(3):
        home = make_listing_in(PublicationState.PUBLISHED)
        ConsentRecord.objects.create(
            lister=home.lister,
            listing=home,
            purpose=ConsentPurpose.CONTACT_CALL,
            method=ConsentMethod.VERBAL_PHONE,
            notice_version="test-v1",
        )
        homes.append(home)

    first = contact.reveal(seeker, homes[0], "call")
    assert first.left_today == 1  # none left in the day, one earned
    second = contact.reveal(seeker, homes[1], "call")
    assert second.left_today == 0
    with pytest.raises(DailyLimitError):
        contact.reveal(seeker, homes[2], "call")
    assert standing_of(seeker).extra_numbers == 0


# --- The automatic checks (D-64) -----------------------------------------------------------------


def checked(post: Post) -> list[str]:
    service.send(post)
    post.refresh_from_db()
    assert state(post) == (
        PublicationState.SUBMITTED if post.problems else PublicationState.PUBLISHED
    )
    return post.problems


def test_a_photo_already_on_another_home_is_a_problem(area):
    post = owner_post()
    ours = post.listing.media.first()
    other = make_listing_in(PublicationState.PUBLISHED)
    make_media(other, sha256=ours.sha256, phash=ours.phash)

    assert checked(post) == ["photo_elsewhere"]


def test_an_owner_number_on_two_other_open_homes_is_a_problem(area):
    post = owner_post()
    for _ in range(checks.OTHER_OPEN_HOMES):
        make_listing_in(PublicationState.PUBLISHED, lister=post.listing.lister)

    assert checked(post) == ["number_on_many_homes"]


def test_the_same_number_with_an_open_home_of_this_size_here_is_a_problem(area):
    post = owner_post()
    home = make_home(locality=area, bhk=Bhk.BHK2, location=HSR_POINT)
    make_listing_in(PublicationState.PUBLISHED, lister=post.listing.lister, home=home)

    assert checked(post) == ["same_home_open"]


@pytest.mark.parametrize(("rent", "problems"), [(5000, ["price_unusual"]), (21000, [])])
def test_a_rent_far_from_the_areas_usual_is_a_problem(area, rent, problems):
    for _ in range(checks.PRICE_SAMPLE):
        home = make_home(locality=area, bhk=Bhk.BHK2, location=HSR_POINT)
        make_listing_in(PublicationState.PUBLISHED, home=home, rent_amount=20000)

    assert checks.usual_rent(owner_post(amount=rent).listing) == 20000
    assert checked(owner_post(amount=rent)) == problems


def test_too_few_homes_say_nothing_about_the_price(area):
    home = make_home(locality=area, bhk=Bhk.BHK2, location=HSR_POINT)
    make_listing_in(PublicationState.PUBLISHED, home=home, rent_amount=20000)

    assert checked(owner_post(amount=2000)) == []


def test_a_very_short_video_is_a_problem(area):
    post = owner_post()
    make_media(
        post.listing,
        kind=MediaKind.CLIP,
        uploaded_by=post.poster,
        duration_seconds=checks.MIN_VIDEO_SECONDS - 3,
        **fingerprints(),
    )

    assert checked(post) == ["video_short"]


def test_an_owner_number_of_a_blocked_person_is_a_problem(area):
    blocked = person(OWNER_PHONE)
    Contributor.objects.create(
        user=blocked, phone_hash=blocked.phone_hash, standing=Standing.BLOCKED
    )
    post = sent_shared()

    assert service.answer_from_whatsapp(OWNER_DIGITS, f"YES {post.code}") == "to_person"
    assert Post.objects.get(pk=post.pk).problems == ["number_blocked"]
    assert AuditLog.objects.filter(action="posting.to_person").exists()


def test_problems_are_kept_for_the_person_who_checks(area):
    post = owner_post()
    Contributor.objects.filter(user=post.poster).update(standing=Standing.CHECKED)
    make_media(
        post.listing,
        kind=MediaKind.CLIP,
        uploaded_by=post.poster,
        duration_seconds=2,
        **fingerprints(),
    )

    assert checked(post) == ["poster_checked", "video_short"]
    assert not Post.objects.get(pk=post.pk).rewarded


# --- The timer ------------------------------------------------------------------------------------


def test_the_owner_is_reminded_once_after_two_days(area):
    post = sent_shared()
    Post.objects.filter(pk=post.pk).update(asked_at=timezone.now() - timedelta(days=3))

    assert service.run_timers() == {"advanced": 0, "reminded": 1, "closed": 0}
    assert service.run_timers() == {"advanced": 0, "reminded": 0, "closed": 0}

    templates = OutboxMessage.objects.filter(listing=post.listing).values_list(
        "template", flat=True
    )
    assert sorted(templates) == [messages.OWNER_SHARED, messages.OWNER_SHARED_AGAIN]
    assert Post.objects.get(pk=post.pk).reminded_at is not None


def test_a_home_the_owner_never_answered_for_is_closed_after_a_week(area):
    post = sent_shared()
    Post.objects.filter(pk=post.pk).update(asked_at=timezone.now() - timedelta(days=8))

    assert service.run_timers() == {"advanced": 0, "reminded": 0, "closed": 1}

    post.refresh_from_db()
    assert (post.owner_answer, post.owner_answered_via) == (OwnerAnswer.NO_ANSWER, AnswerVia.TIMER)
    listing = Listing.objects.get(pk=post.listing_id)
    assert listing.state_reason == StateReason.LISTER_UNREACHABLE
    assert standing_of(post.poster).strikes == 0  # no answer is not the poster's fault


def test_a_post_waits_for_its_video_then_the_timer_moves_it_on(area):
    post = owner_post()
    clip = make_media(
        post.listing, kind=MediaKind.CLIP, uploaded_by=post.poster, status=MediaStatus.UPLOADED
    )

    service.send(post)
    assert state(post) == PublicationState.DRAFT
    assert service.run_timers()["advanced"] == 0

    processed = {  # what the worker writes when the video is processed
        "status": MediaStatus.READY,
        "duration_seconds": 30,
        "processed_at": timezone.now(),
        "width": 1280,
        "height": 720,
        **fingerprints(),
    }
    type(clip).objects.filter(pk=clip.pk).update(**processed)
    assert service.run_timers() == {"advanced": 1, "reminded": 0, "closed": 0}
    assert state(post) == PublicationState.PUBLISHED


def test_without_three_photos_the_post_waits(area):
    post = service.start(person(), basics())
    add_photos(post, 2)
    make_media(post.listing, kind=MediaKind.CLIP, uploaded_by=post.poster, duration_seconds=0)

    service.send(post)

    assert state(post) == PublicationState.DRAFT
    assert service.advance(post) == "waiting_media"
