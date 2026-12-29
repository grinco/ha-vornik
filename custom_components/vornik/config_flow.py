"""Sign in to Vornik: a static companion key on the LAN (recommended), or OAuth (design §4.4)."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import aiohttp
import probatio

from homeassistant.components.application_credentials import AuthorizationServer
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from yarl import URL

from .application_credentials import authorization_server_context
from .client import VornikAuthError, VornikClient, VornikError
from .const import (
    CONF_API_KEY,
    CONF_AUTHORIZATION_URL,
    CONF_DEFAULT_WORKFLOW,
    CONF_NIGHT_ENTITY,
    CONF_PHONE_ONLY,
    CONF_PHONES,
    CONF_PUSH_URL,
    CONF_RESULTS_MAY_ASK,
    CONF_TASKS_PER_DAY,
    CONF_TOKEN_URL,
    CONF_URL,
    CONF_WORK_DEVICES,
    CONF_WORK_ENABLED,
    CONF_WORKFLOWS,
    DOMAIN,
    MCP_PATH,
    PUSH_EXTERNAL,
    PUSH_INTERNAL,
)
from .work import DAY_BOUND

_LOGGER = logging.getLogger(__name__)

KEY_FIELD = selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))


async def async_discover(hass, url: str) -> AuthorizationServer:
    """Find Vornik's authorize and token endpoints (RFC 9728, then RFC 8414)."""
    session = async_get_clientsession(hass)
    mcp = URL(url)
    origin = mcp.origin()
    auth_server = origin
    async with session.get(
        origin.with_path(f"/.well-known/oauth-protected-resource{mcp.path}"),
        timeout=aiohttp.ClientTimeout(total=10),
    ) as resp:
        if resp.status == 200:
            meta = await resp.json(content_type=None)
            if servers := meta.get("authorization_servers"):
                auth_server = URL(servers[0])
    async with session.get(
        auth_server.origin().with_path(
            "/.well-known/oauth-authorization-server" + (auth_server.path.rstrip("/") or "")
        ),
        timeout=aiohttp.ClientTimeout(total=10),
    ) as resp:
        resp.raise_for_status()
        meta = await resp.json(content_type=None)
    return AuthorizationServer(
        authorize_url=meta["authorization_endpoint"], token_url=meta["token_endpoint"]
    )


def companion_url(given: str) -> str:
    """The companion endpoint from what the operator typed: Vornik answers a companion key
    only on this exact path, so a bare host, or a trailing slash, would be refused."""
    url = URL(given.strip())
    path = url.path.rstrip("/")
    if path in ("", "/"):
        path = MCP_PATH
    return str(url.with_path(path).with_query(None).with_fragment(None))


