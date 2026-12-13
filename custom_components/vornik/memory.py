"""Memory tool logic: bounds, ages and truncation (household design §4.4).

No Home Assistant imports, so every rule here is plain and testable.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

TIMEOUT = 4.0  # seconds of wall clock for the whole Vornik round trip
TTL_DAYS = 3650  # Vornik's maximum: a household note outlives the 30-day default
RECALL_HITS = 3
QUERY_MAX = 200
NOTE_MAX = 500
TEXT_MAX = 600

MSG_BAD_QUERY = "I couldn't understand what to look for."
MSG_TOO_LONG = "That's too long to note; say it shorter."
MSG_NONE = "I don't have anything about that."
MSG_UNREACHABLE = "I can't reach my memory right now."
MSG_NOTED = "Noted. It's marked unverified."

_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)


def clean_query(value: Any) -> str | None:
    """The query to send, or None when it is empty or too long."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if 0 < len(text) <= QUERY_MAX else None


def clean_note(value: Any) -> str | None:
    """The note to send, or None when it is empty or too long."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if 0 < len(text) <= NOTE_MAX else None


def shift_years(day: date, years: int) -> date:
    """The same calendar day `years` away; 29 February becomes the 28th."""
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def event_date(value: Any, today: date) -> str | None:
    """An ISO calendar date within [today - 1 y, today + 10 y], or None.

    Anything else (a phrase, an impossible date, a date with a time) is out of
    range: the note is still kept, without a date.
    """
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return None
    if shift_years(today, -1) <= day <= shift_years(today, 10):
        return day.isoformat()
    return None


def _parse_when(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        if len(value) == 10:
            day = date.fromisoformat(value)
            return datetime(day.year, day.month, day.day)
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _local(when: datetime, now: datetime) -> datetime:
    """`when` in `now`'s zone; a date-only value is taken as local already."""
    if when.tzinfo is None:
        return when.replace(tzinfo=now.tzinfo)
    return when.astimezone(now.tzinfo) if now.tzinfo else when.replace(tzinfo=None)


def age_words(when: datetime, now: datetime) -> str:
    """How long ago, in words Lara can say."""
    days = (now.date() - _local(when, now).date()).days
    if days == 0:
        return "today"
    if days == 1:
        return "yesterday"
    if 1 < days < 14:
        return f"{days} days ago"
    month = _MONTHS[when.month - 1]
    if days < 0:  # a note about a day still to come
        return f"for {when.day} {month}" + ("" if when.year == now.year else f" {when.year}")
    return f"in {month}" if when.year == now.year else f"in {month} {when.year}"


def format_hits(hits: list[dict[str, Any]], now: datetime) -> str:
    """At most 3 hits, each with its age, at most 600 characters in all."""
    lines: list[str] = []
    for hit in hits[:RECALL_HITS]:
        if not isinstance(hit, dict):
            continue
        content = str(hit.get("content") or "").strip()
        if not content:
            continue
        when = _parse_when(hit.get("event_time")) or _parse_when(hit.get("created_at"))
        prefix = f"{age_words(when, now)}: " if when else ""
        lines.append(prefix + content)
    if not lines:
        return MSG_NONE
    while len(lines) > 1 and len("\n".join(lines)) > TEXT_MAX:
        lines.pop()
    text = "\n".join(lines)
    if len(text) > TEXT_MAX:
        text = text[: TEXT_MAX - 1] + "…"
    return text
