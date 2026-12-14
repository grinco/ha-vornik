"""The "Vornik memory" LLM API: recall, remember and correct (design §4.4, §4.5)."""

from __future__ import annotations

import asyncio
import logging
from time import monotonic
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
    "Always use recall before answering about the household, its people, past or "
    "arrangements; not for devices or general knowledge. Use remember only when asked: "
    "one sentence, dated if about a day. Give each note's age; it's unverified. To fix, "
    "forget or merge notes, use correct. If recall lacks a fact, say you have no note, "
    "not that you weren't told."
)


class _MemoryTool(llm.Tool):
    integration = DOMAIN

    def __init__(
        self, client: VornikClient, recent: memory.Recent, device: str | None
    ) -> None:
        self._client = client
        self._recent = recent
        self._device = device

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
    description = (
        "Look up what the household told you: people, ages, birthdays, plans, "
        "arrangements, past events."
    )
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
        kept: list[dict[str, Any]] = []
        text = memory.format_hits(hits, dt_util.now(), kept)
        _LOGGER.info("recall: %s hits", len(kept))
        now = monotonic()
        for hit in reversed(kept):  # the first hit ends up newest
            if isinstance(hit.get("chunk_id"), str) and hit["chunk_id"]:
                content = str(hit.get("content") or "").strip()
                self._recent.add(self._device, memory.Entry(content, hit["chunk_id"], now))
        return llm.ToolResult(data={"result": text})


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
        return llm.ToolResult(data={"result": await self.write(note, tool_input.tool_args.get("date"))})

    async def write(self, note: str, raw_date: Any) -> str:
        """Store a note; on success it goes on the device's recent list."""
        args: dict[str, Any] = {"content": note, "ttl_days": memory.TTL_DAYS}
        if (day := memory.event_date(raw_date, dt_util.now().date())) is not None:
            args["event_time"] = day
        elif raw_date:
            _LOGGER.info("Note kept without its date, out of range: %r", raw_date)
        data = await self._vornik("remember", args)
        if data is None:
            return memory.MSG_UNREACHABLE
        admitted = data.get("admitted")
        if isinstance(admitted, int) and admitted < 1:
            _LOGGER.info("Vornik did not admit a note: %s", data.get("decision"))
            return memory.MSG_NOT_KEPT
        self._recent.add(self._device, memory.Entry(note, None, monotonic()))
        return memory.MSG_NOTED


class CorrectTool(_MemoryTool):
    name = "correct"
    description = (
        "Forget, or replace, a note that just came up. To merge notes, one call per note: "
        "the first with right set to the combined text, the others without right."
    )
    parameters = probatio.Schema(
        {
            probatio.Required("which", description="the wrong note, in the speaker's words"): str,
            probatio.Optional(
                "right",
                description="only if the speaker said the correct fact: that fact, one sentence",
            ): str,
            probatio.Optional("date", description="YYYY-MM-DD, if the fact is about a day"): str,
        }
    )

    async def async_call(
        self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext
    ) -> llm.ToolResult:
        args = tool_input.tool_args
        which = memory.clean_which(args.get("which"))
        if which is None:
            return llm.ToolResult(data={"result": memory.MSG_BAD_WHICH})
        right = None
        if args.get("right") is not None:
            right = memory.clean_note(args.get("right"))
            if right is None:
                return llm.ToolResult(data={"result": memory.MSG_TOO_LONG})
        entries = self._recent.live(self._device, monotonic())
        if not entries:
            return llm.ToolResult(data={"result": memory.MSG_NOTHING_RECENT})
        entry = memory.choose(entries, which)
        if entry is None:
            _LOGGER.info("correct: unclear which of %s notes", len(entries))
            return llm.ToolResult(data={"result": memory.which_one(entries)})
        state = {"refuted": False}
        try:
            async with asyncio.timeout(memory.CORRECT_TIMEOUT):
                answer = await self._correct(entry, right, args.get("date"), state)
        except TimeoutError:
            _LOGGER.warning("Vornik correct took longer than %s s", memory.CORRECT_TIMEOUT)
            answer = memory.MSG_HALF if state["refuted"] else memory.MSG_UNREACHABLE
        return llm.ToolResult(data={"result": answer})

    async def _correct(
        self, entry: memory.Entry, right: str | None, raw_date: Any, state: dict[str, bool]
    ) -> str:
        chunk_id = entry.chunk_id
        if chunk_id is None:
            found = await self._vornik("recent_memory", {"limit": memory.RECENT_LOOKUP})
            if found is None:
                return memory.MSG_UNREACHABLE
            rows = found.get("entries") if isinstance(found.get("entries"), list) else []
            chunk_id = next(
                (r["chunk_id"] for r in rows
                 if isinstance(r, dict) and isinstance(r.get("chunk_id"), str) and r["chunk_id"]
                 and memory.snippet_matches(r.get("snippet"), entry.text)),
                None,
            )
            if chunk_id is None:
                _LOGGER.info("correct: written note not found in recent memory")
                return memory.MSG_NOT_FOUND
        done = await self._vornik(
            "memory_correct", {"chunk_ids": [chunk_id], "reason": "forget_command"}
        )
        if done is None:
            return memory.MSG_UNREACHABLE
        count = done.get("refuted_count")
        _LOGGER.info("correct: chunk %s refuted %s", chunk_id, count)
        self._recent.drop(self._device, entry)
        if not isinstance(count, int) or count < 1:
            _LOGGER.info("correct: chunk %s not found by Vornik", chunk_id)
            return memory.MSG_NOT_FOUND
        state["refuted"] = True
        if right is None:
            return memory.MSG_FORGOTTEN
        writer = RememberTool(self._client, self._recent, self._device)
        answer = await writer.write(right, raw_date)
        noted = answer == memory.MSG_NOTED
        _LOGGER.info("correct: chunk %s replacement %s", chunk_id, "noted" if noted else "not noted")
        return memory.MSG_REPLACED if noted else memory.MSG_HALF


class VornikMemoryAPI(llm.API):
    """recall, remember and correct over the household memory key."""

    def __init__(self, hass: HomeAssistant, entry_id: str, client: VornikClient) -> None:
        super().__init__(hass=hass, id=f"{DOMAIN}-memory-{entry_id}", name=API_NAME)
        self._client = client
        self._recent = memory.Recent()

    async def async_get_api_instance(self, llm_context: llm.LLMContext) -> llm.APIInstance:
        return llm.APIInstance(
            api=self,
            api_prompt=API_PROMPT,
            llm_context=llm_context,
            tools=[
                tool(self._client, self._recent, llm_context.device_id)
                for tool in (RecallTool, RememberTool, CorrectTool)
            ],
        )
