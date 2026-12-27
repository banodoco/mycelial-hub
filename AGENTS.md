# Working in Mycelial Hub

Read [agent/start.md](agent/start.md) first, then the [workspace README](README.md). This is a **public**
repository: never commit secrets, `.env` files or personal data.

The update procedure is [Draft a BNDC weekly update](agent/workstreams/bndc-weekly-update.md). The shapes it
uses are the records [channels/bndc-updates.md](channels/bndc-updates.md),
[formats/prose.md](formats/prose.md) and [formats/showcase.md](formats/showcase.md); the voice it must match
is [voice/pom-voice.md](voice/pom-voice.md).

The canonical draft and archive is `updates/<YYYY-MM-DD>.md`; read the
[paste-ready rule](channels/bndc-updates.md#public-git-and-paste-ready-rule) before writing one. Every other
run artefact — `items.json`, `candidates.md`, `review.html`, `transcripts/` and `media/` — lives under the
gitignored `.local/<YYYY-MM-DD>/` folder. Nothing under `.local/` is committed, and `.local/` never holds a
competing draft. The committed `formats/*` and `channels/*` records are read-only inputs to a run, never
scratch space.

Run `otto check` after changing any committed record or agent document. It verifies structure and generated
skills, not the quality of a draft or permission to post.
