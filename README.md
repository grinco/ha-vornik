# Vornik for Home Assistant

Gives Home Assistant's voice assistant a **memory** ("remember that the plumber comes on
Tuesday") and lets it **hand longer jobs to [Vornik](https://github.com/EaseIT-cz/vornik)**
("find me a cheap 64 GB USB stick"). When a job is done, the answer is spoken in the room you
asked from, or sent to your phone.

[![Open your Home Assistant instance and add this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=grinco&repository=ha-vornik&category=integration)

> [!TIP]
> **No Vornik yet?** Open Claude Code, Codex or another coding agent that can run commands on
> the computer where Vornik should live, and paste this:
>
> ```text
> Set up Vornik for me. Follow the runbook at https://agents.vornik.io
> ```
>
> It installs Vornik and checks each step. It stops for the two things that stay yours: anything
> that needs admin rights, and typing your AI model's API key.
> Prefer to do it by hand? See Vornik's [Getting Started](https://docs.vornik.io/getting-started/).

## Install

You need [HACS](https://hacs.xyz/docs/use/) in Home Assistant, and a running Vornik (the **No Vornik yet?**
box above).

**1. Get a key for Home Assistant.** In the same coding agent, paste:

```text
Create a Vornik companion key for Home Assistant on a project called "household" (create the
project if it does not exist). It should only read and write memory: no workflows, no
delegation. Print the key once, and tell me the address Home Assistant should use to reach
Vornik from my home network.
```

Keep the key it prints: you need it in step 3, and it is shown only once. The address looks like
`http://192.0.2.10:8080`, with your Vornik
host's own address and port; the integration adds the rest of the path itself.

**2. Install the integration.** Click the **Add to HACS** button at the top of this page, then
**Download**. (By hand: HACS → *Custom repositories*, `https://github.com/grinco/ha-vornik`,
category *Integration*.) Restart Home Assistant when it asks (*Settings → System → Restart*).

**3. Connect it to Vornik.** Click the **Add integration** button:

[![Open your Home Assistant instance and start setting up Vornik.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=vornik)

(Or: *Settings → Devices & services → Add integration → Vornik*.) Choose **A companion key on
the local network**, then paste the address and the key from step 1.

**4. Give the memory to your voice assistant.** Click:

[![Open your Home Assistant instance and show your voice assistants.](https://my.home-assistant.io/badges/voice_assistants.svg)](https://my.home-assistant.io/redirect/voice_assistants/)

Open your assistant, click the gear next to its **Conversation agent**, and tick **Vornik
memory** (next to *Assist*). Save.

Try it: *"Remember that the bins go out on Thursday."* Then: *"When do the bins go out?"*

Not working? Open *Settings → System → Repairs*. A Vornik entry there says what is wrong with
the key. If Vornik no longer accepts it (it was revoked, say), the entry asks you to paste a new
one, or to sign in again if you used OAuth.

## Optional: let it do longer jobs

This needs a second key, for a project that runs workflows (searches, research).

**1. Get a work key.** In your coding agent, paste:

```text
Create a Vornik companion key for Home Assistant that may start workflows on a project called "work"
(create the project if it does not exist), and read the status and results of those
workflows. No memory access. Print the key once. Then make sure
Vornik is allowed to send finished results to my Home Assistant at <your Home Assistant address>:
if that address is on my home network, add it to the project's companion_push.allowed_cidrs,
and check that the Vornik host can reach it.
```

Replace `<your Home Assistant address>` with the address you open Home Assistant at. Keep the key
it prints: you need it in step 2, and it is shown only once. Vornik
sends each finished result there; Home Assistant also checks every 5 minutes, in case one is lost.

**2. Add it as a second Vornik entry.** Click the **Add integration** button from step 3 again
(or *Settings → Devices & services → Add integration → Vornik*), choose **A companion key on the local network**, and paste the same Vornik address as in step 1 and the new key.

**3. Turn it on.** On that entry click **Configure**, tick **The assistant may start work**, and
pick at least one phone for results. Under **Where Vornik sends results**, choose your external
address if Vornik is not on your home network.

**4. Give it to your voice assistant.** As in step 4 above, tick **Vornik work** next to
Vornik memory.

Try it: *"Find me a cheap 64 GB USB stick."* The assistant says it started (*"cancel that"* stops it); the answer comes
back by itself when it is ready. If nothing comes back, check *Settings → System → Repairs*.

## What it does

**Vornik memory** has three tools:

- **recall**: looks up something the household said before. It returns the three best notes,
  each with its age ("yesterday", "in March"), 600 characters in all.
- **remember**: notes one short fact (up to 500 characters), optionally with the date it is
  about. Notes are kept for ten years; the integration sets that, not the model.
- **correct**: forgets, or replaces, a note that just came up ("no, I said Wednesday", "forget
  that"). It reaches only a note recalled or noted on the same device in the last 10 minutes, one note per call.
  The note is refuted in Vornik, not deleted, so it can be restored there.

**Vornik work** needs a key offered `delegate`, `status`, `result` and `catalog`, and no memory
tools. An ordinary companion key sends your words as the prompt; a broker key sends them as the
workflow's one text input. It has up to six tools:

- **start_work**: starts a workflow with the request. A refusal (a device or workflow not
  allowed, the day's limit, no address for the push) begins "Not started:", so the assistant
  cannot mistake it for a start.
- **work_status**: lists the work started in the last week.
- **work_result**: reads a finished result aloud, marked as untrusted quoted text.
- **send_result_to_phone**: sends the whole result to the phones.
- **cancel_work**: stops a task that is still running ("cancel the flight search"). It is never
  delivered afterwards. Offered only when the key may cancel tasks in Vornik.
- **answer_result**: passes on your answer to a result that asked a question. Offered only when
  the option that opens the microphone is on (see *Options for work*).


### How results come back

- A finished result is announced on the satellite that asked: its `speech` field, or "ready"
  with the full text sent to the phone. With no room, it goes to the phone.
- Vornik marks text a broker fetched from outside with `untrusted_content` tags. They are
  removed from what is spoken or sent to a phone, and kept in what the assistant reads back.
- Vornik pushes when a task ends; Home Assistant also reads each open task's status every 5
  minutes, in case a push is lost.
- At night a result headed for a room is held, unless the task finished within 15 minutes of the request. A held
  result is announced when night mode ends and someone is in the room, or sent to the phone at
  09:00 the next morning, or at once if the hold began before noon and 09:00 has passed.
- **Announcing a held result needs a sensor in the satellite's area**: any `binary_sensor` with
  device class occupancy, presence or motion. Someone is in the room when one of them is on. With
  no such sensor, a held result goes to the phone when night mode ends or at 09:00, whichever is
  first. If you use [Magic Areas](https://github.com/jseidl/magic-areas), its area sensor decides
  instead. Results that are not held need no sensor.
- A failed delivery is retried: three times in the room, then three times on the phone. Then a
  repair issue is raised.
- If one phone gets a result and another does not, it counts as delivered. The phone that missed
  it is named in the log, in the work status and when you ask to send the result again. Notices
  (a task waiting for you, one that could not be confirmed) are not tracked this way; a phone
  that misses one is only in the log.
- Every **send_result_to_phone** is logged at INFO with the run and how many phones it reached.
- A task that waits for you in Vornik is told to the phones, and told again after 72 hours.
- A task still running after 6 hours is cancelled.
- With a key on a broker project, a workflow that declares a write (`proposes`) is never started and
  never offered. A key on an ordinary project does not report writes, so list only workflows whose
  tools you trust: one that holds a writing tool, such as one of a Home Assistant MCP server, can
  be started.
- Home Assistant needs the URL the push option names: internal, or external over `https`.

### Options for work

All are in the work entry's **Configure** dialog:

- the night-mode alarm panel (`armed_night` holds results until morning);
- the phones that get results and notices;
- which satellites may start work (none listed: all);
- which workflows the assistant may start (none listed: all);
- which workflows are never spoken in a room;
- the default workflow;
- whether a result that asks a question opens the microphone for the answer (off). When such a
  result has been spoken in a room, the satellite asks "What should I tell it?" and listens. Your
  answer (up to 500 characters) starts new work on the same workflow, and counts toward the day's
  limit. Answer within 10 minutes, at the same satellite. It needs a satellite that can start a
  conversation, and a workflow that marks its result as a question;
- where Vornik sends results: your internal or external address;
- the most tasks started a day (20).

### Start work from an automation

The action `vornik.start_work` hands a request to Vornik from an automation or a script. It needs
a work entry with **The assistant may start work** on.

```yaml
action: vornik.start_work
data:
  request: Check whether the pharmacy on the corner is open tonight
  satellite: assist_satellite.satellite_1
response_variable: work
```

| field | |
|---|---|
| `request` | the work, in words (up to 1000 characters) |
| `workflow` | optional: a workflow the entry may start. Without it, the default |
| `satellite` | optional: speak the result in this satellite's room. Without it, the result goes to the phones |
| `config_entry_id` | the work entry; needed only when there are several |

The response holds `started` (true or false) and `result` (the answer in words). A refusal, such as
the day's limit, does not stop the automation. The list of satellites that may start work does not
apply to the action. Do not build `request` from text that outsiders can
write, such as a doorbell transcript: Vornik would take it as work.

### Details

- Each tool call is bounded at 4 seconds, including any token refresh. It is never retried.
  If Vornik does not answer, the assistant says it can't reach its memory. Vornik's own error text is
  logged and never shown to the model.
- Each note is marked unverified, and the assistant says so when it notes it.
- `correct` reaches only recent notes on the same device; an older one is reached by asking
  about it first. Typed chat without a device shares one list.
- Each `correct` outcome is logged at INFO with the note's id only (never its text), so
  "Done, I've forgotten that." can be checked in the Home Assistant log.
- A static key is sent as a bearer token. Over plain HTTP, keep Vornik's port reachable only
  from the Home Assistant host.

### Why not Home Assistant's built-in MCP client

It can reach Vornik too, but it puts every tool the key is offered, with Vornik's full
descriptions, into every turn's prompt. On a cloud model that added about 0.5 s to turns that
use no tool at all. This integration offers short tools, and Vornik still checks the key on
every call.

### Signing in with OAuth instead of a key

The other choice in step 3, *Sign in through Vornik's public address*, uses OAuth. Register an
OAuth client in Vornik and add it under *Settings → Application credentials*. Keys made that
way are offered every tool their scopes allow, until Vornik can narrow them.

The memory entry works only if its key is offered both `recall` and `remember` **and** Vornik
says it belongs to the `household` project. Otherwise Home Assistant shows a repair issue and
the assistant gets no memory tools.

## Development

How this integration is built, tested and released: [`docs/ENGINEERING-TENETS.md`](docs/ENGINEERING-TENETS.md).
