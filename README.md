# Mycelial Hub

`mycelial-hub` is the **public** Mycelial / Banodoco community operations and comms workspace: the pinned
Otto workspace that holds the update *formats*, the real *voice* exemplars and the tooling that drafts and
validates the community update before Peter posts it. It is deliberately **not** `otto-hub`, the **private**
fleet control plane that runs Otto workers, holds credentials and drives internal automation. Treat every
file here as world-readable: no secrets, no `.env`, no personal data.

## What lives here

The workspace is a three-record Otto spine plus the material a run needs:

- [`channels/`](channels/bndc-updates.md) — one `channel` record per Discord destination: its IDs, audience,
  character limits, sequence convention and privacy rules. Today: [#updates](channels/bndc-updates.md).
- [`formats/`](formats/prose.md) — one `format` record per reusable shape of update, pointing at the channels
  it is written for. Today: [prose](formats/prose.md) and [showcase](formats/showcase.md).
- [`updates/`](updates/README.md) — one `update` record per post: the canonical draft *and* its archive,
  `updates/YYYY-MM-DD.md`.
- [`agent/`](agent/start.md) — the agent front door and the
  [draft-a-weekly-update](agent/workstreams/bndc-weekly-update.md) workstream that spells out the two entry
  paths and the drafting core.
- [`voice/`](voice/pom-voice.md) — Peter's actual voice, plus verbatim [exemplars](voice/exemplars) of real
  posted chains to calibrate against.
- `scripts/` — the `bndc_update.py` toolkit (`close-last`, `collect`, `check-members`, `diff-last`, `fetch-x`,
  `creator-posts`, `stage`, `refresh`, `refresh-items`, `render`, `serve`, `validate`) and its tests. Raw
  research, review and media scratch stay in the gitignored `.local/<YYYY-MM-DD>/`.

## Quickstart

One prerequisite: the read-only Hivemind CLI, which the tooling uses to read reactions and channel history.

```sh
# 1. Install hivemind (read-only access to the Banodoco guild mirror).
#    Put the binary on your PATH as `hivemind`.
which hivemind

# 2. Verify Otto and the pinned workspace, then build its skills.
otto --version          # expect otto 0.6.0
otto skills build
otto check
```

Then, from the workspace root:

```sh
# Step 0: pull what Peter actually posted into updates/<prev-date>.md, then diff it.
python3 scripts/bndc_update.py close-last

# Pre-prep shortlist (Path B): Peter's reactions + a Hivemind sweep of
# #live_updates, #daily_summaries, top-reacted posts and channel highlights.
# With no --since it opens at the end of the latest posted #updates chain.
python3 scripts/bndc_update.py collect

# Verify names and privacy before you write anyone's name down.
python3 scripts/bndc_update.py check-members <id-or-name> --json

# Calibrate against last week's real posts vs last week's draft.
python3 scripts/bndc_update.py diff-last --limit 15

# Fetch an X/Twitter post's metadata + media (downloads into .local/<today>/media).
python3 scripts/bndc_update.py fetch-x https://x.com/<handle>/status/<id> --json
python3 scripts/bndc_update.py fetch-x https://x.com/<handle>/status/<id> --stage   # -> CDN url

# Find that one great post by a creator across the whole Discord, fast.
python3 scripts/bndc_update.py creator-posts "<id-or-name>" --days 14 --media-only

# Edit the draft live: serve the review page on 127.0.0.1 (loopback only, nothing
# uploaded) and every change in the Draft Message Cards saves straight into
# updates/<YYYY-MM-DD>.md — header and ## Sources untouched. Opens the browser; Ctrl+C stops it.
python3 scripts/bndc_update.py serve .local/<YYYY-MM-DD>

# Offline fallback, no server: a self-contained review.html over file://
# (edits persist in this browser's localStorage; Download saves them by hand).
python3 scripts/review.py .local/<YYYY-MM-DD>
#   or: python3 scripts/bndc_update.py render .local/<YYYY-MM-DD> --draft updates/<YYYY-MM-DD>.md

# Renew the expired media on a run folder (in place) and re-render review.html.
#   <run_dir> is the .local/<YYYY-MM-DD> folder collect wrote. Needs a bot token for the
#   fast Discord-REST route; otherwise it falls back to paced `hivemind media`.
python3 scripts/bndc_update.py refresh-items .local/<YYYY-MM-DD> [--all]
python3 scripts/bndc_update.py refresh-items .local/<YYYY-MM-DD> --sources highlights pom_reacted

# Stage a new visual to the public staging channel, then refresh + validate.
# Staging talks straight to Discord's REST v10 API with the standard library — no bot
# checkout. It needs a bot token (one-time setup; never committed):
#   export DISCORD_BOT_TOKEN='<bot token>'
#   or export BNDC_BOT_TOKEN_CMD='op read op://mycelial/bndc-bot/token'
python3 scripts/bndc_update.py stage <file> --caption "..."
python3 scripts/bndc_update.py refresh <msg_id>
python3 scripts/bndc_update.py validate updates/<YYYY-MM-DD>.md   # privacy + URL checks run by default
```

The canonical draft and archive is `updates/<YYYY-MM-DD>.md` — read the
[paste-ready rule](channels/bndc-updates.md#public-git-and-paste-ready-rule) before writing one. You
`validate` and commit it; `validate`, `render` and `serve` also accept a run folder like `.local/<YYYY-MM-DD>`
and resolve it to `updates/<folder>.md`.

Optional environment variables (never committed): `DISCORD_BOT_TOKEN` (the bot token used by `stage`,
`refresh` and `fetch-x --stage`) or `BNDC_BOT_TOKEN_CMD` (a command whose stdout is that token — e.g.
`railway variables --json | jq -r .DISCORD_BOT_TOKEN`), and `BNDC_STAGING_CHANNEL_ID` (defaults to the public
staging channel `#sub_test_1`).

## Governance

This repository is public. Outside contributors are welcome to **nominate** stories and creators, **research**
and verify them, and **improve** the formats, the voice notes and the tooling through pull requests.

Peter (`pom`) is the **sole approver and poster**: every update goes out in his voice, and he is the only
person who posts it. The tooling never auto-posts to `#updates` — or anywhere — and staging a visual to the
public `#sub_test_1` channel is the furthest any automated step may go. Read the rules in
[channels/bndc-updates.md](channels/bndc-updates.md) before you write a draft.

## Licence

[MIT](LICENSE) © 2026 Mycelial / Banodoco contributors.
