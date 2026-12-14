"""Signing in and the registration gate (design §4.4, rev 27)."""

import asyncio
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir, llm
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.vornik import async_create_client, memory
from custom_components.vornik.client import VornikClient, VornikError
from custom_components.vornik.const import CONF_API_KEY, CONF_PROJECT, CONF_URL, DOMAIN

from .conftest import FakeVornik, setup_entry

LAN = "http://192.0.2.10:8080/api/v1/mcp/companion"
TOOLS = {"result": {"tools": [{"name": "recall"}, {"name": "remember"}, {"name": "whoami"}]}}
WHOAMI = {"result": {"content": [{"type": "text", "text": '{"project_id": "household"}'}]}}


def _rpc_answers(aioclient_mock: AiohttpClientMocker, project: str = "household") -> None:
    """One URL answers every JSON-RPC call; route by method in a side effect."""

    async def answer(method, url, data):
        from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse
        import json

        body = json.loads(data) if isinstance(data, (str, bytes)) else data
        if body["method"] == "tools/list":
            payload = TOOLS
        else:
            text = '{"project_id": "%s"}' % project
            payload = {"result": {"content": [{"type": "text", "text": text}]}}
        return AiohttpClientMockResponse(method, url, json=payload)

    aioclient_mock.post(LAN, side_effect=answer)


# ---------------------------------------------------------------- static key


async def test_static_key_is_the_bearer_token(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    # The module-level import is the real factory; conftest patches only the package attribute.
    _rpc_answers(aioclient_mock)
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_URL: LAN, CONF_API_KEY: "sk-vornik-test"})
    entry.add_to_hass(hass)
    client = await async_create_client(hass, entry)
    assert sorted(await client.list_tools()) == ["recall", "remember", "whoami"]
    assert aioclient_mock.mock_calls[-1][3]["Authorization"] == "Bearer sk-vornik-test"


async def test_flow_static_key_creates_entry(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _rpc_answers(aioclient_mock)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "api_key"}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: LAN, CONF_API_KEY: "sk-vornik-test"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_API_KEY] == "sk-vornik-test"
    assert result["data"][CONF_URL] == LAN
    assert result["title"] == "Vornik household"
    sent = [call for call in aioclient_mock.mock_calls if str(call[1]) == LAN]
    assert sent and all(c[3]["Authorization"] == "Bearer sk-vornik-test" for c in sent)


async def test_flow_static_key_refused_key(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(LAN, status=401)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "api_key"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: LAN, CONF_API_KEY: "sk-wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


# ---------------------------------------------------------------- the project check


async def test_memory_key_on_another_project_registers_nothing(hass: HomeAssistant) -> None:
    fake = FakeVornik(["recall", "remember", "whoami"])
    fake.project = "household-broker"
    entry = await setup_entry(hass, fake)
    assert f"{DOMAIN}-memory-{entry.entry_id}" not in {a.id for a in llm.async_get_apis(hass)}
    assert len([1 for (d, _) in ir.async_get(hass).issues if d == DOMAIN]) == 1


async def test_expected_project_is_an_option(hass: HomeAssistant) -> None:
    fake = FakeVornik(["recall", "remember", "whoami"])
    fake.project = "family"
    entry = await setup_entry(hass, fake, options={CONF_PROJECT: "family"})
    assert f"{DOMAIN}-memory-{entry.entry_id}" in {a.id for a in llm.async_get_apis(hass)}


async def test_whoami_failure_retries_setup(hass: HomeAssistant) -> None:
    fake = FakeVornik(["recall", "remember", "whoami"])
    fake.whoami_error = VornikError("down")
    entry = await setup_entry(hass, fake, expect_loaded=False)
    assert entry.state is ConfigEntryState.SETUP_RETRY


# ---------------------------------------------------------------- token refresh inside the bound


async def test_token_refresh_counts_toward_four_seconds(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    async def slow_token() -> str:
        await asyncio.sleep(3)
        return "t"

    async def slow_answer(method, url, data):
        from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

        await asyncio.sleep(2)
        return AiohttpClientMockResponse(method, url, json={"result": {"content": []}})

    aioclient_mock.post(LAN, side_effect=slow_answer)
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    from custom_components.vornik import memory
    from custom_components.vornik.memory_api import RecallTool

    tool = RecallTool(
        VornikClient(async_get_clientsession(hass), LAN, slow_token), memory.Recent(), None
    )
    ctx = llm.LLMContext(platform="t", context=None, language="en", assistant="c", device_id=None)
    result = await tool.async_call(hass, llm.ToolInput(tool_name="recall", tool_args={"query": "x"}), ctx)
    assert result.data["result"] == memory.MSG_UNREACHABLE


# ---------------------------------------------------------------- the address, and why a key is refused


@pytest.mark.parametrize(
    "given",
    [
        "http://192.0.2.10:8080",
        "http://192.0.2.10:8080/",
        "http://192.0.2.10:8080/api/v1/mcp/companion/",
        " http://192.0.2.10:8080/api/v1/mcp/companion ",
    ],
)
async def test_flow_completes_the_address(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, given: str
) -> None:
    _rpc_answers(aioclient_mock)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "api_key"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: given, CONF_API_KEY: "sk-vornik-test"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_URL] == LAN


async def test_refusal_logs_vornik_reason_not_the_key(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, caplog: pytest.LogCaptureFixture
) -> None:
    aioclient_mock.post(
        LAN,
        status=403,
        json={"error": {"code": "FORBIDDEN", "message": "companion API keys may only use /api/v1/mcp/companion"}},
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "api_key"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: LAN, CONF_API_KEY: "sk-vornik-secret123"}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    assert "403" in caplog.text
    assert "may only use /api/v1/mcp/companion" in caplog.text
    assert "sk-vornik-secret123" not in caplog.text


async def test_only_vornik_own_error_answers_are_tool_errors(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A refusal Vornik gave means no task exists (work_manager.REFUSED_BEFORE_CREATE); the
    same text from a proxy or a failed request proves nothing, so it must not get the type."""
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    from custom_components.vornik.client import VornikToolError

    async def token() -> str:
        return "sk-vornik-test"

    text = "NOTIFY_REJECTED: notify.url targets 10.0.0.5"
    client = VornikClient(async_get_clientsession(hass), LAN, token)
    answers = [
        ({"result": {"isError": True, "content": [{"type": "text", "text": text}]}}, 200, True),
        ({"error": {"code": -32000, "message": text}}, 200, True),
        (text, 502, False),
    ]
    for body, status, vornik_said_it in answers:
        aioclient_mock.clear_requests()
        if isinstance(body, dict):
            aioclient_mock.post(LAN, json=body, status=status)
        else:
            aioclient_mock.post(LAN, text=body, status=status)
        with pytest.raises(VornikError) as raised:
            await client.call("delegate", {})
        assert isinstance(raised.value, VornikToolError) is vornik_said_it, body
