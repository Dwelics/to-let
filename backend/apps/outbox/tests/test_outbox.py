"""The outbox (task P3-I08): each message once, never at night, retried with growing waits.
Times are fixed in the tests (India time), so they pass on any day."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounts.models import User
from apps.listings.tests.factories import make_lister
from apps.outbox import service
from apps.outbox.models import MessageStatus, OutboxMessage
from apps.outbox.senders import ConsoleSender, MemorySender, SendError
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord

pytestmark = pytest.mark.django_db

INDIA = service.INDIA
DAY = datetime(2026, 11, 9, 10, 0, tzinfo=INDIA)  # a Monday, 10 am in India
NIGHT = datetime(2026, 11, 9, 22, 0, tzinfo=INDIA)
EARLY = datetime(2026, 11, 9, 7, 59, tzinfo=INDIA)


@pytest.fixture(autouse=True)
def memory_sender(settings):
    settings.OUTBOX_SENDER_BACKEND = "apps.outbox.senders.MemorySender"
    MemorySender.sent.clear()
    MemorySender.fail_with = None
    yield MemorySender
    MemorySender.sent.clear()
    MemorySender.fail_with = None


@pytest.fixture
def owner():
    return make_lister(display_name="Ramesh", phone="9812345678")


def queue(owner, key="owner_check:L1:2026-W46", **extra):
    values = {
        "key": key,
        "channel": "whatsapp",
        "template": "owner.weekly_check",
        "lister": owner,
        "params": {"name": "Ramesh"},
        "not_before": DAY - timedelta(minutes=5),
    }
    values.update(extra)
    return service.enqueue(**values)


def allow(owner, purpose=ConsentPurpose.OWNER_UPDATES) -> ConsentRecord:
    return ConsentRecord.objects.create(
        lister=owner, purpose=purpose, method=ConsentMethod.VERBAL_PHONE, notice_version="t1"
    )


class TestQueueing:
    def test_the_same_key_twice_is_one_message(self, owner):
        first, created = queue(owner)
        again, created_again = queue(owner, params={"name": "someone else"})

        assert (created, created_again) == (True, False)
        assert again.pk == first.pk
        assert OutboxMessage.objects.count() == 1
        assert again.params == {"name": "Ramesh"}  # the first one stays as it was

    def test_a_message_goes_to_exactly_one_person(self, owner):
        user = User.objects.create_user(username="seeker-1")
        with pytest.raises(ValueError, match="exactly one"):
            service.enqueue(key="k1", channel="sms", template="t", lister=owner, user=user)
        with pytest.raises(ValueError, match="exactly one"):
            service.enqueue(key="k2", channel="sms", template="t")

    @pytest.mark.parametrize(
        ("field", "value"), [("channel", "pigeon"), ("consent_purpose", "marketing")]
    )
    def test_unknown_channels_and_purposes_are_refused(self, owner, field, value):
        with pytest.raises(ValueError, match="Unknown"):
            queue(owner, **{field: value})

    def test_the_number_is_never_copied_into_the_message(self, owner):
        message, _ = queue(owner)

        row = OutboxMessage.objects.filter(pk=message.pk).values().get()
        assert "9812345678" not in json.dumps(row, default=str)


class TestSending:
    def test_a_due_message_is_sent_once(self, owner, memory_sender):
        message, _ = queue(owner)

        first = service.send_due(now=DAY)
        second = service.send_due(now=DAY + timedelta(minutes=1))

        assert first["sent"] == 1
        assert not second
        assert len(memory_sender.sent) == 1
        sent = memory_sender.sent[0]
        assert (sent.channel, sent.phone, sent.template) == (
            "whatsapp",
            "+919812345678",
            "owner.weekly_check",
        )
        message.refresh_from_db()
        assert message.status == MessageStatus.SENT
        assert message.sent_at == DAY
        assert message.attempts == 1
        assert message.provider_message_id == "memory-1"

    def test_a_message_for_later_waits(self, owner, memory_sender):
        queue(owner, not_before=DAY + timedelta(hours=1))

        assert not service.send_due(now=DAY)
        assert memory_sender.sent == []

    def test_two_workers_never_take_the_same_message(self, owner):
        queue(owner)

        with CaptureQueriesContext(connection) as queries:
            service.send_due(now=DAY)

        locks = [q["sql"] for q in queries.captured_queries if "FOR UPDATE" in q["sql"]]
        assert locks
        assert all("SKIP LOCKED" in sql for sql in locks)

    def test_the_number_used_is_the_owners_number_now(self, owner, memory_sender):
        queue(owner)
        owner.phone = "9900011122"
        owner.save()

        service.send_due(now=DAY)

        assert memory_sender.sent[0].phone == "+919900011122"


class TestQuietHours:
    def test_nothing_goes_out_at_night(self, owner, memory_sender):
        message, _ = queue(owner, not_before=NIGHT - timedelta(minutes=5))

        counts = service.send_due(now=NIGHT)

        assert counts == {"moved_to_morning": 1}
        assert memory_sender.sent == []
        message.refresh_from_db()
        assert message.next_attempt_at == datetime(2026, 11, 10, 8, 0, tzinfo=INDIA)
        assert message.status == MessageStatus.PENDING

    def test_before_eight_it_waits_for_eight_the_same_morning(self, owner, memory_sender):
        message, _ = queue(owner, not_before=EARLY - timedelta(minutes=5))

        service.send_due(now=EARLY)

        message.refresh_from_db()
        assert message.next_attempt_at == datetime(2026, 11, 9, 8, 0, tzinfo=INDIA)
        assert memory_sender.sent == []

    def test_at_eight_it_goes(self, owner, memory_sender):
        queue(owner, not_before=EARLY - timedelta(minutes=5))
        service.send_due(now=EARLY)

        counts = service.send_due(now=datetime(2026, 11, 9, 8, 0, tzinfo=INDIA))

        assert counts["sent"] == 1

    @pytest.mark.parametrize(
        ("hour", "minute", "quiet"),
        [(20, 59, False), (21, 0, True), (2, 0, True), (7, 59, True), (8, 0, False)],
    )
    def test_the_quiet_hours_are_9pm_to_8am_india_time(self, hour, minute, quiet):
        assert service.is_quiet(datetime(2026, 11, 9, hour, minute, tzinfo=INDIA)) is quiet


class TestRefusals:
    def test_a_refusal_is_retried_with_growing_waits(self, owner, memory_sender):
        message, _ = queue(owner)
        memory_sender.fail_with = SendError("provider_down")
        now = DAY
        waits = []
        for _ in range(4):
            assert service.send_due(now=now) == {"retry_later": 1}
            message.refresh_from_db()
            waits.append(message.next_attempt_at - now)
            now = message.next_attempt_at

        assert waits == [
            timedelta(minutes=1),
            timedelta(minutes=5),
            timedelta(minutes=30),
            timedelta(hours=2),
        ]
        assert service.send_due(now=now) == {"gave_up": 1}
        message.refresh_from_db()
        assert (message.status, message.attempts, message.last_error) == (
            MessageStatus.FAILED,
            5,
            "provider_down",
        )

    def test_a_final_refusal_gives_up_at_once(self, owner, memory_sender):
        message, _ = queue(owner)
        memory_sender.fail_with = SendError("not_on_whatsapp", final=True)

        assert service.send_due(now=DAY) == {"gave_up": 1}
        message.refresh_from_db()
        assert message.status == MessageStatus.FAILED

    def test_an_unexpected_error_is_tried_again_later(self, owner, memory_sender, caplog):
        message, _ = queue(owner)
        memory_sender.fail_with = RuntimeError("library bug")  # not a SendError

        with caplog.at_level(logging.ERROR):
            assert service.send_due(now=DAY) == {"retry_later": 1}
        message.refresh_from_db()
        assert (message.status, message.last_error) == (MessageStatus.PENDING, "unexpected")


class TestWhoMayGetIt:
    def test_a_message_that_needs_permission_waits_for_none(self, owner, memory_sender):
        message, _ = queue(owner, consent_purpose=ConsentPurpose.OWNER_UPDATES)

        assert service.send_due(now=DAY) == {"no_consent": 1}
        message.refresh_from_db()
        assert message.status == MessageStatus.CANCELLED
        assert memory_sender.sent == []

    def test_with_the_owners_permission_it_goes(self, owner, memory_sender):
        allow(owner)
        queue(owner, consent_purpose=ConsentPurpose.OWNER_UPDATES)

        assert service.send_due(now=DAY)["sent"] == 1

    def test_a_withdrawn_permission_stops_it(self, owner, memory_sender):
        consent = allow(owner)
        # Given before it is withdrawn (DAY is a fixed date: "now" passed it on 2026-11-09).
        consent.granted_at = DAY - timedelta(days=1)
        consent.save(update_fields=["granted_at"])
        consent.withdraw(DAY - timedelta(hours=1))
        queue(owner, consent_purpose=ConsentPurpose.OWNER_UPDATES)

        assert service.send_due(now=DAY) == {"no_consent": 1}

    def test_another_permission_does_not_count(self, owner, memory_sender):
        allow(owner, ConsentPurpose.CONTACT_CALL)
        queue(owner, consent_purpose=ConsentPurpose.OWNER_UPDATES)

        assert service.send_due(now=DAY) == {"no_consent": 1}

    def test_a_seeker_gets_it_on_their_number(self, memory_sender):
        user = User.objects.create_user(username="seeker-1", phone="9811122233")
        service.enqueue(key="k-user", channel="sms", template="t", user=user, not_before=DAY)

        assert service.send_due(now=DAY)["sent"] == 1
        assert memory_sender.sent[0].phone == "+919811122233"

    def test_a_disabled_account_gets_nothing_even_with_a_number(self, memory_sender):
        user = User.objects.create_user(username="seeker-2", phone="9811122244", is_active=False)
        message, _ = service.enqueue(
            key="k-user", channel="sms", template="t", user=user, not_before=DAY
        )

        assert service.send_due(now=DAY) == {"no_recipient": 1}
        message.refresh_from_db()
        assert message.status == MessageStatus.CANCELLED
        assert memory_sender.sent == []

    def test_a_deleted_account_has_no_number_left(self, memory_sender):
        user = User.objects.create_user(username="seeker-3", is_active=False)  # anonymised
        service.enqueue(key="k-user", channel="sms", template="t", user=user, not_before=DAY)

        assert service.send_due(now=DAY) == {"no_recipient": 1}


class TestCleanUp:
    def test_finished_messages_go_after_90_days(self, owner):
        old_sent, _ = queue(owner, key="old-sent")
        old_pending, _ = queue(owner, key="old-pending")
        recent, _ = queue(owner, key="recent")
        long_ago = DAY - timedelta(days=91)
        OutboxMessage.objects.filter(pk__in=[old_sent.pk, old_pending.pk]).update(
            created_at=long_ago
        )
        OutboxMessage.objects.filter(pk__in=[old_sent.pk, recent.pk]).update(
            status=MessageStatus.SENT, sent_at=long_ago
        )

        assert service.purge_finished(now=DAY) == 1
        assert set(OutboxMessage.objects.values_list("idempotency_key", flat=True)) == {
            "old-pending",  # still waiting: never deleted
            "recent",
        }


def test_the_console_sender_logs_only_a_masked_number(caplog):
    with caplog.at_level(logging.WARNING):
        ConsoleSender().send(
            channel="whatsapp", phone="+919812345678", template="owner.weekly_check", params={}
        )

    assert "9812345678" not in caplog.text
    assert "owner.weekly_check" in caplog.text
