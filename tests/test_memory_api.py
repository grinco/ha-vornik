"""The two-tool memory API (household design §4.4, §10).

Every bound is tested on both sides of it. The fake Vornik stands in for the
companion MCP endpoint; nothing here reaches a real Vornik.
"""

import asyncio
from datetime import date, datetime, timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir, llm
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.vornik import memory
from custom_components.vornik.client import VornikError
from custom_components.vornik.const import DOMAIN

from .conftest import FakeVornik, setup_entry

MEMORY_TOOLS = ["recall", "remember", "recent_memory", "memory_list", "delegate", "status"]
BROKER_TOOLS = ["delegate", "status", "result", "list", "cancel", "catalog"]


async def _api(hass: HomeAssistant, entry: MockConfigEntry) -> llm.APIInstance:
    ctx = llm.LLMContext(
        platform="test", context=None, language="en", assistant="conversation", device_id=None
    )
    return await llm.async_get_api(hass, f"{DOMAIN}-memory-{entry.entry_id}", ctx)


async def _call(api: llm.APIInstance, tool: str, **args) -> str:
    result = await api.async_call_tool(llm.ToolInput(tool_name=tool, tool_args=args))
    return result.data["result"]


# ---------------------------------------------------------------- which key registers the API


async def test_memory_key_registers_exactly_three_tools(hass: HomeAssistant) -> None:
    fake = FakeVornik(MEMORY_TOOLS)
    entry = await setup_entry(hass, fake)
    api = await _api(hass, entry)
    assert sorted(t.name for t in api.tools) == ["correct", "recall", "remember"]
    assert api.api.name == "Vornik memory"


@pytest.mark.parametrize(
    "tools", [["recall", "recent_memory", "delegate"], ["delegate", "status", "list"]],
    ids=["no remember", "no catalog"],
)
async def test_other_key_registers_no_api_and_one_issue(hass: HomeAssistant, tools) -> None:
    fake = FakeVornik(tools)
    entry = await setup_entry(hass, fake)
    assert f"{DOMAIN}-memory-{entry.entry_id}" not in {a.id for a in llm.async_get_apis(hass)}
    issues = [i for (d, _), i in ir.async_get(hass).issues.items() if d == DOMAIN]
    assert len(issues) == 1
    # A reload does not raise a second one.
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert len([1 for (d, _) in ir.async_get(hass).issues if d == DOMAIN]) == 1


# ---------------------------------------------------------------- remember


async def test_remember_always_sends_ten_years(hass: HomeAssistant) -> None:
    fake = FakeVornik(MEMORY_TOOLS)
    api = await _api(hass, await setup_entry(hass, fake))
    assert await _call(api, "remember", note="The boiler was serviced") == memory.MSG_NOTED
    name, args = fake.calls[-1]
    assert name == "remember"
    assert args["ttl_days"] == 3650
    assert args["content"] == "The boiler was serviced"
    assert "event_time" not in args


@pytest.mark.parametrize(
    ("offset", "sent"),
    [("year_back", True), ("year_back_minus_1", False), ("ten_ahead", True), ("ten_ahead_plus_1", False)],
)
async def test_remember_date_range(hass: HomeAssistant, offset: str, sent: bool) -> None:
    today = dt_util.now().date()
    back = memory.shift_years(today, -1)
    ahead = memory.shift_years(today, 10)
    day = {
        "year_back": back,
        "year_back_minus_1": back - timedelta(days=1),
        "ten_ahead": ahead,
        "ten_ahead_plus_1": ahead + timedelta(days=1),
    }[offset]
    fake = FakeVornik(MEMORY_TOOLS)
    api = await _api(hass, await setup_entry(hass, fake))
    assert await _call(api, "remember", note="bins", date=day.isoformat()) == memory.MSG_NOTED
    args = fake.calls[-1][1]
    assert (args.get("event_time") == day.isoformat()) is sent
    assert args["content"] == "bins"


