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
    ("four hits", C + "memory.py", "RECALL_HITS = 3", "RECALL_HITS = 4"),
    ("event_time ignored for age", C + "memory.py", '_parse_when(hit.get("event_time")) or ', ""),
    ("error text returned", C + "memory_api.py", "_LOGGER.warning(\"Vornik %s failed: %s\", name, err)",
     "return {\"hits\": [{\"content\": str(err)}]}"),
    ("errors propagate", C + "memory_api.py", "except Exception as err:", "except ValueError as err:"),
    ("one memory tool is enough", C + "__init__.py", "if MEMORY_TOOLS <= tools and", "if MEMORY_TOOLS & tools and"),
    ("no repair issue", C + "__init__.py", "        ir.async_create_issue(", "        (lambda *a, **k: None)("),
    ("third tool offered", C + "memory_api.py", "tools=[RecallTool(self._client), RememberTool(self._client)],",
     "tools=[RecallTool(self._client), RememberTool(self._client), RecallTool(self._client)],"),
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
