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
- **0.3.1** fixes three things found in the first live run on 2026-12-14 (reviewed in three
  rounds, the last GREEN):
  - Vornik's `untrusted_content` tags reached a phone notification. They are now removed for
    phones and speakers and kept for the model.
  - The model once told a user "task's running" after a refusal. Every refusal now begins
    "Not started:", decided by what happened, not by the wording.
  - A push Vornik would not register was silent. It is now a warning.
- **Stage 2 is live on the reference install.** "Vornik work" is in the agent's LLM APIs; the
  latency gate passed on 2026-12-14 (n = 40 a column, no measurable rise: p90 1792 ms memory
  only, 1139 ms with work; median +70 ms). A typed request ran `quick-research`, and its result
  reached the phones. Device-filter and day-bound refusals were seen live, with no Vornik call.
- **The push could not reach Home Assistant** on the reference install: Vornik's host has no
  route to Home Assistant's LAN address (10 attempts timed out). 0.3.1 adds the option to push
  to the external `https` URL, and reads each open task's status every 5 minutes as a backstop
  (hourly before). The option's change was reviewed in three rounds, the last GREEN.
  **Fixed live on 2026-12-14:** 0.3.1 installed with `push_url: external`; two requests were
  delivered by push 48 s and 60 s after starting, before the first 5-minute read.
- **0.3.2** (2026-12-14), from that evening's live use, reviewed GREEN:
  - Vornik's own `NOTIFY_REJECTED:` answer is "Not started:" with no entry kept and the day's
    start given back; before, it left a `pending` entry and the model promised a result.
  - The device refusal says "work can't be started from this device", naming no device.
  - The work prompt says `start_work` is the only way to have something new looked up, and not
    to retry after "Not started:".
  - Repository rules: `docs/ENGINEERING-TENETS.md`, `SECURITY.md`, `AGENTS.md`, a bug form.
  - The release gate checks every job of the CI run on the tagged commit (below).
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
    python3 scripts/mutate.py              # every row, in parallel (MUTATE_JOBS, default all CPUs)
    python3 scripts/mutate.py "renotice"   # only the matching rows

Each mutant runs in its own temporary copy of the repository, so the working tree is never
modified and a killed run leaves nothing behind.

**Releases:** CI runs the tests and the full mutation check on every branch push (a newer push
cancels an older run on the same branch). The Release workflow does not repeat them: it
publishes only if CI succeeded on the exact tagged commit. So tag a commit after its CI is
green.

## Next, in order

1. ~~Release 0.3.0~~: done 2026-12-14.
2. ~~Give stage 2 to the agent~~: done 2026-12-14 (above). The agent's settings form fails
   while listing models, so its LLM APIs are changed as a config subentry update.
3. **Prove stage 2 done**, on the reference install. Done: a typed request delivered to the
   phones; refusals by device filter and day bound. Left:
   - with `push_url` external, a request delivered by its push, well inside 5 minutes;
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

- **The release gate** (`.github/workflows/release.yml`) was reviewed in 10 rounds on
  2026-12-14; the maintainer shipped it after round 10. Declined, each checked against the code
  or a run of the step's script against a stub `gh`: a skipped job passing (its conclusion is
  `skipped`, which fails the check); a cancelled run waiting 2 hours (a completed run with no
  green job errors at once); a push run waiting for approval (approval holds only fork pull
  request runs and protected environments; the gate counts push runs, and CI uses no
  environment). Open MINORs, not fixed: an API answer whose shape changed would read as "no
  run" until the 2-hour timeout; the "no top-level job has an `if`" assumption is stated, not
  checked.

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
