"""A refused sign-in asks for a new one, and an odd answer is not an unknown error.

Found in the HACS review of 0.4.0 (hacs/default#17385, 2026-12-29). The key was typed in plain
text. A revoked key was retried for ever. A web page or a silent host ended in "Unknown error".
"""

import asyncio
import json
import time
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.components.application_credentials import (
    ClientCredential,
    async_import_client_credential,
)
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import OAuth2TokenRequestReauthError
from homeassistant.helpers import config_entry_oauth2_flow, issue_registry as ir, selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.vornik import async_create_client, client as client_module
from custom_components.vornik.client import VornikAuthError, VornikClient, VornikError
from custom_components.vornik.const import (
    CONF_API_KEY,
    CONF_AUTHORIZATION_URL,
    CONF_TOKEN_URL,
    CONF_URL,
    DOMAIN,
)

LAN = "http://192.0.2.10:8080/api/v1/mcp/companion"
AUTHORIZE = "https://vornik.example/oauth/authorize"
TOKEN = "https://vornik.example/oauth/token"
REDIRECT = "https://ha.example/auth/external/callback"


@pytest.fixture(autouse=True)
def real_client(fake_client):
    """These tests go through the real client, over a mocked network."""
    with patch("custom_components.vornik.async_create_client", async_create_client):
        yield


def _vornik(aioclient_mock: AiohttpClientMocker, good: str) -> None:
    """Vornik answers `good`; any other bearer gets its 401 (respondUnauthorized)."""

    async def answer(method, url, data):
        bearer = aioclient_mock.mock_calls[-1][3]["Authorization"]
        if bearer != f"Bearer {good}":
            return AiohttpClientMockResponse(
                method, url, status=401, json={"error": {"code": "UNAUTHORIZED", "message": "Invalid API key"}}
            )
        body = json.loads(data) if isinstance(data, (str, bytes)) else data
        if body["method"] == "tools/list":
            payload = {"result": {"tools": [{"name": "recall"}, {"name": "remember"}]}}
        else:
            payload = {"result": {"content": [{"type": "text", "text": '{"project_id": "household"}'}]}}
        return AiohttpClientMockResponse(method, url, json=payload)

    aioclient_mock.clear_requests()
    aioclient_mock.post(LAN, side_effect=answer)


async def _key_entry(hass: HomeAssistant, key: str) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="Vornik", data={CONF_URL: LAN, CONF_API_KEY: key})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _reauths(hass: HomeAssistant) -> list[dict]:
    return [f for f in hass.config_entries.flow.async_progress() if f["context"]["source"] == SOURCE_REAUTH]


async def _key_form(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    return await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "api_key"})


def _is_password(schema, field: str) -> bool:
    found = schema.schema[field]
    return isinstance(found, selector.TextSelector) and found.config["type"] == selector.TextSelectorType.PASSWORD


# ---------------------------------------------------------------- the key is not shown


async def test_the_key_is_typed_into_a_password_field(hass: HomeAssistant) -> None:
    form = await _key_form(hass)
    assert _is_password(form["data_schema"], CONF_API_KEY)


# ---------------------------------------------------------------- signing in again, with a key


