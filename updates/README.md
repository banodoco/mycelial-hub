# Updates archive

Every vetted Banodoco community update lives here as one file per post:
`updates/YYYY-MM-DD.md`. The file is the permanent, public record of that post —
the Otto record header (channel, formats, date, status), the exact Discord
messages the community saw between the `<!-- messages:start/end -->` markers,
and a `## Sources` table with durable permalinks for the work it covers.

Only privacy-checked drafts and posted updates belong here. The raw research
behind a post — `candidates.md`, `items.json`, `review.html`, `transcripts/`,
`media/` — stays in the gitignored `.local/<YYYY-MM-DD>/` scratch folder and is
never committed; it can carry unvetted, NSFW or personal material.

Copy a message straight from `<!-- messages:start -->` to
`<!-- messages:end -->`; `python3 scripts/bndc_update.py validate updates/<date>.md`
checks it, and `git log updates/<date>.md` shows how the post was vetted.
