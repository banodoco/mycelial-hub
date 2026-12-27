# Banodoco #updates

The public announcement channel where Peter ("pom") posts the community update in his own voice. This is a
`channel` record: the lines below the title, down to the first `##` heading, are metadata; the rest is the
contract the tooling and agents must honour.

**Channel:** Banodoco community updates
**Destination:** #updates
**Audience:** the whole Banodoco / Mycelial community — public
**Status:** live

## Destinations and IDs

Guild: `1076117621407223829`. Every ID below is a real, public Discord snowflake and may be committed.

- `#updates` — production destination — `1138790534987661363`
- `#sub_test_1` — staging, treated as public — `1320120559425818655`
- `#live_updates` — `1138790297355174039`
- `#daily_summaries` — `1507878962515148952`
- `#top_gens` — `1385774922118336513`
- `#microgrants` — `1479173703441846404`

A post is a **chain** of consecutive messages by pom, separated from the previous post by days. **Only the
first message greets `@everyone`**; every later message threads straight on. A draft is the ordered list of
those messages in `updates/<YYYY-MM-DD>.md` — an optional YAML frontmatter block followed by the messages,
separated by a stand-alone `---` line.

## Public Git and paste-ready rule

`updates/<YYYY-MM-DD>.md` is the **sole** draft *and* archive record for a post, and the only committed place
that carries paste-ready Discord text:

- While `Status: draft` it holds the **exact text Peter will paste** — real `<@USER_ID>` mentions and live
  media URLs.
- When the post goes out, `close-last` rewrites the file with the **actual posted text**, records the posted
  permalinks in `## Sources`, and neutralizes the expiring signed CDN URLs.

Everything else in this public repository leans the other way:

- [`voice/exemplars/`](../voice/exemplars) is **always neutralized** — member mentions become role
  placeholders (`<@CREATOR_X>`) and CDN links become a durable message permalink plus `[media: <filename>]`.
- `.local/<YYYY-MM-DD>/` is **gitignored scratch only** — research, review and media — and never holds a
  competing `draft.md`.

## Message limits

- A normal message is at most **2,000 characters**.
- A message posted with Nitro is at most **4,000 characters**.
- `validate <run_dir> --nitro` checks the 4,000 limit; the default check is 2,000.

## Media quality rule

Highest-quality original by default, transcoding only as a last resort:

- Upload the **untouched original first**; let the automatic HTTP 413 step-down re-encode only when Discord
  actually refuses it.
- When a clip lives on X, take the **highest-bitrate variant** (`fetch-x` picks the best MP4 automatically).
- If a source is **below 720px on its short side or under 1.5 Mbps**, check for an HD/upscaled copy of the
  **same** clip (e.g. a raw Discord upload); never silently substitute a different clip — present alternatives
  for Peter to choose.
- When the creator posted the same clip **both raw on Discord and re-encoded on X**, prefer the **raw Discord
  original** over the X re-encode.

## Sequence convention

- Open with `Hi @everyone,` or `Hey @everyone, welcome to this week's update!` and then go straight in.
- Number the themes (`**1) …**`, `**2) …**`) or thread them with natural transitions ("First…", "And this
  by…", "And speaking of Ingi…", "That's it for today's lazy post!").
- Move between messages with a short transition or a "PS:" / "PPS:" tail rather than a heading per message.
- Put media URLs on their own line. Close with a plain thanks: "As always, thanks to everyone for all their
  contributions and work and sharing".

## Privacy gate

The database does **not** filter for you: `message_feed` returns every row, so the hub must apply the flags
itself before writing anyone's name or work into a draft.

- Someone is includable only when `members.include_in_updates` **and** `members.allow_content_sharing` are
  both true. A missing or false flag means **do not name them**; resolve short names to IDs first with
  `check-members`, and treat anything unresolved as `unverified`.
- Raw numeric mentions, member IDs and expiring CDN URLs belong **only** in the paste-ready
  `updates/<YYYY-MM-DD>.md` draft (see the [paste-ready rule](#public-git-and-paste-ready-rule)). Everywhere
  else committed — exemplars, records, docs — redacts mentions to role placeholders and replaces CDN links
  with a durable message permalink plus `[media: file]`.
- Refresh media URLs through the bot (or sequential `hivemind media`) and verify them with a
  `Range: bytes=0-0` request before you rely on them.

## Never auto-post

Nothing here — no script, no agent, no CI job — posts to `#updates`. Staging a new visual to the public
`#sub_test_1` channel is the furthest an automated step may go. Peter reviews the rendered cards and posts
each message himself.
