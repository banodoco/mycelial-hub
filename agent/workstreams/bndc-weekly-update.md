---
description: Draft, verify and stage one Banodoco community update in Peter's voice, choosing between the direct-input and pre-prep entry paths.
skill: true
---

# Draft a BNDC weekly update

The procedure for turning a week of community output (plus Peter's own thoughts) into a review-ready
`#updates` chain he can post himself. It is grounded in the two records
[channels/bndc-updates.md](../../channels/bndc-updates.md) and [formats/prose.md](../../formats/prose.md), and
in Peter's voice as recorded in [voice/pom-voice.md](../../voice/pom-voice.md).

## When to use

Use this whenever Peter wants a community update drafted — a weekly roundup, a "thoughts" post, or a lazy
"Ideogram is out" note. The canonical draft is the committed record `updates/<YYYY-MM-DD>.md`; ephemeral
research and scratch live in `.local/<YYYY-MM-DD>/`. It ends at a rendered `review.html` whose Draft Message
Cards Peter can copy from. It never posts. Do not use it to change a committed `channels/*` or `formats/*`
record — those are read-only inputs to a run.

## Outcome

The committed record `updates/<YYYY-MM-DD>.md` — the ordered message chain between its
`<!-- messages:start/end -->` markers, every message within its 2,000-character (or 4,000-character Nitro)
limit, every name privacy-checked, every media URL live, and a `## Sources` table with durable permalinks.
The run folder `.local/<YYYY-MM-DD>/` (`items.json`, `candidates.md`, `draft.md`, `review.html`,
`transcripts/`, `media/`) is gitignored scratch and never committed. Plus at most a few crisp proposed edits
to [voice/pom-voice.md](../../voice/pom-voice.md) from calibrating against last week's real post.

## Inputs

- The committed records: [channels/bndc-updates.md](../../channels/bndc-updates.md) (IDs, limits, privacy,
  never-auto-post) and [formats/prose.md](../../formats/prose.md) / [formats/showcase.md](../../formats/showcase.md)
  (the shape).
- [voice/pom-voice.md](../../voice/pom-voice.md) and its [exemplars](../../voice/exemplars) — the voice.
- `hivemind` (read-only reactions and history) and the `scripts/bndc_update.py` toolkit.
- Peter's own dictation, links and picks, whichever entry path is in play.

Optional helpers when present: `ffmpeg`/`ffprobe` (transcode oversized media to fit the upload cap) and
`yt-dlp` (last-resort media download). The toolkit works without them.

## Procedure

Run from the workspace root. Committed `formats/*` and `channels/*` are **read-only**. The one committed
artefact is `updates/<YYYY-MM-DD>.md`; everything else this procedure produces is ephemeral scratch under
`.local/<YYYY-MM-DD>/`.

### 0. Calibrate (every run, both paths)

Compare last week's real `#updates` chain against last week's draft and propose at most a few crisp updates
to [voice/pom-voice.md](../../voice/pom-voice.md):

```sh
python3 scripts/bndc_update.py diff-last --limit 15
```

### Choose the entry path

**Path A — Direct Input (Pom-led).** Peter drops dictation, thoughts or links straight in. This is the
default when he has already decided what the post is about.

1. Verify every name, fact and permission: `check-members` for people, `hivemind` for the underlying
   message and its reactions. Anything unresolved is `unverified` and does not go in. To find a specific
   creator's recent posts (across every channel) instead of browsing week by week, use
   `creator-posts <id-or-name> --days 14 --media-only`.
2. Draft the messages between `<!-- messages:start -->` and `<!-- messages:end -->` in
   `updates/<YYYY-MM-DD>.md` in his voice, one idea per message, separated by `---` (keep a working copy in
   `.local/<YYYY-MM-DD>/draft.md` if useful — it parses identically without the markers).
3. Render `review.html` early so he can read it while you keep working:
   `python3 scripts/bndc_update.py render .local/<YYYY-MM-DD> --draft updates/<YYYY-MM-DD>.md`.
4. Produce or fetch the visuals and stage the new ones to the public staging channel `#sub_test_1`:
   `python3 scripts/bndc_update.py stage <file> --caption "..."`. Staging needs a Discord bot token — set
   `DISCORD_BOT_TOKEN`, or `BNDC_BOT_TOKEN_CMD` to a command whose stdout is the token (`stage` prints this
   guidance when it is missing). For media that lives on X, pull the metadata and media in one step —
   `fetch-x <status-url>` prints the `vxtwitter_url` and media URLs, and `fetch-x <status-url> --stage`
   downloads the best MP4 (transcoding under `--max-mb` when needed) and uploads it, returning the fresh
   Discord CDN URL.
5. `refresh` the staged message IDs and `validate updates/<YYYY-MM-DD>.md`, then hand Peter the rendered
   cards to **Copy 1…N** and post himself.

**Path B — Pre-Prep Shortlist (Agent-led → Pom builds on top).** Use this when Peter has not decided yet.
The agent leads first, then Peter builds.

1. Run the pre-prep shortlist **first**: `python3 scripts/bndc_update.py collect --days 7`. This intersects
   Peter's reactions with a Hivemind sweep of `#live_updates`, `#daily_summaries`, top-reacted posts and
   channel highlights, and writes `items.json`, `candidates.md` and `review.html`.
2. Open the playable shortlist page for him:
   `python3 scripts/bndc_update.py render .local/<YYYY-MM-DD>` (self-contained, playable media).
3. Peter browses the shortlist and dictates his picks and commentary on top of it.
4. Those picks flow into the **exact same** drafting core as Path A — steps 2 to 5 above: draft `draft.md`,
   render early, produce/stage visuals, `refresh` + `validate`, and Copy 1…N.

Either way, the drafting core is identical: draft → render early → stage visuals → refresh/validate → copy.

### Drafting core (both paths)

- One idea per message; open the chain with a greeting line; separate messages with a stand-alone `---`.
- Use natural transitions ("First…", "And this by…", "And speaking of…"), not `**1 · <@ID>**` headings.
- First mention tags a creator as `<@CREATOR_X>`; repeats use their natural short name (e.g. `VK`), never the
  full display name.
- Media URLs sit on their own line. In the repository, a raw CDN link becomes the durable message permalink
  plus `[media: <filename>]`.
- Match the voice in the exemplars exactly; never corporate-smooth it.

### Visuals, staging and verification

- Stage new visuals only to the public staging channel (`#sub_test_1`, `1320120559425818655`) via
  `stage`; never to `#updates`.
- `refresh <msg_id>` the staged messages (bot, or sequential `hivemind media`), verify each with a
  `Range: bytes=0-0` request, and record the earliest `ex=` you still rely on.
- `validate updates/<YYYY-MM-DD>.md [--nitro] [--check-urls] [--check-privacy]` (or a run folder, with
  `--draft`) before you hand it over.

## Completion

Done when: `updates/<YYYY-MM-DD>.md` exists with its six (or N) messages between the markers and its
`## Sources` table; `validate` passes (character limits, live URLs, privacy); every name is verified; the
gitignored run folder `.local/<YYYY-MM-DD>/` holds the research, review and media scratch; `review.html`
renders the Draft Message Cards with per-message Copy buttons and the playable shortlist; and any proposed
[voice/pom-voice.md](../../voice/pom-voice.md) updates from `diff-last` are recorded. Peter posts it himself
— the run ends at the rendered cards, never at a posted message.
