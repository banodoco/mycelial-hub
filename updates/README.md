# Updates archive

Every vetted Banodoco community update lives here as one file per post:
`updates/YYYY-MM-DD.md`. The file is the permanent, public record of that post —
the Otto record header (channel, formats, date, status), the exact Discord
messages the community saw between the `<!-- messages:start/end -->` markers,
and a `## Sources` table with durable permalinks for the work it covers.

The file is both the draft and the archive. While `Status: draft` it holds the
paste-ready text — real `<@USER_ID>` mentions and live media URLs — and
`close-last` then rewrites it with what Peter actually posted and flips it to
`Status: posted`. That neutralisation rule is canonical in
[channels/bndc-updates.md](../channels/bndc-updates.md#public-git-and-paste-ready-rule);
nothing else in the repository commits raw mentions or expiring CDN links.

Only privacy-checked drafts and posted updates belong here. The raw research
behind a post — `candidates.md`, `items.json`, `review.html`, `transcripts/`,
`media/` — stays in the gitignored `.local/<YYYY-MM-DD>/` scratch folder and is
never committed; it can carry unvetted, NSFW or personal material.

Copy a message straight from `<!-- messages:start -->` to
`<!-- messages:end -->`; `python3 scripts/bndc_update.py validate updates/<date>.md`
checks it (privacy and URL checks run by default; `--offline` skips the network
ones), and `git log updates/<date>.md` shows how the post was vetted.
