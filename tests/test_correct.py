"""The correct tool (household design §4.5, rev 38).

One note per call, only a note that came up on the same device in the last
10 minutes, refuted by its id: never by claim search, never as Vornik's
verified correction.
"""

from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm

from custom_components.vornik import memory
from custom_components.vornik.client import VornikError
from custom_components.vornik.const import DOMAIN

from .conftest import FakeVornik, setup_entry
from .test_memory_api import MEMORY_TOOLS

KITCHEN = "satellite-kitchen"
OFFICE = "satellite-office"


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def clock():
    c = Clock()
    with patch("custom_components.vornik.memory_api.monotonic", c):
        yield c


async def _api(hass, entry, device=KITCHEN) -> llm.APIInstance:
    ctx = llm.LLMContext(
        platform="test", context=None, language="en", assistant="conversation", device_id=device
    )
    return await llm.async_get_api(hass, f"{DOMAIN}-memory-{entry.entry_id}", ctx)


async def _call(api, tool, **args) -> str:
    result = await api.async_call_tool(llm.ToolInput(tool_name=tool, tool_args=args))
    return result.data["result"]


def _corrects(fake):
    return [a for n, a in fake.calls if n == "memory_correct"]


def _remembers(fake):
    return [a for n, a in fake.calls if n == "remember"]


async def _setup(hass):
    fake = FakeVornik(MEMORY_TOOLS)
    entry = await setup_entry(hass, fake)
    return fake, entry


# ---------------------------------------------------------------- the API


async def test_api_offers_exactly_three_tools(hass: HomeAssistant) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    assert sorted(t.name for t in api.tools) == ["correct", "recall", "remember"]
    assert "correct" in api.api_prompt


# ---------------------------------------------------------------- what it refutes, and how


async def test_written_note_is_refuted_by_its_own_id(hass: HomeAssistant, clock) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="Somebody else's note")  # older, same device
    fake.notes.insert(0, {"chunk_id": "x0", "content": "The bins go out on Tuesday"})
    assert await _call(api, "remember", note="The bins go out on Tuesday") == memory.MSG_NOTED
    answer = await _call(api, "correct", which="the bins on Tuesday")
    assert answer == memory.MSG_FORGOTTEN
    (args,) = _corrects(fake)
    # The newest note with that text: the one just written, not the older twin.
    assert args == {"chunk_ids": [fake.notes[-1]["chunk_id"]], "reason": "forget_command"}
    assert fake.notes[-1]["chunk_id"] != "x0"
    assert "wrong_claim" not in args and "correction" not in args
    assert len(_remembers(fake)) == 2  # no replacement asked for


async def test_recall_hit_is_refuted_by_its_chunk_id(hass: HomeAssistant, clock) -> None:
    fake, entry = await _setup(hass)
    fake.recall_hits = [{"chunk_id": "h7", "content": "The cleaner comes on Fridays"}]
    api = await _api(hass, entry)
    await _call(api, "recall", query="cleaner")
    assert await _call(api, "correct", which="cleaner") == memory.MSG_FORGOTTEN
    assert _corrects(fake) == [{"chunk_ids": ["h7"], "reason": "forget_command"}]
    assert not [n for n, _ in fake.calls if n == "recent_memory"]


async def test_long_note_found_through_byte_cut_snippet(hass: HomeAssistant, clock) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    note = "Škoda service: " + "ř" * 300  # cut at 240 bytes, mid-character
    await _call(api, "remember", note=note)
    assert await _call(api, "correct", which="Škoda service") == memory.MSG_FORGOTTEN
    assert _corrects(fake)[0]["chunk_ids"] == ["n1"]


async def test_written_note_not_in_recent_memory_changes_nothing(hass: HomeAssistant, clock) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="The bins go out on Tuesday")
    fake.notes.clear()  # Vornik no longer lists it
    answer = await _call(api, "correct", which="bins", right="The bins go out on Wednesday")
    assert answer == memory.MSG_NOT_FOUND
    assert not _corrects(fake)
    assert len(_remembers(fake)) == 1