@pytest.mark.parametrize("value", ["next Friday", "2026-02-30", "2026-12-13T18:00"])
async def test_remember_unparseable_date_still_keeps_note(hass: HomeAssistant, value: str) -> None:
    fake = FakeVornik(MEMORY_TOOLS)
    api = await _api(hass, await setup_entry(hass, fake))
    assert await _call(api, "remember", note="bins", date=value) == memory.MSG_NOTED
    assert fake.calls[-1][1]["content"] == "bins"
    assert "event_time" not in fake.calls[-1][1]


@pytest.mark.parametrize(("length", "ok"), [(500, True), (501, False)])
async def test_remember_note_bound(hass: HomeAssistant, length: int, ok: bool) -> None:
    fake = FakeVornik(MEMORY_TOOLS)
    api = await _api(hass, await setup_entry(hass, fake))
    answer = await _call(api, "remember", note="n" * length)
    if ok:
        assert answer == memory.MSG_NOTED
        assert fake.calls[-1][1]["content"] == "n" * length
    else:
        assert answer == memory.MSG_TOO_LONG
        assert not [c for c in fake.calls if c[0] == "remember"]


async def test_remember_empty_note_refused(hass: HomeAssistant) -> None:
    fake = FakeVornik(MEMORY_TOOLS)
    api = await _api(hass, await setup_entry(hass, fake))
    assert await _call(api, "remember", note="   ") == memory.MSG_TOO_LONG
    assert not [c for c in fake.calls if c[0] == "remember"]


# ---------------------------------------------------------------- recall


@pytest.mark.parametrize(("query", "sent"), [("q" * 200, True), ("q" * 201, False), ("  ", False)])
async def test_recall_query_bound(hass: HomeAssistant, query: str, sent: bool) -> None:
    fake = FakeVornik(MEMORY_TOOLS)
    api = await _api(hass, await setup_entry(hass, fake))
    answer = await _call(api, "recall", query=query)
    recalls = [c for c in fake.calls if c[0] == "recall"]
    if sent:
        assert recalls[-1][1] == {"query": query, "limit": 5}
    else:
        assert answer == memory.MSG_BAD_QUERY
        assert not recalls


def _hit(content: str, days_ago: int) -> dict:
    when = dt_util.now() - timedelta(days=days_ago)
    return {"content": content, "created_at": when.isoformat()}


async def test_recall_three_hits_at_600_all_returned(hass: HomeAssistant) -> None:
    # "2 days ago: " is 12 characters; 3 lines + 2 newlines = 600 exactly.
    fake = FakeVornik(MEMORY_TOOLS)
    fake.recall_hits = [_hit("a" * 188, 2), _hit("b" * 187, 2), _hit("c" * 187, 2)]
    api = await _api(hass, await setup_entry(hass, fake))
    answer = await _call(api, "recall", query="x")
    assert len(answer) == 600
    assert answer.count("\n") == 2
    assert answer.endswith("c" * 187)


async def test_recall_five_short_hits_all_returned_sixth_dropped(hass: HomeAssistant) -> None:
    # 0.2.2: five facts about one subject must reach the model together.
    fake = FakeVornik(MEMORY_TOOLS)
    fake.recall_hits = [_hit(f"fact {n}", 2) for n in "abcdef"]
    api = await _api(hass, await setup_entry(hass, fake))
    answer = await _call(api, "recall", query="x")
    assert answer.count("\n") == 4
    assert "fact e" in answer and "fact f" not in answer


async def test_recall_five_hits_at_600_all_returned(hass: HomeAssistant) -> None:
    # 5 lines of 12 + 107 or 108 characters, + 4 newlines = 600 exactly.
    fake = FakeVornik(MEMORY_TOOLS)
    fake.recall_hits = [_hit(c * (108 if c == "a" else 107), 2) for c in "abcde"]
    api = await _api(hass, await setup_entry(hass, fake))
    answer = await _call(api, "recall", query="x")
    assert len(answer) == 600
    assert answer.endswith("e" * 107)


