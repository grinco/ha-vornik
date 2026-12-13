"""Vornik: household memory and work for Home Assistant's assistant (design §4.4)."""

from __future__ import annotations

import logging

from homeassistant.components.application_credentials import AuthorizationServer
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_entry_oauth2_flow, issue_registry as ir, llm
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .application_credentials import authorization_server_context
from .client import VornikClient, VornikError
from .const import (
    CONF_API_KEY,
    CONF_AUTHORIZATION_URL,
    CONF_PROJECT,
    CONF_TOKEN_URL,
    CONF_URL,
    DEFAULT_PROJECT,
    DOMAIN,
)
from .memory_api import VornikMemoryAPI

_LOGGER = logging.getLogger(__name__)

MEMORY_TOOLS = frozenset({"recall", "remember"})

type VornikConfigEntry = ConfigEntry[VornikClient]


async def async_create_client(hass: HomeAssistant, entry: ConfigEntry) -> VornikClient:
    """A client that signs its requests with the entry's static key or its OAuth token."""
    session_http = async_get_clientsession(hass)
    if CONF_API_KEY in entry.data:
        key = str(entry.data[CONF_API_KEY])

        async def static_key() -> str:
            return key

        return VornikClient(session_http, entry.data[CONF_URL], static_key)
    with authorization_server_context(
        AuthorizationServer(
            authorize_url=entry.data[CONF_AUTHORIZATION_URL],
            token_url=entry.data[CONF_TOKEN_URL],
        ),
        entry.data[CONF_URL],
    ):
        implementation = await config_entry_oauth2_flow.async_get_config_entry_implementation(
            hass, entry
        )
    session = config_entry_oauth2_flow.OAuth2Session(hass, entry, implementation)

    async def token() -> str:
        await session.async_ensure_token_valid()
        return str(session.token["access_token"])

    return VornikClient(session_http, entry.data[CONF_URL], token)


def _issue_id(entry: ConfigEntry) -> str:
    return f"not_memory_key_{entry.entry_id}"


async def async_setup_entry(hass: HomeAssistant, entry: VornikConfigEntry) -> bool:
    """Register the memory API when the entry holds the household memory key."""
    client = await async_create_client(hass, entry)
    try:
        tools = set(await client.list_tools())
        project = await client.whoami()
    except VornikError as err:
        raise ConfigEntryNotReady(f"Vornik did not answer setup: {err}") from err
    entry.runtime_data = client
    expected = entry.options.get(CONF_PROJECT, DEFAULT_PROJECT)

    if MEMORY_TOOLS <= tools and project == expected:
        ir.async_delete_issue(hass, DOMAIN, _issue_id(entry))
        entry.async_on_unload(
            llm.async_register_api(hass, VornikMemoryAPI(hass, entry.entry_id, client))
        )
    else:
        _LOGGER.warning(
            "Vornik entry %s is not a memory key for %s: project %s, offered %s",
            entry.title,
            expected,
            project or "unknown",
            ", ".join(sorted(tools)) or "no tools",
        )
        ir.async_create_issue(
            hass,
            DOMAIN,
            _issue_id(entry),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="not_memory_key",
            translation_placeholders={"title": entry.title, "project": expected},
        )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: VornikConfigEntry) -> bool:
    """Nothing to stop: the API is unregistered by its unload callback."""
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Drop the entry's repair issue with it."""
    ir.async_delete_issue(hass, DOMAIN, _issue_id(entry))