# ---------------------------------------------------------------- reach: device and time


async def test_other_device_changes_nothing(hass: HomeAssistant, clock) -> None:
    fake, entry = await _setup(hass)
    await _call(await _api(hass, entry, KITCHEN), "remember", note="The bins go out on Tuesday")
    answer = await _call(await _api(hass, entry, OFFICE), "correct", which="bins")
    assert answer == memory.MSG_NOTHING_RECENT
    assert not _corrects(fake)


@pytest.mark.parametrize(("seconds", "reached"), [(599, True), (601, False)])
async def test_ten_minute_window(hass: HomeAssistant, clock, seconds: int, reached: bool) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="The bins go out on Tuesday")
    clock.t += seconds
    answer = await _call(api, "correct", which="bins")
    assert (answer == memory.MSG_FORGOTTEN) is reached
    assert bool(_corrects(fake)) is reached


async def test_eleventh_entry_pushes_out_the_oldest(hass: HomeAssistant, clock) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    names = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel",
             "india", "juliet", "kilo"]
    for name in names:
        await _call(api, "remember", note=f"The {name} note")
    assert await _call(api, "correct", which="alpha") != memory.MSG_FORGOTTEN
    assert not _corrects(fake)
    assert await _call(api, "correct", which="bravo") == memory.MSG_FORGOTTEN


async def test_corrected_entry_cannot_be_corrected_twice(hass: HomeAssistant, clock) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="The bins go out on Tuesday")
    assert await _call(api, "correct", which="bins") == memory.MSG_FORGOTTEN
    assert await _call(api, "correct", which="bins") == memory.MSG_NOTHING_RECENT
    assert len(_corrects(fake)) == 1


# ---------------------------------------------------------------- choosing among several


async def test_better_match_is_the_only_one_refuted(hass: HomeAssistant, clock) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="The bins go out on Tuesday")
    await _call(api, "remember", note="The dentist is on Tuesday at nine")
    assert await _call(api, "correct", which="the bins on Tuesday") == memory.MSG_FORGOTTEN
    assert _corrects(fake) == [{"chunk_ids": ["n1"], "reason": "forget_command"}]


@pytest.mark.parametrize("which", ["the garden", "Tuesday"], ids=["no shared word", "tie"])
async def test_ambiguous_asks_which_and_changes_nothing(hass: HomeAssistant, clock, which) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="The bins go out on Tuesday")
    await _call(api, "remember", note="The dentist is on Tuesday at nine " + "x" * 80)
    answer = await _call(api, "correct", which=which)
    assert answer.startswith("Which one: ")
    assert "The dentist is on Tuesday at nine" in answer and "The bins go out on Tuesday" in answer
    assert all(len(part) <= 60 for part in answer.removeprefix("Which one: ").split("; "))
    assert not _corrects(fake)


async def test_single_entry_needs_no_shared_word(hass: HomeAssistant, clock) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="The bins go out on Tuesday")
    assert await _call(api, "correct", which="that") == memory.MSG_FORGOTTEN


# ---------------------------------------------------------------- the replacement


async def test_replacement_stored_after_refutation(hass: HomeAssistant, clock) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="The bins go out on Tuesday")
    answer = await _call(api, "correct", which="bins", right="The bins go out on Wednesday")
    assert answer == memory.MSG_REPLACED
    assert _corrects(fake) == [{"chunk_ids": ["n1"], "reason": "forget_command"}]
    names = [n for n, _ in fake.calls]
    assert names.index("memory_correct") < len(names) - 1 - names[::-1].index("remember")
    new = _remembers(fake)[-1]
    assert new == {"content": "The bins go out on Wednesday", "ttl_days": 3650}


