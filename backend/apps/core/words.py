"""The words people see, on pages the server draws (the seeker website, P4-I01, ADR-0009).

Every word comes from the copy deck (docs/copy-deck-v1.md, D-36), through
copy.generated.json next to this file. That file is written by
`python scripts/check_copy_deck.py --write` (the same command writes the team app's
copy.generated.js) and checked by the deck check; docs/ stays on our laptops, so the JSON is
what ships and what CI reads. Numbers and dates follow the simplicity standard §8: Western
digits with Indian grouping in both languages (apps/core/money.py), English dates day-first
("1 Dec"), Kannada month-first ("ಡಿಸೆಂಬರ್ 1"). Never Django's gettext or the locale's formats
(they print "150000" and US dates, D-36).
"""

from __future__ import annotations

import json
from datetime import date, datetime
from functools import cache
from pathlib import Path

from django.utils import timezone

from apps.core.money import group

LANGUAGES = ("en", "kn")
DEFAULT_LANGUAGE = "en"
BUNDLE = Path(__file__).resolve().parent / "copy.generated.json"


@cache
def deck() -> dict[str, dict[str, str]]:
    """{key: {"en": ..., "kn": ...}} from the generated bundle (read once per process)."""
    return json.loads(BUNDLE.read_text(encoding="utf-8"))


def t(key: str, lang: str, **values: object) -> str:
    """The deck's words for `key` in `lang`, with its {placeholders} filled in. An unknown key
    is a bug (the deck check and the tests catch it), so it raises KeyError."""
    text = deck()[key][lang if lang in LANGUAGES else DEFAULT_LANGUAGE]
    for name, value in values.items():
        text = text.replace(f"{{{name}}}", str(value))
    return text


def money(amount: int, lang: str) -> str:
    """Rupees with Indian grouping in both languages: 150000 -> "₹1,50,000" (`fmt.money`)."""
    return t("fmt.money", lang, amount=group(amount))


def big_money(amount: int, lang: str) -> str:
    """How people say a big price (D-68): "₹85 lakh", "₹1.2 crore"; smaller ones in full."""
    if amount >= 1_00_00_000:
        n = f"{amount / 1_00_00_000:.2f}".rstrip("0").rstrip(".")
        return t("fmt.crore", lang, n=n)
    if amount >= 1_00_000:
        n = f"{amount / 1_00_000:.1f}".rstrip("0").rstrip(".")
        return t("fmt.lakh", lang, n=n)
    return money(amount, lang)


def months(n: int, lang: str) -> str:
    return t("fmt.one_month", lang) if n == 1 else t("fmt.months", lang, n=n)


def day_month(day: date, lang: str) -> str:
    """The day and the month in words: "1 Dec" / "ಡಿಸೆಂಬರ್ 1", never only numbers (§8.3)."""
    return t("fmt.date", lang, day=day.day, month=t(f"fmt.month.{day.month}", lang))


def ago(moment: datetime, lang: str, now: datetime | None = None) -> str:
    """How long ago, in the review screen's steps (static/review/screens.js `ago`): "just
    now", "1 hour ago", "5 hours ago", "yesterday", "3 days ago"."""
    now = now or timezone.now()
    hours = int(max((now - moment).total_seconds(), 0) // 3600)
    if hours < 1:
        return t("fmt.just_now", lang)
    if hours == 1:
        return t("fmt.hour_ago", lang)
    if hours < 24:
        return t("fmt.hours_ago", lang, n=hours)
    days = hours // 24
    return t("fmt.yesterday", lang) if days == 1 else t("fmt.days_ago", lang, n=days)
