"""Stage 2's rules: labels, which task, the delivery ladder, the night hold (docs/design.md §6.5, "The night hold").

No Home Assistant imports, so every rule here is plain and testable.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, time, timedelta
import json
import re
from typing import Any

REQUEST_MAX = 1000
LABEL_MAX = 40
SPEECH_MAX = 400
READ_MAX = 600
PHONE_MAX = 3500
LIST_MAX = 5
RECENT = 7 * 24 * 3600.0
DAY_BOUND = 20

GIVE_UP = 6 * 3600.0
UNCONFIRMED_FINAL = 24 * 3600.0
WAITING_RENOTICE = 72 * 3600.0
DROP = 30 * 24 * 3600.0
STATUS_EVERY = 300.0  # a backstop for a lost push (operator, 2026-12-14)
LOOKUP_AFTER = 120.0  # mode L (#8): first `list {task_type}` for an entry with no task id
MORNING = time(9, 0)  # local wall-clock hour a held result goes to the phones; see release_at
NOON = time(12, 0)  # a hold that begins before this is released at 09:00 the same day; see release_at
ASK_WINDOW = 10 * 60.0  # #5: answer_result takes an answer this long after the question
ANSWER_MAX = 500
AT_MIN = 2 * 60.0  # §6.9: a one-off starts at least this far ahead...
AT_MAX = 7 * 24 * 3600.0  # ...and at most this far
LATE_MAX = 3600.0  # a one-off found this late (Home Assistant was down) is dropped, and the phones told
SCHEDULED_MAX = 5  # one-offs waiting to start, per entry
FRESH = 15 * 60.0  # a task that finishes within this many seconds of `started` (the request) is not held (operator, 2026-12-14)

# Every state an entry can hold (design §7's table, rev 46's `waiting`).
PENDING, RUNNING, WAITING, HELD = "pending", "running", "waiting", "held"
DELIVERED, UNDELIVERED, UNCONFIRMED = "delivered", "undelivered", "unconfirmed"
CANCELLED = "cancelled"  # cancelled by the person (#22); final, never delivered
SCHEDULED = "scheduled"  # §6.9: a one-off waiting for its time; Vornik has not been called
MISSED = "missed"  # §6.9: a one-off that could not start at its time; final, the phones were told
OPEN = (RUNNING, WAITING, HELD)

_END = {"COMPLETED", "FAILED", "CANCELLED", "CANCELED", "CLOSED"}
_WAITING = {"AWAITING_INPUT", "AWAITING_APPROVAL", "PAUSED"}

# Room route: 1-3 room, 4-6 phone. Phone route: 1-3 phone. Minutes after the n-th failure.
_ROOM_DELAYS = {1: 5, 2: 15, 3: 45, 4: 5, 5: 15}
_PHONE_DELAYS = {1: 5, 2: 15}


@dataclass
class Entry:
    """One run in the task map: a delivery record, keyed by run_ref."""

    run_ref: str
    label: str
    workflow: str
    area: str | None
    satellite: str | None
    deliver: str  # "room" or "phone"
    started: float  # epoch seconds
    push_token: str
    state: str = PENDING
    task_id: str | None = None
    attempts: int = 0
    retry_at: float | None = None
    waiting_since: float | None = None
    renoticed: bool = False
    held: bool = False
    held_at: float | None = None  # when the night hold began; the release step counts from it
    late: bool = False
    gave_up: bool = False
    last_status: float | None = None
    clock: float | None = None  # when the 6 h give-up clock started: `started`, or the end of a wait
    outcome: str | None = None  # "completed" or "unfinished", once the task has ended
    phones_failed: list[str] = field(default_factory=list)  # phones the last send missed while another got it (#11)
    question: str | None = None  # #5: the spoken result that asked; never given to a model
    asked_at: float | None = None  # #5: when the microphone was opened for the answer
    due: float | None = None  # §6.9: when a scheduled one-off starts
    request: str | None = None  # §6.9: its words, kept only until they are sent

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Entry:
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in names})


def clean_request(value: Any) -> str | None:
    """The request to send, or None when it is empty or too long."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if 0 < len(text) <= REQUEST_MAX else None


def due_from(value: Any, now: datetime) -> float | None:
    """§6.9: an ISO 8601 date and time, AT_MIN to AT_MAX after `now` (aware), as epoch seconds.
    Without an offset it is read in now's time zone (the household's)."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        at = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=now.tzinfo)
    ahead = (at - now).total_seconds()
    return at.timestamp() if AT_MIN <= ahead <= AT_MAX else None


def label_of(request: str) -> str:
    """The request's first words, at most LABEL_MAX characters, cut at a word."""
    text = " ".join(request.split())
    if len(text) <= LABEL_MAX:
        return text
    cut = text[: LABEL_MAX + 1]
    space = cut.rfind(" ")
    return (cut[:space] if space > 0 else text[:LABEL_MAX]).rstrip(" ,.;:")


