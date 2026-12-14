# Backlog and handover

This is where to start when picking up work on ha-vornik. The design is `docs/design.md`.
This file holds the current state, the rules, and what comes next, in order.

## Where things stand (2026-12-14)

- **Released and running on the reference install: 0.3.0** (tagged `v0.3.0` on `6807705`,
  installed through HACS on 2026-12-14). It holds stage 1 (memory: recall, remember, correct)
  and stage 2 (work: the "Vornik work" API and its options, the webhook, delivery with the night
  hold). It has 184 tests and 111 mutants, and CI and the Release workflow both ran the full
  mutation check green. Two rounds of code review are done: round 1 was RED, round 2 found one
  MAJOR, and every finding is fixed or answered (`docs/design.md` §6; the household design's
  rev 47 notes).
- **Stage 2 is set up but not yet given to the agent.** A broker work key is in a second
  entry, which loads as a work key with no repair issue. Its catalog lists three workflows, and
  its options are set (work on, two phones, the night entity). "Vornik work" is **not** in the
  agent's LLM APIs yet: that waits for the latency gate (Next, step 2).
- **Stage 3** is outlined only (`docs/design.md` §8). It waits on vornik-enterprise #1114
  (labelled `release:next`) and #1115.

The first household's own choices are in
[`docs/vornik-household-design.md`](https://github.com/grinco/homeassistant-config-v2/blob/master/docs/vornik-household-design.md)
of `grinco/homeassistant-config-v2`: which project, phones, satellites and night entity. That
document also holds the review history, revs 1 to 47. Settings for one house belong there, not
here.

## Rules for this repository

- **It is public.** Never commit a household member's name, a birth date, an address or street,
  an IP address, a private hostname, or a key. Tests use invented content only (flights to
  Lisbon, invoices). Scan the diff and the commit message before every push.
- **Write the test first.** Watch it fail for the right reason, then change the code.
- **Add a mutant for each new rule** in `scripts/mutate.py`. A mutant that survives means a test
  is missing; a test that passes against the old code tests nothing.
- **Have every change reviewed** (design or code) by an architectural review before calling it
  done. Fix what is real; record what is not taken, with the reason.
- **Commits** are authored by the repository owner, with no `Co-Authored-By` and no
  "generated with" footers. `main` takes direct pushes.
- **Releases** are made by pushing a `v*` tag; the Release workflow builds them. Install only
  through HACS, never by copying files onto a Home Assistant host.
- **On a live Home Assistant:** use its MCP tools or the UI, never raw REST calls with a token;
  a bad token can get the client banned. Never use `automation.trigger` to test: it skips
  conditions and actuates real hardware.

**Running the tests locally** (Python 3.14 and
`pytest-homeassistant-custom-component==0.13.375`, or the CI image):

    python3 -m pytest -q
    python3 scripts/mutate.py              # the full run, about 75 minutes
    python3 scripts/mutate.py "renotice"   # only the matching rows

`mutate.py` rewrites source files in place while it runs. Do not edit the working tree, and do
not start a second run, until it has finished. A killed run can leave a mutant behind: check
that every row's original text is present exactly once before committing.

## Next, in order

1. ~~Release 0.3.0~~: done 2026-12-14.
2. **Give stage 2 to the agent at the reference install.** Done on 2026-12-14: the work key was
   minted and added as a second entry, and its options are set. Home Assistant has no internal
   URL set, so the webhook URL falls back to the host's detected LAN address over plain HTTP.
   That address must be in the work project's `companion_push.allowed_cidrs`, which the
   operator sets on Vornik's side; it is not readable from here, so the first push proves it.
   Left:
   1. Run the **latency gate** (`docs/design.md` §4): 20 no-tool questions, two passes, both
      APIs selected against memory only, at most +300 ms at p90. Only if it passes, add
      "Vornik work" to the agent's LLM APIs. If it fails, deselect it and measure the tool
      descriptions.
   2. The reference install's agent is an Ollama subentry whose settings form currently fails
      (`cannot_connect` while listing models), so change its LLM APIs as a config subentry
      update, not through that form.
3. **Prove stage 2 done**, on the reference install:
   - a request spoken at a satellite runs a research workflow, and its result is announced in
     that room;
   - started at night, the result is held and released by the hold rules;
   - "what did you find?" reads the result back;
   - a phone-only workflow's result reaches the phone and is never spoken;
   - a refused device, an exhausted day and an unlisted workflow each say so without calling
     Vornik.
4. **Not built yet,** with no order among them:
   - links for binary artifacts in `send_result_to_phone`, which sends the text only today.
     Vornik's artifact URL lasts 5 minutes, so the integration must fetch the file and store
     it in Home Assistant's media;
   - `assist_satellite.start_conversation` instead of `announce` when a workflow's egress says
     `expects_reply`;
   - sensors for the day's count of started tasks and the key's budget;
   - the workflow's cost estimate in `start_work`'s answer;
   - mode L: find a task whose `delegate` answer was lost, with `list` filtered by `task_type`
     (needs vornik-enterprise #1110);
   - `answer_work`: answer a task waiting for input, and announce `input-required` pushes
     (needs #1114);
   - an INFO log line, with the `run_ref`, for every `send_result_to_phone`;
   - report a partial phone failure: today one phone succeeding counts as delivered.
5. **Stage 3: design first** (`docs/design.md` §8), once #1114 and #1115 ship. Start with the
   open question there, a one-off at a given time.

## Decided, so do not reopen without new evidence

- **Recall before every answer** is Vornik's to provide, not the integration's.
- **Work key types:** ordinary and broker keys are both supported. Writing workflows are never
  started in stage 2.
- **Filters:** the device and workflow lists default to empty, which means all.
- **A failed result read counts as a failed delivery attempt** (§6.5). A Vornik outage longer
  than the ladder therefore ends in `undelivered` and a repair issue; the result stays
  reachable through `work_result`.
- **Repeated waits** each restart the 6 h give-up clock, bounded by the 30-day drop.
- **The memory prompt is capped at 250 words,** from the 2026-12-14 measurement (§4).
- **Answering from `work_result` can reach exposed devices** (§6.7, path 3). Each installation
  decides whether to accept that; the reference install accepts it.
