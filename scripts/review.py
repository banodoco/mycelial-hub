#!/usr/bin/env python3
"""review.py — deterministic, self-contained ``review.html`` for a BNDC update run.

The generator is pure stdlib and side-effect free apart from writing one HTML file.
It renders up to two sections, each optional:

* **Draft message cards** — one card per Discord message in the committed
  ``updates/<YYYY-MM-DD>.md`` record, with a *Post before …* expiry banner, an
  exact character-count badge, rendered prose (mentions resolved to short names),
  inline playable media, and separate copy buttons for prose and standalone
  URLs. Each card stays together for editing, saving and export.
  ``Edit``/``Done`` reveals the raw message, the count badge and preview
  follow each keystroke, and the edit is saved — straight back into
  ``updates/<date>.md`` when the page is served by ``bndc_update.py serve``,
  otherwise to ``localStorage`` keyed by the loaded draft's content hash, so a
  re-rendered record never inherits edits written against an older draft.  The
  draft bar copies the edited messages, downloads the rebuilt
  ``updates/<date>.md`` (record header and ``## Sources`` intact), or resets them.
* **Shortlist & candidates** — one card per item in ``items.json``, opening on the
  curated ``Shortlist`` filter, with filter pills, a channel dropdown, free-text
  search, a pick toggle and a personal note field.  Picks and notes persist in
  ``localStorage`` keyed by the run directory and can be exported straight back to
  the agent as Markdown + JSON.

Both inputs are optional: the page works with only ``items.json`` (Path B
pre-prep, before drafting) or only the ``updates/`` record (Path A).

Usage::

    python3 scripts/review.py .local/2026-12-18                  # static page
    python3 scripts/bndc_update.py serve .local/2026-12-18       # live editing
"""

from __future__ import annotations

import hashlib
import html as _html
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
UPDATES_DIRNAME = "updates"

# --------------------------------------------------------------------------- #
# text / media helpers
# --------------------------------------------------------------------------- #

MEDIA_URL_RE = re.compile(r"^https?://(?:cdn|media)\.discordapp\.(?:com|net)/\S+$")
DIRECT_MEDIA_HOST_RE = re.compile(r"^https?://(?:cdn|media)\.discordapp\.(?:com|net)/", re.I)
VX_POST_RE = re.compile(
    r"https?://(?:www\.)?vxtwitter\.com/([a-z0-9_]{1,20})/status(?:es)?/([0-9]{5,24})/?(?:[?#]\S*)?",
    re.I,
)
ANY_URL_RE = re.compile(r"https?://[^\s<>\"']+")
INLINE_LINK_RE = re.compile(
    r"\[(?P<angle_label>[^\]\n]+)\]\(\s*<(?P<angle_url>https?://[^>\s]+)>\s*\)"  # [label](<url>)
    r"|\[(?P<plain_label>[^\]\n]+)\]\(\s*(?P<plain_url>https?://[^\s)]+?)\s*\)"  # [label](url)
    r"|<(?P<auto_url>https?://[^\s<>]+)>"  # <url> — preview-suppressed in Discord
    r"|(?P<bare_url>https?://[^\s<>\"']+)"  # bare URL
)
EX_RE = re.compile(r"[?&]ex=([0-9a-fA-F]+)")
MENTION_RE = re.compile(r"<@!?(\d+)>")
CHANNEL_REF_RE = re.compile(r"<#(\d+)>")
RENDER_TOKEN_RE = re.compile(f"{MENTION_RE.pattern}|{CHANNEL_REF_RE.pattern}")
TRAILING_JUNK = ".,;:!?)\"'"

VIDEO_EXTS = {"mp4", "mov", "webm", "m4v", "mkv", "avi"}
IMAGE_EXTS = {"png", "jpg", "jpeg", "webp", "gif", "avif", "bmp", "tiff"}
AUDIO_EXTS = {"mp3", "ogg", "wav", "m4a", "flac"}


def esc(value) -> str:
    """HTML-escape ``value`` (``None`` becomes an empty string)."""
    return _html.escape("" if value is None else str(value), quote=True)


def trim_url(url: str) -> str:
    return url.rstrip(TRAILING_JUNK)


def url_path(url: str) -> str:
    return url.split("?", 1)[0].split("&", 1)[0]


def url_ext(url: str) -> str:
    tail = url_path(url).rsplit("/", 1)[-1]
    return tail.rsplit(".", 1)[-1].lower() if "." in tail else ""


def media_kind(url: str) -> str:
    """``"video"``, ``"image"``, ``"audio"`` or ``"link"``."""
    ext = url_ext(url)
    if ext in VIDEO_EXTS:
        return "video"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in AUDIO_EXTS:
        return "audio"
    return "link"


def is_media_url(url: str) -> bool:
    return media_kind(url) != "link"


def is_direct_media_url(url: str) -> bool:
    """True for a directly fetchable media file *or* any Discord CDN attachment."""
    return is_media_url(url) or bool(DIRECT_MEDIA_HOST_RE.match(trim_url(url)))


def detect_media(content: str | None) -> list[dict]:
    """Every Discord CDN media URL in ``content``, in order, de-duplicated."""
    if not content:
        return []
    found: list[dict] = []
    seen: set[str] = set()
    for raw in ANY_URL_RE.findall(content):
        url = trim_url(raw)
        if url in seen:
            continue
        kind = media_kind(url)
        if kind == "link" and not MEDIA_URL_RE.match(url):
            continue
        seen.add(url)
        found.append({"url": url, "kind": "image" if kind == "link" else kind})
    return found