async def test_a_revoked_key_asks_for_a_new_one_at_setup(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _vornik(aioclient_mock, good="sk-new")
    entry = await _key_entry(hass, "sk-revoked")
    assert entry.state is ConfigEntryState.SETUP_ERROR  # not SETUP_RETRY: the key will never work
    [flow] = _reauths(hass)
    assert flow["step_id"] == "reauth_api_key"
    # The README sends people to Repairs when the key is wrong, so it must show there.
    assert ("homeassistant", f"config_entry_reauth_{DOMAIN}_{entry.entry_id}") in ir.async_get(hass).issues

    form = await hass.config_entries.flow.async_configure(flow["flow_id"])
    assert _is_password(form["data_schema"], CONF_API_KEY)
    form = await hass.config_entries.flow.async_configure(flow["flow_id"], {CONF_API_KEY: "sk-wrong"})
    assert form["type"] is FlowResultType.FORM
    assert form["errors"] == {"base": "invalid_auth"}
    assert entry.data[CONF_API_KEY] == "sk-revoked"

    done = await hass.config_entries.flow.async_configure(flow["flow_id"], {CONF_API_KEY: " sk-new "})
    await hass.async_block_till_done()
    assert done["type"] is FlowResultType.ABORT
    assert done["reason"] == "reauth_successful"
    assert entry.data == {CONF_URL: LAN, CONF_API_KEY: "sk-new"}
    assert entry.state is ConfigEntryState.LOADED


async def test_a_key_revoked_while_running_asks_for_a_new_one(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _vornik(aioclient_mock, good="sk-old")
    entry = await _key_entry(hass, "sk-old")
    assert entry.state is ConfigEntryState.LOADED
    _vornik(aioclient_mock, good="sk-new")
    old_client = entry.runtime_data.client
    for _ in range(2):  # a second refusal opens no second dialog
        with pytest.raises(VornikAuthError):
            await old_client.call("recall", {})
        await hass.async_block_till_done()
    [flow] = _reauths(hass)

    manager = hass.config_entries
    with patch.object(manager, "async_reload", wraps=manager.async_reload) as reload:
        done = await manager.flow.async_configure(flow["flow_id"], {CONF_API_KEY: "sk-new"})
        await hass.async_block_till_done()
    # Once, through the entry's own update listener.
    assert [c.args for c in reload.call_args_list] == [(entry.entry_id,)]
    assert done["reason"] == "reauth_successful"
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.client is not old_client


async def test_another_entrys_key_is_not_taken(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A household has a memory key and a work key; pasting the wrong one must not double it."""
    MockConfigEntry(domain=DOMAIN, data={CONF_URL: LAN, CONF_API_KEY: "sk-other"}).add_to_hass(hass)
    _vornik(aioclient_mock, good="sk-other")
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_URL: LAN, CONF_API_KEY: "sk-revoked"})
    entry.add_to_hass(hass)
    flow = await entry.start_reauth_flow(hass)
    done = await hass.config_entries.flow.async_configure(flow["flow_id"], {CONF_API_KEY: "sk-other"})
    assert done["type"] is FlowResultType.ABORT
    assert done["reason"] == "already_configured"
    assert entry.data[CONF_API_KEY] == "sk-revoked"


# ---------------------------------------------------------------- signing in again, with OAuth


async def _oauth_entry(hass: HomeAssistant, access_token: str, expires_in: float) -> MockConfigEntry:
    assert await async_setup_component(hass, "application_credentials", {})
    await async_import_client_credential(hass, DOMAIN, ClientCredential("client", "secret"), "vornik")
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Vornik",
        data={
            CONF_URL: LAN,
            CONF_AUTHORIZATION_URL: AUTHORIZE,
            CONF_TOKEN_URL: TOKEN,
            "auth_implementation": "vornik",
            "token": {
                "access_token": access_token, "refresh_token": "dead", "expires_at": time.time() + expires_in,
            },
        },
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_a_refresh_token_refused_while_running_asks_to_sign_in_again(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer
) -> None:
    _vornik(aioclient_mock, good="old")
    aioclient_mock.post(TOKEN, status=400, json={"error": "invalid_grant"})
    entry = await _oauth_entry(hass, "old", expires_in=3600)
    assert entry.state is ConfigEntryState.LOADED
    freezer.tick(3600)
    with pytest.raises(OAuth2TokenRequestReauthError):
        await entry.runtime_data.client.call("recall", {})
    await hass.async_block_till_done()
    [flow] = _reauths(hass)
    assert flow["step_id"] == "reauth_confirm"


async def test_a_refused_refresh_token_asks_to_sign_in_again(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, hass_client_no_auth, current_request_with_host
) -> None:
    _vornik(aioclient_mock, good="new")
    aioclient_mock.post(TOKEN, status=400, json={"error": "invalid_grant"})
    entry = await _oauth_entry(hass, "old", expires_in=-60)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    [flow] = _reauths(hass)
    assert flow["step_id"] == "reauth_confirm"

    _vornik(aioclient_mock, good="new")
    aioclient_mock.post(
        TOKEN, json={"access_token": "new", "refresh_token": "live", "token_type": "bearer", "expires_in": 3600}
    )
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    if result["type"] is FlowResultType.FORM:  # more than one client: pick one
        result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"implementation": "vornik"})
    assert result["type"] is FlowResultType.EXTERNAL_STEP
    assert result["url"].startswith(AUTHORIZE)
    state = config_entry_oauth2_flow._encode_jwt(
        hass, {"flow_id": flow["flow_id"], "redirect_uri": REDIRECT}
    )
    browser = await hass_client_no_auth()
    assert (await browser.get(f"/auth/external/callback?code=abcd&state={state}")).status == 200
    done = await hass.config_entries.flow.async_configure(flow["flow_id"])
    await hass.async_block_till_done()
    assert done["type"] is FlowResultType.ABORT
    assert done["reason"] == "reauth_successful"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
    assert entry.data["token"]["refresh_token"] == "live"
    assert entry.data[CONF_URL] == LAN
    assert entry.state is ConfigEntryState.LOADED


# ---------------------------------------------------------------- odd answers and silence


async def _silent(method, url, data):
    await asyncio.sleep(3600)


def _odd_answer(aioclient_mock: AiohttpClientMocker, kind: str) -> None:
    if kind == "web page":
        aioclient_mock.post(LAN, text="<!DOCTYPE html><title>Proxy</title>")
    else:
        aioclient_mock.post(LAN, side_effect=_silent)


@pytest.mark.parametrize("kind", ["web page", "silent"])
async def test_an_odd_answer_is_cannot_connect_in_the_flow(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    monkeypatch.setattr(client_module, "REQUEST_TIMEOUT", 0.05)
    _odd_answer(aioclient_mock, kind)
    form = await _key_form(hass)
    async with asyncio.timeout(5):
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_URL: LAN, CONF_API_KEY: "sk-vornik-test"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


@pytest.mark.parametrize("kind", ["web page", "silent"])
async def test_an_odd_answer_retries_setup(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    monkeypatch.setattr(client_module, "REQUEST_TIMEOUT", 0.05)
    _odd_answer(aioclient_mock, kind)
    async with asyncio.timeout(5):
        entry = await _key_entry(hass, "sk-vornik-test")
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert _reauths(hass) == []  # the key may be good


async def test_the_bound_covers_the_token(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A token endpoint that never answers holds setup up just as long as Vornik would."""
    monkeypatch.setattr(client_module, "REQUEST_TIMEOUT", 0.05)

    async def token() -> str:
        await asyncio.sleep(3600)
        return "t"

    client = VornikClient(async_get_clientsession(hass), LAN, token)
    async with asyncio.timeout(5):
        with pytest.raises(VornikError):
            await client.list_tools()


def test_the_bound_is_fifteen_seconds() -> None:
    assert client_module.REQUEST_TIMEOUT == 15.0
