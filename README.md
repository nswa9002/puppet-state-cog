# PuppetState (Red-DiscordBot cog)

Daily NationStates puppet state report + JunkDaJunk button, entirely from Discord.
Built for Red-DiscordBot.

**NationStates side is exclusively the API.** Every request goes to
`https://www.nationstates.net/cgi-bin/api.cgi` — that is the only
NationStates URL in the package (a test asserts this) — and the HTML site
is never hit. Descriptive User-Agent, spaced sequential requests, one 429
retry honoring Retry-After.

JunkDaJunk behavior is a clean reimplementation inspired by the original
JunkDaJunk by **9003**, rewritten for Hare by **Kractero**
(https://hare.kractero.com/tools/junkdajunk). No Hare code was copied;
credit to both for the concept and rule design.

## What it does

- **Once a day** (configurable time, server local) scans every puppet's
  `lastlogin` via the API. Puppets with a new login since the last scan get a
  card-state fetch, Gold Retriever-style, all via api.cgi: bank, **deck
  value** (INFO `DECK_VALUE`), **junk value** (per-rarity junk values summed
  over the deck), card count, packs available, pending issue count.
  Deck capacity is **not exposed by the API**, so the report shows card count
  with "capacity n/a via API" unless a capacity field ever appears.
- Posts a report embed to a set channel: changed puppets + summary
  (silent when nothing changed, configurable).
- Every report carries a persistent **Run JunkDaJunk** button. Owner taps →
  confirm → JDJ runs over the report's puppets with preconfigured rules:
  legendary always gifts to main, value over the gift threshold (default
  1.00) gifts, cards at/under per-rarity MV/bid junk thresholds junk via
  API `junkcard`/`giftcard` prepare+execute, bid < MV never junks, unknown
  value never junks blind. Progress edits the message; summary at the end.

## ⚠️ Rules note (read before enabling the button)

Junking/gifting are **restricted actions** under the NationStates scripting
rules, which normally require manual, one-click-per-action execution in the
browser. JunkDaJunk is an established community tool and API-only tools are
generally treated as exempt, but a Discord-button-triggered bulk run is
further from a manual tap than Hare's in-browser flow. **Whether to use the
button is the owner's call** — the daily report itself is read-only API use.

## Security

- Passwords are accepted **by DM only**; the command refuses in guild
  channels and saves nothing. Owner-only commands throughout.
- Passwords live in Red Config on the server — **plaintext at rest**. Anyone
  with shell/file access to the server (or a Config backup) can read them. Keep the
  Lightsail box locked down, restrict who can invite/admin the bot, and use
  a puppet-only password you can rotate.
- Passwords are never echoed or logged by the cog.

## Install

```
[p]repo add puppetstate <path-or-git-url-to-this-folder>
[p]cog install puppetstate puppetstate
[p]load puppetstate
```
(For a local folder on the server, `[p]repo add` accepts a local path in
recent Red versions; otherwise push this folder to a git repo and use its URL.
Requires `aiohttp`, listed in info.json — Red installs it on cog install.)

## Setup (all from Discord)

```
[p]puppets main <main_nation>
[p]puppets add puppet_one puppet_two ...
[p]puppets channel #reports
[p]puppets time 09:00
```
Then **DM the bot**:
```
[p]puppets password <shared_password>
[p]puppets password <password> <nation>    # per-nation override
```
Check and test:
```
[p]puppets status
[p]puppets scan        # run now, posts report (first run sets login baselines)
[p]puppets silent true # no report when nothing changed
[p]puppets jdj         # view JunkDaJunk rules
[p]puppets jdj gift_over 2.0
[p]puppets jdj junk_mv_epic 0.5
[p]puppets jdj whitelist_add 12345:4
```

## Tests

```
pip install discord.py aiohttp
python3 tests/test_puppetstate.py
```
Stub-Red smoke test + logic/parser tests with mock API XML. This does not
replace loading the cog in a real Red instance — first load is the
real check, especially the exact API XML shapes for packs/deck.
