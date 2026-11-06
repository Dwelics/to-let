"""Rupee amounts for Indian readers (simplicity standard §8.2, D-36).

Never the locale's default: Django's "kn" has no digit grouping ("150000"), its "en" groups
the Western way ("150,000"), and the browser's kn-IN says "1.5 million". In both languages we
write Western digits with Indian grouping: 8,500 · 1,50,000 · 2,50,00,000. The words around a
number ("a month", "lakh", "ಲಕ್ಷ") come from the copy deck (fmt.*), never from here.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from django.utils import numberformat

LAKH = 100_000


def group(amount: int) -> str:
    """Indian digit grouping, the same in every language: 150000 -> "1,50,000"."""
    return numberformat.format(
        int(amount), ".", grouping=(3, 2, 0), thousand_sep=",", force_grouping=True
    )


def rupees(amount: int) -> str:
    """The amount with the rupee sign: 150000 -> "₹1,50,000" (copy deck `fmt.money`)."""
    return f"₹{group(amount)}"


def lakhs(amount: int) -> str:
    """How many lakhs, for `fmt.lakh` ("₹{n} lakh"): 150000 -> "1.5", 500000 -> "5",
    1234567 -> "12.35". Two decimals at most, trailing zeros dropped."""
    value = (Decimal(int(amount)) / LAKH).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return group(int(value)) if value == value.to_integral() else f"{value.normalize():f}"
