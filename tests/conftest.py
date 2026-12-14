"""Shared fixtures: a fake Vornik and an entry set up without a real OAuth sign-in."""

import asyncio
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.vornik.const import DOMAIN

URL = "https://vornik.invalid/api/v1/mcp/companion"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


_CURRENT: list["FakeVornik"] = []


@pytest.fixture(autouse=True)
def fake_client():
    """Every set-up or reload in a test gets the test's FakeVornik."""

    async def create(hass, entry):
        return _CURRENT[-1]

    with patch("custom_components.vornik.async_create_client", side_effect=create):
        yield
    _CURRENT.clear()


def go_snippet(content: str) -> str:
    """Vornik's recent_memory snippet: cut at 240 BYTES, then an ellipsis."""
    raw = content.encode()
    if len(raw) <= 240:
        return content
    return raw[:240].decode(errors="replace") + "…"


class FakeVornik:
    """Stands in for VornikClient: records calls, answers like Vornik's MCP."""

    def __init__(self, tools: list[str]) -> None:
        self.tools = tools
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.recall_hits: list[dict[str, Any]] = []
        self.delay = 0.0
        self.error: BaseException | None = None
        self.list_error: BaseException | None = None
        self.project = "household"
        self.whoami_error: BaseException | None = None
        # Notes written through remember, oldest first: Vornik's own store.
        self.notes: list[dict[str, Any]] = []
        self.admit = True
        self.fail_on: dict[str, BaseException] = {}
        self.refuted: set[str] = set()
        self.flip = True  # False: memory_correct flips nothing (refuted_count 0)

    async def list_tools(self) -> list[str]:
        if self.list_error:
            raise self.list_error
        return list(self.tools)

    async def whoami(self) -> str:
        return str((await self.call("whoami", {}))["project_id"])

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "whoami":
            if self.whoami_error:
                raise self.whoami_error
            return {"project_id": self.project}
        self.calls.append((name, dict(args)))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        if name in self.fail_on:
            raise self.fail_on[name]
        if name == "recall":
            return {"hits": self.recall_hits, "returned": len(self.recall_hits)}
        if name == "remember":
            # Vornik returns no chunk id for a note, only the admission (rev 38).
            if not self.admit:
                return {"decision": "rejected", "artifact_id": "", "admitted": 0,
                        "quarantined": 0, "rejected": 1}
            self.notes.append({"chunk_id": f"n{len(self.notes) + 1}", "content": args["content"]})
            return {"decision": "admitted", "artifact_id": "a1", "admitted": 1,
                    "quarantined": 0, "rejected": 0}
        if name == "recent_memory":
            live = [n for n in reversed(self.notes) if n["chunk_id"] not in self.refuted]
            return {"entries": [{"chunk_id": n["chunk_id"], "snippet": go_snippet(n["content"])}
                                for n in live[: min(int(args.get("limit", 5)), 20)]]}
        if name == "memory_correct":
            known = {n["chunk_id"] for n in self.notes} | {h.get("chunk_id") for h in self.recall_hits}
            flipped = [c for c in args.get("chunk_ids", []) if c in known and c not in self.refuted]
            if not self.flip:
                flipped = []
            self.refuted.update(flipped)
            return {"refuted_count": len(flipped), "refuted": [{"chunk_id": c} for c in flipped]}
        return {}


async def setup_entry(
    hass: HomeAssistant,
    fake: FakeVornik,
    expect_loaded: bool = True,
    options: dict[str, Any] | None = None,
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Vornik",
        data={"url": URL, "api_key": "sk-vornik-test"},
        options=options or {},
    )
    entry.add_to_hass(hass)
    _CURRENT.append(fake)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    if expect_loaded:
        assert entry.state is ConfigEntryState.LOADED
    return entry