def phone_name(service: str) -> str:
    """How a phone's notify service is said: mobile_app_kitchen_tablet -> "kitchen tablet"."""
    return service.removeprefix("mobile_app_").replace("_", " ")


def is_final(entry: Entry, now: float) -> bool:
    """No further transition: delivered, undelivered, cancelled, or unconfirmed at 24 h."""
    if entry.state in (DELIVERED, UNDELIVERED, CANCELLED, MISSED):
        return True
    return entry.state == UNCONFIRMED and now - entry.started >= UNCONFIRMED_FINAL


def resolve(entries: list[Entry], which: str | None, now: float) -> tuple[Entry | None, list[Entry]]:
    """The entry `which` names, or None and the choices to offer; never a guess."""
    recent = sorted((e for e in entries if now - e.started <= RECENT),
                    key=lambda e: e.started, reverse=True)
    choices = recent[:LIST_MAX]
    key = " ".join((which or "").split()).casefold()
    if key in ("", "latest"):
        return (recent[0], []) if recent else (None, [])
    exact = [e for e in recent if e.label.casefold() == key]
    if len(exact) == 1:
        return exact[0], []
    if not exact:
        prefix = [e for e in recent if e.label.casefold().startswith(key)]
        if len(prefix) == 1:
            return prefix[0], []
    return None, choices


def target_for(deliver: str, attempt: int) -> str:
    """Where attempt n (1-based) goes."""
    return "room" if deliver == "room" and attempt <= 3 else "phone"


def next_delay(deliver: str, failed: int) -> int | None:
    """Minutes until the next attempt after the n-th failed one; None: undelivered."""
    return (_ROOM_DELAYS if deliver == "room" else _PHONE_DELAYS).get(failed)


def release_at(held_at: datetime) -> datetime:
    """09:00 of the morning that ends the hold's night: the same day for a hold that began before
    noon (the night just ending), the next day for one that began at noon or later."""
    morning = held_at.replace(hour=MORNING.hour, minute=MORNING.minute, second=0, microsecond=0)
    return morning if held_at.time() < NOON else morning + timedelta(days=1)


def hold_decision(night: bool, presence: str | None, satellite_up: bool, now: datetime, held_at: datetime) -> str:
    """Design §6.5, "The night hold": the first step that applies decides. announce, phone or hold."""
    if not night and presence == "on" and satellite_up:
        return "announce"
    if now >= release_at(held_at):
        return "phone"
    if night:
        return "hold"
    if not satellite_up or presence not in ("on", "off"):
        return "phone"
    return "hold"


def broker_inputs(schema: Any, request: str) -> dict[str, Any] | None:
    """A broker workflow's typed inputs from a spoken request, or None if it needs more."""
    if not isinstance(schema, dict):
        return {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    if not props:
        return {}
    required = [r for r in schema.get("required") or [] if r in props]
    candidates = required if required else list(props)
    if len(candidates) != 1:
        return None
    name = candidates[0]
    spec = props[name] if isinstance(props[name], dict) else {}
    if spec.get("type") != "string":
        return None
    return {name: request}


def status_kind(status: Any) -> str:
    """end, waiting or running, from a Vornik task status."""
    value = str(status or "").upper()
    if value in _END:
        return "end"
    if value in _WAITING:
        return "waiting"
    return "running"


def expects_reply(result: dict[str, Any]) -> bool:
    """Vornik 2026.12.4: the result's egress says the workflow asks a question (#5). Only a literal true."""
    egress = result.get("egress")
    return isinstance(egress, dict) and egress.get("expects_reply") is True


def completed(result: dict[str, Any]) -> bool:
    return str(result.get("status") or "").upper() == "COMPLETED"


_WRAPPER = re.compile(r"</?untrusted_content(?:\s[^>]*)?>")


def unwrap(text: str) -> str:
    """Remove the tags Vornik puts around text a broker fetched from outside. They label that
    text for a model; a phone or a speaker must not show them. `result_text` keeps them unless
    told the text is for people, so a forgotten argument errs toward the model's boundary."""
    return _WRAPPER.sub("", text).strip()


def result_text(result: dict[str, Any], for_people: bool = False) -> tuple[str | None, str]:
    """The `speech` field, if any (bounded), and the whole result as text."""
    clean = unwrap if for_people else str.strip
    speech: str | None = None
    parts: list[str] = []
    output = result.get("output")
    if isinstance(output, dict):
        said = clean(output["speech"]) if isinstance(output.get("speech"), str) else ""
        if said:
            speech = said
        parts.append(clean(json.dumps(output, ensure_ascii=False, indent=1)))
    elif isinstance(output, str) and (body := clean(output)):
        parts.append(body)
    for art in result.get("artifacts") or []:
        if isinstance(art, dict) and isinstance(art.get("content"), str) and (body := clean(art["content"])):
            parts.append(body)
    if speech is not None and len(speech) > SPEECH_MAX:
        speech = speech[: SPEECH_MAX - 1] + "…"
    return speech, "\n\n".join(parts)


def cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"
