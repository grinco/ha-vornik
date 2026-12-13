"""The "Vornik memory" LLM API: recall and remember, nothing else (design §4.4)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.util import dt as dt_util

from . import memory
from .client import VornikClient
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

API_NAME = "Vornik memory"
# Kept short: it is in every prompt while the API is selected (design §4.2, §4.3).
API_PROMPT = (
    "You have a household memory. Use recall for questions about the household's past, "
    "facts or arrangements, not for devices, weather or general knowledge. Use remember "
    "only when asked to remember something, in one sentence; pass date when the note is "
    "about a day. Say when a remembered thing was noted, and that notes are unverified. "
    "You cannot forget notes."
)


class _MemoryTool(llm.Tool):
    integration = DOMAIN

    def __init__(self, client: VornikClient) -> None:
        self._client = client

    async def _vornik(self, name: str, args: dict[str, Any]) -> dict[str, Any] | None:
        """One round trip within the time bound; None on any failure."""
        try:
            async with asyncio.timeout(memory.TIMEOUT):
                return await self._client.call(name, args)
        except TimeoutError:
            _LOGGER.warning("Vornik %s took longer than %s s", name, memory.TIMEOUT)
        except Exception as err:  # noqa: BLE001 - the text is logged, never returned
            _LOGGER.warning("Vornik %s failed: %s", name, err)
        return None


class RecallTool(_MemoryTool):
    name = "recall"
    description = "Look up something the household told you before."
    parameters = probatio.Schema({probatio.Required("query", description="what to look for"): str})

    async def async_call(
        self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext
    ) -> llm.ToolResult:
        query = memory.clean_query(tool_input.tool_args.get("query"))
        if query is None:
            return llm.ToolResult(data={"result": memory.MSG_BAD_QUERY})
        data = await self._vornik("recall", {"query": query, "limit": memory.RECALL_HITS})
        if data is None:
            return llm.ToolResult(data={"result": memory.MSG_UNREACHABLE})
        hits = data.get("hits") if isinstance(data.get("hits"), list) else []
        return llm.ToolResult(data={"result": memory.format_hits(hits, dt_util.now())})


class RememberTool(_MemoryTool):
    name = "remember"
    description = "Note something the household asked you to remember."
    parameters = probatio.Schema(
        {
            probatio.Required("note", description="one sentence"): str,
            probatio.Optional("date", description="YYYY-MM-DD, if it is about a day"): str,
        }
    )

    async def async_call(
        self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext
    ) -> llm.ToolResult:
        note = memory.clean_note(tool_input.tool_args.get("note"))
        if note is None:
            return llm.ToolResult(data={"result": memory.MSG_TOO_LONG})
        args: dict[str, Any] = {"content": note, "ttl_days": memory.TTL_DAYS}
        raw_date = tool_input.tool_args.get("date")
        if (day := memory.event_date(raw_date, dt_util.now().date())) is not None:
            args["event_time"] = day
        elif raw_date:
            _LOGGER.info("Note kept without its date, out of range: %r", raw_date)
        if await self._vornik("remember", args) is None:
            return llm.ToolResult(data={"result": memory.MSG_UNREACHABLE})
        return llm.ToolResult(data={"result": memory.MSG_NOTED})


class VornikMemoryAPI(llm.API):
    """recall and remember over the household memory key."""

    def __init__(self, hass: HomeAssistant, entry_id: str, client: VornikClient) -> None:
        super().__init__(hass=hass, id=f"{DOMAIN}-memory-{entry_id}", name=API_NAME)
        self._client = client

    async def async_get_api_instance(self, llm_context: llm.LLMContext) -> llm.APIInstance:
        return llm.APIInstance(
            api=self,
            api_prompt=API_PROMPT,
            llm_context=llm_context,
            tools=[RecallTool(self._client), RememberTool(self._client)],
        )