@pytest.mark.parametrize(
    "failure", ["error", "nothing flipped"], ids=["vornik error", "refuted_count 0"]
)
async def test_failed_refutation_writes_nothing(hass: HomeAssistant, clock, failure) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="The bins go out on Tuesday")
    if failure == "error":
        fake.fail_on["memory_correct"] = VornikError("SECRET down")
    else:
        fake.flip = False  # already refuted: Vornik flips nothing
    answer = await _call(api, "correct", which="bins", right="The bins go out on Wednesday")
    assert len(_corrects(fake)) == 1
    expected = memory.MSG_UNREACHABLE if failure == "error" else memory.MSG_NOT_FOUND
    assert answer == expected
    assert "SECRET" not in answer
    assert len(_remembers(fake)) == 1


async def test_replacement_failing_is_said(hass: HomeAssistant, clock) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="The bins go out on Tuesday")
    fake.admit = False
    answer = await _call(api, "correct", which="bins", right="The bins go out on Wednesday")
    assert answer == memory.MSG_HALF
    assert len(_corrects(fake)) == 1


async def test_replacement_date_follows_remember(hass: HomeAssistant, clock) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="The dentist is on Monday")
    day = (memory.shift_years(__import__("datetime").date.today(), 11)).isoformat()
    await _call(api, "correct", which="dentist", right="The dentist is on Tuesday", date=day)
    assert "event_time" not in _remembers(fake)[-1]


# ---------------------------------------------------------------- bounds


@pytest.mark.parametrize(("length", "ok"), [(200, True), (201, False), (0, False)])
async def test_which_bound(hass: HomeAssistant, clock, length: int, ok: bool) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="The bins go out on Tuesday")
    answer = await _call(api, "correct", which="b" * length)
    assert (answer == memory.MSG_FORGOTTEN) is ok
    if not ok:
        assert answer == memory.MSG_BAD_WHICH
        assert not _corrects(fake)


@pytest.mark.parametrize(("length", "ok"), [(500, True), (501, False)])
async def test_right_bound(hass: HomeAssistant, clock, length: int, ok: bool) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="The bins go out on Tuesday")
    answer = await _call(api, "correct", which="bins", right="r" * length)
    assert (answer == memory.MSG_REPLACED) is ok
    if not ok:
        assert answer == memory.MSG_TOO_LONG
        assert not _corrects(fake)


async def test_one_call_over_four_seconds(hass: HomeAssistant, clock) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="The bins go out on Tuesday")
    fake.delay = 4.1
    assert await _call(api, "correct", which="bins") == memory.MSG_UNREACHABLE
    assert len([n for n, _ in fake.calls if n == "recent_memory"]) == 1  # no retry


async def test_whole_tool_bounded_at_eight_seconds(hass: HomeAssistant, clock) -> None:
    assert memory.CORRECT_TIMEOUT == 8.0
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="The bins go out on Tuesday")
    fake.delay = 3.0  # recent_memory, memory_correct, remember: 9 s in all
    loop = hass.loop
    start = loop.time()
    answer = await _call(api, "correct", which="bins", right="The bins go out on Wednesday")
    assert loop.time() - start < 8.5
    assert answer == memory.MSG_HALF  # the refutation landed at 6 s; the new note did not


async def test_whole_tool_under_eight_seconds_completes(hass: HomeAssistant, clock) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="The bins go out on Tuesday")
    fake.delay = 2.6  # three calls, 7.8 s
    answer = await _call(api, "correct", which="bins", right="The bins go out on Wednesday")
    assert answer == memory.MSG_REPLACED


# ---------------------------------------------------------------- remember's admission


async def test_remember_not_admitted_is_said_and_not_listed(hass: HomeAssistant, clock) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    fake.admit = False
    assert await _call(api, "remember", note="The bins go out on Tuesday") == memory.MSG_NOT_KEPT
    assert await _call(api, "correct", which="bins") == memory.MSG_NOTHING_RECENT


# ---------------------------------------------------------------- 0.2.1: smoke-test findings


