from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from .errors import ValidationError
from .models import TODAY
from .money import to_decimal


_SPACE_RE = re.compile(r"\s+")
_NON_WORD_RE = re.compile(r"[^a-z0-9]+")


def normalize_text(value: str | None) -> str:
    if not value:
        return ""
    lowered = value.strip().lower()
    lowered = _NON_WORD_RE.sub(" ", lowered)
    return _SPACE_RE.sub(" ", lowered).strip()


def parse_date(value: str | date | None) -> date:
    if value is None or value == "":
        return TODAY
    if isinstance(value, date):
        return value
    cleaned = value.strip().lower()
    if cleaned == "today":
        return TODAY
    try:
        return date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValidationError(f"Invalid date '{value}'. Use YYYY-MM-DD or 'today'.") from exc


def parse_decimal(value: object, *, field_name: str) -> Decimal:
    try:
        return to_decimal(value)
    except Exception as exc:  # noqa: BLE001 - produce a safe user-facing validation error
        raise ValidationError(f"Invalid decimal for {field_name}: {value!r}.") from exc


def require_positive_int(value: object, *, field_name: str, max_value: int = 100_000) -> int:
    try:
        parsed = int(value)
    except Exception as exc:  # noqa: BLE001
        raise ValidationError(f"{field_name} must be an integer.") from exc
    if parsed <= 0:
        raise ValidationError(f"{field_name} must be greater than zero.")
    if parsed > max_value:
        raise ValidationError(f"{field_name} is too large.")
    return parsed


def coerce_percent(value: object, *, field_name: str) -> Decimal:
    percent = parse_decimal(value, field_name=field_name)
    if percent < 0 or percent > 100:
        raise ValidationError(f"{field_name} must be between 0 and 100.")
    return percent


def next_id(existing_ids: list[str], prefix: str, width: int = 4, start: int = 1) -> str:
    highest = start - 1
    for existing_id in existing_ids:
        if not existing_id.startswith(prefix):
            continue
        suffix = existing_id[len(prefix) :]
        if suffix.isdigit():
            highest = max(highest, int(suffix))
    return f"{prefix}{highest + 1:0{width}d}"
