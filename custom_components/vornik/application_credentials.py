"""Application credentials for Vornik: OAuth with PKCE and an RFC 8707 resource.

Vornik's authorization server is discovered per entry, so the implementation is
built from a context the flow and the setup set (the same pattern as Home
Assistant's own Model Context Protocol integration).
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
import contextvars
from dataclasses import dataclass

from homeassistant.components.application_credentials import (
    AuthorizationServer,
    ClientCredential,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.config_entry_oauth2_flow import LocalOAuth2ImplementationWithPkce


@dataclass(frozen=True)
class _AuthContext:
    authorization_server: AuthorizationServer
    resource: str


_context: contextvars.ContextVar[_AuthContext | None] = contextvars.ContextVar(
    "vornik_authorization_server", default=None
)


@contextmanager
def authorization_server_context(
    authorization_server: AuthorizationServer, resource: str
) -> Generator[None]:
    """Set the authorization server the next implementation is built for."""
    token = _context.set(_AuthContext(authorization_server, resource))
    try:
        yield
    finally:
        _context.reset(token)


class VornikOAuth2Implementation(LocalOAuth2ImplementationWithPkce):
    """PKCE, plus the resource indicator Vornik's tokens are bound to."""

    def __init__(self, hass, domain, client_id, authorize_url, token_url, resource, client_secret, name):
        super().__init__(hass, domain, client_id, authorize_url, token_url, client_secret)
        self._resource = resource
        self._name = name

    @property
    def name(self) -> str:
        return self._name or self.client_id

    @property
    def extra_authorize_data(self) -> dict:
        return {**super().extra_authorize_data, "resource": self._resource}

    async def _token_request(self, data: dict) -> dict:
        return await super()._token_request({**data, "resource": self._resource})


async def async_get_auth_implementation(
    hass: HomeAssistant, auth_domain: str, credential: ClientCredential
) -> VornikOAuth2Implementation:
    """The implementation for the authorization server in context."""
    if (ctx := _context.get()) is None:
        raise RuntimeError("No Vornik authorization server set in context")
    return VornikOAuth2Implementation(
        hass,
        auth_domain,
        credential.client_id,
        ctx.authorization_server.authorize_url,
        ctx.authorization_server.token_url,
        ctx.resource,
        credential.client_secret,
        credential.name,
    )