async def test_same_text_written_then_recalled_is_one_entry(hass: HomeAssistant, clock) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="The canary is teal")
    fake.recall_hits = [
        {"chunk_id": "n1", "content": "The canary is teal"},
        {"chunk_id": "h2", "content": "No canary colour is recorded"},
    ]
    await _call(api, "recall", query="canary")
    # Written and recalled, it is one note: no tie with itself.
    assert await _call(api, "correct", which="the canary is teal") == memory.MSG_FORGOTTEN
    assert _corrects(fake) == [{"chunk_ids": ["n1"], "reason": "forget_command"}]


async def test_same_text_keeps_the_known_chunk_id(hass: HomeAssistant, clock) -> None:
    fake, entry = await _setup(hass)
    fake.recall_hits = [{"chunk_id": "h7", "content": "The cleaner comes on Fridays"}]
    api = await _api(hass, entry)
    await _call(api, "recall", query="cleaner")
    await _call(api, "remember", note="The cleaner comes on Fridays")
    await _call(api, "remember", note="The bins go out on Tuesday")
    assert await _call(api, "correct", which="cleaner Fridays") == memory.MSG_FORGOTTEN
    assert _corrects(fake) == [{"chunk_ids": ["h7"], "reason": "forget_command"}]
    assert not [n for n, _ in fake.calls if n == "recent_memory"]


def test_right_is_only_what_the_speaker_said() -> None:
    from custom_components.vornik.memory_api import CorrectTool

    keys = {str(k): k for k in CorrectTool.parameters.schema}
    text = keys["right"].description.lower()
    assert "only" in text and "said" in text


async def test_outcome_is_logged_with_ids_only(hass: HomeAssistant, clock, caplog) -> None:
    fake, entry = await _setup(hass)
    fake.recall_hits = [{"chunk_id": "h7", "content": "The cleaner comes on Fridays"}]
    api = await _api(hass, entry)
    await _call(api, "recall", query="cleaner")
    caplog.set_level("INFO", logger="custom_components.vornik")
    await _call(api, "correct", which="cleaner")
    logged = [r.getMessage() for r in caplog.records if r.name.startswith("custom_components.vornik")]
    assert any("h7" in m and "refuted 1" in m for m in logged), logged
    assert not any("cleaner" in m.lower() or "sk-vornik" in m for m in logged)


async def test_not_found_is_logged(hass: HomeAssistant, clock, caplog) -> None:
    fake, entry = await _setup(hass)
    api = await _api(hass, entry)
    await _call(api, "remember", note="The bins go out on Tuesday")
    fake.notes.clear()
    caplog.set_level("INFO", logger="custom_components.vornik")
    await _call(api, "correct", which="bins")
    logged = [r.getMessage() for r in caplog.records if r.name.startswith("custom_components.vornik")]
    assert any("correct" in m and "not found" in m for m in logged), logged


@pytest.mark.parametrize("admit", [True, False])
async def test_replacement_outcome_is_logged(hass: HomeAssistant, clock, caplog, admit) -> None:
    fake, entry = await _setup(hass)
    fake.recall_hits = [{"chunk_id": "h7", "content": "The cleaner comes on Fridays"}]
    api = await _api(hass, entry)
    await _call(api, "recall", query="cleaner")
    fake.admit = admit
    caplog.set_level("INFO", logger="custom_components.vornik")
    await _call(api, "correct", which="cleaner", right="The cleaner comes on Thursdays")
    logged = [r.getMessage() for r in caplog.records if r.name.startswith("custom_components.vornik")]
    want = "replacement noted" if admit else "replacement not noted"
    assert any(m == f"correct: chunk h7 {want}" for m in logged), logged


def test_correct_description_explains_merging() -> None:
    from custom_components.vornik.memory_api import CorrectTool

    text = CorrectTool.description.lower()
    assert "merge" in text and "one call per note" in text
    assert "first" in text and "right" in text
