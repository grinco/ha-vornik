"""A small client for Vornik's companion MCP endpoint.

The endpoint is stateless JSON-RPC over HTTP POST, so plain aiohttp is enough:
no session, no event stream.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
import itertools
import json
from typing import Any

import aiohttp

PROTOCOL_VERSION = "2025-11-25"


class VornikError(Exception):
    """Vornik answered with an error, or could not be reached."""


def _reason(text: str) -> str:
    """Vornik's own message from an error body, short; never the request."""
    try:
        body = json.loads(text)
    except ValueError:
        return text.strip()[:200]
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        return str(err.get("message") or err.get("code") or "")[:200]
    return str(err or "")[:200]


class VornikToolError(VornikError):
    """Vornik itself answered the call with an error (not the network, not a proxy)."""


class VornikAuthError(VornikError):
    """Vornik refused the key (HTTP 401 or 403)."""


class VornikClient:
    """Calls tools on one Vornik key."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        url: str,
        token: Callable[[], Awaitable[str]],
    ) -> None:
        self._session = session
        self._url = url
        self._token = token
        self._ids = itertools.count(1)

    async def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {await self._token()}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
        }
        body = {"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params}
        try:
            async with self._session.post(self._url, json=body, headers=headers) as resp:
                if resp.status != 200:
                    reason = _reason(await resp.text())
                    error = VornikAuthError if resp.status in (401, 403) else VornikError
                    raise error(f"HTTP {resp.status}: {reason}" if reason else f"HTTP {resp.status}")
                payload = await resp.json(content_type=None)
        except aiohttp.ClientError as err:
            raise VornikError(str(err)) from err
        if not isinstance(payload, dict):
            raise VornikError("not a JSON-RPC answer")
        if "error" in payload:
            raise VornikToolError(str(payload["error"]))
        result = payload.get("result")
        if not isinstance(result, dict):
            raise VornikError("no result")
        return result

    async def list_tools(self) -> list[str]:
        """Names of the tools this key is offered."""
        result = await self._rpc("tools/list", {})
        return [t["name"] for t in result.get("tools", []) if isinstance(t, dict) and "name" in t]

    async def whoami(self) -> str:
        """The project the key belongs to."""
        return str((await self.call("whoami", {})).get("project_id", ""))

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Call a tool and return its structured result."""
        result = await self._rpc("tools/call", {"name": name, "arguments": args})
        text = ""
        for part in result.get("content") or []:
            if isinstance(part, dict) and part.get("type") == "text":
                text = part.get("text", "")
                break
        if result.get("isError"):
            raise VornikToolError(text or "tool error")
        if isinstance(result.get("structuredContent"), dict):
            return result["structuredContent"]
        try:
            data = json.loads(text) if text else {}
        except ValueError:
            return {"text": text}
        return data if isinstance(data, dict) else {"value": data}
