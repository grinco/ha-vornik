"""One-off work at a later time: the integration's own timer (design §6.9, stage 3 §8.4)."""

from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.vornik.client import VornikToolError

from .conftest import setup_entry
from .test_work import OPTIONS, SAT, FakeWork, _api, _call, _mgr, _start, house  # noqa: F401 - house is a fixture

T0 = "2026-12-15 18:00:00+00:00"


def _at(minutes: float) -> str:
    """A local wall-clock time `minutes` from now, as the model writes it (no offset)."""
    return (dt_util.now() + timedelta(minutes=minutes)).replace(tzinfo=None).isoformat(timespec="minutes")


async def _later(hass, entry, minutes: float, **kw) -> str:
    return await _start(hass, entry, at=_at(minutes), **kw)


async def _tick(entry, freezer, delta: timedelta) -> None:
    freezer.tick(delta)
    await _mgr(entry).async_tick()


async def test_scheduled_work_starts_at_its_time_and_counts_then(hass: HomeAssistant, house, freezer) -> None:
    freezer.move_to(T0)
    fake = FakeWork()
    entry = await setup_entry(hass, fake, options=OPTIONS)
    answer = await _later(hass, entry, 90)
    assert answer.startswith("Scheduled:"), answer
    [e] = _mgr(entry).entries.values()
    assert e.state == "scheduled" and not fake.delegations() and _mgr(entry)._count == 0
    await _tick(entry, freezer, timedelta(minutes=90) - timedelta(seconds=1))
    assert not fake.delegations()
    await _tick(entry, freezer, timedelta(seconds=1))
    [d] = fake.delegations()
    assert d["prompt"] == "find flights to Lisbon in May" and d["task_type"] == e.run_ref
    assert e.state == "running" and _mgr(entry)._count == 1
    assert e.started == dt_util.utcnow().timestamp()  # the give-up clock counts from the real start
    assert e.request is None  # the words are not kept once sent
    assert e.deliver == "room" and e.satellite == SAT


async def test_only_two_minutes_to_seven_days_ahead(hass: HomeAssistant, house, freezer) -> None:
    freezer.move_to(T0)
    fake = FakeWork()
    entry = await setup_entry(hass, fake, options=OPTIONS)
    for bad in (_at(1), _at(-30), _at(7 * 24 * 60 + 1), "tomorrow at eight", "", "2026-13-40T08:00"):
        assert (await _start(hass, entry, at=bad)).startswith("Not started:"), bad
    assert not _mgr(entry).entries
    assert (await _later(hass, entry, 2)).startswith("Scheduled:")
    assert (await _later(hass, entry, 7 * 24 * 60)).startswith("Scheduled:")


async def test_a_time_with_an_offset_is_taken_as_given(hass: HomeAssistant, house, freezer) -> None:
    freezer.move_to(T0)
    entry = await setup_entry(hass, FakeWork(), options=OPTIONS)
    assert (await _start(hass, entry, at="2026-12-15T20:00:00+00:00")).startswith("Scheduled:")
    [e] = _mgr(entry).entries.values()
    assert e.due == dt_util.parse_datetime("2026-12-15T20:00:00+00:00").timestamp()


async def test_the_day_bound_is_checked_at_the_start_time(hass: HomeAssistant, house, freezer) -> None:
    freezer.move_to(T0)
    fake = FakeWork()
    entry = await setup_entry(hass, fake, options={**OPTIONS, "tasks_per_day": 1})
    assert (await _start(hass, entry)).startswith("Started:")  # today's one task
    assert (await _later(hass, entry, 60)).startswith("Scheduled:")  # not refused now
    await _tick(entry, freezer, timedelta(minutes=60))
    assert len(fake.delegations()) == 1
    e = [x for x in _mgr(entry).entries.values() if x.state != "running"][0]
    assert e.state == "missed"
    assert len(house["phone"]) == 1 and "wasn't started" in house["phone"][0].data["message"]


async def test_a_restart_keeps_it(hass: HomeAssistant, house, freezer) -> None:
    freezer.move_to(T0)
    fake = FakeWork()
    entry = await setup_entry(hass, fake, options=OPTIONS)
    await _later(hass, entry, 30)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    [e] = _mgr(entry).entries.values()
    assert e.state == "scheduled"
    await _tick(entry, freezer, timedelta(minutes=89))  # Home Assistant was down; 59 min late
    assert len(fake.delegations()) == 1 and e.state == "running"


async def test_more_than_an_hour_late_is_dropped_and_told(hass: HomeAssistant, house, freezer) -> None:
    freezer.move_to(T0)
    fake = FakeWork()
    entry = await setup_entry(hass, fake, options=OPTIONS)
    await _later(hass, entry, 30)
    await _tick(entry, freezer, timedelta(minutes=91))
    [e] = _mgr(entry).entries.values()
    assert e.state == "missed" and not fake.delegations()
    assert len(house["phone"]) == 1 and "wasn't started" in house["phone"][0].data["message"]
    await _tick(entry, freezer, timedelta(minutes=1))
    assert len(house["phone"]) == 1  # told once


