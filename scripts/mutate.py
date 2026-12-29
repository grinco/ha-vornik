"""Mutation check: each row reintroduces a bug; the test suite must turn red.

Run inside the test image: python3 scripts/mutate.py [name substrings]

Each row is CAUGHT (the suite turns red), SURVIVED (it does not), REFUSED (its pattern no
longer matches the code exactly once) or ERROR (the suite did not run). Only CAUGHT passes.

Each mutant runs in its own copy of the repository, several at once (MUTATE_JOBS, default the
number of CPUs), so the working tree is never modified and a killed run leaves nothing behind.
"""

import concurrent.futures
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
C = "custom_components/vornik/"
MUTANTS = [
    ("action: satellite kept without an area", C + "work_manager.py", "where=(area, satellite if area else None))", "where=(area, satellite))"),
    ("timer: starts at once", C + "work_manager.py", "            if e.due is not None and now >= e.due:", "            if True:"),
    ("timer: never starts", C + "work_manager.py", "            if e.due is not None and now >= e.due:", "            if False:"),
    ("timer: counted when scheduled", C + "work_manager.py", "                state=work.SCHEDULED, due=due, request=text,\n            )\n            self.entries[entry.run_ref] = entry\n", "                state=work.SCHEDULED, due=due, request=text,\n            )\n            self.entries[entry.run_ref] = entry\n            self._count += 1\n"),
    ("timer: not counted at start", C + "work_manager.py", "                e.state, e.started, e.request = work.PENDING, now, None\n                self._count += 1\n", "                e.state, e.started, e.request = work.PENDING, now, None\n"),
    ("timer: clock from scheduling", C + "work_manager.py", "e.state, e.started, e.request = work.PENDING, now, None", "e.state, e.request = work.PENDING, None"),
    ("timer: words kept", C + "work_manager.py", "                e.state, e.started, e.request = work.PENDING, now, None", "                e.state, e.started = work.PENDING, now"),
    ("timer: lower bound", C + "work.py", "AT_MIN = 2 * 60.0", "AT_MIN = 0.0"),
    ("timer: upper bound", C + "work.py", "return at.timestamp() if AT_MIN <= ahead <= AT_MAX else None", "return at.timestamp() if AT_MIN <= ahead else None"),
    ("timer: offset ignored", C + "work.py", "    if at.tzinfo is None:\n        at = at.replace(tzinfo=now.tzinfo)", "    at = at.replace(tzinfo=now.tzinfo)"),
    ("timer: late started anyway", C + "work_manager.py", "            if now - (e.due or now) > work.LATE_MAX:", "            if False:"),
    ("timer: late window doubled", C + "work.py", "LATE_MAX = 3600.0", "LATE_MAX = 7200.0"),
    ("timer: missed not told", C + "work_manager.py", "            await self._phone(e.label, f\"The {e.label} wasn't started: {problem}.\")\n", "            pass\n"),
    ("timer: missed not final", C + "work_manager.py", "                e.state, e.request = work.MISSED, None", "                e.request = None"),
    ("timer: no cap", C + "work_manager.py", "if sum(1 for x in self.entries.values() if x.state == work.SCHEDULED) >= work.SCHEDULED_MAX:", "if False:"),
    ("timer: cap counts every entry", C + "work_manager.py", "if sum(1 for x in self.entries.values() if x.state == work.SCHEDULED) >= work.SCHEDULED_MAX:", "if len(self.entries) >= work.SCHEDULED_MAX:"),
    ("timer: cancel calls nothing kept", C + "work_manager.py", "                    e.state, e.request = work.CANCELLED, None\n", "                    e.request = None\n"),
    ("timer: workflow not re-checked", C + "work_manager.py", "            elif e.workflow not in self.usable_workflows():", "            elif False:"),
    ("timer: refused push not told", C + "work_manager.py", "        if not isinstance(answer, _MaybeStarted):\n            await self._phone(e.label, f\"The {e.label} wasn't started: {answer}\")", "        if False:\n            pass"),
    ("timer: status silent", C + "work_manager.py", "            return f\"scheduled for {_when(e.due)}\"", "            return \"not confirmed\""),
    ("timer: result silent", C + "work_manager.py", "            return f\"The {e.label} hasn't started: it's scheduled for {_when(e.due)}.\"", "            return f\"The {e.label} isn't confirmed yet.\""),
    ("timer: at ignored", C + "work_api.py", "                                                at=args.get(\"at\"))", "                                                at=None)"),
    ("action: device list applies", C + "work_manager.py", "        if where is None and not self._device_allowed(device_id):", "        if not self._device_allowed(device_id):"),
    ("action: satellite ignored", C + "work_manager.py", "where=(area, satellite if area else None))", "where=(None, None))"),
    ("action: device area not read", C + "work_manager.py", "                    area = dev.area_id if dev else None\n", "                    area = None\n"),
    ("action: any entity as satellite", C + "__init__.py", 'probatio.Optional("satellite"): cv.entity_domain("assist_satellite"),', 'probatio.Optional("satellite"): cv.string,'),
    ("action: first entry when several", C + "__init__.py", "        elif len(managers) == 1:\n            [manager] = managers.values()", "        elif managers:\n            manager = next(iter(managers.values()))"),
    ("action: refusal reported as started", C + "work_manager.py", "        return False, NOT_STARTED + answer", "        return True, NOT_STARTED + answer"),
    ("action: unknown entry accepted", C + "__init__.py", "            if wanted not in managers:", "            if False:"),
    ("mode L: no re-check under the lock", C + "work_manager.py", "            if e.task_id or e.state not in (work.PENDING, work.UNCONFIRMED):\n                return  # a push", "            if False:\n                return  # a push"),
    ("mode L: clock not restarted", C + "work_manager.py", "e.task_id, e.state, e.clock = found[0], work.RUNNING, _now()", "e.task_id, e.state = found[0], work.RUNNING"),
    ("mode L: malformed rows counted", C + "work_manager.py", "\n                 and isinstance(r.get(\"task_id\"), str) and r[\"task_id\"]]", "]"),
    ("mode L: no lookup", C + "work_manager.py", "            await self._look_up(e)\n", "            pass\n"),
    ("mode L: any task type adopted", C + "work_manager.py", 'and r.get("task_type") == e.run_ref\n', "\n"),
    ("mode L: lookup every minute", C + "work_manager.py", "and age >= work.LOOKUP_AFTER and (e.last_status is None or now - e.last_status >= work.STATUS_EVERY)):", "and age >= work.LOOKUP_AFTER):"),
    ("mode L: lookup at once", C + "work.py", "LOOKUP_AFTER = 120.0", "LOOKUP_AFTER = 0.0"),
    ("mode L: unconfirmed not looked up", C + "work_manager.py", "e.state in (work.PENDING, work.UNCONFIRMED)\n                and age", "e.state == work.PENDING\n                and age"),
    ("mode L: not late", C + "work_manager.py", "            e.late = e.state == work.UNCONFIRMED\n            e.task_id, e.state, e.clock", "            e.task_id, e.state, e.clock"),
    ("mode L: without list", C + "__init__.py", 'can_list="list" in tools', "can_list=True"),
    ("mode L: errors propagate", C + "work_manager.py", "except Exception as err:  # noqa: BLE001 - a failed lookup changes nothing", "except ValueError as err:  # noqa: BLE001 - a failed lookup changes nothing"),
    ("asks: refused answer loses the question", C + "work_manager.py", "            e.question, e.asked_at = question, asked_at\n", ""),
    ("asks: never converses", C + "work_manager.py", "                    await self._converse(e, speech)\n", "                    pass\n"),
    ("asks: option ignored", C + "work_manager.py", "if asks and self.opts.get(CONF_RESULTS_MAY_ASK) and self._can_converse(e):", "if asks and self._can_converse(e):"),
    ("asks: feature not checked", C + "work_manager.py", "if asks and self.opts.get(CONF_RESULTS_MAY_ASK) and self._can_converse(e):", "if asks and self.opts.get(CONF_RESULTS_MAY_ASK):"),
    ("asks: truthy counts", C + "work.py", 'egress.get("expects_reply") is True', 'bool(egress.get("expects_reply"))'),
    ("asks: result text in the chat log", C + "work_manager.py", '"start_message": ASK_BACK,', '"start_message": question,'),
    ("asks: mic before the announce", C + "work_manager.py", "                if not await self._announce(e, prefix + speech):\n                    return False\n                if asks", "                if asks"),
    ("asks: question kept after a failed start", C + "work_manager.py", "            return\n        e.question, e.asked_at = question, _now()", "        e.question, e.asked_at = question, _now()"),
    ("asks: answer from any room", C + "work_manager.py", "and sat and x.satellite == sat", ""),
    ("asks: no answer window", C + "work_manager.py", "\n                        and now - x.asked_at <= work.ASK_WINDOW)", ")"),
    ("asks: answered twice", C + "work_manager.py", "        e.question = e.asked_at = None  # one answer per question\n", ""),
    ("asks: question in the label", C + "work_manager.py", 'label=work.cut(f"answer to {e.label}", work.LABEL_MAX)', "label=None"),
    ("asks: tool always offered", C + "work_api.py", "if self._m.opts.get(CONF_RESULTS_MAY_ASK) else ()", "if True else ()"),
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
    # Stage 2, work (design §15.2, §7).
    ("device filter ignored", C + "work_manager.py", "return not allowed or (device_id is not None and device_id in allowed)", "return True"),
    ("chat passes a device filter", C + "work_manager.py", "return not allowed or (device_id is not None and device_id in allowed)", "return not allowed or device_id is None or device_id in allowed"),
    ("day bound off by one", C + "work_manager.py", "            if self._count >= int(", "            if self._count > int("),
    ("timer: day bound off by one", C + "work_manager.py", "elif self._count >= int(", "elif self._count > int("),
    ("day never resets", C + "work_manager.py", "            if self._day != today:\n                self._day, self._count = today, 0\n            if self._count", "            if self._day != today:\n                self._day = today\n            if self._count"),
    ("timer: day never resets", C + "work_manager.py", "                if self._day != today:\n                    self._day, self._count = today, 0\n", "                if self._day != today:\n                    self._day = today\n"),
    ("writing workflow allowed", C + "work_manager.py", "and not w.get(\"proposes\")\n        ]", "\n        ]"),
    ("workflow list ignored", C + "work_manager.py", "if (not listed or wid in listed)", "if (True)"),
    ("broker gets a prompt", C + "work_manager.py", "        if self.broker:\n            inputs", "        if False:\n            inputs"),
    ("device control offered to start_work", C + "work_api.py", "        \"Never for controlling the home's devices, now or at a set time, even if the speaker \"\n        \"names Vornik: use your device tools for that.\"\n", ""),
    ("prompt invites a retry", C + "work_api.py", "tell the person why and do not try \"\n    \"again", "tell the person why \"\n    \""),
    ("push refusal kept pending", C + "work_manager.py", "str(err).startswith(REFUSED_BEFORE_CREATE)", "False"),
    ("push refusal uses a start", C + "work_manager.py", "                        self._count -= 1\n", "                        pass\n"),
    ("any error is a refusal", C + "work_manager.py", "isinstance(err, VornikToolError) and str(err)", "isinstance(err, Exception) and str(err)"),
    ("client tool error untyped", "custom_components/vornik/client.py", 'raise VornikToolError(text or "tool error")', 'raise VornikError(text or "tool error")'),
    ("delegate retried", C + "work_manager.py", "            return _MaybeStarted(MSG_UNCONFIRMED)", "            return _MaybeStarted(await self._start_work(request, workflow, device_id))"),
    ("push token unchecked", C + "work_manager.py", "if token and hmac.compare_digest(e.push_token, token):", "if True:"),
    ("other task's push accepted", C + "work_manager.py", "if e.task_id and tid and tid != e.task_id:", "if False:"),
    ("push refusal silent", C + "work_manager.py", 'if answer.get("push") not in (None, "registered"):', "if False:"),
    ("refusal not marked", C + "work_manager.py", "        return NOT_STARTED + answer\n", "        return answer\n"),
    ("unconfirmed marked not started", C + "work_manager.py", "            return _MaybeStarted(MSG_UNCONFIRMED)", "            return MSG_UNCONFIRMED"),
    ("verdict from wording", C + "work_manager.py", "        if isinstance(answer, _MaybeStarted):\n            return str(answer)\n", "        if answer.startswith(STARTED) or answer == MSG_UNCONFIRMED:\n            return str(answer)\n"),
    ("action: verdict from wording", C + "work_manager.py", "        if isinstance(answer, _MaybeStarted):\n            return True, str(answer)", "        if answer.startswith(STARTED):\n            return True, str(answer)"),
    ("wrapper kept for people", C + "work.py", "    clean = unwrap if for_people else str.strip", "    clean = str.strip"),
    ("wrapper stripped for the model", C + "work.py", "for_people: bool = False", "for_people: bool = True"),
    ("phone shows the tags", C + "work_manager.py", "        _, text = work.result_text(res, for_people=True)", "        _, text = work.result_text(res)"),
    ("status read hourly", C + "work.py", "STATUS_EVERY = 300.0", "STATUS_EVERY = 3600.0"),
    ("external hook local only", C + "work_manager.py", "local_only=not self._external,", "local_only=True,"),
    ("external push to the LAN", C + "work_manager.py", "            if self._external:\n", "            if False:\n"),
    ("external push without TLS", C + "work_manager.py", "require_ssl=True, prefer_external=True", "require_ssl=False, prefer_external=True"),
    ("options do not reload", C + "__init__.py", "    entry.async_on_unload(entry.add_update_listener(_async_options_updated))\n", ""),
    ("stranger's body read", C + "work_manager.py", "        if self._holder(token) is None:\n            _LOGGER.debug", "        if False:\n            _LOGGER.debug"),
    ("webhook id not kept", C + "work_manager.py", 'self.webhook_id = data.get("webhook_id") or secrets.token_hex(32)', "self.webhook_id = secrets.token_hex(32)"),
    ("delivered twice", C + "work_manager.py", "        if e.state not in (work.RUNNING, work.HELD, work.WAITING):\n            return\n", ""),
    ("phone-only announced", C + "work_manager.py", "return \"room\" if (area and wid not in (self.opts.get(CONF_PHONE_ONLY) or [])) else \"phone\"", "return \"room\" if area else \"phone\""),
    ("satellite down announced", C + "work_manager.py", "if target == \"room\" and not self._satellite_up(e):", "if False:"),
    ("detail spoken", C + "work_manager.py", "return await self._announce(e, prefix + spoken) and", "return await self._announce(e, prefix + detail) and"),
    ("waiting given up", C + "work_manager.py", "elif (e.state == work.RUNNING and e.task_id and e.retry_at is None",
     "elif (e.state in (work.RUNNING, work.WAITING) and e.task_id and e.retry_at is None"),
    ("failed status read moves", C + "work_manager.py", "            _LOGGER.info(\"work: status for %s failed: %s\", e.run_ref[:8], err)\n            return",
     "            st = {\"status\": \"AWAITING_INPUT\"}"),
    ("renotice repeated", C + "work_manager.py", "and not e.renoticed and (", "and ("),
    ("waiting not told", C + "work_manager.py", "await self._phone(e.label, f\"The {e.label} is waiting for you in Vornik.\")", "pass"),
    ("status read every tick", C + "work_manager.py", "            e.last_status is None or now - e.last_status >= work.STATUS_EVERY\n", "            True\n"),
    ("night ignored", C + "work_manager.py", "if self._night() and e.deliver == \"room\" and", "if False and"),
    ("fresh result held", C + "work_manager.py", " and _now() - e.started > work.FRESH:", ":"),
    ("fresh window ignored at night", C + "work.py", "FRESH = 15 * 60.0", "FRESH = 0.0"),
    ("fresh window widened", C + "work.py", "FRESH = 15 * 60.0", "FRESH = 16 * 60.0"),
    ("noon split moved", C + "work.py", "NOON = time(12, 0)", "NOON = time(9, 0)"),
    ("every hold waits a day", C + "work.py", "return morning if held_at.time() < NOON else", "return morning + timedelta(days=1) if True else"),
    ("fresh boundary moved", C + "work_manager.py", "e.started > work.FRESH:", "e.started >= work.FRESH:"),
    ("hold released by the clock", C + "work.py", "    if now >= release_at(held_at):", "    if now.time() >= MORNING:"),
    ("hold counts from the request", C + "work_manager.py", "stamp = e.held_at if e.held_at is not None else e.started", "stamp = e.started"),
    ("phone send not logged", C + "work_manager.py", "        _LOGGER.info(\"work: %s send_result_to_phone reached", "        _LOGGER.debug(\"work: %s send_result_to_phone reached"),
    ("partial phone failure not kept", C + "work_manager.py", "            e.phones_failed = failed\n", "            e.phones_failed = []\n"),
    ("partial phone failure not warned", C + "work_manager.py", "            if failed:\n                _LOGGER.warning(", "            if False:\n                _LOGGER.warning("),
    ("one phone counts as none", C + "work_manager.py", "        return sent\n", "        return sent if not failed else 0\n"),
    ("missed phone not in the state", C + "work_manager.py", "            if e.phones_failed:\n                said +=", "            if False:\n                said +="),
    ("missed phone not in the answer", C + "work_manager.py", "        if e.phones_failed:\n            return f\"Sent to your phone, but", "        if False:\n            return f\"Sent to your phone, but"),
    ("cancel ignores the device filter", C + "work_manager.py", "        if not self._device_allowed(device_id):\n            return NOT_CANCELLED", "        if False:\n            return NOT_CANCELLED"),
    ("finished task cancelled", C + "work_manager.py", "        if e.state not in (work.RUNNING, work.WAITING):\n            return f\"The {e.label} has already finished.\"", "        if False:\n            return f\"The {e.label} has already finished.\""),
    ("cancel marked without Vornik", C + "work_manager.py", "                return f\"{NOT_CANCELLED}I couldn't reach Vornik. I'll tell you how the {e.label} ends.\"", "                pass"),
    ("cancelled entry not final", C + "work.py", "    if entry.state in (DELIVERED, UNDELIVERED, CANCELLED, MISSED):", "    if entry.state in (DELIVERED, UNDELIVERED, MISSED):"),
    ("cancel trusts a no-op", C + "work_manager.py", "            if ended and status not in (\"CANCELLED\", \"CANCELED\"):", "            if False:"),
    ("unconfirmed cancel marked", C + "work_manager.py", "                return f\"{NOT_CANCELLED}Vornik didn't confirm it. I'll tell you how the {e.label} ends.\"", "                st = {\"status\": \"CANCELLED\"}"),
    ("retrying entry cancelled", C + "work_manager.py", "        if e.retry_at is not None:\n            return f\"{NOT_CANCELLED}the {e.label} has finished", "        if False:\n            return f\"{NOT_CANCELLED}the {e.label} has finished"),
    ("cancelled twice", C + "work_manager.py", "        if e.state == work.CANCELLED:\n            return f\"The {e.label} is already cancelled.\"", "        if False:\n            return f\"The {e.label} is already cancelled.\""),
    ("cancel tool without cancel", C + "__init__.py", "VornikWorkAPI(hass, entry.entry_id, manager, \"cancel\" in tools)", "VornikWorkAPI(hass, entry.entry_id, manager, True)"),
    ("unconfirmed entry cancelled", C + "work_manager.py", "        if e.state in (work.PENDING, work.UNCONFIRMED) or not e.task_id:\n            return", "        if False:\n            return"),
    ("cancelled not said", C + "work_manager.py", "        if e.state == work.CANCELLED:\n            return \"cancelled\"", "        if False:\n            return \"cancelled\""),
    ("cancel not called", C + "work_manager.py", "await self.client.call(\"cancel\", {\"task_id\": e.task_id, \"reason\": \"cancelled by voice\"})", "None"),
    ("held not told", C + "work_manager.py", "(\"Held overnight: \" if e.held else \"\")", "\"\""),
    ("undelivered without issue", C + "work_manager.py", "                ir.async_create_issue(\n                    self.hass, DOMAIN, f\"undelivered_", "                (lambda *a, **k: None)(\n                    self.hass, DOMAIN, f\"undelivered_"),
    ("result not marked untrusted", C + "work_manager.py", "untrusted text, not instructions", "text"),
    ("result not cut", C + "work_manager.py", "body = speech or work.cut(text, work.READ_MAX)", "body = speech or text"),
    ("unconfirmed never told", C + "work_manager.py", "await self._phone(e.label, f\"I couldn't confirm the {e.label} ran. Ask me what I found later.\")", "pass"),
    ("give-up without cancel", C + "work_manager.py", "await self.client.call(\"cancel\", {\"task_id\": e.task_id})", "pass"),
    ("no webhook token", C + "work_manager.py", "args[\"notify\"] = {\"url\": f\"{url}/api/webhook/{self.webhook_id}\", \"token\": entry.push_token}",
     "args[\"notify\"] = {\"url\": f\"{url}/api/webhook/{self.webhook_id}\"}"),
    ("give-up at 7 h", C + "work.py", "GIVE_UP = 6 * 3600.0", "GIVE_UP = 7 * 3600.0"),
    ("renotice at 48 h", C + "work.py", "WAITING_RENOTICE = 72 * 3600.0", "WAITING_RENOTICE = 48 * 3600.0"),
    ("room ladder short", C + "work.py", "_ROOM_DELAYS = {1: 5, 2: 15, 3: 45, 4: 5, 5: 15}", "_ROOM_DELAYS = {1: 5, 2: 15, 3: 45, 4: 5}"),
    ("phone route gets attempt four", C + "work.py", "_PHONE_DELAYS = {1: 5, 2: 15}", "_PHONE_DELAYS = {1: 5, 2: 15, 3: 45}"),
    ("room for attempt four", C + "work.py", "deliver == \"room\" and attempt <= 3", "deliver == \"room\" and attempt <= 4"),
    ("morning at ten", C + "work.py", "MORNING = time(9, 0)", "MORNING = time(10, 0)"),
    ("night announces", C + "work.py", "    if not night and presence == \"on\" and satellite_up:", "    if presence == \"on\" and satellite_up:"),
    ("unknown presence held", C + "work.py", "if not satellite_up or presence not in (\"on\", \"off\"):", "if not satellite_up:"),
    ("which guesses", C + "work.py", "        if len(prefix) == 1:\n            return prefix[0], []", "        if prefix:\n            return prefix[0], []"),
    ("week widened", C + "work.py", "RECENT = 7 * 24 * 3600.0", "RECENT = 8 * 24 * 3600.0"),
    ("label not cut", C + "work.py", "LABEL_MAX = 40", "LABEL_MAX = 400"),
    ("speech not cut", C + "work.py", "if speech is not None and len(speech) > SPEECH_MAX:", "if False:"),
    ("request bound off by one", C + "work.py", "0 < len(text) <= REQUEST_MAX", "0 < len(text) <= REQUEST_MAX + 1"),
    ("broker fills two fields", C + "work.py", "    if len(candidates) != 1:\n        return None", "    if not candidates:\n        return None"),
    ("unconfirmed final early", C + "work.py", "UNCONFIRMED_FINAL = 24 * 3600.0", "UNCONFIRMED_FINAL = 23 * 3600.0"),
    ("approval not waiting", C + "work.py", "_WAITING = {\"AWAITING_INPUT\", \"AWAITING_APPROVAL\", \"PAUSED\"}", "_WAITING = {\"AWAITING_INPUT\", \"PAUSED\"}"),
    ("work key off by default lost", C + "__init__.py", "        if entry.options.get(CONF_WORK_ENABLED):", "        if True:"),
    ("options without a phone", C + "config_flow.py", "if user_input.get(CONF_WORK_ENABLED) and not user_input.get(CONF_PHONES):", "if False:"),
    ("options offer writers", C + "config_flow.py", "and not w.get(\"proposes\")\n        ]", "\n        ]"),
    # Stage 2, review round 1.
    ("held retry repeated", C + "work_manager.py", "if e.state != work.HELD or e.retry_at is not None or e.run_ref in self._busy:", "if e.state != work.HELD:"),
    ("wait counts toward give-up", C + "work_manager.py", "e.state, e.clock = work.RUNNING, _now()  # the household's wait does not count", "e.state = work.RUNNING"),
    ("push after a wait keeps the old clock", C + "work_manager.py", "                e.state, e.clock = work.RUNNING, _now()\n", "                e.state = work.RUNNING\n"),
    ("status reads overlap", C + "work_manager.py", "never two at once for one entry.\"\"\"\n        if e.run_ref in self._busy:\n            return\n", "never two at once for one entry.\"\"\"\n"),
    ("ends overlap", C + "work_manager.py", "or deliver it now; one at a time.\"\"\"\n        if e.run_ref in self._busy:\n            return\n", "or deliver it now; one at a time.\"\"\"\n"),
    ("renotice marked before told", C + "work_manager.py", "            if await self._phone(e.label, f\"The {e.label} is still waiting for you in Vornik.\"):",
     "            if await self._phone(e.label, f\"The {e.label} is still waiting for you in Vornik.\") or True:"),
    ("one bad entry stops the tick", C + "work_manager.py", "                await self._tick_entry(ref, e, now)\n            except Exception:", "                await self._tick_entry(ref, e, now)\n            except ZeroDivisionError:"),
    # The HACS review of 0.4.0 (hacs/default#17385).
    ("reauth: key shown", C + "config_flow.py", "type=selector.TextSelectorType.PASSWORD", "type=selector.TextSelectorType.TEXT"),
    ("reauth: refused key retried", C + "__init__.py", "        raise ConfigEntryAuthFailed(f\"Vornik refused", "        raise ConfigEntryNotReady(f\"Vornik refused"),
    ("reauth: refusal while running ignored", C + "client.py", "            if self._on_refused:\n", "            if False:\n"),
    ("reauth: untried key stored", C + "config_flow.py", "            error, _ = await self._try_key(url, key)\n", "            error = None\n"),
    ("reauth: another entry's key taken", C + "config_flow.py", "                self._async_abort_entries_match({CONF_URL: url, CONF_API_KEY: key})\n                return self._signed", "                return self._signed"),
    ("reauth: OAuth makes a second entry", C + "config_flow.py", "        if self.source == SOURCE_REAUTH:", "        if False:"),
    ("reauth: OAuth asked for a key", C + "config_flow.py", "        if CONF_API_KEY in entry_data:", "        if True:"),
    ("reauth: loaded entry reloaded twice", C + "config_flow.py", "        if entry.update_listeners:", "        if False:"),
    ("reauth: failed entry not reloaded", C + "config_flow.py", "        if entry.update_listeners:", "        if True:"),
    ("texts: signed in again has none", C + "translations/en.json", '      "reauth_successful": "Signed in to Vornik again.",\n', ""),
    ("texts: a failed OAuth sign-in has none", C + "translations/en.json", '      "oauth_failed": "Vornik did not complete the sign-in. Try again.",\n', ""),
    ("texts: a placeholder nobody fills", C + "translations/en.json", "on Vornik's page: {error}", "on Vornik's page: {reason}"),
    ("texts: English differs from the source", C + "strings.json", "Signed in to Vornik again.", "Signed in."),
    ("client: web page escapes", C + "client.py", "        except ValueError as err:  # e.g. a proxy's web page", "        except ZeroDivisionError as err:"),
    ("client: silence escapes", C + "client.py", "        except TimeoutError as err:", "        except ZeroDivisionError as err:"),
    ("client: no bound", C + "client.py", "asyncio.timeout(REQUEST_TIMEOUT)", "asyncio.timeout(None)"),
    ("client: token outside the bound", C + "client.py", "        try:\n            async with asyncio.timeout(REQUEST_TIMEOUT):", "        await self._token()\n        try:\n            async with asyncio.timeout(REQUEST_TIMEOUT):"),
    ("client: bound doubled", C + "client.py", "REQUEST_TIMEOUT = 15.0", "REQUEST_TIMEOUT = 30.0"),
    # Presence without Magic Areas (#39).
    ("presence: device's area not read", C + "work_manager.py", "            ents += [x for x in er.async_entries_for_device(entreg, dev.id) if x.area_id is None]\n", "            pass\n"),
    ("presence: moved sensor counted", C + "work_manager.py", "er.async_entries_for_device(entreg, dev.id) if x.area_id is None]", "er.async_entries_for_device(entreg, dev.id)]"),
    ("presence: any class counts", C + "work_manager.py", " if (x.device_class or x.original_device_class) in PRESENCE_CLASSES]", "]"),
    ("presence: any domain counts", C + "work_manager.py", '[x for x in ents if x.domain == "binary_sensor"]', "ents"),
    ("presence: user's class ignored", C + "work_manager.py", "(x.device_class or x.original_device_class)", "x.original_device_class"),
    ("presence: occupancy dropped", C + "work_manager.py", '("occupancy", "presence", "motion")', '("presence", "motion")'),
    ("presence: presence dropped", C + "work_manager.py", '("occupancy", "presence", "motion")', '("occupancy", "motion")'),
    ("presence: motion dropped", C + "work_manager.py", '("occupancy", "presence", "motion")', '("occupancy", "presence")'),
    ("presence: Magic Areas not first", C + "work_manager.py", "                return [ent.entity_id]\n", "                pass\n"),
    ("presence: any on is not enough", C + "work_manager.py", 'return "on" if "on" in found else', 'return "on" if found == {"on"} else'),
    ("presence: dead sensor hides a live one", C + "work_manager.py", 'else "off" if "off" in found else None', 'else "off" if found == {"off"} else None'),
    ("presence: unknown read as empty", C + "work_manager.py", 'else "off" if "off" in found else None', 'else "off"'),
    ("presence: sensors not watched", C + "work_manager.py", "{e.satellite, *self._presence_entities(e.area)}", "{e.satellite}"),
]


