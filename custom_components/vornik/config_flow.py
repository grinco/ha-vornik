"""Sign in to Vornik: a static companion key on the LAN (recommended), or OAuth (design §4.4)."""

from __future__ import annotations

import logging
from typing import Any

import aiohttp
import probatio

from homeassistant.components.application_credentials import AuthorizationServer
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from yarl import URL

from .application_credentials import authorization_server_context
from .client import VornikAuthError, VornikClient, VornikError
from .const import CONF_API_KEY, CONF_AUTHORIZATION_URL, CONF_TOKEN_URL, CONF_URL, DOMAIN, MCP_PATH

_LOGGER = logging.getLogger(__name__)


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

            async def token() -> str:
                return key

            client = VornikClient(async_get_clientsession(self.hass), url, token)
            try:
                await client.list_tools()
                project = await client.whoami()
            except VornikAuthError as err:
                _LOGGER.warning("Vornik refused the key at %s: %s", url, err)
                errors["base"] = "invalid_auth"
            except VornikError as err:
                _LOGGER.warning("Vornik did not answer at %s: %s", url, err)
                errors["base"] = "cannot_connect"
            else:
                self._async_abort_entries_match({CONF_URL: url, CONF_API_KEY: key})
                return self.async_create_entry(
                    title=f"Vornik {project}".strip(), data={CONF_URL: url, CONF_API_KEY: key}
                )
        return self.async_show_form(
            step_id="api_key",
            data_schema=probatio.Schema(
                {probatio.Required(CONF_URL): str, probatio.Required(CONF_API_KEY): str}
            ),
            errors=errors,
        )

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
        return self.async_create_entry(title="Vornik", data={**self.data, **data})
