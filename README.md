# Vornik for Home Assistant

Gives Home Assistant's voice assistant a household memory kept in
[Vornik](https://github.com/EaseIT-cz/vornik). It registers one LLM API, **Vornik memory**,
which has three tools:

- **recall**: look up something the household said before. It returns the three best notes,
  each with its age ("yesterday", "in March"), 600 characters in all.
- **remember**: note one short fact (up to 500 characters), optionally with the date it is
  about. Notes are kept for ten years. The integration sets that, not the model.
- **correct**: forget, or replace, a note that just came up ("no, I said Wednesday", "forget
  that"). It reaches only a note recalled or noted on the same device in the last 10 minutes,
  one note per call. The note is refuted in Vornik, not deleted, so it can be restored there.

Select **Vornik memory** in your conversation agent's options (*Control Home Assistant* /
LLM APIs), next to Assist.

## Why not the built-in MCP client

Home Assistant's MCP client can reach Vornik too, but it puts every tool the key is offered,
with Vornik's full descriptions, into every turn's prompt. On a cloud model that added about
0.5 s to turns that use no tool at all. This integration offers two short tools. Every call
still goes through Vornik's companion endpoint, so Vornik checks the key and its scopes on
each call as usual.

## Setting it up

This needs a running Vornik. To install one, follow Vornik's
[Getting Started](https://docs.vornik.io/getting-started/) guide.

1. Install through HACS (custom repository, category *Integration*) and restart.
2. On the Vornik host, mint a memory-only key on the household project:
   `vornikctl companion grant --memory-all --no-delegate …` (no `--workflows`).
3. *Settings → Devices & services → Add integration → Vornik → A companion key on the local
   network*. Give the MCP address on your LAN (`http://<vornik-host>:<port>/api/v1/mcp/companion`)
   and the key. The address may be just `http://<vornik-host>:<port>`; the integration adds the path.

The other choice, *Sign in through Vornik's public address*, uses OAuth. Register an OAuth
client in Vornik and add it under *Application credentials*. Keys minted that way are offered
every tool their scopes allow, until Vornik can narrow them.

The entry registers the API only if the key is offered both `recall` and `remember` **and**
`whoami` names the `household` project. Otherwise it raises a repair issue and the assistant gets no memory tools.

## Behaviour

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

## Work (stage 2)

A second entry, with a **work key**, lets the assistant hand work to Vornik and tell you the
result when it is done. A work key is offered `delegate`, `status`, `result` and `catalog`, and
no memory tools. It may be an ordinary companion key, which sends your words as the prompt, or a
broker key, which sends them as the workflow's one text input.

1. Mint a key on the work project. Vornik posts to Home Assistant's webhook when a task ends,
   at the address the **Where Vornik sends results** option names: the internal URL (Vornik
   must reach it, and the project must list it in `companion_push.allowed_cidrs`) or the
   external `https` URL. Home Assistant also reads each open task's status every 5 minutes,
   in case a push is lost.
2. Add it as a second Vornik entry (*A companion key on the local network*).
3. In the entry's options, turn on **The assistant may start work** and pick at least one phone. The
   rest is optional:
   - the night-mode alarm panel (`armed_night` holds results until morning);
   - which satellites may start work (none listed: all);
   - which workflows the assistant may start (none listed: all);
   - which workflows are never spoken in a room;
   - the default workflow;
   - the most tasks started a day (20).
4. Select **Vornik work** in the conversation agent, next to Vornik memory.

It registers four tools:

- **start_work**: starts a workflow with the request. A refusal (a device or workflow not
  allowed, the day's limit, no address for the push) begins "Not started:", so the assistant
  cannot mistake it for a start.
- **work_status**: lists the work started in the last week.
- **work_result**: reads a finished result aloud, marked as untrusted quoted text.
- **send_result_to_phone**: sends the whole result to the phones.

**How results come back:**

- A finished result is announced on the satellite that asked: its `speech` field, or "ready"
  with the full text sent to the phone. With no room, it goes to the phone.
- Vornik marks text a broker fetched from outside with `untrusted_content` tags. They are
  removed from what is spoken or sent to a phone, and kept in what the assistant reads back.
- Vornik pushes when a task ends; Home Assistant also reads each open task's status every 5
  minutes, in case a push is lost.
- At night it is held, unless the task finished within 15 minutes of the request. A held
  result is announced when night mode ends and someone is in the room, or sent to the phone at
  09:00 the next morning, or at once if the hold began before noon and 09:00 has passed.
- A failed delivery is retried: three times in the room, then three times on the phone. Then a
  repair issue is raised.
- A task that waits for you in Vornik is told to the phones, and told again after 72 hours.
- A task still running after 6 hours is cancelled.
- A workflow that can write (one that declares `proposes`) is never started and never offered.
- Home Assistant needs the URL the push option names: internal, or external over `https`.

## Development

```bash
python3 -m pytest -q          # needs pytest-homeassistant-custom-component
python3 scripts/mutate.py     # reintroduces known bugs; each must turn a test red
```

New behaviour starts with a failing test.
