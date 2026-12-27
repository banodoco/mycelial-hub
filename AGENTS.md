# Working in Mycelial Hub

Read [agent/start.md](agent/start.md) first, then the [workspace README](README.md). This is a **public**
repository: never commit secrets, `.env` files, raw member IDs or expiring Discord CDN URLs.

The update procedure is [Draft a BNDC weekly update](agent/workstreams/bndc-weekly-update.md). The shapes it
uses are the two records [channels/bndc-updates.md](channels/bndc-updates.md) and
[formats/prose.md](formats/prose.md); the voice it must match is [voice/pom-voice.md](voice/pom-voice.md).

All run artefacts — `items.json`, `candidates.md`, `draft.md`, `review.html`, `transcripts/` and `media/` —
live under the gitignored `.local/<YYYY-MM-DD>/` folder. Nothing under `.local/` is committed. The committed
`formats/*` and `channels/*` records are read-only inputs to a run, never scratch space.

Run `otto check` after changing any committed record or agent document. It verifies structure and generated
skills, not the quality of a draft or permission to post.
