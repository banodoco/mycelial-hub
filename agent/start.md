---
description: Find the Mycelial Hub workspace direction, the two primitives and the update workstream before starting a task.
skill: true
---

# Start here

Read the [workspace README](../README.md) first, then the record your request needs. This workspace is the
**public** Mycelial / Banodoco community operations and comms hub; it is not the private fleet control plane.
Nothing here posts anywhere on its own, and nothing secret or personal is ever committed.

## What lives here

The workspace has a two-primitive Otto spine declared in [otto.toml](../otto.toml):

- A **channel** says *where* a post goes. Records live under `channels/`; the live one is
  [#updates](../channels/bndc-updates.md).
- A **format** says *how* it reads. Records live under `formats/`; the live ones are
  [prose](../formats/prose.md) and [showcase](../formats/showcase.md).

Everything else is supporting material, not a record:

- [voice/pom-voice.md](../voice/pom-voice.md) is Peter's actual voice, with verbatim
  [exemplars](../voice/exemplars) of real posted chains to calibrate against.
- `scripts/` holds the `bndc_update.py` toolkit. Run artefacts for a draft live only under the gitignored
  `.local/<YYYY-MM-DD>/` folder — never commit them.
- [Draft a BNDC weekly update](workstreams/bndc-weekly-update.md) is the procedure to follow to produce a
  draft.

## The rules

Read [Otto's operating contract](otto:operating-contract) and the [settings](otto:settings) before acting.
In particular:

- Workspace records (`channels/`, `formats/`) are read-only during a run. Mutable run artefacts belong in
  `.local/<YYYY-MM-DD>/`.
- Verify a name and its privacy flags with `check-members` and `hivemind` before you write it down; treat
  anything unresolved as `unverified`.
- Never commit secrets, `.env` files, raw member IDs or expiring CDN URLs. Peter posts everything himself;
  the tooling never auto-posts.

Run `otto check` after changing any committed record or agent document. It verifies structure, not the
quality of a draft or permission to post.