async def test_recall_one_over_600_drops_the_third_whole(hass: HomeAssistant) -> None:
    fake = FakeVornik(MEMORY_TOOLS)
    fake.recall_hits = [_hit("a" * 188, 2), _hit("b" * 187, 2), _hit("c" * 188, 2)]
    api = await _api(hass, await setup_entry(hass, fake))
    answer = await _call(api, "recall", query="x")
    assert "c" not in answer
    assert answer == "2 days ago: " + "a" * 188 + "\n2 days ago: " + "b" * 187


@pytest.mark.parametrize(("length", "cut"), [(588, False), (589, True)])
async def test_recall_first_line_600_straddle(hass: HomeAssistant, length: int, cut: bool) -> None:
    # "2 days ago: " is 12 characters: 588 makes a line of 600, 589 one of 601.
    fake = FakeVornik(MEMORY_TOOLS)
    fake.recall_hits = [_hit("a" * length, 2)]
    api = await _api(hass, await setup_entry(hass, fake))
    answer = await _call(api, "recall", query="x")
    assert len(answer) == 600
    assert answer.endswith("…") is cut


async def test_recall_first_line_599_drops_second_whole(hass: HomeAssistant) -> None:
    fake = FakeVornik(MEMORY_TOOLS)
    fake.recall_hits = [_hit("a" * 587, 2), _hit("b", 2)]
    api = await _api(hass, await setup_entry(hass, fake))
    answer = await _call(api, "recall", query="x")
    assert answer == "2 days ago: " + "a" * 587


async def test_api_prompt_only_with_api(hass: HomeAssistant) -> None:
    fake = FakeVornik(MEMORY_TOOLS)
    entry = await setup_entry(hass, fake)
    api = await _api(hass, entry)
    assert "remember" in api.api_prompt and "recall" in api.api_prompt
    assert len(api.api_prompt.split()) <= 250  # measured, design rev 44
    # 0.2.2: a fact recall did not return is not found, never "you didn't say it".
    assert "say you have no note" in api.api_prompt and "weren't told" in api.api_prompt
    # 0.2.3 (operator): recall every time before answering about the household.
    assert api.api_prompt.startswith("Always use recall before answering about the household")
    assert "merge" in api.api_prompt


async def test_recall_long_single_hit_is_cut_to_600(hass: HomeAssistant) -> None:
    fake = FakeVornik(MEMORY_TOOLS)
    fake.recall_hits = [_hit("a" * 700, 2)]
    api = await _api(hass, await setup_entry(hass, fake))
    answer = await _call(api, "recall", query="x")
    assert len(answer) == 600
    assert answer.endswith("…")


async def test_recall_nothing_found(hass: HomeAssistant) -> None:
    fake = FakeVornik(MEMORY_TOOLS)
    fake.recall_hits = []
    api = await _api(hass, await setup_entry(hass, fake))
    assert await _call(api, "recall", query="x") == memory.MSG_NONE


async def test_recall_age_prefers_event_time(hass: HomeAssistant) -> None:
    fake = FakeVornik(MEMORY_TOOLS)
    old = (dt_util.now() - timedelta(days=1)).date().isoformat()
    fake.recall_hits = [{"content": "c", "created_at": dt_util.now().isoformat(), "event_time": old}]
    api = await _api(hass, await setup_entry(hass, fake))
    assert await _call(api, "recall", query="x") == "yesterday: c"


@pytest.mark.parametrize(
    ("days", "words"), [(0, "today"), (1, "yesterday"), (13, "13 days ago")]
)
def test_age_words_recent(days: int, words: str) -> None:
    now = datetime(2026, 12, 14, 12, 0, tzinfo=dt_util.UTC)
    assert memory.age_words(now - timedelta(days=days), now) == words


