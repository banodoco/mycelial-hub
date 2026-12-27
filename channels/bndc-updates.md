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

A post is a **chain** of consecutive messages by pom, each starting a fresh `@everyone` greeting, separated
from the previous post by days. A draft is the ordered list of those messages; the run folder is
`.local/<YYYY-MM-DD>/` and its `draft.md` is an optional YAML frontmatter block followed by the messages
separated by a stand-alone `---` line.

## Message limits

- A normal message is at most **2,000 characters**.
- A message posted with Nitro is at most **4,000 characters**.
- `validate <run_dir> --nitro` checks the 4,000 limit; the default check is 2,000.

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
- Never commit a raw numeric mention (`<@…>`), a member ID or an expiring CDN URL. Exemplars redact member
  mentions to role placeholders and replace CDN links with a durable message permalink plus `[media: file]`.
- Refresh media URLs through the bot (or sequential `hivemind media`) and verify them with a
  `Range: bytes=0-0` request before you rely on them.

## Never auto-post

Nothing here — no script, no agent, no CI job — posts to `#updates`. Staging a new visual to the public
`#sub_test_1` channel is the furthest an automated step may go. Peter reviews the rendered cards and posts
each message himself.
