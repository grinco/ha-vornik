"""Mutation check: each row reintroduces a bug; the test suite must turn red.

Run inside the test image: python3 scripts/mutate.py
"""

import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
C = "custom_components/vornik/"
MUTANTS = [
    ("ttl not sent", C + "memory_api.py", '"ttl_days": memory.TTL_DAYS', '"ttl_days": 30'),
    ("ttl constant wrong", C + "memory.py", "TTL_DAYS = 3650", "TTL_DAYS = 365"),
    ("timeout 5 s", C + "memory.py", "TIMEOUT = 4.0", "TIMEOUT = 5.0"),
    ("query bound off by one", C + "memory.py", "0 < len(text) <= QUERY_MAX", "0 < len(text) <= QUERY_MAX + 1"),
    ("empty query allowed", C + "memory.py", "0 < len(text) <= QUERY_MAX", "0 <= len(text) <= QUERY_MAX"),
    ("note bound off by one", C + "memory.py", "0 < len(text) <= NOTE_MAX", "0 < len(text) < NOTE_MAX"),
    ("date lower bound open", C + "memory.py", "shift_years(today, -1) <= day", "shift_years(today, -1) < day"),
    ("date upper bound widened", C + "memory.py", "day <= shift_years(today, 10)", "day <= shift_years(today, 11)"),
    ("date with time accepted", C + "memory.py", "or len(value) != 10:\n        return None\n    try:\n        day = date.fromisoformat(value)",
     "or len(value) < 10:\n        return None\n    try:\n        day = datetime.fromisoformat(value).date()"),
    ("truncation ignores newlines", C + "memory.py", 'len("\\n".join(lines)) > TEXT_MAX', "sum(map(len, lines)) > TEXT_MAX"),
    ("cut too long", C + "memory.py", 'text[: TEXT_MAX - 1] + "…"', 'text[:TEXT_MAX] + "…"'),
    ("six hits", C + "memory.py", "RECALL_HITS = 5", "RECALL_HITS = 6"),
    ("event_time ignored for age", C + "memory.py", '_parse_when(hit.get("event_time")) or ', ""),
    ("error text returned", C + "memory_api.py", "_LOGGER.warning(\"Vornik %s failed: %s\", name, err)",
     "return {\"hits\": [{\"content\": str(err)}]}"),
    ("errors propagate", C + "memory_api.py", "except Exception as err:", "except ValueError as err:"),
    ("one memory tool is enough", C + "__init__.py", "if MEMORY_TOOLS <= tools and", "if MEMORY_TOOLS & tools and"),
    ("no repair issue", C + "__init__.py", "        ir.async_create_issue(", "        (lambda *a, **k: None)("),
    ("correct tool missing", C + "memory_api.py", "for tool in (RecallTool, RememberTool, CorrectTool)", "for tool in (RecallTool, RememberTool)"),
    ("claim search used", C + "memory_api.py", '{"chunk_ids": [chunk_id], "reason": "forget_command"}', '{"wrong_claim": entry.text, "reason": "forget_command"}'),
    ("verified correction used", C + "memory_api.py", '{"chunk_ids": [chunk_id], "reason": "forget_command"}',
     '{"chunk_ids": [chunk_id], "reason": "forget_command", **({"correction": right} if right else {})}'),
    ("any device reaches", C + "memory_api.py", "tool(self._client, self._recent, llm_context.device_id)", "tool(self._client, self._recent, None)"),
    ("window off by two", C + "memory.py", "WINDOW = 600.0", "WINDOW = 602.0"),
    ("list holds eleven", C + "memory.py", "RECENT_MAX = 10", "RECENT_MAX = 11"),
    ("tie accepted", C + "memory.py", "if best < 1 or scores.count(best) > 1:", "if best < 1:"),
    ("same text listed twice", C + "memory.py", "for old in [e for e in entries if e.text.strip() == key]:", "for old in []:"),
    ("known chunk id lost", C + "memory.py", "                entry.chunk_id = old.chunk_id", "                pass"),
    ("right invites guessing", C + "memory_api.py", 'description="only if the speaker said the correct fact: that fact, one sentence"',
     'description="the correct fact, one sentence"'),
    ("outcome not logged", C + "memory_api.py", '_LOGGER.info("correct: chunk %s refuted %s", chunk_id, count)', "pass"),
    ("not found not logged", C + "memory_api.py", '_LOGGER.info("correct: written note not found in recent memory")', "pass"),
    ("replacement not logged", C + "memory_api.py", '"noted" if noted else "not noted"', '"noted"'),
    ("four hits", C + "memory.py", "RECALL_HITS = 5", "RECALL_HITS = 4"),
    ("no positive answer", C + "memory_api.py", "say you have no note, ", "say nothing, "),
    ("blames the speaker", C + "memory_api.py", "not that you weren't told.", "not that you forgot."),
    ("recall optional", C + "memory_api.py", '"Always use recall before answering', '"Use recall when answering'),
    ("merge not explained", C + "memory_api.py", "To merge notes, one call per note", "To fix notes, one call"),
    ("recall scope unnamed", C + "memory_api.py", '"Look up what the household told you: people, ages, birthdays, plans, "', '"Look up something the household told you before. "'),
    ("recall not logged", C + "memory_api.py", '_LOGGER.info("recall: %s hits", len(kept))', "pass"),
    # (No mutant drops `best < 1`: with two or more entries all at 0 the top is a tie anyway.)
    ("single entry needs a word", C + "memory.py", "if len(entries) == 1:\n        return entries[0]", "if False:\n        return entries[0]"),
    ("replace after failed refutation", C + "memory_api.py", "if not isinstance(count, int) or count < 1:\n            _LOGGER", "if False:\n            _LOGGER"),
    ("corrected entry kept", C + "memory_api.py", "        self._recent.drop(self._device, entry)\n", ""),
    ("oldest twin chosen", C + "memory_api.py", '(r["chunk_id"] for r in rows', '(r["chunk_id"] for r in reversed(rows)'),
    ("cut snippet never matches", C + "memory.py", 'if not snippet.endswith("…"):\n        return False', 'if True:\n        return False'),
    ("which bound off by one", C + "memory.py", "0 < len(text) <= WHICH_MAX", "0 < len(text) <= WHICH_MAX + 1"),
    ("whole-tool bound widened", C + "memory.py", "CORRECT_TIMEOUT = 8.0", "CORRECT_TIMEOUT = 10.0"),
    ("half success called unreachable", C + "memory_api.py", 'answer = memory.MSG_HALF if state["refuted"] else memory.MSG_UNREACHABLE', "answer = memory.MSG_UNREACHABLE"),
    ("not admitted said noted", C + "memory_api.py", "if isinstance(admitted, int) and admitted < 1:", "if False:"),
    ("recall hits not listed", C + "memory_api.py", "                self._recent.add(self._device, memory.Entry(content, hit[\"chunk_id\"], now))\n", "                pass\n"),
    ("choices not cut", C + "memory.py", "if len(e.text) <= CHOICE_CHARS", "if True"),
    ("project not checked", C + "__init__.py", "if MEMORY_TOOLS <= tools and project == expected:", "if MEMORY_TOOLS <= tools:"),
    ("project option ignored", C + "__init__.py", "expected = entry.options.get(CONF_PROJECT, DEFAULT_PROJECT)", "expected = DEFAULT_PROJECT"),
    ("whoami failure swallowed", C + "__init__.py", "        project = await client.whoami()\n", "        project = await client.whoami() if False else \"household\"\n"),
    ("static key ignored", C + "__init__.py", "    if CONF_API_KEY in entry.data:", "    if False:"),
    ("401 not told apart", C + "client.py", "VornikAuthError if resp.status in (401, 403)", "VornikAuthError if resp.status in (499,)"),
    ("token outside the bound", C + "memory_api.py", "async with asyncio.timeout(memory.TIMEOUT):", "async with asyncio.timeout(memory.TIMEOUT + 2):"),
    ("bare host not completed", C + "config_flow.py", 'if path in ("", "/"):\n        path = MCP_PATH', 'if False:\n        path = MCP_PATH'),
    ("trailing slash kept", C + "config_flow.py", 'path = url.path.rstrip("/")', "path = url.path"),
    ("refusal not logged", C + "config_flow.py", '_LOGGER.warning("Vornik refused the key at %s: %s", url, err)', "pass"),
    ("retry on timeout", C + "memory_api.py", "        except TimeoutError:\n            _LOGGER.warning(\"Vornik %s took longer than %s s\", name, memory.TIMEOUT)",
     "        except TimeoutError:\n            return await self._client.call(name, args)"),
]


def run() -> bool:
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"],
                       cwd=ROOT, capture_output=True, text=True)
    return r.returncode == 0


def main() -> int:
    if not run():
        print("suite is not green before mutating")
        return 1
    survived = 0
    for name, path, old, new in MUTANTS:
        f = ROOT / path
        src = f.read_text()
        if src.count(old) != 1:
            print(f"  REFUSED  {name}: pattern found {src.count(old)} times")
            survived += 1
            continue
        f.write_text(src.replace(old, new))
        try:
            green = run()
        finally:
            f.write_text(src)
        print(f"  {'SURVIVED' if green else 'CAUGHT  '}  {name}")
        survived += green
    print(f"\n{len(MUTANTS) - survived}/{len(MUTANTS)} caught")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
