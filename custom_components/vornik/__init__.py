"""Vornik: household memory and work for Home Assistant's assistant (design §4.4)."""

from __future__ import annotations

from dataclasses import dataclass
import logging

from homeassistant.components.application_credentials import AuthorizationServer
import probatio

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady, ServiceValidationError
from homeassistant.helpers import config_entry_oauth2_flow, config_validation as cv, issue_registry as ir, llm
from homeassistant.helpers.typing import ConfigType
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .application_credentials import authorization_server_context
from .client import VornikAuthError, VornikClient, VornikError
from .const import (
    CONF_API_KEY,
    CONF_AUTHORIZATION_URL,
    CONF_PROJECT,
    CONF_TOKEN_URL,
    CONF_URL,
    CONF_WORK_ENABLED,
    DEFAULT_PROJECT,
    DOMAIN,
    WORK_TOOLS,
)
from .memory_api import VornikMemoryAPI
from .work_api import VornikWorkAPI
from .work_manager import WorkManager

_LOGGER = logging.getLogger(__name__)

MEMORY_TOOLS = frozenset({"recall", "remember"})

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
START_WORK_SCHEMA = probatio.Schema({
    probatio.Optional("config_entry_id"): cv.string,
    probatio.Required("request"): cv.string,
    probatio.Optional("workflow"): cv.string,
    probatio.Optional("satellite"): cv.entity_domain("assist_satellite"),
})


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the action vornik.start_work (design §6.8)."""

    async def start_work(call: ServiceCall) -> ServiceResponse:
        managers = {
            e.entry_id: e.runtime_data.work for e in hass.config_entries.async_entries(DOMAIN)
            if e.state is ConfigEntryState.LOADED and getattr(e.runtime_data, "work", None) is not None
        }
        wanted = call.data.get("config_entry_id")
        if wanted:
            if wanted not in managers:
                raise ServiceValidationError(f"No Vornik work entry {wanted} with work turned on")
            manager = managers[wanted]
        elif len(managers) == 1:
            [manager] = managers.values()
        else:
            raise ServiceValidationError(
                "No Vornik work entry with work turned on" if not managers
                else "Several Vornik work entries: name one with config_entry_id"
            )
        started, text = await manager.async_start_from_action(
            call.data["request"], call.data.get("workflow"), call.data.get("satellite")
        )
        if not started and not call.return_response:
            _LOGGER.warning("vornik.start_work: %s", text)
        return {"started": started, "result": text}

    hass.services.async_register(
        DOMAIN, "start_work", start_work, schema=START_WORK_SCHEMA, supports_response=SupportsResponse.OPTIONAL
    )
    return True



@dataclass
class VornikRuntime:
    """What a set-up entry holds: its client, what kind of key it is, and its work manager."""

    client: VornikClient
    kind: str  # "memory", "work" or "other"
    work: WorkManager | None = None


type VornikConfigEntry = ConfigEntry[VornikRuntime]


async def async_create_client(hass: HomeAssistant, entry: ConfigEntry) -> VornikClient:
    """A client that signs its requests with the entry's static key or its OAuth token.

    A refusal asks the operator to sign in again, whenever it comes: a key revoked while Home
    Assistant runs would otherwise go unnoticed until the next restart."""
    session_http = async_get_clientsession(hass)

    def refused() -> None:
        entry.async_start_reauth(hass)

    if CONF_API_KEY in entry.data:
        key = str(entry.data[CONF_API_KEY])

        async def static_key() -> str:
            return key

        return VornikClient(session_http, entry.data[CONF_URL], static_key, refused)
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

    return VornikClient(session_http, entry.data[CONF_URL], token, refused)


def _issue_id(entry: ConfigEntry) -> str:
    return f"not_memory_key_{entry.entry_id}"


async def async_setup_entry(hass: HomeAssistant, entry: VornikConfigEntry) -> bool:
    """Register the memory API when the entry holds the household memory key."""
    client = await async_create_client(hass, entry)
    try:
        tools = set(await client.list_tools())
        project = await client.whoami()
    except VornikAuthError as err:
        raise ConfigEntryAuthFailed(f"Vornik refused the sign-in: {err}") from err
    except VornikError as err:
        raise ConfigEntryNotReady(f"Vornik did not answer setup: {err}") from err
    expected = entry.options.get(CONF_PROJECT, DEFAULT_PROJECT)
    entry.runtime_data = VornikRuntime(client, "other")
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    if WORK_TOOLS <= tools and "recall" not in tools:
        # A work key (design §15.2): stage 2 runs only when the operator turned it on.
        entry.runtime_data.kind = "work"
        ir.async_delete_issue(hass, DOMAIN, _issue_id(entry))
        if entry.options.get(CONF_WORK_ENABLED):
            manager = WorkManager(hass, entry, client, can_list="list" in tools)
            await manager.async_start()
            entry.runtime_data.work = manager
            entry.async_on_unload(manager.async_stop)
            entry.async_on_unload(llm.async_register_api(hass, VornikWorkAPI(hass, entry.entry_id, manager, "cancel" in tools)))
        return True

    if MEMORY_TOOLS <= tools and project == expected:
        entry.runtime_data.kind = "memory"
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


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: VornikConfigEntry) -> bool:
    """Nothing to stop: the API is unregistered by its unload callback."""
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Drop the entry's repair issue with it."""
    ir.async_delete_issue(hass, DOMAIN, _issue_id(entry))
