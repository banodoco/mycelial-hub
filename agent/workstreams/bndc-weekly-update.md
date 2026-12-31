---
description: Draft, verify and stage one Banodoco community update in Peter's voice, choosing between the direct-input and pre-prep entry paths.
skill: true
---

# Draft a BNDC weekly update

The procedure for turning a week of community output (plus Peter's own thoughts) into a review-ready
`#updates` chain he can post himself. It is grounded in the records
[channels/bndc-updates.md](../../channels/bndc-updates.md), [formats/prose.md](../../formats/prose.md) and
[formats/showcase.md](../../formats/showcase.md), and in Peter's voice as recorded in
[voice/pom-voice.md](../../voice/pom-voice.md).

## When to use

Use this whenever Peter wants a community update drafted — a weekly roundup, a "thoughts" post, or a lazy
"Ideogram is out" note. The canonical draft is the committed record `updates/<YYYY-MM-DD>.md`; raw research
and scratch live in the gitignored `.local/<YYYY-MM-DD>/`. It ends at a reviewable page — served live on
loopback by `python3 scripts/bndc_update.py serve .local/<YYYY-MM-DD>`, or rendered statically — whose Draft
Message Cards Peter edits and copies from. It never posts. Do not use it to change a committed `channels/*`
or `formats/*` record — those are read-only inputs to a run.

## Outcome

The committed record `updates/<YYYY-MM-DD>.md` — one paste-ready message chain between its
`<!-- messages:start/end -->` markers (real `<@USER_ID>` mentions, live media URLs), every message within its
2,000-character (or 4,000-character Nitro) limit, every name privacy-checked, every media URL live, and a
`## Sources` table with durable permalinks. Raw scratch under `.local/<YYYY-MM-DD>/` (`items.json`,
`candidates.md`, `review.html`, `transcripts/`, `media/`) is gitignored and never committed, and holds no
competing draft. Plus at most a few crisp proposed edits to
[voice/pom-voice.md](../../voice/pom-voice.md) from calibrating against last week's real post.

## Inputs

- The committed records: [channels/bndc-updates.md](../../channels/bndc-updates.md) (IDs, limits, privacy,
  never-auto-post and the paste-ready rule) and [formats/prose.md](../../formats/prose.md) /
  [formats/showcase.md](../../formats/showcase.md) (the shape).
- [voice/pom-voice.md](../../voice/pom-voice.md) and its [exemplars](../../voice/exemplars) — the voice.
- `hivemind` (read-only reactions and history) and the `scripts/bndc_update.py` toolkit.
- Peter's own dictation, links and picks, whichever entry path is in play.

Optional helpers when present: `ffmpeg`/`ffprobe` (transcode oversized media to fit the upload cap) and
`yt-dlp` (last-resort media download). The toolkit works without them.

`hivemind search` is currently **broken** on the live endpoint — PostgREST returns
`42P01 relation "public.unified_feed" does not exist`. Search with `creator-posts`, `hivemind recent` /
`get` / `around`, or the raw `message_feed` table over PostgREST instead.

## Procedure

Run from the workspace root. Committed `formats/*` and `channels/*` are **read-only**. The one committed
artefact is `updates/<YYYY-MM-DD>.md`; everything else this procedure produces is ephemeral scratch under
`.local/<YYYY-MM-DD>/`.

### 0. Close the last update (every run, first)

Pull what Peter actually posted into the archive, then learn from the edits he made:

```sh
python3 scripts/bndc_update.py close-last
```

`close-last` finds the newest `updates/*.md` still at `Status: draft`, fetches the `#updates` chain posted
on/after its `Date`, rewrites the file with the posted text, records the posted permalinks in `## Sources`,
flips it to `Status: posted`, and prints a word-level diff against your draft. Commit that, then read the diff
and propose **at most a few** crisp edits to [voice/pom-voice.md](../../voice/pom-voice.md) — small, specific
lessons are worth more than a rewrite. If Peter never posted, it asks whether to pass `--mark-skipped` (or
`--dry-run` to preview).

### Choose the entry path

**Path A — Direct Input (Pom-led).** Peter drops dictation, thoughts or links straight in. This is the
default when he has already decided what the post is about.

1. Verify every name, fact and permission: `check-members` for people, `hivemind` for the underlying
   message and its reactions. Anything unresolved is `unverified` and does not go in. To find a specific
   creator's recent posts (across every channel) instead of browsing week by week, use
   `creator-posts <id-or-name> --days 14 --media-only`.
2. Draft the messages between `<!-- messages:start -->` and `<!-- messages:end -->` in
   `updates/<YYYY-MM-DD>.md` in his voice, one idea per message, separated by `---`.
3. Serve the page live so he can read *and* edit it while you keep working:
   `python3 scripts/bndc_update.py serve .local/<YYYY-MM-DD>`. It binds `127.0.0.1` only, opens the browser,
   and writes every card edit straight back into `updates/<YYYY-MM-DD>.md`. Offline/static fallback when a
   server is not wanted: `python3 scripts/bndc_update.py render .local/<YYYY-MM-DD> --draft
   updates/<YYYY-MM-DD>.md`, then `open .local/<YYYY-MM-DD>/review.html`.
4. Produce or fetch the visuals and stage the new ones to the public staging channel `#sub_test_1`:
   `python3 scripts/bndc_update.py stage <file> --caption "..."`. Staging talks straight to Discord's REST
   v10 API with the standard library — no bot checkout — and needs a bot token: set `DISCORD_BOT_TOKEN`, or
   `BNDC_BOT_TOKEN_CMD` to a command whose stdout is the token (`stage` prints this guidance when it is
   missing). For media that lives on X, pull the metadata and media in one step — `fetch-x <status-url>`
   prints the `vxtwitter_url` and media URLs, and `fetch-x <status-url> --stage` downloads the best MP4
   (transcoding under `--max-mb` when needed) and uploads it, returning the fresh Discord CDN URL.
   Upload the untouched original first and prefer the highest-quality source — see the
   [Media quality rule](../../channels/bndc-updates.md#media-quality-rule) before accepting any downscaled copy.
   If a picked tool or workflow post only has a static thumbnail or text, check its thread replies and any
   linked GitHub `README` / `demo/` folder for a short before/after demo clip before drafting.
5. `refresh` the staged message IDs and validate the draft, then hand Peter the rendered cards
   to copy and post in order. On a card with a clip, he pastes the text and URL separately.

   ```sh
   python3 scripts/bndc_update.py refresh <msg_id>
   python3 scripts/bndc_update.py validate updates/<YYYY-MM-DD>.md
   ```

   Re-run `serve` (or `render`) after any change so he opens the final playable, editable page directly —
   under `serve` his edits are already in `updates/<YYYY-MM-DD>.md` as he types.

**Path B — Pre-Prep Shortlist (Agent-led → Pom builds on top).** Use this when Peter has not decided yet.
The agent leads first, then Peter builds.

1. Run the pre-prep shortlist **first**: `python3 scripts/bndc_update.py collect`. With no `--since`, the
   window opens at the end of the latest posted `#updates` chain (falling back to 7 days), so it is always
   "since last time". It excludes `#introductions` and `#nsfw` unless you pass `--include-noisy`, and curates
   a **top 12–20 shortlist** — each item with a one-line `reason` — into `items.json` alongside the full feed.
2. Open the playable shortlist page for him: `python3 scripts/bndc_update.py serve .local/<YYYY-MM-DD>`
   (playable media, opening on the `Shortlist` tab; the Draft Message Cards save straight into
   `updates/<YYYY-MM-DD>.md`). `render` + `open .local/<YYYY-MM-DD>/review.html` gives the same page offline,
   without live saving.
3. Peter browses the shortlist and dictates his picks and commentary on top of it.
4. Those picks flow into the **exact same** drafting core as Path A — steps 2 to 5 above: draft
   `updates/<YYYY-MM-DD>.md`, render early, produce/stage visuals, `refresh` + `validate`, then review the copy buttons.

Either way, the drafting core is identical: draft → render early → stage visuals → refresh/validate → copy.

### Drafting core (both paths)

- One idea per message; **only the first message greets `@everyone`**, and messages are separated by a
  stand-alone `---`.
- Use natural transitions ("First…", "And this by…", "And speaking of…"), not `**1 · <@ID>**` headings.
- The paste-ready draft keeps the **real** mention (`<@USER_ID>`) at first mention and the natural short name
  (e.g. `WAS`) on repeats; only the committed exemplars redact it to `<@CREATOR_X>`.
- Keep a feature's text and media together in one card. Put each live media URL on its own line after the
  text. The editor gives each bare URL a separate copy button. Inline links stay with the prose.
  Exemplars swap media URLs for the durable message permalink plus `[media: <filename>]`.
- Match the voice in the exemplars exactly; never corporate-smooth it.

### The review page (`review.html`)

On a card with a clip, click **Copy text** and paste the text into Discord. Then click **Copy URL** and
paste the URL as a separate message. Follow the numbered buttons in order if there are more parts.
A check mark shows which parts you copied. Single-part cards keep **Copy message**.
Saving, downloading and **Copy edited messages** keep each card intact.

For a vxtwitter video, put the bare post URL on its own line. The editor previews the video and copies
the original post link. If the stream is unavailable, the editor can use a video in the run's `media/`
folder named `<status_id>_1.mp4` or a silent `<status_id>_preview.mp4`. Check playback and the copied link.

`python3 scripts/bndc_update.py serve .local/<YYYY-MM-DD>` is the primary way to open it: a small stdlib
server on `127.0.0.1` (never `0.0.0.0`, nothing uploaded) renders the page from disk and writes every card
edit straight back into `updates/<YYYY-MM-DD>.md` — atomically, and only inside the
`<!-- messages:start/end -->` markers, so the Otto header and the `## Sources` table stay byte-identical. A
pill in the draft bar reads `Live · edits save directly to updates/<YYYY-MM-DD>.md`, then `Saving…` and
`Saved to … ✓` as you type (400 ms debounce; `Done`, `Reset` and `Reset edits` save at once, and a failed
write turns it red). `Ctrl+C` stops it.

Opened straight off disk (`scripts/review.py`, or `render` then `open review.html`), the same page runs over
`file://` with no server. `Edit` writes your change to this browser's `localStorage`, keyed by the run *and*
the loaded draft's content hash, so re-rendering an updated record never resurrects stale edits.
`Download YYYY-MM-DD.md` saves your edits in either mode. Next week's Step 0 (`close-last`) pulls the final posted text into
`updates/<date>.md` for you. Expired media shows an amber/red **Expired — run refresh-items** pill beside its
caption link, so a dead player names its own fix.

### Visuals, staging and verification

- Stage new visuals only to the public staging channel (`#sub_test_1`, `1320120559425818655`) via
  `stage`; never to `#updates`.
- `refresh <msg_id>` the staged messages (paced `hivemind media`, or the Discord API directly when
  `DISCORD_BOT_TOKEN` and `--channel-id` are set), verify each with a `Range: bytes=0-0` request, and record
  the earliest `ex=` you still rely on.
- Got a run folder whose media has expired? `refresh-items <run_dir>` renews the expired shortlist media in
  place and re-renders `review.html`; add `--sources highlights pom_reacted` to renew the other review tabs,
  or `--all` for every item. `collect` already does this on a fresh run when a bot token is available, so the
  Highlights and Pom Reacted tabs play too.
- `python3 scripts/bndc_update.py validate updates/<YYYY-MM-DD>.md [--nitro] [--offline]` (or a run folder,
  with `--draft`) before you hand it over. Privacy **and** live-URL checks run by default; `--offline` skips
  the network checks.

## Completion

Done when: `close-last` has archived the previous post; `updates/<YYYY-MM-DD>.md` exists with its N messages
between the markers and its `## Sources` table; `validate` passes (character limits, live URLs, privacy);
every name is verified; the gitignored run folder `.local/<YYYY-MM-DD>/` holds the research, review and media
scratch with no competing draft; the review page (served live by `serve` and/or rendered to `review.html`)
shows the Draft Message Cards with per-message Copy buttons and the playable shortlist; and any proposed
[voice/pom-voice.md](../../voice/pom-voice.md) updates from the `close-last` diff are recorded. Peter posts
it himself — the run ends at the reviewable cards, never at a posted message.
