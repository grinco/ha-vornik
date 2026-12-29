"""Is someone in the room? Home Assistant's own sensors decide, Magic Areas not needed (#39)."""

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import setup_entry
from .test_work import NIGHT, NOT_FRESH, OPTIONS, PRESENCE, FakeWork, _mgr, _push, _start, house  # noqa: F401

MOTION = "binary_sensor.room_motion"
DESK = "binary_sensor.room_desk"


@pytest.fixture
def plain(hass: HomeAssistant, house):  # noqa: F811
    """The house without Magic Areas."""
    er.async_get(hass).async_remove(PRESENCE)
    hass.states.async_remove(PRESENCE)
    return house


def _sensor(hass: HomeAssistant, entity_id: str, area: str, device_class: str, state: str | None, *,
            on_device: bool = False, own_area: str | None = None) -> None:
    """A binary_sensor in the area: placed there itself, or through its device."""
    entreg, name = er.async_get(hass), entity_id.split(".")[1]
    device_id = None
    if on_device:
        other = MockConfigEntry(domain="test")
        other.add_to_hass(hass)
        devreg = dr.async_get(hass)
        device_id = devreg.async_get_or_create(config_entry_id=other.entry_id, identifiers={("test", name)}).id
        devreg.async_update_device(device_id, area_id=area)
    ent = entreg.async_get_or_create("binary_sensor", "test", name, suggested_object_id=name,
                                     device_id=device_id, original_device_class=device_class,
                                     original_name=name)
    assert ent.entity_id == entity_id
    if own_area or not on_device:
        entreg.async_update_entity(entity_id, area_id=own_area or area)
    if state is not None:
        hass.states.async_set(entity_id, state)


async def _hold(hass: HomeAssistant, hass_client_no_auth, freezer):
    """A result held at 06:00; the caller then ends the night."""
    freezer.move_to(dt_util.as_utc(dt_util.now().replace(hour=6, minute=0, second=0, microsecond=0)))
    fake = FakeWork()
    entry = await setup_entry(hass, fake, options=OPTIONS)
    client = await hass_client_no_auth()
    await _start(hass, entry)
    [e] = _mgr(entry).entries.values()
    hass.states.async_set(NIGHT, "armed_night")
    freezer.tick(NOT_FRESH)
    fake.finish("task_1")
    await _push(hass, client, entry, e.push_token, {"task_id": "task_1", "state": "completed"})
    assert e.state == "held"
    return entry, e


async def _set(hass: HomeAssistant, entity_id: str, state: str) -> None:
    hass.states.async_set(entity_id, state)
    await hass.async_block_till_done()


@pytest.mark.parametrize("on_device", [False, True])
@pytest.mark.parametrize("device_class", ["occupancy", "presence", "motion"])
async def test_a_sensor_in_the_area_announces(
    hass: HomeAssistant, plain, hass_client_no_auth, freezer, device_class: str, on_device: bool
) -> None:
    _sensor(hass, MOTION, plain["area"], device_class, "on", on_device=on_device)
    _, e = await _hold(hass, hass_client_no_auth, freezer)
    await _set(hass, NIGHT, "disarmed")
    assert e.state == "delivered" and len(plain["announce"]) == 1 and plain["phone"] == []


async def test_an_empty_room_is_held_until_any_sensor_turns_on(
    hass: HomeAssistant, plain, hass_client_no_auth, freezer
) -> None:
    _sensor(hass, MOTION, plain["area"], "motion", "off", on_device=True)
    _sensor(hass, DESK, plain["area"], "occupancy", "off")
    _, e = await _hold(hass, hass_client_no_auth, freezer)
    await _set(hass, NIGHT, "disarmed")
    assert e.state == "held" and plain["announce"] == [] and plain["phone"] == []
    await _set(hass, MOTION, "on")  # the change itself is heard; no tick
    assert e.state == "delivered" and len(plain["announce"]) == 1 and plain["phone"] == []


async def test_an_empty_room_still_goes_to_the_phone_at_nine(
    hass: HomeAssistant, plain, hass_client_no_auth, freezer
) -> None:
    _sensor(hass, MOTION, plain["area"], "motion", "off")
    entry, e = await _hold(hass, hass_client_no_auth, freezer)
    await _set(hass, NIGHT, "disarmed")
    freezer.tick(timedelta(hours=3))
    await _mgr(entry).async_tick()
    assert e.state == "delivered" and plain["announce"] == [] and len(plain["phone"]) == 1


async def test_a_dead_sensor_does_not_hide_a_live_one(
    hass: HomeAssistant, plain, hass_client_no_auth, freezer
) -> None:
    _sensor(hass, DESK, plain["area"], "occupancy", "unavailable")
    _sensor(hass, MOTION, plain["area"], "motion", "off")
    _, e = await _hold(hass, hass_client_no_auth, freezer)
    await _set(hass, NIGHT, "disarmed")
    assert e.state == "held"
    await _set(hass, MOTION, "on")
    assert e.state == "delivered" and len(plain["announce"]) == 1 and plain["phone"] == []


@pytest.mark.parametrize("case", ["none", "door", "not a binary_sensor", "moved", "unavailable", "no state"])
async def test_a_room_that_cannot_tell_goes_to_the_phone(
    hass: HomeAssistant, plain, hass_client_no_auth, freezer, case: str
) -> None:
    from homeassistant.helpers import area_registry as ar

    if case == "door":
        _sensor(hass, MOTION, plain["area"], "door", "on")
    elif case == "not a binary_sensor":
        ent = er.async_get(hass).async_get_or_create("sensor", "test", "s", suggested_object_id="room_motion",
                                                     original_device_class="motion", original_name="s")
        er.async_get(hass).async_update_entity(ent.entity_id, area_id=plain["area"])
        hass.states.async_set(ent.entity_id, "on")
    elif case == "moved":  # the device is in the room, but the sensor was given another area
        hall = ar.async_get(hass).async_create("Hall").id
        _sensor(hass, MOTION, plain["area"], "motion", "on", on_device=True, own_area=hall)
    elif case == "unavailable":
        _sensor(hass, MOTION, plain["area"], "motion", "unavailable")
    elif case == "no state":
        _sensor(hass, MOTION, plain["area"], "motion", None)
    _, e = await _hold(hass, hass_client_no_auth, freezer)
    await _set(hass, NIGHT, "disarmed")
    assert e.state == "delivered" and plain["announce"] == [] and len(plain["phone"]) == 1


async def test_a_device_class_the_user_set_counts(
    hass: HomeAssistant, plain, hass_client_no_auth, freezer
) -> None:
    _sensor(hass, MOTION, plain["area"], "door", "on")
    er.async_get(hass).async_update_entity(MOTION, device_class="occupancy")
    _, e = await _hold(hass, hass_client_no_auth, freezer)
    await _set(hass, NIGHT, "disarmed")
    assert e.state == "delivered" and len(plain["announce"]) == 1 and plain["phone"] == []


async def test_magic_areas_decides_alone_when_installed(
    hass: HomeAssistant, house, hass_client_no_auth, freezer  # noqa: F811
) -> None:
    _sensor(hass, MOTION, house["area"], "motion", "on")
    hass.states.async_set(PRESENCE, "off")
    _, e = await _hold(hass, hass_client_no_auth, freezer)
    await _set(hass, NIGHT, "disarmed")
    assert e.state == "held" and house["announce"] == []
    await _set(hass, PRESENCE, "on")
    assert e.state == "delivered" and len(house["announce"]) == 1
