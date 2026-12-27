# Peter's voice (pom)

This is the voice every Mycelial / Banodoco community update is written in: Peter's actual posting style,
built from the four real `#updates` chains kept under [`exemplars/`](exemplars). Read those chains before you
write — they are ground truth, and this page is only a summary of what they show. A draft that reads
smoother, more formal or more "on-brand" than the exemplars is wrong.

## Cadence

Peter writes fast, in short bursts, and posts the result as a **chain** of separate messages rather than one
wall of text. Each message carries one idea; the next message usually opens with a connective — "And look at
how…", "And this from…", "And speaking of…", "This means that…", "But the same skills…", "For example…".
The tone is talking-to-friends, not announcing-to-an-audience.

- Sentences are short and run together with commas; long enumerations end in "etc. etc." and are left as-is.
- He undercuts himself honestly: "Today's a very lazy update because I'm tired.", "I know this is imperfect
  but…", "Apologies the lack of updates, I've been deep down some agent rabbit-holes".
- He uses "you" to address readers directly and "I" for what he is doing: "I'd encourage you to:", "I've
  noticed a few instances lately of people here behaving in slightly obnoxious and rude ways."
- Enthusiasm is real and unhedged on things he likes ("Obviously it's early… But it's also insane that…"),
  and he names a specific detail rather than praising in general.
- He is comfortable being blunt and uses strong words when he means them ("looked like dogshit", "like
  someone literally pissing in a swimming pool"). Do not soften these into corporate euphemisms.

## Openers and closers

- Open with a greeting line: `Hi @everyone,` or `Hey @everyone, welcome to this week's update!`, then a blank
  line, then straight into it.
- A themed post numbers its sections (`**1) …**`, `**2) …**`) or opens with a headline premise ("**share 6
  thoughts** on the moment we're at in AI").
- A roundup threads items with "And …" transitions and no per-item heading.
- Close plainly: "That's all for this week!", "Today's rants done!", "That's it for today's lazy post!".
- Almost always end with a genuine, specific thanks — "As always, thanks to everyone who tests stuff, shares
  stuff for others to use, and generally tries to push things forward!" — sometimes followed by a `PS:` /
  `PPS:` tail (either a practical note or one last pure-vibes standout clip).

## Punctuation and mechanics

- Em-dashes and en-dashes are used freely, often with no surrounding spaces: "…is impressive – the lack of
  any kind of pixel shift is insane vs. ChatGPT". Keep the dash he used; do not normalise it to a hyphen.
- A hyphen joins a casual aside: "I mean check out this from H3 - look at all the little details".
- Lowercase text shorthand is part of the voice: `w/`, `rn`, `vs.`, `e.g.`, `etc. etc.`
- Emphasis uses `**bold**` for the point of a section and for state words ("WAY higher leverage", "RAPIDLY
  become commoditised"); `***bold italic***` appears when he really means it.
- Curly apostrophes (`'`) and long dashes come straight from his keyboard/dictation. Keep them.
- Typos and casual spellings are his ("bene able", "writen code", "visaual warping", "Sentinal interace",
  "That's to everyone who did anything this week/year!"). Do not silently "fix" his phrasing into something
  more polished — a draft that reads cleaner than the exemplars does not sound like him.

## How he links and credits

- Credit a creator by tagging them at **first mention** as a mention, then by their **natural short name** on
  repeats: tag once, then "And another one from VK" — never the full display name, never "VK (5080 128gb)".
- The paste-ready draft in `updates/<YYYY-MM-DD>.md` keeps the real mention; only the committed exemplars rub
  it down to a role placeholder like `<@CREATOR_A>` (see the
  [paste-ready rule](../channels/bndc-updates.md#public-git-and-paste-ready-rule)).
- Attributions are chatty and name the source medium: "by Mankyu on X", "this from his X is just glorious",
  "check out this sequence by Ingi".
- Media sits on its own line as a bare URL (Discord, X via `vxtwitter`, Hugging Face): the paste-ready draft
  keeps the live URL, and the committed exemplars replace it with the durable message permalink plus
  `[media: <filename>]`.
- When he praises a tool, he says what it lets you do and what he would do with it: "if there's something
  you'd like to exist, you can almost certainly do it w/ time and effort".

## Speech-to-text cleanup rules

Peter often dictates. Clean up only what dictation broke — never what makes it his.

- **Fix:** obvious misheard words, doubled words, missing punctuation that changes meaning, stray filler
  ("um", "uh"), and capitalisation of the first word of a sentence.
- **Keep:** his contractions, sentence fragments, lowercase shorthand, `etc. etc.`, dashes, repetition-for-
  emphasis, informal grammar, and any word that is clearly him talking rather than a machine glitch.
- **Never:** corporate-smooth, hedge, add throat-clearing, reorder his sentences into a tidy essay, or turn
  a blunt line into a polite one. If a draft would embarrass him by sounding like a press release, it is
  wrong.

## The `diff-last` learning loop

At the start of a run, compare last week's real posted `#updates` chain against last week's draft:

```sh
python3 scripts/bndc_update.py diff-last --limit 15
```

Read what Peter changed between draft and post — words he cut, places he added emphasis, how he rearranged
the order — and propose **at most a few** crisp updates back into this page. Small, specific lessons ("he
opens roundups with the strongest visual, not the most important-sounding one") are worth more than a
rewrite. This page is a living record of his voice, not a style guide written once.
