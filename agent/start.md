---
description: Find the Mycelial Hub workspace direction, the record kinds and the update workstream before starting a task.
skill: true
---

# Start here

Read the [workspace README](../README.md) first, then the record your request needs. This workspace is the
**public** Mycelial / Banodoco community operations and comms hub; it is not the private fleet control plane.
Nothing here posts anywhere on its own, and nothing secret or personal is ever committed.

## What lives here

The workspace has a three-record Otto spine declared in [otto.toml](../otto.toml):

- A **channel** says *where* a post goes. Records live under `channels/`; the live one is
  [#updates](../channels/bndc-updates.md).
- A **format** says *how* it reads. Records live under `formats/`; the live ones are
  [prose](../formats/prose.md) and [showcase](../formats/showcase.md).
- An **update** is one post — draft and archive in one file — `updates/YYYY-MM-DD.md`
  ([archive](../updates/README.md)).

Everything else is supporting material, not a record:

- [voice/pom-voice.md](../voice/pom-voice.md) is Peter's actual voice, with verbatim
  [exemplars](../voice/exemplars) of real posted chains to calibrate against.
- `scripts/` holds the `bndc_update.py` toolkit. Raw run artefacts live only under the gitignored
  `.local/<YYYY-MM-DD>/` folder — never commit them.
- [Draft a BNDC weekly update](workstreams/bndc-weekly-update.md) is the procedure to follow to produce a
  draft.

## The rules

Read [Otto's operating contract](otto:operating-contract) and the [settings](otto:settings) before acting.
In particular:

- The committed records (`channels/`, `formats/`) are read-only during a run. Raw run artefacts belong in
  `.local/<YYYY-MM-DD>/`; the one committed output is the paste-ready draft `updates/<YYYY-MM-DD>.md`
  ([rule](../channels/bndc-updates.md#public-git-and-paste-ready-rule)).
- Verify a name and its privacy flags with `check-members` and `hivemind` before you write it down; treat
  anything unresolved as `unverified`.
- Never commit secrets, `.env` files or personal data. Peter posts everything himself; the tooling never
  auto-posts.

Run `otto check` after changing any committed record or agent document. It verifies structure, not the
quality of a draft or permission to post.