def ex_to_iso(ex_hex: str | int | None) -> str | None:
    """Decode a Discord CDN ``ex=`` hex expiry into a UTC ISO-8601 string."""
    if ex_hex is None:
        return None
    try:
        stamp = int(str(ex_hex), 16)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(stamp, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def url_expiry(url: str) -> str | None:
    match = EX_RE.search(url or "")
    return ex_to_iso(match.group(1)) if match else None


def parse_utc(text: str | None) -> datetime | None:
    """Parse an ISO-8601 stamp into an aware UTC datetime, or ``None``."""
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment.replace(tzinfo=moment.tzinfo or timezone.utc).astimezone(timezone.utc)


def earliest_media_expiry(messages: list[str] | None) -> datetime | None:
    """The earliest ``ex=`` expiry across every media URL in ``messages``."""
    moments = [
        moment
        for message in messages or []
        for raw in ANY_URL_RE.findall(message or "")
        if (moment := parse_utc(url_expiry(trim_url(raw))))
    ]
    return min(moments) if moments else None


def humanize(delta: timedelta) -> str:
    """``1h 20m`` / ``45m`` — a compact remaining-time label."""
    minutes = max(int(delta.total_seconds() // 60), 0)
    hours, minutes = divmod(minutes, 60)
    if hours and minutes:
        return f"{hours}h {minutes}m"
    if hours:
        return f"{hours}h"
    return f"{minutes}m"


def expiry_banner(messages: list[str] | None, now: datetime | None = None) -> str:
    """A "Post before …" banner for the earliest ``ex=`` across the draft."""
    moment = earliest_media_expiry(messages)
    if moment is None:
        return ""
    now = now or datetime.now(timezone.utc)
    stamp = moment.strftime("%Y-%m-%d %H:%M UTC")
    left = moment - now
    if left.total_seconds() <= 0:
        css, note = "expired", f"media expired {stamp} — refresh before posting"
    elif left <= timedelta(hours=2):
        css, note = "warn", f"media expires in {humanize(left)} — refresh before posting"
    else:
        css, note = "info", f"media expires {stamp}"
    return (
        f'<div class="banner {css}"><b>Post before {stamp}</b> — {esc(note)}</div>'
    )


# --------------------------------------------------------------------------- #
# draft parsing (shared contract with bndc_update.py)
# --------------------------------------------------------------------------- #


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Split optional leading ``---`` YAML frontmatter from the body.

    Returns ``({}, text)`` when there is no frontmatter.  Values are parsed
    with a deliberately tiny ``key: value`` reader — enough for the run
    metadata blocks this workspace writes, and deterministic by construction.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, text
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            return _parse_kv("\n".join(lines[1:idx])), "\n".join(lines[idx + 1:])
    return {}, text


def _parse_kv(block: str) -> dict:
    data: dict[str, str] = {}
    for line in block.split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep:
            continue
        data[key.strip()] = value.strip().strip('"').strip("'")
    return data


MESSAGES_START = "<!-- messages:start -->"
MESSAGES_END = "<!-- messages:end -->"


def extract_messages_block(text: str) -> str:
    """Return only what sits between the ``<!-- messages:start/end -->`` markers.

    A committed update record (``updates/YYYY-MM-DD.md``) wraps its Discord
    messages in those markers, keeping the Otto record header above them and a
    ``## Sources`` table below. When either marker is absent the text is
    returned unchanged, so a plain ``draft.md`` parses exactly as before.
    """
    start = text.find(MESSAGES_START)
    end = text.find(MESSAGES_END)
    if start == -1 or end < start:
        return text
    return text[start + len(MESSAGES_START):end]


def split_messages(body: str) -> list[str]:
    """Split a draft body into ordered messages on standalone ``---`` lines."""
    messages: list[str] = []
    current: list[str] = []
    for line in body.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line.strip() == "---":
            messages.append("\n".join(current).strip())
            current = []
        else:
            current.append(line)
    messages.append("\n".join(current).strip())
    return [msg for msg in messages if msg]


def parse_draft(text: str) -> dict:
    """``{"frontmatter": {...}, "body": str, "messages": [str, ...]}``."""
    frontmatter, body = parse_frontmatter(text)
    body = extract_messages_block(body)
    return {"frontmatter": frontmatter, "body": body, "messages": split_messages(body)}


# --------------------------------------------------------------------------- #
# prose rendering
# --------------------------------------------------------------------------- #


def render_mention(user_id: str, mentions: dict | None) -> str:
    """``<@id>`` as ``@ShortName`` when the id is known, else the raw mention."""
    name = (mentions or {}).get(str(user_id))
    if name:
        return (
            f'<span class="mention" title="user id {esc(user_id)}">@{esc(name)}</span>'
        )
    return f'<span class="mention">&lt;@{esc(user_id)}&gt;</span>'


def _md_plain(text: str, mentions: dict | None = None) -> str:
    """Escape ``text`` for HTML, rendering mentions as short names.

    Mentions are resolved *before* escaping (so ``<@123>`` becomes ``@ShortName``
    rather than a literal token) and re-inserted afterwards, which keeps bold and
    code spans that wrap a mention intact.
    """
    tokens: list[str] = []

    def hold(match: re.Match) -> str:
        user_id, channel_id = match.group(1), match.group(2)
        if user_id:
            tokens.append(render_mention(user_id, mentions))
        else:
            tokens.append(f'<span class="channel">#{esc(channel_id)}</span>')
        return f"\x00{len(tokens) - 1}\x00"

    out = esc(RENDER_TOKEN_RE.sub(hold, text or ""))
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out, flags=re.S)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    return re.sub(r"\x00(\d+)\x00", lambda m: tokens[int(m.group(1))], out)


def render_inline(text: str, mentions: dict | None = None) -> str:
    """Escape ``text``, render mentions, markdown links and bare URLs."""
    parts: list[str] = []
    pos = 0
    for match in INLINE_LINK_RE.finditer(text):
        parts.append(_md_plain(text[pos:match.start()], mentions))
        label = match.group("angle_label") or match.group("plain_label")
        raw_url = (
            match.group("angle_url")
            or match.group("plain_url")
            or match.group("auto_url")
            or match.group("bare_url")
        )
        url = trim_url(raw_url)
        if label is None:
            display = re.sub(r"^https?://", "", url)
            if len(display) > 76:
                display = display[:73] + "…"
            inner = esc(display)
        else:
            inner = _md_plain(label, mentions)
        parts.append(f'<a href="{esc(url)}" target="_blank" rel="noopener">{inner}</a>')
        # Trailing punctuation trimmed off a bare URL stays in the prose, not the link.
        pos = match.end() - (len(raw_url) - len(url))
    parts.append(_md_plain(text[pos:], mentions))
    return "".join(parts)


def preview_video_src(url: str) -> str:
    """``url`` with ``#t=0.001`` so a player decodes and paints its first frame.

    Chrome and Safari treat the media fragment as a seek target and show frame one
    as a poster while preloading metadata only — no black box until Play, and no
    download of the whole clip. The fragment never reaches the ``href`` of the
    caption link or the copied message text, which stay byte-for-byte the original.
    """
    return url if "#" in url else f"{url}#t=0.001"


def media_embed(url: str, kind: str | None = None, *, eager_preview: bool = False) -> str:
    """A playable media element for a bare CDN URL.

    ``eager_preview`` is for the handful of draft-message cards: enough is
    preloaded to paint the first frame immediately. The default keeps
    ``preload="none"`` plus a ``data-lazy-preview`` hook, because an 800-item
    shortlist must not fire a request per clip on load.
    """
    kind = kind or media_kind(url)
    href = esc(url)
    expiry = url_expiry(url)
    moment = parse_utc(expiry) if expiry else None
    if moment is not None and moment <= datetime.now(timezone.utc):
        # A dead black player with no explanation is the worst outcome; name the
        # cause and the fix right beside the caption link.
        meta = (
            f'<span class="badge expired" title="expired {esc(expiry)}">'
            "Expired — run refresh-items</span>"
        )
    else:
        meta = f'<span class="exp">expires {esc(expiry)}</span>' if expiry else ""
    if kind == "video":
        if eager_preview:
            src = esc(preview_video_src(url))
            inner = f'<video controls playsinline preload="metadata" src="{src}"></video>'
        else:
            inner = (
                f'<video controls playsinline preload="none" data-lazy-preview="1" '
                f'src="{href}"></video>'
            )
    elif kind == "audio":
        inner = f'<audio controls preload="none" src="{href}"></audio>'
    elif kind == "image":
        loading = "" if eager_preview else ' loading="lazy"'
        inner = f'<img{loading} src="{href}" alt="">'
    else:
        inner = f'<a href="{href}" target="_blank" rel="noopener">{esc(url)}</a>'
    name = url_path(url).rsplit("/", 1)[-1]
    return (
        f'<figure class="media">{inner}<figcaption>'
        f'<a href="{href}" target="_blank" rel="noopener">{esc(name)}</a> {meta}'
        "</figcaption></figure>"
    )


def is_standalone_media(line: str) -> bool:
    """True when the whole line is one media URL, so it renders as a player."""
    stripped = line.strip()
    return bool(ANY_URL_RE.fullmatch(stripped)) and is_media_url(trim_url(stripped))


def standalone_media_urls(text: str | None) -> set[str]:
    """Every media URL that ``render_text`` will turn into an inline player."""
    if not text:
        return set()
    return {
        trim_url(line.strip())
        for line in text.replace("\r\n", "\n").split("\n")
        if is_standalone_media(line)
    }


def render_text(
    text: str | None, mentions: dict | None = None, *, eager_preview: bool = False
) -> str:
    """Render message prose: paragraphs, resolved mentions, links and inline media.

    ``eager_preview`` is passed through to :func:`media_embed` and is set only for
    draft-message cards, whose few clips should show a first frame straight away.
    """
    if not text:
        return ""
    blocks: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if not line.strip():
            blocks.append('<div class="gap"></div>')
            continue
        if is_standalone_media(line):
            blocks.append(media_embed(trim_url(line.strip()), eager_preview=eager_preview))
            continue
        blocks.append(f"<p>{render_inline(line, mentions)}</p>")
    return "\n".join(blocks)


def char_badge(count: int, nitro: bool = False) -> str:
    """``(css_class, label)`` for a message character count.

    ``warn`` marks the last 200 characters before a plain 2000 limit, so the
    badge turns amber while there is still room to trim; past 2000 a message is
    amber (needs Nitro) and past either limit it is red.
    """
    if count > 4000:
        return "over", f"{count} / 4000+"
    if count > 2000:
        return ("nitro-ok" if nitro else "nitro"), f"{count} / 4000"
    if count > 1800 and not nitro:
        return "warn", f"{count} / 2000"
    return "ok", f"{count} / 2000"


# --------------------------------------------------------------------------- #
# run loading
# --------------------------------------------------------------------------- #


def draft_candidates(run_dir) -> list[Path]:
    """Where the committed ``updates/<date>.md`` record for a run folder may live."""
    run = Path(run_dir)
    filename = f"{run.name}.md"
    raw = [
        run.parent.parent / UPDATES_DIRNAME / filename,
        Path(UPDATES_DIRNAME) / filename,
        _REPO_ROOT / UPDATES_DIRNAME / filename,
    ]
    candidates: list[Path] = []
    for path in raw:
        if path not in candidates:
            candidates.append(path)
    return candidates


def default_draft_path(run_dir) -> Path | None:
    """The ``updates/<date>.md`` record for a run folder, or ``None``.

    ``.local/<date>/draft.md`` is deliberately not a draft source: the committed
    ``updates/<date>.md`` record is the single source of truth.
    """
    for candidate in draft_candidates(run_dir):
        if candidate.is_file():
            return candidate
    return None


def build_mentions(items: dict | None) -> dict:
    """``{user id: short name}`` from ``items.json`` — its map plus every author."""
    mentions: dict[str, str] = {}
    if not items:
        return mentions
    for key, value in (items.get("mentions") or {}).items():
        if value:
            mentions[str(key)] = str(value)
    for item in items.get("items") or []:
        author_id = item.get("author_id")
        name = item.get("short_name") or item.get("author_name")
        if author_id is not None and name:
            mentions.setdefault(str(author_id), str(name))
    return mentions


def load_items(run_dir: Path) -> dict | None:
    path = run_dir / "items.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def cached_post_videos(run_dir: Path, messages: list[str]) -> dict[str, str]:
    """Local video fallbacks for bare VX links in this draft only."""
    media = run_dir / "media"
    if not media.is_dir() or media.is_symlink():
        return {}
    found = {}
    for message in messages:
        for line in message.splitlines():
            post = VX_POST_RE.fullmatch(line.strip())
            if not post:
                continue
            status = post[2]
            for name in (f"{status}_1.mp4", f"{status}_preview.mp4"):
                clip = media / name
                if clip.is_file() and not clip.is_symlink() and clip.stat().st_size:
                    found[status] = f"media/{name}"
                    break
    return found


def record_wrappers(text: str) -> tuple[str, str]:
    """``(prefix, suffix)`` around the ``<!-- messages:start/end -->`` block.

    ``prefix`` runs up to and including the start marker and ``suffix`` starts at
    the end marker, so the download export can rebuild the whole record from an
    edited message list and keep the Otto header above it and ``## Sources``
    below it.  A record without markers yields ``("", "")``.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    start = normalized.find(MESSAGES_START)
    end = normalized.find(MESSAGES_END)
    if start == -1 or end < start:
        return "", ""
    return normalized[: start + len(MESSAGES_START)], normalized[end:]


def load_draft(run_dir: Path, draft_path=None) -> dict | None:
    path = Path(draft_path) if draft_path else default_draft_path(run_dir)
    if path is None or not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    draft = parse_draft(text)
    prefix, suffix = record_wrappers(text)
    draft.update(
        {"source": str(path), "filename": path.name, "prefix": prefix, "suffix": suffix}
    )
    return draft


def relative_to_repo(path) -> str:
    """``updates/2026-12-27.md`` for a record inside the repo, else ``str(path)``."""
    resolved = Path(path).resolve()
    for base in (_REPO_ROOT, Path.cwd()):
        try:
            return str(resolved.relative_to(base))
        except ValueError:
            continue
    return str(resolved)


def draft_hash(messages: list[str] | None) -> str:
    """Short (8 hex chars) SHA-256 of the loaded draft messages.

    The page keys offline ``localStorage`` edits by this, so re-rendering an
    updated ``updates/<date>.md`` can never rehydrate edits made against an older
    draft.  Messages are joined with a NUL separator, so ``["ab", "c"]`` and
    ``["a", "bc"]`` hash differently.
    """
    joined = "\x00".join(messages or [])
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:8]


def _json_for_script(payload) -> str:
    """JSON that can neither close the ``<script>`` block nor break a JS string."""
    return (
        json.dumps(payload, ensure_ascii=False, sort_keys=True)
        .replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


# --------------------------------------------------------------------------- #
# fragments
# --------------------------------------------------------------------------- #

STATUS_LABEL = {
    "allowed": "allowed",
    "no_mention": "no mention",
    "no_share": "no sharing",
    "unverified": "unverified",
}


def draft_cards_html(
    messages: list[str], nitro: bool = False, mentions: dict | None = None
) -> str:
    """One editable card per draft message; ``Edit`` reveals the raw text.

    Each card carries the hidden editor holding the *exact* message — escaped, so
    a message can never break out of the ``<textarea>`` — and every id the inline
    script needs to keep the count badge, the preview and the copy buttons in
    step with what is typed.
    """
    cards: list[str] = []
    total = len(messages)
    for index, message in enumerate(messages, 1):
        cls, label = char_badge(len(message), nitro=nitro)
        # render_text already turns standalone media lines into players, so a card
        # never shows the same clip twice.
        cards.append(
            f"""<article class="card draft" id="msg-{index}">
  <header class="card-head">
    <div class="card-title">Message {index} of {total}
      <span class="badge edited" id="edited-{index}" hidden>edited</span>
    </div>
    <div class="card-tools">
      <span class="count {cls}" id="count-{index}">{esc(label)} chars</span>
      <button class="btn edit" type="button" data-edit="{index}" aria-pressed="false">Edit</button>
      <button class="btn reset" type="button" data-reset-msg="{index}" hidden>Reset</button>
      <div class="copy-actions" id="copies-{index}" role="group" aria-label="Copy message {index}">
        <button class="btn copy" type="button" data-copy="{index}">Copy message {index}</button>
      </div>
    </div>
  </header>
  <textarea class="msg-editor" id="editor-{index}" data-msg-index="{index}" rows="12"
    spellcheck="false" hidden>{esc(message)}</textarea>
  <div class="prose" id="prose-{index}">{render_text(message, mentions, eager_preview=True)}</div>
</article>"""
        )
    return "\n".join(cards)


def item_cards_html(items: list[dict], mentions: dict | None = None) -> str:
    cards: list[str] = []
    for item in items:
        mid = item.get("message_id") or item.get("id")
        privacy = item.get("privacy") or {}
        status = privacy.get("status", "unverified")
        sources = " ".join(item.get("sources") or [])
        content = item.get("content") or ""
        author = item.get("short_name") or item.get("author_name") or "unknown"
        channel = item.get("channel_name") or item.get("channel_id") or "?"
        reason = item.get("shortlist_reason") or ""
        # Media on its own line already renders inline; everything else (attachments,
        # links buried in a sentence) gets a player at the foot of the card.
        inline = standalone_media_urls(content)
        media_html = "".join(
            media_embed(m["url"], m.get("kind"))
            for m in (item.get("media") or [])
            if m.get("url") and m["url"] not in inline
        )
        permalink = item.get("permalink") or ""
        cards.append(
            f"""<article class="card item" data-id="{esc(mid)}" data-status="{esc(status)}"
  data-channel="{esc(channel)}" data-sources="{esc(sources)}" data-shortlist="{"1" if item.get("shortlist") else "0"}"
  data-search="{esc((str(author) + ' ' + str(channel) + ' ' + str(item.get('content') or '')).lower())}">
  <header class="card-head">
    <div class="card-title">
      <span class="author">{esc(author)}</span>
      <span class="badge {esc(status)}">{esc(STATUS_LABEL.get(status, status))}</span>
    </div>
    <div class="card-tools">
      <span class="chip">{esc(channel)}</span>
      <span class="chip">{esc(item.get("created_at", ""))}</span>
      <button class="btn pick" type="button" data-pick="{esc(mid)}">Pick</button>
    </div>
  </header>
  <div class="prose">{render_text(content, mentions)}</div>
  {media_html}
  <footer class="card-foot">
    <a href="{esc(permalink)}" target="_blank" rel="noopener">open in Discord</a>
    <span class="chip">id {esc(mid)}</span>
    <span class="chip">reactions {esc(item.get("reaction_count", 0))}</span>
    <span class="chip">{esc(sources)}</span>
    {f'<span class="chip star">★ {esc(reason)}</span>' if reason else ''}
  </footer>
  <textarea class="note" rows="2" placeholder="personal note for {esc(author)}…" data-note="{esc(mid)}"></textarea>
</article>"""
        )
    return "\n".join(cards)


# --------------------------------------------------------------------------- #
# page
# --------------------------------------------------------------------------- #

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>@@TITLE@@</title>
<style>
:root{
  --bg:#0f1115; --surface:#161922; --surface-2:#1c2029; --line:#262c38;
  --text:#e8ebf2; --muted:#98a2b3; --accent:#7dd3fc;
  --ok:#34d399; --amber:#fbbf24; --bad:#fb7185; --grey:#94a3b8;
  --sans:ui-sans-serif,-apple-system,BlinkMacSystemFont,"Segoe UI",Inter,Roboto,sans-serif;
  --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.62 var(--sans);
  -webkit-font-smoothing:antialiased}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
h1,h2{margin:0;font-weight:600;letter-spacing:-.01em}
.topbar{position:sticky;top:0;z-index:20;background:rgba(15,17,21,.92);
  backdrop-filter:blur(10px);border-bottom:1px solid var(--line)}
.bar-in{max-width:1080px;margin:0 auto;padding:14px 20px;display:flex;gap:16px;
  align-items:flex-start;justify-content:space-between;flex-wrap:wrap}
.bar-sub{margin:4px 0 0;color:var(--muted);font-size:12.5px;display:flex;gap:10px;flex-wrap:wrap}
.bar-actions{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.wrap{max-width:1080px;margin:0 auto;padding:24px 20px 80px}
section{margin-top:32px}
.sec-head{display:flex;align-items:baseline;justify-content:space-between;gap:12px;
  border-bottom:1px solid var(--line);padding-bottom:8px;margin-bottom:16px}
.sec-head h2{font-size:16px}
.sec-head .meta{color:var(--muted);font-size:12.5px}
.controls{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:14px}
.pills{display:flex;gap:6px;flex-wrap:wrap}
.pill{appearance:none;font:inherit;font-size:12.5px;padding:6px 12px;border-radius:999px;
  border:1px solid var(--line);background:transparent;color:var(--muted);cursor:pointer}
.pill[aria-pressed="true"]{background:var(--surface-2);color:var(--text);border-color:var(--accent)}
input[type=search],select{font:inherit;font-size:13px;padding:7px 10px;border-radius:8px;
  border:1px solid var(--line);background:var(--surface);color:var(--text)}
.btn{appearance:none;font:inherit;font-size:12.5px;padding:6px 12px;border-radius:8px;
  border:1px solid var(--line);background:var(--surface-2);color:var(--text);cursor:pointer}
.btn:hover{border-color:var(--accent)}
.btn.pick[aria-pressed="true"]{background:var(--ok);border-color:var(--ok);color:#08211a}
.card{background:var(--surface);border:1px solid var(--line);border-radius:12px;
  padding:16px 18px;margin-bottom:14px}
.card.hidden{display:none}
.card.draft.editing{border-color:var(--accent)}
.card-head{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;align-items:center;
  margin-bottom:10px}
.card-title{font-weight:600;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.card-tools{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.copy-actions{display:flex;gap:6px;flex-wrap:wrap}
.copy[data-step]{display:inline-flex;align-items:center;gap:7px;padding-left:8px}
.copy[data-step]::before{content:attr(data-step);display:grid;place-items:center;
  width:18px;height:18px;border-radius:50%;font:600 11px var(--sans);
  color:var(--accent);background:rgba(125,211,252,.12)}
.copy[data-step].copied::before{content:"✓";background:var(--ok);color:#08211a}
.prose a,.media figcaption{overflow-wrap:anywhere}
.count{font:12px var(--mono);padding:3px 8px;border-radius:6px;border:1px solid var(--line)}
.count.ok{color:var(--ok);border-color:rgba(52,211,153,.4)}
.count.nitro{color:var(--amber);border-color:rgba(251,191,36,.4)}
.count.nitro-ok{color:var(--ok);border-color:rgba(52,211,153,.4)}
.count.warn{color:var(--amber);border-color:rgba(251,191,36,.4)}
.count.over{color:var(--bad);border-color:rgba(251,113,133,.5)}
.badge{font-size:11.5px;padding:2px 8px;border-radius:999px;border:1px solid var(--line);color:var(--muted)}
.badge.allowed{color:var(--ok);border-color:rgba(52,211,153,.45)}
.badge.no_mention{color:var(--amber);border-color:rgba(251,191,36,.45)}
.badge.no_share{color:var(--bad);border-color:rgba(251,113,133,.45)}
.badge.unverified{color:var(--grey)}
.badge.edited{color:var(--accent);border-color:rgba(125,211,252,.45)}
.badge.expired{color:var(--bad);border-color:rgba(251,113,133,.55)}
.chip{font:11.5px var(--mono);color:var(--muted);background:var(--surface-2);
  padding:2px 8px;border-radius:6px}
.prose p{margin:0 0 8px}
.prose .gap{height:6px}
.prose code{font:13px var(--mono);background:var(--surface-2);padding:1px 5px;border-radius:5px}
.mention{color:var(--accent);background:rgba(125,211,252,.12);padding:1px 5px;border-radius:5px}
.channel{color:var(--accent);background:rgba(125,211,252,.08);padding:1px 5px;border-radius:5px}
figure.media{margin:10px 0;padding:10px;background:var(--surface-2);border:1px solid var(--line);
  border-radius:10px}
figure.media video,figure.media img,figure.media audio{max-width:100%;border-radius:8px;display:block;
  background:#0b0d11}
figure.media video{width:100%;aspect-ratio:16/9;object-fit:contain}
figure.media.post video{aspect-ratio:auto;max-height:65vh;min-height:180px}
figure.media img{max-height:420px;object-fit:contain}
figure.media audio{width:100%}
figcaption{font:11.5px var(--mono);color:var(--muted);margin-top:6px;display:flex;gap:10px;flex-wrap:wrap}
.exp{color:var(--amber)}
.card-foot{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:8px;font-size:12.5px}
textarea.note{width:100%;margin-top:10px;font:13px/1.5 var(--sans);color:var(--text);
  background:var(--surface-2);border:1px solid var(--line);border-radius:8px;padding:8px 10px;resize:vertical}
textarea.msg-editor{width:100%;margin:0 0 12px;font:13px/1.55 var(--mono);white-space:pre-wrap;
  color:var(--text);background:var(--surface-2);border:1px solid var(--line);border-radius:8px;
  padding:10px 12px;resize:vertical}
.empty{color:var(--muted);font-size:13.5px;padding:14px;border:1px dashed var(--line);border-radius:10px}
.toast{position:fixed;left:50%;bottom:24px;transform:translateX(-50%) translateY(20px);
  background:var(--surface-2);border:1px solid var(--line);border-radius:10px;padding:9px 16px;
  font-size:13px;opacity:0;transition:.2s;pointer-events:none;z-index:50}
.toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
.count-pill{font-size:12.5px;color:var(--muted)}
.count-pill b{color:var(--accent);font-weight:600}
.banner{border-radius:10px;padding:10px 14px;margin-bottom:14px;font-size:13.5px;
  border:1px solid var(--line)}
.banner b{color:var(--text)}
.banner.info{background:rgba(125,211,252,.08);border-color:rgba(125,211,252,.35)}
.banner.warn{background:rgba(251,191,36,.1);border-color:rgba(251,191,36,.45)}
.banner.expired{background:rgba(251,113,133,.12);border-color:rgba(251,113,133,.55)}
.chip.star{color:var(--amber)}
.save-status{font:12px var(--mono);padding:3px 9px;border-radius:999px;border:1px solid var(--line);
  color:var(--muted);overflow-wrap:anywhere}
.save-status[data-state="live"]{color:var(--accent);border-color:rgba(125,211,252,.45)}
.save-status[data-state="saving"]{color:var(--amber);border-color:rgba(251,191,36,.45)}
.save-status[data-state="saved"]{color:var(--ok);border-color:rgba(52,211,153,.45)}
.save-status[data-state="error"]{color:var(--bad);border-color:rgba(251,113,133,.55)}
@media(max-width:680px){
  .topbar{position:static}
  .bar-in,.wrap{padding-inline:12px}
  .bar-sub,.bar-actions{overflow-wrap:anywhere}
  .save-status{border-radius:8px}
  .card{padding:14px}
  .card-tools,.copy-actions{width:100%}
  .copy-actions .btn{flex:1;justify-content:center;min-height:40px}
}
</style>
</head>
<body>
<header class="topbar"><div class="bar-in">
  <div>
    <h1>@@TITLE@@</h1>
    <p class="bar-sub">@@SUBTITLE@@</p>
  </div>
  <div class="bar-actions">@@BAR_ACTIONS@@</div>
</div></header>
<main class="wrap">@@BODY@@</main>
<div class="toast" id="toast" role="status" aria-live="polite"></div>
<script>
const RUN = @@RUN_JSON@@;
// id → short name: an inline edit keeps rendering <@454824938529095680> as @WAS.
const MENTIONS = @@MENTIONS_JSON@@;
/* Picks and notes are personal and outlive a re-render, so they stay under one key
   per run. Message edits are content: they are keyed by the loaded draft's hash, so
   re-rendering an updated updates/<date>.md can never rehydrate older edits. When the
   page is served (`save_endpoint`), the record on disk is the source of truth instead
   and nothing is read back from or written to localStorage. */
const store = (() => {
  const live = !!RUN.save_endpoint;
  const runKey = "bndc-review:" + RUN.key;
  const draftKey = "bndc-review-edits:" + RUN.key + ":" + ((RUN.draft && RUN.draft.hash) || "none");
  let data = {picks: {}, notes: {}, edits: {}};
  try {
    const saved = JSON.parse(localStorage.getItem(runKey) || "{}");
    data.picks = saved.picks || {}; data.notes = saved.notes || {};
  } catch (e) {}
  if (!live) {
    try { data.edits = JSON.parse(localStorage.getItem(draftKey) || "{}") || {}; } catch (e) {}
  }
  return {
    live: live,
    save() {
      try {
        localStorage.setItem(runKey, JSON.stringify({picks: data.picks, notes: data.notes}));
      } catch (e) {}
    },
    saveEdits() {
      if (live) return;
      try { localStorage.setItem(draftKey, JSON.stringify(data.edits)); } catch (e) {}
    },
    pick(id) { return !!data.picks[id]; },
    setPick(id, on) { if (on) data.picks[id] = 1; else delete data.picks[id]; this.save(); },
    note(id) { return data.notes[id] || ""; },
    setNote(id, text) { if (text) data.notes[id] = text; else delete data.notes[id]; this.save(); },
    edit(index) { return data.edits[index]; },
    setEdit(index, text) {
      if (typeof text === "string") data.edits[index] = text; else delete data.edits[index];
      this.saveEdits();
    },
    clearEdits() { data.edits = {}; this.saveEdits(); },
    all() { return data; },
  };
})();

function toast(message) {
  const el = document.getElementById("toast");
  el.textContent = message; el.classList.add("show");
  clearTimeout(el._t); el._t = setTimeout(() => el.classList.remove("show"), 1600);
}

async function copyText(text, message, btn, label) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (e) {
    const ta = document.createElement("textarea");
    ta.style.position = "fixed";
    ta.style.left = "-10000px";
    ta.value = text; document.body.appendChild(ta); ta.select();
    let copied = false;
    try { copied = document.execCommand("copy"); } catch (e2) {}
    ta.remove();
    if (!copied) {
      toast("Copy failed. Select the text in Edit and copy it manually.");
      return;
    }
  }
  toast(message || "Copied");
  if (btn.dataset.step) btn.classList.add("copied");
  else markCopied(btn, label);
}

function markCopied(btn, label) {
  const original = btn.textContent;
  btn.textContent = label || "✓ copied";
  btn.disabled = true;
  setTimeout(() => { btn.textContent = original; btn.disabled = false; }, 1200);
}

/* --- inline draft editing ---------------------------------------------- */
/* A small mirror of the Python renderers, so a card previews exactly what the
   edited text will show in Discord (mentions, links, inline media). */

const INLINE_LINK_RE = /\\[([^\\]\\n]+)\\]\\(\\s*<(https?:\\/\\/[^>\\s]+)>\\s*\\)|\\[([^\\]\\n]+)\\]\\(\\s*(https?:\\/\\/[^\\s)]+?)\\s*\\)|<(https?:\\/\\/[^\\s<>]+)>|(https?:\\/\\/[^\\s<>"']+)/g;
const RENDER_TOKEN_RE = /<@!?(\\d+)>|<#(\\d+)>/g;
const ANY_URL_RE = /https?:\\/\\/[^\\s<>"']+/;
const EX_RE = /[?&]ex=([0-9a-fA-F]+)/;
const VIDEO_EXTS = ["mp4", "mov", "webm", "m4v", "mkv", "avi"];
const IMAGE_EXTS = ["png", "jpg", "jpeg", "webp", "gif", "avif", "bmp", "tiff"];
const AUDIO_EXTS = ["mp3", "ogg", "wav", "m4a", "flac"];

function esc(text) {
  return String(text === null || text === undefined ? "" : text)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#x27;");
}

function trimUrl(url) { return url.replace(/[.,;:!?)"']+$/, ""); }
function urlPath(url) { return url.split("?")[0].split("&")[0]; }
function urlExt(url) {
  const tail = urlPath(url).split("/").pop();
  return tail.indexOf(".") === -1 ? "" : tail.split(".").pop().toLowerCase();
}
function mediaKind(url) {
  const ext = urlExt(url);
  if (VIDEO_EXTS.indexOf(ext) !== -1) return "video";
  if (IMAGE_EXTS.indexOf(ext) !== -1) return "image";
  if (AUDIO_EXTS.indexOf(ext) !== -1) return "audio";
  return "link";
}
function urlExpiry(url) {
  const match = EX_RE.exec(url || "");
  if (!match) return "";
  const stamp = parseInt(match[1], 16);
  if (!isFinite(stamp)) return "";
  return new Date(stamp * 1000).toISOString().replace(/\\.\\d{3}Z$/, "Z");
}
function renderMention(userId) {
  const name = MENTIONS[userId];
  if (name) return '<span class="mention" title="user id ' + esc(userId) + '">@' + esc(name) + "</span>";
  return '<span class="mention">&lt;@' + esc(userId) + "&gt;</span>";
}
function mdPlain(text) {
  const tokens = [];
  const held = String(text).replace(RENDER_TOKEN_RE, (match, userId, channelId) => {
    tokens.push(userId
      ? renderMention(userId)
      : '<span class="channel">#' + esc(channelId) + "</span>");
    return "\\u0000" + (tokens.length - 1) + "\\u0000";
  });
  return esc(held)
    .replace(/\\*\\*([\\s\\S]+?)\\*\\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\\u0000(\\d+)\\u0000/g, (match, i) => tokens[Number(i)]);
}
function renderInline(text) {
  const parts = [];
  let pos = 0;
  let match;
  INLINE_LINK_RE.lastIndex = 0;
  while ((match = INLINE_LINK_RE.exec(text)) !== null) {
    parts.push(mdPlain(text.slice(pos, match.index)));
    const label = match[1] || match[3];
    const rawUrl = match[2] || match[4] || match[5] || match[6];
    const url = trimUrl(rawUrl);
    let inner;
    if (label === undefined) {
      let display = url.replace(/^https?:\\/\\//, "");
      if (display.length > 76) display = display.slice(0, 73) + "…";
      inner = esc(display);
    } else {
      inner = mdPlain(label);
    }
    parts.push('<a href="' + esc(url) + '" target="_blank" rel="noopener">' + inner + "</a>");
    pos = match.index + match[0].length - (rawUrl.length - url.length);
  }
  parts.push(mdPlain(text.slice(pos)));
  return parts.join("");
}
function previewVideoSrc(url) {
  // #t=0.001 makes Chrome and Safari paint the first frame while preloading only
  // metadata; the caption link and the copied text keep the untouched URL.
  return url.indexOf("#") === -1 ? url + "#t=0.001" : url;
}
function mediaEmbed(url, eagerPreview) {
  const kind = mediaKind(url);
  const href = esc(url);
  const expiry = urlExpiry(url);
  const expiryMs = expiry ? Date.parse(expiry) : NaN;
  const meta = (expiryMs && expiryMs <= Date.now())
    ? '<span class="badge expired" title="expired ' + esc(expiry) + '">Expired — run refresh-items</span>'
    : (expiry ? '<span class="exp">expires ' + esc(expiry) + "</span>" : "");
  let inner = '<a href="' + href + '" target="_blank" rel="noopener">' + esc(url) + "</a>";
  if (kind === "video") {
    // Draft cards show their first frame at once; shortlist cards stay inert until
    // scrolled into view, so 800 off-screen clips fire no request on load.
    inner = eagerPreview
      ? '<video controls playsinline preload="metadata" src="' + esc(previewVideoSrc(url)) + '"></video>'
      : '<video controls playsinline preload="none" data-lazy-preview="1" src="' + href + '"></video>';
  }
  else if (kind === "audio") inner = '<audio controls preload="none" src="' + href + '"></audio>';
  else if (kind === "image") {
    inner = '<img' + (eagerPreview ? '' : ' loading="lazy"') + ' src="' + href + '" alt="">';
  }
  const name = urlPath(url).split("/").pop();
  return '<figure class="media">' + inner + '<figcaption><a href="' + href +
    '" target="_blank" rel="noopener">' + esc(name) + "</a> " + meta + "</figcaption></figure>";
}
function standaloneUrl(line) {
  const stripped = line.trim();
  const match = stripped.match(ANY_URL_RE);
  return match && match[0] === stripped ? stripped : "";
}
function isStandaloneMedia(line) {
  const url = standaloneUrl(line);
  return !!url && mediaKind(trimUrl(url)) !== "link";
}
function renderText(text, eagerPreview) {
  if (!text) return "";
  return String(text).replace(/\\r\\n/g, "\\n").replace(/\\r/g, "\\n").split("\\n").map((line) => {
    if (!line.trim()) return '<div class="gap"></div>';
    if (isStandaloneMedia(line)) return mediaEmbed(trimUrl(line.trim()), eagerPreview);
    return "<p>" + renderInline(line) + "</p>";
  }).join("\\n");
}

// Enhance a bare post link in the preview only. The anchor, editor and clipboard
// all keep the author's original URL, even while the player uses a cached file.
const VX_POST_RE = new RegExp(@@VX_PATTERN@@, "i");
const postVideos = new Map();
function postVideoUrl(handle, id) {
  if (!postVideos.has(id)) {
    const request = fetch("https://api.vxtwitter.com/" + handle + "/status/" + id, {
      credentials: "omit", referrerPolicy: "no-referrer", signal: AbortSignal.timeout(7000)
    }).then(response => response.ok ? response.json() : null).then(post => {
      if (!post || String(post.tweetID) !== id) return null;
      const video = (post.media_extended || []).find(item =>
        item.type === "video" && /^https:\\/\\/video\\.twimg\\.com\\//i.test(item.url));
      return video ? video.url : null;
    }).catch(() => null);
    postVideos.set(id, request);
  }
  return postVideos.get(id);
}
async function showPostVideo(anchor, handle, id) {
  const cached = RUN.post_videos[id];
  const remote = await postVideoUrl(handle, id);
  if (!anchor.isConnected || (!remote && !cached)) return;
  const figure = document.createElement("figure");
  figure.className = "media post";
  const caption = document.createElement("figcaption");
  const player = document.createElement("video");
  player.controls = player.playsInline = true;
  player.preload = "metadata";
  player.setAttribute("aria-label", "Video by " + handle);
  anchor.parentElement.replaceWith(figure);
  caption.append(anchor);
  figure.append(player, caption);
  function useCache() {
    player.onerror = () => player.remove();
    player.src = previewVideoSrc(cached);
    caption.append(cached.endsWith("_preview.mp4") ? "Silent preview" : "Local video");
  }
  if (remote) {
    player.onerror = cached ? useCache : () => player.remove();
    player.src = previewVideoSrc(remote);
  } else useCache();
}
function previewPosts(index) {
  const prose = document.getElementById("prose-" + index);
  for (const link of prose.querySelectorAll("p > a:only-child")) {
    const url = link.getAttribute("href");
    const match = VX_POST_RE.exec(url);
    if (match && link.parentElement.textContent.trim() === link.textContent &&
        msgValue(index).split("\\n").some(line => line.trim() === url)) {
      showPostVideo(link, match[1], match[2]);
    }
  }
}

function charBadge(count, nitro) {
  if (count > 4000) return ["over", count + " / 4000+"];
  if (count > 2000) return [nitro ? "nitro-ok" : "nitro", count + " / 4000"];
  if (count > 1800 && !nitro) return ["warn", count + " / 2000"];
  return ["ok", count + " / 2000"];
}
function msgEditor(index) {
  return document.querySelector('textarea.msg-editor[data-msg-index="' + index + '"]');
}
function msgOriginal(index) {
  const messages = RUN.draft && RUN.draft.messages ? RUN.draft.messages : [];
  return messages[index - 1] || "";
}
function msgValue(index) {
  // The live editor value: Copy must ship exactly what the card shows.
  const editor = msgEditor(index);
  return editor ? editor.value : msgOriginal(index);
}
// Split only for the clipboard. A bare URL gets its own paste, in source order.
// Read the raw lines so mentions, Markdown and signed query strings survive.
function copyParts(value) {
  const parts = [];
  let lines = [];
  function flush() {
    while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
    if (lines.length) parts.push({kind: "text", value: lines.join("\\n")});
    lines = [];
  }
  for (const line of value.split(/\\r?\\n/)) {
    const url = standaloneUrl(line);
    if (url) {
      flush();
      parts.push({kind: "URL", value: url});
    } else if (lines.length || line.trim()) {
      lines.push(line);
    }
  }
  flush();
  return parts;
}
function syncCopyButtons(index, value) {
  const group = document.getElementById("copies-" + index);
  const parts = copyParts(value);
  const split = parts.length > 1;
  const actions = split ? parts : [{kind: "message", value}];
  group.replaceChildren(...actions.map((part, i) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn copy";
    btn.dataset.copy = index;
    btn.disabled = !part.value.trim();
    if (split) btn.dataset.step = i + 1;
    btn.textContent = split ? "Copy " + part.kind : "Copy message " + index;
    const label = "Message " + index + (split ? " · " + part.kind + " " + (i + 1) + " of " + parts.length : "");
    btn.title = label;
    btn.addEventListener("click", () => copyText(part.value, "Copied · " + label, btn));
    return btn;
  }));
}
function syncMessageChrome(index) {
  const value = msgValue(index);
  syncCopyButtons(index, value);
  const edited = value !== msgOriginal(index);
  const badge = document.getElementById("count-" + index);
  if (badge) {
    const [cls, label] = charBadge(value.length, !!RUN.nitro);
    badge.className = "count " + cls;
    badge.textContent = label + " chars";
  }
  const chip = document.getElementById("edited-" + index);
  if (chip) chip.hidden = !edited;
  const revert = document.querySelector('button[data-reset-msg="' + index + '"]');
  if (revert) revert.hidden = !edited;
  return edited;
}
function refreshMessage(index) {
  const edited = syncMessageChrome(index);
  store.setEdit(index, edited ? msgValue(index) : null);
  const prose = document.getElementById("prose-" + index);
  if (prose) {
    prose.innerHTML = renderText(msgValue(index), true);
    clearTimeout(prose._preview);
    prose._preview = setTimeout(() => previewPosts(index), 350);
  }
}
function toggleEditor(index) {
  const editor = msgEditor(index);
  if (!editor) return;
  const opening = editor.hidden;
  editor.hidden = !opening;
  const button = document.querySelector('button[data-edit="' + index + '"]');
  if (button) {
    button.textContent = opening ? "Done" : "Edit";
    button.setAttribute("aria-pressed", opening ? "true" : "false");
  }
  const card = document.getElementById("msg-" + index);
  if (card) card.classList.toggle("editing", opening);
  if (opening) editor.focus();
}
function editedMessages() {
  const total = RUN.draft && RUN.draft.messages ? RUN.draft.messages.length : 0;
  const all = [];
  for (let i = 1; i <= total; i++) all.push(msgValue(i));
  return all;
}
/* --- live saving (serve mode) ------------------------------------------ */
/* Served by `bndc_update.py serve`, updates/<date>.md on disk is the source of
   truth: every edit POSTs back to the local server, which rewrites the record
   atomically. Offline (file://) this stays completely inert. */

let saveTimer = null;
let saving = false;

function setSaveStatus(state, text) {
  const el = document.getElementById("save-status");
  if (!el) return;
  el.dataset.state = state;
  el.textContent = text;
}
function queueSave() {
  // Debounced: a burst of typing becomes one write.
  if (!store.live) return;
  clearTimeout(saveTimer);
  saveTimer = setTimeout(saveDraft, 400);
}
function flushSave() {
  if (!store.live) return;
  clearTimeout(saveTimer);
  saveDraft();
}
async function saveDraft() {
  if (!store.live) return;
  if (saving) { queueSave(); return; }   // never drop a keystroke made mid-flight
  saving = true;
  setSaveStatus("saving", "Saving…");
  try {
    const response = await fetch(RUN.save_endpoint, {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Review-Token": RUN.save_token || ""},
      body: JSON.stringify({messages: editedMessages()}),
    });
    if (!response.ok) throw new Error("HTTP " + response.status);
    const result = await response.json();
    setSaveStatus("saved", "Saved to " + (result.path || "the draft") + " ✓ "
      + new Date().toLocaleTimeString());
  } catch (e) {
    setSaveStatus("error", "Save failed — is serve still running?");
  } finally {
    saving = false;
  }
}

function draftFileText() {
  // Rebuild updates/<date>.md: Otto header, edited messages, then ## Sources.
  const draft = RUN.draft || {};
  const joined = editedMessages().join("\\n\\n---\\n\\n");
  const prefix = draft.prefix || "";
  const suffix = draft.suffix || "";
  if (!prefix && !suffix) return joined + "\\n";
  return prefix + "\\n" + joined + "\\n" + suffix;
}
function downloadFile(name, text) {
  const url = URL.createObjectURL(new Blob([text], {type: "text/markdown;charset=utf-8"}));
  const link = document.createElement("a");
  link.href = url; link.download = name;
  document.body.appendChild(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function refreshCounts() {
  const picked = Object.keys(store.all().picks).length;
  const el = document.getElementById("picked-count");
  if (el) el.innerHTML = "<b>" + picked + "</b> picked";
}

function applyFilters() {
  const active = [...document.querySelectorAll(".pill[aria-pressed=true]")]
    .map((p) => p.dataset.filter).filter((f) => f !== "all");
  const q = (document.getElementById("q") || {}).value || "";
  const channel = (document.getElementById("channel") || {}).value || "";
  const term = q.trim().toLowerCase();
  let visible = 0;
  document.querySelectorAll(".card.item").forEach((card) => {
    const okPill = active.length === 0 || active.every((f) => {
      if (f === "picked") return store.pick(card.dataset.id);
      if (f === "shortlist") return card.dataset.shortlist === "1";
      if (f === "highlights") return card.dataset.sources.includes("highlights");
      return card.dataset.sources.includes(f);
    });
    const okChannel = !channel || card.dataset.channel === channel;
    const okSearch = !term || card.dataset.search.includes(term);
    const show = okPill && okChannel && okSearch;
    card.classList.toggle("hidden", !show);
    if (show) visible += 1;
  });
  const counter = document.getElementById("visible-count");
  if (counter) counter.textContent = visible;
}

function loadLazyPreview(video) {
  // Later the first frame is painted, still without fetching the whole clip.
  delete video.dataset.lazyPreview;
  video.preload = "metadata";
  const src = video.getAttribute("src") || "";
  if (src.indexOf("#") === -1) video.src = src + "#t=0.001";
  video.load();
}
function initLazyPreviews() {
  const lazy = document.querySelectorAll('video[data-lazy-preview="1"]');
  if (!lazy.length) return;
  // Cards hidden by a filter never intersect, so they only load once they show.
  const observer = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      const video = entry.target;
      if (!entry.isIntersecting || !video.dataset.lazyPreview) return;
      // Never interrupt a clip that is already loading or playing.
      if (video.paused && video.readyState === 0) loadLazyPreview(video);
    });
  }, {rootMargin: "200px 0px"});
  lazy.forEach((video) => observer.observe(video));
}

function buildExport() {
  const lines = ["### Picks — run " + RUN.run_dir, ""];
  const payload = [];
  const ids = Object.keys(store.all().picks).sort();
  if (!ids.length) return "No picks yet.";
  ids.forEach((id) => {
    const note = store.note(id);
    lines.push("- " + id + (note ? " — " + note : ""));
    payload.push({message_id: id, note: note});
  });
  lines.push("", "```json", JSON.stringify(payload, null, 2), "```");
  return lines.join("\\n");
}

function boot() {
  document.querySelectorAll("textarea.msg-editor").forEach((area) => {
    const index = Number(area.dataset.msgIndex);
    // Offline only: an edit made before a reload comes back verbatim. Served by
    // `serve`, the record on disk wins and the server-rendered text stands.
    const saved = store.live ? null : store.edit(index);
    if (typeof saved === "string") area.value = saved;
    area.addEventListener("input", () => { refreshMessage(index); queueSave(); });
    if (typeof saved === "string") refreshMessage(index);
    else { syncMessageChrome(index); previewPosts(index); }
  });
  document.querySelectorAll("button[data-edit]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const index = Number(btn.dataset.edit);
      const editor = msgEditor(index);
      const opening = editor ? editor.hidden : false;
      toggleEditor(index);
      if (!opening) flushSave();   // `Done` commits at once, no debounce
    });
  });
  document.querySelectorAll("button[data-reset-msg]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const index = Number(btn.dataset.resetMsg);
      const area = msgEditor(index);
      if (area) area.value = msgOriginal(index);
      refreshMessage(index);
      flushSave();
      toast("Reverted message " + index);
    });
  });
  const copyEdited = document.getElementById("copy-edited");
  if (copyEdited) copyEdited.addEventListener("click", () => {
    const all = editedMessages();
    copyText(all.join("\\n\\n---\\n\\n"), "Copied " + all.length + " messages", copyEdited);
  });
  const download = document.getElementById("download-md");
  if (download) download.addEventListener("click", () => {
    const name = download.dataset.filename || "draft.md";
    downloadFile(name, draftFileText());
    toast("Downloaded " + name);
  });
  const resetEdits = document.getElementById("reset-edits");
  if (resetEdits) resetEdits.addEventListener("click", () => {
    store.clearEdits();
    document.querySelectorAll("textarea.msg-editor").forEach((area) => {
      const index = Number(area.dataset.msgIndex);
      area.value = msgOriginal(index);
      refreshMessage(index);
    });
    flushSave();
    toast("Cleared edits");
  });
  const pills = Array.from(document.querySelectorAll(".pill"));
  const allPill = pills.find((pill) => pill.dataset.filter === "all");
  const setPill = (pill, on) => { if (pill) pill.setAttribute("aria-pressed", on ? "true" : "false"); };
  pills.forEach((pill) => {
    pill.addEventListener("click", () => {
      if (pill.dataset.filter === "all") {
        // "All" is exclusive: it clears every other filter.
        pills.forEach((other) => setPill(other, other === pill));
      } else {
        setPill(pill, pill.getAttribute("aria-pressed") !== "true");
        setPill(allPill, false);
        const stillActive = pills.some((other) =>
          other.dataset.filter !== "all" && other.getAttribute("aria-pressed") === "true");
        if (!stillActive) setPill(allPill, true);
      }
      applyFilters();
    });
  });
  ["q", "channel"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("input", applyFilters);
  });
  document.querySelectorAll(".btn.pick").forEach((btn) => {
    const id = btn.dataset.pick;
    const sync = () => btn.setAttribute("aria-pressed", store.pick(id) ? "true" : "false");
    sync();
    btn.addEventListener("click", () => {
      store.setPick(id, !store.pick(id));
      sync(); refreshCounts(); applyFilters();
    });
  });
  document.querySelectorAll("textarea.note").forEach((area) => {
    const id = area.dataset.note;
    area.value = store.note(id);
    area.addEventListener("input", () => store.setNote(id, area.value.trim()));
  });
  const exportBtn = document.getElementById("export-picks");
  if (exportBtn) exportBtn.addEventListener("click", () => {
    copyText(buildExport(), "Copied picks + notes", exportBtn, "✓ copied picks");
  });
  const reset = document.getElementById("reset-picks");
  if (reset) reset.addEventListener("click", () => {
    store.all().picks = {}; store.all().notes = {}; store.save();
    document.querySelectorAll(".btn.pick").forEach((b) => b.setAttribute("aria-pressed", "false"));
    document.querySelectorAll("textarea.note").forEach((a) => { a.value = ""; });
    refreshCounts(); applyFilters(); toast("Cleared picks and notes");
  });
  refreshCounts();
  applyFilters();
  initLazyPreviews();
}
document.addEventListener("DOMContentLoaded", boot);
</script>
</body>
</html>
"""


def build_html(
    run_dir: Path,
    items: dict | None,
    draft: dict | None,
    save_endpoint: str | None = None,
    save_token: str | None = None,
) -> str:
    nitro = False
    if draft and draft.get("frontmatter"):
        nitro = str(draft["frontmatter"].get("nitro", "")).lower() in {"1", "true", "yes"}
    mentions = build_mentions(items)
    sections: list[str] = []
    bar_actions: list[str] = []
    subtitle: list[str] = [f"run dir <code>{esc(run_dir)}</code>"]

    if draft and draft["messages"]:
        count = len(draft["messages"])
        filename = draft.get("filename") or "draft.md"
        subtitle.append(f"{count} draft message{'' if count == 1 else 's'}")
        if save_endpoint:
            # Serve mode: say plainly where an edit lands, so nobody hunts for it.
            label = relative_to_repo(draft["source"]) if draft.get("source") else filename
            bar_actions.append(
                '<span class="save-status" id="save-status" data-state="live">'
                f"Live · edits save directly to {esc(label)}</span>"
            )
        bar_actions.append(
            '<button class="btn" type="button" id="copy-edited">Copy edited messages</button>'
            f'<button class="btn" type="button" id="download-md" data-filename="{esc(filename)}">'
            f"Download {esc(filename)}</button>"
            '<button class="btn" type="button" id="reset-edits">Reset edits</button>'
        )
        sections.append(
            '<section id="draft"><div class="sec-head"><h2>Draft message cards</h2>'
            f'<span class="meta">{count} message{"s" if count != 1 else ""} · '
            f'{"4000" if nitro else "2000"} char limit</span></div>'
            + expiry_banner(draft["messages"])
            + draft_cards_html(draft["messages"], nitro=nitro, mentions=mentions)
            + "</section>"
        )

    if items and items.get("items"):
        entries = items["items"]
        channels = sorted({str(i.get("channel_name") or i.get("channel_id")) for i in entries})
        curated = sum(1 for entry in entries if entry.get("shortlist"))
        subtitle.append(f"{len(entries)} items · {curated} shortlisted")
        bar_actions = [
            '<span class="count-pill" id="picked-count"></span>',
            '<button class="btn" type="button" id="export-picks">Export picks</button>',
            '<button class="btn" type="button" id="reset-picks">Reset</button>',
        ] + bar_actions
        pills = [
            ("all", "All"),
            ("shortlist", f"Shortlist ({curated})"),
            ("pom_reacted", "Pom reacted"),
            ("live_updates", "Live updates"),
            ("daily_summaries", "Daily summaries"),
            ("highlights", "Highlights"),
            ("picked", "Picked"),
        ]
        # A curated shortlist is the point of the page: open on it, not on 870 rows.
        default = "shortlist" if curated else "all"
        pill_html = "".join(
            f'<button class="pill" type="button" data-filter="{key}" '
            f'aria-pressed="{"true" if key == default else "false"}">{label}</button>'
            for key, label in pills
        )
        options = "".join(
            f'<option value="{esc(ch)}">{esc(ch)}</option>' for ch in channels
        )
        sections.append(
            '<section id="shortlist"><div class="sec-head"><h2>Shortlist &amp; candidates</h2>'
            f'<span class="meta"><span id="visible-count">{len(entries)}</span> shown</span></div>'
            '<div class="controls"><div class="pills">' + pill_html + "</div>"
            '<input type="search" id="q" placeholder="search text, author, channel…">'
            f'<select id="channel"><option value="">all channels</option>{options}</select>'
            "</div>" + item_cards_html(entries, mentions=mentions) + "</section>"
        )

    if not sections:
        sections.append(
            '<div class="empty">Nothing to review yet — add <code>draft.md</code> '
            "and/or <code>items.json</code> to this run folder and re-run "
            "<code>scripts/review.py</code>.</div>"
        )

    run_payload = {
        "key": str(run_dir),
        "run_dir": str(run_dir),
        # Absent for a static file:// build; set by `bndc_update.py serve`.
        "save_endpoint": save_endpoint,
        "save_token": save_token,
        "post_videos": cached_post_videos(run_dir, draft["messages"]) if draft else {},
        "nitro": nitro,
        "mentions": mentions,
        "draft": {
            "messages": draft["messages"],
            "filename": draft.get("filename") or "draft.md",
            "hash": draft_hash(draft["messages"]),
            "prefix": draft.get("prefix", ""),
            "suffix": draft.get("suffix", ""),
        }
        if draft
        else None,
    }
    title = "BNDC update review"
    if items and items.get("window"):
        window = items["window"]
        title = f"BNDC update review — {window.get('since', '')[:10]} → {window.get('until', '')[:10]}"

    return (
        PAGE.replace("@@TITLE@@", esc(title))
        .replace("@@SUBTITLE@@", " · ".join(subtitle))
        .replace("@@BAR_ACTIONS@@", "".join(bar_actions))
        .replace("@@VX_PATTERN@@", _json_for_script(f"^{VX_POST_RE.pattern}$"))
        .replace("@@BODY@@", "\n".join(sections))
        .replace("@@RUN_JSON@@", _json_for_script(run_payload))
        .replace("@@MENTIONS_JSON@@", _json_for_script(mentions))
    )


def render_review_html(
    run_dir,
    draft_path=None,
    save_endpoint: str | None = None,
    save_token: str | None = None,
) -> str:
    """The review page as a string, reading the run folder and record off disk.

    ``save_endpoint``/``save_token`` are ``None`` for a static ``file://`` page;
    a local server passes its ``/api/draft`` route and per-run nonce instead.
    """
    run_path = Path(run_dir)
    items = load_items(run_path)
    draft = load_draft(run_path, draft_path)
    return build_html(
        run_path, items, draft, save_endpoint=save_endpoint, save_token=save_token
    )


def render_review(run_dir, out_path=None, draft_path=None, *,
                  save_endpoint: str | None = None, save_token: str | None = None) -> Path:
    """Render ``review.html`` for ``run_dir``; returns the written path.

    The draft comes from the committed ``updates/<run folder name>.md`` record
    (see :func:`default_draft_path`); ``draft_path`` overrides that lookup.
    """
    run_path = Path(run_dir)
    html = render_review_html(
        run_path, draft_path=draft_path, save_endpoint=save_endpoint, save_token=save_token
    )
    target = Path(out_path) if out_path else run_path / "review.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html, encoding="utf-8")
    return target


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        print("usage: review.py <run_dir>", file=sys.stderr)
        return 2
    target = render_review(argv[0])
    print(f"wrote {target}")
    print(f"  live editing: python3 scripts/bndc_update.py serve {argv[0]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
