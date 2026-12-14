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
`whoami` names the `household` project. Otherwise it raises a repair issue and Lara gets no memory tools.

## Behaviour

- Each tool call is bounded at 4 seconds, including any token refresh. It is never retried.
  If Vornik does not answer, Lara says she can't reach her memory. Vornik's own error text is
  logged and never shown to the model.
- Each note is marked unverified, and Lara says so when she notes it.
- `correct` reaches only recent notes on the same device; an older one is reached by asking
  about it first. Typed chat without a device shares one list.
- Each `correct` outcome is logged at INFO with the note's id only (never its text), so
  "Done, I've forgotten that." can be checked in the Home Assistant log.
- A static key is sent as a bearer token. Over plain HTTP, keep Vornik's port reachable only
  from the Home Assistant host.

## Development

```bash
python3 -m pytest -q          # needs pytest-homeassistant-custom-component
python3 scripts/mutate.py     # reintroduces known bugs; each must turn a test red
```

New behaviour starts with a failing test.