async def test_cancel_before_the_time_never_calls_vornik(hass: HomeAssistant, house, freezer) -> None:
    freezer.move_to(T0)
    fake = FakeWork()
    entry = await setup_entry(hass, fake, options=OPTIONS)
    await _later(hass, entry, 30, request="check the pharmacy hours")
    api = await _api(hass, entry, hass.data["_test_devices"]["sat"])
    answer = await _call(api, "cancel_work", which="check the pharmacy hours")
    assert answer.startswith("Cancelled"), answer
    assert not [n for n, _ in fake.calls if n == "cancel"]
    await _tick(entry, freezer, timedelta(minutes=30))
    assert not fake.delegations()
    [e] = _mgr(entry).entries.values()
    assert e.state == "cancelled" and e.request is None


async def test_at_most_five_waiting(hass: HomeAssistant, house, freezer) -> None:
    freezer.move_to(T0)
    entry = await setup_entry(hass, FakeWork(), options=OPTIONS)
    for i in range(5):
        assert (await _later(hass, entry, 30 + i, request=f"check thing {i}")).startswith("Scheduled:")
    assert (await _later(hass, entry, 40, request="one more")).startswith("Not started:")
    # One that has started no longer counts.
    await _tick(entry, freezer, timedelta(minutes=30))
    assert (await _later(hass, entry, 40, request="one more")).startswith("Scheduled:")


async def test_status_and_result_say_when(hass: HomeAssistant, house, freezer) -> None:
    freezer.move_to(T0)
    entry = await setup_entry(hass, FakeWork(), options=OPTIONS)
    await _later(hass, entry, 120)
    status = await _mgr(entry).async_status_text()
    assert "scheduled for" in status
    assert "scheduled for" in await _mgr(entry).async_result_text("latest")


async def test_the_device_list_applies_when_scheduling(hass: HomeAssistant, house, freezer) -> None:
    freezer.move_to(T0)
    entry = await setup_entry(hass, FakeWork(), options={**OPTIONS, "work_devices": [hass.data["_test_devices"]["kid"]]})
    assert (await _later(hass, entry, 30)).startswith("Not started:")
    assert not _mgr(entry).entries


async def test_a_workflow_gone_by_the_time_is_told(hass: HomeAssistant, house, freezer) -> None:
    freezer.move_to(T0)
    fake = FakeWork()
    entry = await setup_entry(hass, fake, options=OPTIONS)
    await _later(hass, entry, 30, workflow="mail-triage")
    fake.workflows = [w for w in fake.workflows if w["id"] != "mail-triage"]
    await _mgr(entry).async_refresh_catalog()
    await _tick(entry, freezer, timedelta(minutes=30))
    [e] = _mgr(entry).entries.values()
    assert e.state == "missed" and not fake.delegations() and len(house["phone"]) == 1


async def test_a_refused_push_at_the_time_is_told(hass: HomeAssistant, house, freezer) -> None:
    from custom_components.vornik.work_manager import REFUSED_BEFORE_CREATE

    freezer.move_to(T0)
    fake = FakeWork()
    entry = await setup_entry(hass, fake, options=OPTIONS)
    await _later(hass, entry, 30)
    fake.fail_on["delegate"] = VornikToolError(REFUSED_BEFORE_CREATE + " notify.url")
    await _tick(entry, freezer, timedelta(minutes=30))
    assert len(house["phone"]) == 1 and "wasn't started" in house["phone"][0].data["message"]
    assert _mgr(entry)._count == 0 and not _mgr(entry).entries  # as for an immediate start


async def test_a_one_off_for_tomorrow_uses_tomorrows_bound(hass: HomeAssistant, house, freezer) -> None:
    freezer.move_to(dt_util.as_utc(dt_util.now().replace(hour=20, minute=0, second=0, microsecond=0)))
    fake = FakeWork()
    entry = await setup_entry(hass, fake, options={**OPTIONS, "tasks_per_day": 1})
    assert (await _start(hass, entry)).startswith("Started:")  # today's one task
    assert (await _later(hass, entry, 12 * 60)).startswith("Scheduled:")  # 08:00 tomorrow
    await _tick(entry, freezer, timedelta(hours=12))
    assert len(fake.delegations()) == 2
    assert not [c for c in house["phone"] if "wasn't started" in c.data["message"]]


async def test_send_to_phone_says_it_has_not_started(hass: HomeAssistant, house, freezer) -> None:
    freezer.move_to(T0)
    entry = await setup_entry(hass, FakeWork(), options=OPTIONS)
    await _later(hass, entry, 120)
    assert "scheduled for" in await _mgr(entry).async_send_to_phone("latest")
    assert house["phone"] == []
