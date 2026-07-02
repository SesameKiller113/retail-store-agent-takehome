from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP


CENT = Decimal("0.01")
ONE_HUNDRED = Decimal("100")


def to_decimal(value: object) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def round_money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def apply_percent_off(price: Decimal, percent: Decimal) -> Decimal:
    multiplier = Decimal("1") - (percent / ONE_HUNDRED)
    return round_money(price * multiplier)


def format_money(value: Decimal) -> str:
    return f"${round_money(value):,.2f}"