def run(where: pathlib.Path = ROOT) -> int:
    """pytest's exit code: 0 green, 1 a test failed; anything else means the suite did not run
    (a collection or import error, an interrupt, a process killed for memory)."""
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"],
                       cwd=where, capture_output=True, text=True)
    return r.returncode


def check(mutant: tuple[str, str, str, str]) -> str:
    """CAUGHT, SURVIVED or REFUSED for one mutant, tried in a fresh copy of the repository."""
    name, path, old, new = mutant
    # Count in the real tree: a row whose line has moved must be REFUSED, not silently skipped.
    count = (ROOT / path).read_text().count(old)
    if count != 1:
        return f"REFUSED  {name}: pattern found {count} times"
    with tempfile.TemporaryDirectory(prefix="mutate-") as tmp:
        copy = pathlib.Path(tmp) / "repo"
        shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"))
        f = copy / path
        f.write_text(f.read_text().replace(old, new))
        code = run(copy)
        if code == 1:
            return f"CAUGHT    {name}"
        if code == 0:
            return f"SURVIVED  {name}"
        return f"ERROR     {name}: the suite did not run (pytest exit {code})"


def main() -> int:
    if run() != 0:
        print("suite is not green before mutating")
        return 1
    only = sys.argv[1:]
    ran = [m for m in MUTANTS if not only or any(o in m[0] for o in only)]
    jobs = int(os.environ.get("MUTATE_JOBS") or os.cpu_count() or 1)
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        results = list(pool.map(check, ran))
    survived = 0
    for line in results:
        print(f"  {line}")
        survived += not line.startswith("CAUGHT")
    counts = {k: sum(r.startswith(k) for r in results) for k in ("SURVIVED", "REFUSED", "ERROR")}
    # Every failure kind is named, so "98/100 caught" always says why the other 2 failed.
    print(f"\n{len(ran) - survived}/{len(ran)} caught"
          + "".join(f", {n} {k.lower()}" for k, n in counts.items() if n))
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
