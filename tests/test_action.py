"""The action vornik.start_work (design §6.8): automations start work through the stage 2 path."""

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.vornik.const import DOMAIN

from .conftest import setup_entry
from .test_work import OPTIONS, SAT, FakeWork, _mgr, _push, house  # noqa: F401 - house is a fixture


async def _act(hass: HomeAssistant, **data):
    return await hass.services.async_call(DOMAIN, "start_work", data, blocking=True, return_response=True)


async def test_phone_route_by_default(hass: HomeAssistant, house, hass_client_no_auth) -> None:
    fake = FakeWork()
    entry = await setup_entry(hass, fake, options=OPTIONS)
    out = await _act(hass, request="check the price of oat milk")
    assert out["started"] is True and out["result"].startswith("Started:")
    [e] = _mgr(entry).entries.values()
    assert e.deliver == "phone" and e.satellite is None
    fake.finish("task_1")
    await _push(hass, await hass_client_no_auth(), entry, e.push_token, {"task_id": "task_1", "state": "completed"})
    assert house["announce"] == [] and len(house["phone"]) == 1


async def test_satellite_route_speaks_in_its_room(hass: HomeAssistant, house, hass_client_no_auth) -> None:
    fake = FakeWork()
    entry = await setup_entry(hass, fake, options=OPTIONS)
    out = await _act(hass, request="what is on at the cinema", satellite=SAT)
    assert out["started"] is True
    [e] = _mgr(entry).entries.values()
    assert e.deliver == "room" and e.satellite == SAT and e.area == house["area"]
    fake.finish("task_1")
    await _push(hass, await hass_client_no_auth(), entry, e.push_token, {"task_id": "task_1", "state": "completed"})
    assert len(house["announce"]) == 1


async def test_the_device_list_does_not_apply(hass: HomeAssistant, house) -> None:
    fake = FakeWork()
    only_kid = {**OPTIONS, "work_devices": [hass.data["_test_devices"]["kid"]]}
    await setup_entry(hass, fake, options=only_kid)
    assert (await _act(hass, request="check the weather", satellite=SAT))["started"] is True


async def test_a_phone_only_workflow_is_never_spoken(hass: HomeAssistant, house) -> None:
    fake = FakeWork()
    entry = await setup_entry(hass, fake, options={**OPTIONS, "phone_only": ["mail-triage"]})
    await _act(hass, request="triage the mailbox", workflow="mail-triage", satellite=SAT)
    [e] = _mgr(entry).entries.values()
    assert e.deliver == "phone"


async def test_a_refusal_answers_without_raising(hass: HomeAssistant, house) -> None:
    fake = FakeWork()
    await setup_entry(hass, fake, options={**OPTIONS, "tasks_per_day": 1})
    assert (await _act(hass, request="first"))["started"] is True
    out = await _act(hass, request="second")
    assert out["started"] is False and out["result"].startswith("Not started:")
    assert len(fake.delegations()) == 1
    # Without a response the call still succeeds.
    await hass.services.async_call(DOMAIN, "start_work", {"request": "third"}, blocking=True)


async def test_a_satellite_that_is_not_one_is_refused(hass: HomeAssistant, house) -> None:
    import probatio

    await setup_entry(hass, FakeWork(), options=OPTIONS)
    with pytest.raises(probatio.Invalid):  # the action's schema, as for any Home Assistant action
        await _act(hass, request="check", satellite="light.kitchen")


async def test_work_off_or_no_entry_is_refused(hass: HomeAssistant, house) -> None:
    await setup_entry(hass, FakeWork(), options={**OPTIONS, "work_enabled": False})
    with pytest.raises(ServiceValidationError):
        await _act(hass, request="check")


async def test_two_work_entries_need_a_choice(hass: HomeAssistant, house) -> None:
    first = await setup_entry(hass, FakeWork(), options=OPTIONS)
    second_fake = FakeWork()
    second = await setup_entry(hass, second_fake, options=OPTIONS)
    with pytest.raises(ServiceValidationError):
        await _act(hass, request="check")
    out = await _act(hass, request="check", config_entry_id=second.entry_id)
    assert out["started"] is True and len(_mgr(second).entries) == 1 and not _mgr(first).entries
    with pytest.raises(ServiceValidationError):
        await _act(hass, request="check", config_entry_id="no-such-entry")


async def test_an_unconfirmed_start_counts_as_started(hass: HomeAssistant, house) -> None:
    # The delegate answer was lost: a task may exist, so the automation must not start it again.
    from custom_components.vornik.client import VornikError

    fake = FakeWork()
    await setup_entry(hass, fake, options=OPTIONS)
    fake.fail_on["delegate"] = VornikError("reset")
    out = await _act(hass, request="check the pharmacy")
    assert out["started"] is True and out["result"].startswith("I couldn't confirm")


async def test_a_satellite_with_no_area_sends_to_the_phones(hass: HomeAssistant, house) -> None:
    from homeassistant.helpers import device_registry as dr

    dr.async_get(hass).async_update_device(hass.data["_test_devices"]["sat"], area_id=None)
    entry = await setup_entry(hass, FakeWork(), options=OPTIONS)
    assert (await _act(hass, request="check the weather", satellite=SAT))["started"] is True
    [e] = _mgr(entry).entries.values()
    assert e.deliver == "phone" and e.satellite is None and e.area is None