class VornikFlowHandler(config_entry_oauth2_flow.AbstractOAuth2FlowHandler, domain=DOMAIN):
    """Config flow for Vornik."""

    DOMAIN = DOMAIN

    def __init__(self) -> None:
        super().__init__()
        self.data: dict[str, Any] = {}

    @property
    def logger(self) -> logging.Logger:
        return _LOGGER

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return VornikOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=["api_key", "oauth"])

    async def async_step_api_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """A companion key minted with vornikctl, sent as a bearer token."""
        errors: dict[str, str] = {}
        if user_input is not None:
            url = companion_url(user_input[CONF_URL])
            key = user_input[CONF_API_KEY].strip()

            error, project = await self._try_key(url, key)
            if error:
                errors["base"] = error
            else:
                self._async_abort_entries_match({CONF_URL: url, CONF_API_KEY: key})
                return self.async_create_entry(
                    title=f"Vornik {project}".strip(), data={CONF_URL: url, CONF_API_KEY: key}
                )
        return self.async_show_form(
            step_id="api_key",
            data_schema=probatio.Schema(
                {probatio.Required(CONF_URL): str, probatio.Required(CONF_API_KEY): KEY_FIELD}
            ),
            errors=errors,
        )

    async def _try_key(self, url: str, key: str) -> tuple[str | None, str]:
        """The form's error, or None and the key's project."""

        async def token() -> str:
            return key

        client = VornikClient(async_get_clientsession(self.hass), url, token)
        try:
            await client.list_tools()
            return None, await client.whoami()
        except VornikAuthError as err:
            _LOGGER.warning("Vornik refused the key at %s: %s", url, err)
            return "invalid_auth", ""
        except VornikError as err:
            _LOGGER.warning("Vornik did not answer at %s: %s", url, err)
            return "cannot_connect", ""

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Vornik refused the entry's sign-in: ask for a new one of the same kind."""
        if CONF_API_KEY in entry_data:
            return await self.async_step_reauth_api_key()
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_api_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            url, key = entry.data[CONF_URL], user_input[CONF_API_KEY].strip()
            error, _ = await self._try_key(url, key)
            if error:
                errors["base"] = error
            else:
                self._async_abort_entries_match({CONF_URL: url, CONF_API_KEY: key})
                return self._signed_in_again({CONF_API_KEY: key})
        return self.async_show_form(
            step_id="reauth_api_key",
            data_schema=probatio.Schema({probatio.Required(CONF_API_KEY): KEY_FIELD}),
            description_placeholders={"title": entry.title, "url": entry.data[CONF_URL]},
            errors=errors,
        )

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """OAuth: go through Vornik's sign-in page again, at the endpoints already found."""
        entry = self._get_reauth_entry()
        if user_input is None:
            return self.async_show_form(
                step_id="reauth_confirm", description_placeholders={"title": entry.title}
            )
        self.data = {k: entry.data[k] for k in (CONF_URL, CONF_AUTHORIZATION_URL, CONF_TOKEN_URL)}
        return await self.async_step_pick_implementation()

    def _signed_in_again(self, updates: dict[str, Any]) -> ConfigFlowResult:
        """Store the new sign-in and reload. A loaded entry reloads through its own update listener;
        one whose setup failed has none."""
        entry = self._get_reauth_entry()
        if entry.update_listeners:
            return self.async_update_and_abort(entry, data_updates=updates)
        return self.async_update_reload_and_abort(entry, data_updates=updates)

    async def async_step_oauth(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            url = companion_url(user_input[CONF_URL])
            try:
                server = await async_discover(self.hass, url)
            except (aiohttp.ClientError, TimeoutError, KeyError, ValueError):
                errors["base"] = "cannot_connect"
            else:
                self.data = {
                    CONF_URL: url,
                    CONF_AUTHORIZATION_URL: server.authorize_url,
                    CONF_TOKEN_URL: server.token_url,
                }
                return await self.async_step_pick_implementation()
        return self.async_show_form(
            step_id="oauth",
            data_schema=probatio.Schema({probatio.Required(CONF_URL): str}),
            errors=errors,
        )

    async def async_step_pick_implementation(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        with authorization_server_context(
            AuthorizationServer(self.data[CONF_AUTHORIZATION_URL], self.data[CONF_TOKEN_URL]),
            self.data[CONF_URL],
        ):
            return await super().async_step_pick_implementation(user_input)

    async def async_oauth_create_entry(self, data: dict[str, Any]) -> ConfigFlowResult:
        if self.source == SOURCE_REAUTH:
            return self._signed_in_again(data)
        return self.async_create_entry(title="Vornik", data={**self.data, **data})


class VornikOptionsFlow(OptionsFlow):
    """Stage 2's settings, on a work key's entry (design §15.2, §15.4)."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        runtime = getattr(self.config_entry, "runtime_data", None)
        if runtime is None or runtime.kind != "work":
            return self.async_abort(reason="not_work_key")
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(CONF_WORK_ENABLED) and not user_input.get(CONF_PHONES):
                errors[CONF_PHONES] = "phone_needed"
            else:
                return self.async_create_entry(data=user_input)
        workflows = await self._workflows(runtime.client)
        phones = sorted(
            s for s in self.hass.services.async_services_for_domain("notify") if s.startswith("mobile_app_")
        )
        current = user_input or self.config_entry.options
        wf_select = selector.SelectSelector(selector.SelectSelectorConfig(
            options=[selector.SelectOptionDict(value=w, label=w) for w in workflows],
            multiple=True, mode=selector.SelectSelectorMode.LIST, custom_value=False,
        ))
        schema: dict[Any, Any] = {
            probatio.Optional(CONF_WORK_ENABLED, default=current.get(CONF_WORK_ENABLED, False)): bool,
            probatio.Optional(CONF_PHONES, default=current.get(CONF_PHONES, [])): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[selector.SelectOptionDict(value=p, label=p) for p in phones],
                    multiple=True, mode=selector.SelectSelectorMode.LIST,
                )
            ),
            probatio.Optional(
                CONF_NIGHT_ENTITY,
                description={"suggested_value": current.get(CONF_NIGHT_ENTITY)},
            ): selector.EntitySelector(selector.EntitySelectorConfig(domain="alarm_control_panel")),
            probatio.Optional(CONF_WORK_DEVICES, default=current.get(CONF_WORK_DEVICES, [])): selector.DeviceSelector(
                selector.DeviceSelectorConfig(
                    multiple=True, entity=[selector.EntityFilterSelectorConfig(domain="assist_satellite")]
                )
            ),
            probatio.Optional(CONF_WORKFLOWS, default=current.get(CONF_WORKFLOWS, [])): wf_select,
            probatio.Optional(CONF_PHONE_ONLY, default=current.get(CONF_PHONE_ONLY, [])): wf_select,
            probatio.Optional(
                CONF_DEFAULT_WORKFLOW,
                description={"suggested_value": current.get(CONF_DEFAULT_WORKFLOW)},
            ): selector.SelectSelector(selector.SelectSelectorConfig(
                options=[selector.SelectOptionDict(value=w, label=w) for w in workflows],
                mode=selector.SelectSelectorMode.DROPDOWN,
            )),
            probatio.Optional(CONF_RESULTS_MAY_ASK, default=current.get(CONF_RESULTS_MAY_ASK, False)): bool,
            probatio.Optional(CONF_PUSH_URL, default=current.get(CONF_PUSH_URL, PUSH_INTERNAL)): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[PUSH_INTERNAL, PUSH_EXTERNAL], translation_key=CONF_PUSH_URL,
                    mode=selector.SelectSelectorMode.LIST,
                )
            ),
            probatio.Optional(
                CONF_TASKS_PER_DAY, default=current.get(CONF_TASKS_PER_DAY, DAY_BOUND)
            ): selector.NumberSelector(selector.NumberSelectorConfig(
                min=1, max=200, step=1, mode=selector.NumberSelectorMode.BOX,
            )),
        }
        return self.async_show_form(step_id="init", data_schema=probatio.Schema(schema), errors=errors)

    @staticmethod
    async def _workflows(client: VornikClient) -> list[str]:
        """The key's workflows that write nothing; empty when Vornik does not answer."""
        try:
            cat = await client.call("catalog", {})
        except VornikError as err:
            _LOGGER.warning("Vornik catalog failed: %s", err)
            return []
        return [
            w["id"] for w in cat.get("workflows") or []
            if isinstance(w, dict) and isinstance(w.get("id"), str) and not w.get("proposes")
        ]
