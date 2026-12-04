"""Tell me when one comes (P4-I07, plan S3): a WhatsApp message when a home that matches a
seeker's saved search is shown.

Every hour (apps/seeker/tasks.py): for each active saved search whose person said yes
(ConsentPurpose.SEEKER_ALERTS, checked again at send time by the outbox), the shown homes that
match it (the same Search as the website, so an alert never names a home the search wouldn't
show), shown since the search was saved, and not told to this person before (AlertedHome). At
most one message per person per day: several searches or homes become one message with a count
and a link. Just before sending, the homes are counted again; none still shown = no message.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from django.db.models import Q
from django.http import QueryDict
from django.utils import timezone

from apps.listings.models import Listing
from apps.outbox import messages
from apps.outbox.models import AlertedHome, Channel
from apps.outbox.service import enqueue
from apps.privacy.models import ConsentPurpose
from apps.seeker.models import SavedSearch
from apps.seeker.search import Search


def queue_alerts(now: datetime | None = None) -> int:
    """Queue today's alerts; returns how many people get one."""
    now = now or timezone.now()
    today = timezone.localdate(now).isoformat()
    found: dict[int, dict] = defaultdict(lambda: {"homes": [], "search": None})
    searches = (
        SavedSearch.objects.filter(stopped_at__isnull=True, consent__withdrawn_at__isnull=True)
        .select_related("user")
        .order_by("created_at")
    )
    for saved in searches:
        if not saved.user.is_active:
            continue
        told = AlertedHome.objects.filter(user=saved.user).values("listing_id")
        new = (
            Search.from_query(QueryDict(saved.query))
            .homes(now)
            .filter(
                Q(published_at__gte=saved.created_at) | Q(state_changed_at__gte=saved.created_at)
            )
            .exclude(pk__in=told)
        )
        homes = list(new.values_list("pk", flat=True)[:20])
        if homes:
            entry = found[saved.user_id]
            entry["user"] = saved.user
            entry["search"] = entry["search"] or saved
            entry["homes"] += [pk for pk in homes if pk not in entry["homes"]]
    site = messages.site_url()
    sent = 0
    for entry in found.values():
        saved, user = entry["search"], entry["user"]
        lang = getattr(user, "preferred_language", "") or "en"
        message, created = enqueue(
            key=f"seeker_alert:{user.pk}:{today}",
            channel=Channel.WHATSAPP,
            template=messages.SEEKER_ALERT,
            user=user,
            params={
                "search": Search.from_query(QueryDict(saved.query)).summary(lang),
                "count": len(entry["homes"]),
                "link": f"{site}/?{saved.query}",
                "stop": f"{site}/my-searches/",
                "lang": lang,
            },
            consent_purpose=ConsentPurpose.SEEKER_ALERTS,
        )
        if not created:  # today's message is out already: these wait for tomorrow
            continue
        AlertedHome.objects.bulk_create(
            [AlertedHome(user=user, listing_id=pk, message=message) for pk in entry["homes"]],
            ignore_conflicts=True,
        )
        sent += 1
    return sent


def still_shown(message) -> str | None:
    """Just before sending: how many of the message's homes are still shown (the count is
    brought up to date); none = don't send."""
    listing_ids = AlertedHome.objects.filter(message=message).values("listing_id")
    count = Listing.objects.for_seekers().filter(pk__in=listing_ids).count()
    if count == 0:
        return "none_shown"
    message.params["count"] = count
    return None
