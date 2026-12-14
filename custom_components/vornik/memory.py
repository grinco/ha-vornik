"""Memory tool logic: bounds, ages and truncation (household design §4.4).

No Home Assistant imports, so every rule here is plain and testable.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import re
from typing import Any

TIMEOUT = 4.0  # seconds of wall clock for the whole Vornik round trip
TTL_DAYS = 3650  # Vornik's maximum: a household note outlives the 30-day default
RECALL_HITS = 5
QUERY_MAX = 200
NOTE_MAX = 500
TEXT_MAX = 600

MSG_BAD_QUERY = "I couldn't understand what to look for."
MSG_TOO_LONG = "That's too long to note; say it shorter."
MSG_NONE = "I don't have anything about that."
MSG_UNREACHABLE = "I can't reach my memory right now."
MSG_NOTED = "Noted. It's marked unverified."
MSG_NOT_KEPT = "I couldn't keep that note."

# Corrections (design §4.5, rev 38).
CORRECT_TIMEOUT = 8.0  # seconds for the whole correct tool
WINDOW = 600.0  # a note can be corrected for 10 minutes after it came up
RECENT_MAX = 10  # entries kept per device
WHICH_MAX = 200
CHOICE_CHARS = 60
RECENT_LOOKUP = 20  # Vornik's recent_memory maximum
MSG_BAD_WHICH = "I couldn't understand which note."
MSG_NOTHING_RECENT = "I can only change a note that just came up. Ask me about it first."
MSG_NOT_FOUND = "I couldn't find that note to change."
MSG_FORGOTTEN = "Done, I've forgotten that."
MSG_REPLACED = "Done, I've replaced it. The new note is unverified."
MSG_HALF = "I forgot the old note, but I couldn't note the new one."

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


def clean_which(value: Any) -> str | None:
    """Which note to change, or None when it is empty or too long."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if 0 < len(text) <= WHICH_MAX else None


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
    """How long ago, in words the assistant can say."""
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


def format_hits(
    hits: list[dict[str, Any]], now: datetime, kept: list[dict[str, Any]] | None = None
) -> str:
    """At most 5 hits, each with its age, at most 600 characters in all.

    `kept`, when given, receives the hits whose lines were returned.
    """
    lines: list[str] = []
    used: list[dict[str, Any]] = []
    for hit in hits[:RECALL_HITS]:
        if not isinstance(hit, dict):
            continue
        content = str(hit.get("content") or "").strip()
        if not content:
            continue
        when = _parse_when(hit.get("event_time")) or _parse_when(hit.get("created_at"))
        prefix = f"{age_words(when, now)}: " if when else ""
        lines.append(prefix + content)
        used.append(hit)
    if not lines:
        return MSG_NONE
    while len(lines) > 1 and len("\n".join(lines)) > TEXT_MAX:
        lines.pop()
        used.pop()
    if kept is not None:
        kept.extend(used)
    text = "\n".join(lines)
    if len(text) > TEXT_MAX:
        text = text[: TEXT_MAX - 1] + "…"
    return text


# ---------------------------------------------------------------- corrections


@dataclass
class Entry:
    """A note that came up: recalled (chunk id known) or just written (text only)."""

    text: str
    chunk_id: str | None
    at: float


class Recent:
    """Notes that came up per device, newest first, for 10 minutes; in memory only."""

    def __init__(self) -> None:
        self._by_device: dict[str | None, list[Entry]] = {}

    def add(self, device: str | None, entry: Entry) -> None:
        """Newest first; the same text is one entry, keeping a chunk id once known."""
        entries = self._by_device.setdefault(device, [])
        key = entry.text.strip()
        for old in [e for e in entries if e.text.strip() == key]:
            entries.remove(old)
            if entry.chunk_id is None:
                entry.chunk_id = old.chunk_id
        entries.insert(0, entry)
        del entries[RECENT_MAX:]

    def live(self, device: str | None, now: float) -> list[Entry]:
        entries = [e for e in self._by_device.get(device, []) if now - e.at <= WINDOW]
        self._by_device[device] = entries
        return list(entries)

    def drop(self, device: str | None, entry: Entry) -> None:
        entries = self._by_device.get(device, [])
        if entry in entries:
            entries.remove(entry)


def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W\d_]{3,}", text.lower()))


def choose(entries: list[Entry], which: str) -> Entry | None:
    """The one entry `which` names, or None when it is not clear which."""
    if len(entries) == 1:
        return entries[0]
    wanted = _words(which)
    scores = [len(wanted & _words(e.text)) for e in entries]
    best = max(scores, default=0)
    if best < 1 or scores.count(best) > 1:
        return None
    return entries[scores.index(best)]


def which_one(entries: list[Entry]) -> str:
    """The question the assistant asks when it is not clear which note is meant."""
    parts = [e.text if len(e.text) <= CHOICE_CHARS else e.text[: CHOICE_CHARS - 1] + "…"
             for e in entries[:3]]
    return "Which one: " + "; ".join(parts)


def snippet_matches(snippet: Any, text: str) -> bool:
    """Whether a recent_memory snippet is `text`; Vornik cuts it at 240 bytes with "…"."""
    if not isinstance(snippet, str):
        return False
    if snippet.strip() == text.strip():
        return True
    if not snippet.endswith("…"):
        return False
    prefix = snippet[:-1].rstrip("\ufffd")
    return len(prefix) > 0 and text.startswith(prefix)