def test_age_words_older() -> None:
    now = datetime(2026, 12, 14, 12, 0, tzinfo=dt_util.UTC)
    assert memory.age_words(datetime(2026, 3, 2, tzinfo=dt_util.UTC), now) == "in March"
    assert memory.age_words(datetime(2025, 3, 2, tzinfo=dt_util.UTC), now) == "in March 2025"
    assert memory.age_words(now - timedelta(days=14), now) == "in November"


def test_shift_years_leap_day() -> None:
    assert memory.shift_years(date(2028, 2, 29), -1) == date(2027, 2, 28)


# ---------------------------------------------------------------- time and errors


@pytest.mark.parametrize(("delay", "answered"), [(3.9, True), (4.1, False)])
async def test_four_second_bound(hass: HomeAssistant, delay: float, answered: bool) -> None:
    assert memory.TIMEOUT == 4.0
    fake = FakeVornik(MEMORY_TOOLS)
    fake.recall_hits = [_hit("found", 1)]
    api = await _api(hass, await setup_entry(hass, fake))
    fake.delay = delay
    answer = await _call(api, "recall", query="x")
    assert (answer == "yesterday: found") is answered
    if not answered:
        assert answer == memory.MSG_UNREACHABLE
    assert len([c for c in fake.calls if c[0] == "recall"]) == 1  # no retry


@pytest.mark.parametrize("tool", ["recall", "remember"])
async def test_vornik_error_text_never_returned(hass: HomeAssistant, tool: str) -> None:
    fake = FakeVornik(MEMORY_TOOLS)
    api = await _api(hass, await setup_entry(hass, fake))
    fake.error = VornikError("SECRET-INTERNAL: project household gate refused key abc")
    args = {"query": "x"} if tool == "recall" else {"note": "x"}
    answer = await _call(api, tool, **args)
    assert answer == memory.MSG_UNREACHABLE
    assert "SECRET" not in answer


async def test_unexpected_exception_is_unreachable(hass: HomeAssistant) -> None:
    fake = FakeVornik(MEMORY_TOOLS)
    api = await _api(hass, await setup_entry(hass, fake))
    fake.error = RuntimeError("boom")
    assert await _call(api, "recall", query="x") == memory.MSG_UNREACHABLE


async def test_unload_unregisters_api(hass: HomeAssistant) -> None:
    fake = FakeVornik(MEMORY_TOOLS)
    entry = await setup_entry(hass, fake)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert f"{DOMAIN}-memory-{entry.entry_id}" not in {a.id for a in llm.async_get_apis(hass)}


async def test_setup_retries_when_tools_list_fails(hass: HomeAssistant) -> None:
    fake = FakeVornik(MEMORY_TOOLS)
    fake.list_error = VornikError("down")
    entry = await setup_entry(hass, fake, expect_loaded=False)
    from homeassistant.config_entries import ConfigEntryState

    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_fake_delay_is_real_wall_clock() -> None:
    """Guard: the bound tests rely on real sleeping, not a frozen clock."""
    start = asyncio.get_running_loop().time()
    await asyncio.sleep(0.05)
    assert asyncio.get_running_loop().time() - start >= 0.05


def test_recall_description_names_people_and_dates() -> None:
    # 0.2.3: asked how old everyone is, the model answered from the device list
    # without recalling; the description says what recall covers.
    from custom_components.vornik.memory_api import RecallTool

    text = RecallTool.description.lower()
    assert all(w in text for w in ("people", "ages", "birthdays", "plans"))


async def test_recall_logs_hit_count_without_query(hass: HomeAssistant, caplog) -> None:
    fake = FakeVornik(MEMORY_TOOLS)
    fake.recall_hits = [_hit("the plumber comes on Friday", 2)]
    api = await _api(hass, await setup_entry(hass, fake))
    caplog.set_level("INFO", logger="custom_components.vornik")
    await _call(api, "recall", query="plumber visit")
    logged = [r.getMessage() for r in caplog.records if r.name.startswith("custom_components.vornik")]
    assert "recall: 1 hits" in logged, logged
    assert not any("plumber" in m for m in logged)
