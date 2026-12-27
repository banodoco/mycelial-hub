#!/usr/bin/env python3
"""Focused tests for scripts/bndc_update.py and scripts/review.py.

No live network: every Hivemind-shaped input is a literal fixture and the
privacy/length/expiry logic is exercised through pure functions.

Run with::

    python3 -m unittest tests/test_bndc_update.py
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import bndc_update as bu  # noqa: E402
import review  # noqa: E402


# --------------------------------------------------------------------------- #
# short_name
# --------------------------------------------------------------------------- #


class ShortNameTests(unittest.TestCase):
    def test_strips_trailing_parenthetical_tags(self):
        cases = {
            "VK (5080 128gb)": "VK",
            "VRGameDevGirl84(RTX 5090)": "VRGameDevGirl84",
            "The Shadow (NYC)": "The Shadow",
            "MATLOWAI / aimatlow (4090) (Berlin)": "MATLOWAI / aimatlow",
            "  VK   (5080   128gb) ": "VK",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(bu.short_name(raw), expected)

    def test_plain_names_unchanged(self):
        for name in ("pom", "VK", "The Shadow", "RuneX"):
            self.assertEqual(bu.short_name(name), name)

    def test_internal_parentheses_kept(self):
        self.assertEqual(bu.short_name("VK (beta) alpha"), "VK (beta) alpha")

    def test_empty_and_none(self):
        self.assertIsNone(bu.short_name(None))
        self.assertEqual(bu.short_name(""), "")

    def test_review_alias_matches(self):
        self.assertEqual(review.__name__, "review")


# --------------------------------------------------------------------------- #
# privacy matrix
# --------------------------------------------------------------------------- #


class PrivacyTests(unittest.TestCase):
    def test_status_matrix(self):
        cases = [
            ({"include_in_updates": True, "allow_content_sharing": True}, "allowed"),
            ({"include_in_updates": False, "allow_content_sharing": True}, "no_mention"),
            ({"include_in_updates": True, "allow_content_sharing": False}, "no_share"),
            ({"include_in_updates": False, "allow_content_sharing": False}, "no_share"),
        ]
        for row, expected in cases:
            with self.subTest(row=row):
                self.assertEqual(bu.privacy_status(row), expected)

    def test_lookup_failure_is_unverified_never_opted_out(self):
        self.assertEqual(bu.privacy_status(None), "unverified")
        self.assertEqual(bu.privacy_status({}), "unverified")
        self.assertEqual(bu.privacy_status({"username": "vkamv"}), "unverified")
        self.assertEqual(
            bu.privacy_status({"include_in_updates": None, "allow_content_sharing": True}),
            "unverified",
        )
        self.assertEqual(
            bu.privacy_status({"include_in_updates": True, "allow_content_sharing": None}),
            "unverified",
        )

    def test_mention_rules(self):
        self.assertEqual(bu.mention_for("allowed", 42), "<@42>")
        self.assertEqual(bu.mention_for("no_mention", 42), "A community member")
        self.assertIsNone(bu.mention_for("no_share", 42))
        self.assertIsNone(bu.mention_for("unverified", 42))

    def test_member_result_shapes(self):
        allowed = bu.member_result(
            "900000000000000100",
            {
                "member_id": 900000000000000100,
                "username": "vkamv",
                "global_name": "VK (5080 128gb)",
                "server_nick": "VK (5080 128gb)",
                "include_in_updates": True,
                "allow_content_sharing": True,
            },
        )
        self.assertEqual(allowed["status"], "allowed")
        self.assertEqual(allowed["short_name"], "VK")
        self.assertEqual(allowed["display_name"], "VK (5080 128gb)")
        self.assertEqual(allowed["mention"], "<@900000000000000100>")

        missing = bu.member_result("nobody", None)
        self.assertEqual(missing["status"], "unverified")
        self.assertIsNone(missing["mention"])
        self.assertIsNone(missing["member_id"])

        no_mention = bu.member_result(
            "x", {"member_id": 7, "username": "quiet", "include_in_updates": False,
                  "allow_content_sharing": True},
        )
        self.assertEqual(no_mention["status"], "no_mention")
        self.assertEqual(no_mention["mention"], "A community member")

    def test_find_member_numeric_then_text(self):
        rows = [
            {"member_id": 111, "username": "alpha", "global_name": "Alpha One", "server_nick": None},
            {"member_id": 222, "username": "beta", "global_name": "Beta (5090)", "server_nick": "Beta (5090)"},
        ]
        self.assertEqual(bu.find_member("222", rows)["username"], "beta")
        self.assertEqual(bu.find_member("Alpha One", rows)["member_id"], 111)
        self.assertEqual(bu.find_member("beta", rows)["member_id"], 222)
        self.assertEqual(bu.find_member("BETA", rows)["member_id"], 222)
        self.assertEqual(bu.find_member("5090", rows)["member_id"], 222)
        self.assertIsNone(bu.find_member("999", rows))
        self.assertIsNone(bu.find_member("", rows))


# --------------------------------------------------------------------------- #
# draft parsing
# --------------------------------------------------------------------------- #

DRAFT_TEXT = """---
title: BNDC Weekly Update — 2026-12-18
window: 2026-12-11T00:00:00Z → 2026-12-18T23:59:59Z (UTC)
nitro: false
---

Hey @everyone, welcome!

Message one body.
Second paragraph.

---

Message two <@123> with a link https://example.com/x

---

<!-- hidden note -->
Message three.
"""


class DraftParsingTests(unittest.TestCase):
    def test_frontmatter_stripped_and_messages_split(self):
        parsed = review.parse_draft(DRAFT_TEXT)
        self.assertEqual(parsed["frontmatter"]["title"], "BNDC Weekly Update — 2026-12-18")
        self.assertEqual(parsed["frontmatter"]["nitro"], "false")
        self.assertEqual(len(parsed["messages"]), 3)
        self.assertTrue(parsed["messages"][0].startswith("Hey @everyone"))
        self.assertIn("Message two", parsed["messages"][1])
        self.assertIn("Message three", parsed["messages"][2])
        self.assertFalse(parsed["body"].lstrip().startswith("---"))
        for message in parsed["messages"]:
            self.assertNotIn("\n---\n", message)
            self.assertFalse(message.startswith("---"))

    def test_no_frontmatter_passthrough(self):
        parsed = review.parse_draft("Just one message.\n\nNo frontmatter here.")
        self.assertEqual(parsed["frontmatter"], {})
        self.assertEqual(parsed["messages"], ["Just one message.\n\nNo frontmatter here."])

    def test_blank_segments_are_dropped(self):
        parsed = review.parse_draft("one\n\n---\n\n---\n\ntwo\n")
        self.assertEqual(parsed["messages"], ["one", "two"])

    def test_crlf_normalised(self):
        parsed = review.parse_draft("---\r\ntitle: t\r\n---\r\n\r\nhello\r\n\r\n---\r\n\r\nbye\r\n")
        self.assertEqual(parsed["frontmatter"], {"title": "t"})
        self.assertEqual(parsed["messages"], ["hello", "bye"])


class ValidateTests(unittest.TestCase):
    def test_length_limit_default_and_nitro(self):
        report = bu.validate_draft(["x" * 2500])
        self.assertFalse(report["ok"])
        self.assertEqual(report["limit"], 2000)
        self.assertTrue(any("2500" in error and "2000" in error for error in report["errors"]))

        nitro = bu.validate_draft(["x" * 2500], nitro=True)
        self.assertTrue(nitro["ok"], nitro["errors"])
        self.assertEqual(nitro["limit"], 4000)

        self.assertTrue(bu.validate_draft(["z" * 2000])["ok"])
        self.assertTrue(bu.validate_draft(["z" * 4000], nitro=True)["ok"])
        self.assertFalse(bu.validate_draft(["z" * 4001], nitro=True)["ok"])

    def test_lengths_reported_per_message(self):
        report = bu.validate_draft(["abc", "de"])
        self.assertEqual([entry["length"] for entry in report["lengths"]], [3, 2])
        self.assertEqual(report["message_count"], 2)

    def test_placeholders_and_html_comments_block(self):
        for token in ("[PICK: 12]", "[UPLOAD LOCAL VIDEO: /tmp/x.mp4]", "[MEDIA 34]", "<!-- trim me -->"):
            with self.subTest(token=token):
                report = bu.validate_draft([f"hello {token} world"])
                self.assertFalse(report["ok"])
                self.assertTrue(any("placeholder" in error for error in report["errors"]))

    def test_repeat_mentions_detected_as_warning(self):
        report = bu.validate_draft(["hey <@123> nice work", "again <@123>, and <@456> too"])
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["pings"]["123"], [1, 2])
        self.assertEqual(report["pings"]["456"], [2])
        self.assertTrue(any("<@123>" in warning for warning in report["warnings"]))
        self.assertFalse(any("<@456>" in warning for warning in report["warnings"]))

    def test_clean_draft_has_no_findings(self):
        report = bu.validate_draft(["hello <@1>", "another message"])
        self.assertTrue(report["ok"])
        self.assertEqual(report["warnings"], [])
        self.assertEqual(report["errors"], [])


# --------------------------------------------------------------------------- #
# expiry decoding
# --------------------------------------------------------------------------- #


class ExpiryTests(unittest.TestCase):
    def test_decode_ex_values(self):
        self.assertEqual(bu.decode_ex("6b267b11"), "2026-12-19T12:39:45Z")
        self.assertEqual(bu.decode_ex("6a70fb19"), "2026-08-03T20:33:29Z")
        self.assertEqual(bu.decode_ex("00000000"), "1970-01-01T00:00:00Z")

    def test_url_expiry(self):
        url = "https://cdn.discordapp.com/attachments/1/2/clip.mp4?ex=6b267b11&is=6b252991&hm=abc"
        self.assertEqual(bu.url_expiry(url), "2026-12-19T12:39:45Z")
        self.assertIsNone(bu.url_expiry("https://example.com/clip.mp4"))
        self.assertIsNone(bu.url_expiry(""))

    def test_review_module_agrees(self):
        self.assertEqual(review.ex_to_iso("6b267b11"), bu.decode_ex("6b267b11"))
        self.assertIsNone(review.ex_to_iso(None))
        self.assertIsNone(review.ex_to_iso("not-hex"))
        self.assertEqual(
            review.url_expiry("https://cdn.discordapp.com/x.mp4?ex=6b1b17fc"),
            "2026-12-10T21:22:04Z",
        )

    def test_media_kinds(self):
        self.assertEqual(review.media_kind("https://cdn.discordapp.com/a/b.mp4?ex=1"), "video")
        self.assertEqual(review.media_kind("https://media.discordapp.net/a/b.png?ex=1"), "image")
        self.assertEqual(review.media_kind("https://github.com/x/y"), "link")


# --------------------------------------------------------------------------- #
# chain grouping
# --------------------------------------------------------------------------- #


class LastChainTests(unittest.TestCase):
    def test_splits_on_gap_larger_than_two_hours(self):
        rows = [
            {"message_id": 5, "content": "e", "created_at": "2026-12-18T23:40:00+00:00"},
            {"message_id": 4, "content": "d", "created_at": "2026-12-18T22:00:00+00:00"},
            {"message_id": 3, "content": "c", "created_at": "2026-12-18T19:00:00+00:00"},
            {"message_id": 2, "content": "b", "created_at": "2026-12-10T00:00:00+00:00"},
        ]
        chain = bu.last_chain(rows)
        self.assertEqual([row["message_id"] for row in chain], [4, 5])

    def test_empty(self):
        self.assertEqual(bu.last_chain([]), [])

    def test_single_message(self):
        rows = [{"message_id": 1, "content": "a", "created_at": "2026-12-18T23:40:00Z"}]
        self.assertEqual([row["message_id"] for row in bu.last_chain(rows)], [1])


# --------------------------------------------------------------------------- #
# item shaping
# --------------------------------------------------------------------------- #


class MakeItemTests(unittest.TestCase):
    ROW = {
        "message_id": 900000000000000001,
        "channel_id": 900000000000000010,
        "author_id": 900000000000000100,
        "content": "clip <https://cdn.discordapp.com/attachments/1/2/x.mp4?ex=6b267b11&is=1&hm=a>",
        "created_at": "2026-12-09T23:57:39+00:00",
        "reaction_count": 13,
        "attachments": [],
    }

    def test_item_carries_permalink_media_and_privacy(self):
        member_map = {
            "900000000000000100": {
                "include_in_updates": True,
                "allow_content_sharing": True,
                "server_nick": "VK (5080 128gb)",
                "username": "vkamv",
            }
        }
        item = bu.make_item(self.ROW, member_map, {"900000000000000010": "minimax_h3_gens"},
                            {"highlights"})
        self.assertEqual(item["short_name"], "VK")
        self.assertEqual(item["channel_name"], "minimax_h3_gens")
        self.assertEqual(
            item["permalink"],
            "https://discord.com/channels/1076117621407223829/900000000000000010/900000000000000001",
        )
        self.assertEqual(item["media"][0]["kind"], "video")
        self.assertEqual(item["privacy"]["status"], "allowed")
        self.assertEqual(item["privacy"]["mention"], "<@900000000000000100>")
        self.assertEqual(item["sources"], ["highlights"])

    def test_missing_member_row_is_unverified(self):
        item = bu.make_item(self.ROW, {}, {}, {"pom_reacted"})
        self.assertEqual(item["privacy"]["status"], "unverified")
        self.assertIsNone(item["privacy"]["mention"])
        self.assertIsNone(item["privacy"]["include_in_updates"])

    def test_attachments_are_added_to_media(self):
        row = dict(self.ROW, content="no links here",
                   attachments=[{"url": "https://cdn.discordapp.com/attachments/1/2/y.png?ex=6b267b11",
                                 "filename": "y.png"}])
        item = bu.make_item(row, {}, {}, set())
        self.assertEqual([m["kind"] for m in item["media"]], ["image"])


# --------------------------------------------------------------------------- #
# review.py rendering
# --------------------------------------------------------------------------- #

ITEM_A = {
    "id": "900000000000000001",
    "message_id": 900000000000000001,
    "channel_id": 900000000000000010,
    "channel_name": "minimax_h3_gens",
    "author_id": 900000000000000100,
    "author_name": "VK (5080 128gb)",
    "short_name": "VK",
    "created_at": "2026-12-09T23:57:39+00:00",
    "content": "A **great** clip\nhttps://cdn.discordapp.com/attachments/1/2/clip.mp4?ex=6b267b11&is=6b252991&hm=x",
    "permalink": "https://discord.com/channels/1076117621407223829/900000000000000010/900000000000000001",
    "reaction_count": 13,
    "media": [
        {
            "url": "https://cdn.discordapp.com/attachments/1/2/clip.mp4?ex=6b267b11&is=6b252991&hm=x",
            "kind": "video",
        }
    ],
    "sources": ["pom_reacted", "highlights"],
    "privacy": {
        "status": "allowed",
        "include_in_updates": True,
        "allow_content_sharing": True,
        "mention": "<@900000000000000100>",
    },
}

ITEM_B = {
    "id": "900000000000000002",
    "message_id": 900000000000000002,
    "channel_id": 900000000000000010,
    "channel_name": "chatter",
    "author_id": 900000000000000200,
    "author_name": "Quiet One",
    "short_name": "Quiet One",
    "created_at": "2026-12-09T23:57:03+00:00",
    "content": "an early sign of epic vibes",
    "permalink": "https://discord.com/channels/1076117621407223829/900000000000000010/900000000000000002",
    "reaction_count": 4,
    "media": [],
    "sources": ["daily_summaries"],
    "privacy": {
        "status": "no_mention",
        "include_in_updates": False,
        "allow_content_sharing": True,
        "mention": "A community member",
    },
}


def sample_items() -> dict:
    """A fresh deep copy per call — tests mutate items and must not leak state."""
    return copy.deepcopy(
        {
            "run_dir": "x",
            "generated_at": "2026-12-27T00:00:00Z",
            "window": {"since": "2026-12-11T00:00:00Z", "until": "2026-12-18T23:59:59Z"},
            "counts": {"items": 2},
            "warnings": [],
            "items": [ITEM_A, ITEM_B],
        }
    )


class ReviewRenderTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self._tmp.name) / ".local" / "2026-12-18"
        self.run_dir.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def html_for(self, draft: str | None = None, items: dict | None = None) -> str:
        if draft is not None:
            (self.run_dir / "draft.md").write_text(draft, encoding="utf-8")
        if items is not None:
            (self.run_dir / "items.json").write_text(
                json.dumps(items, indent=2), encoding="utf-8"
            )
        target = review.render_review(self.run_dir)
        self.assertTrue(target.is_file())
        self.assertEqual(target, self.run_dir / "review.html")
        return target.read_text(encoding="utf-8")

    def test_shortlist_only(self):
        html = self.html_for(items=sample_items())
        self.assertIn("Shortlist &amp; candidates", html)
        self.assertNotIn("Draft message cards", html)
        self.assertIn('data-filter="pom_reacted"', html)
        self.assertIn('data-filter="picked"', html)
        self.assertIn("Export picks", html)
        self.assertIn("badge allowed", html)
        self.assertIn("badge no_mention", html)
        self.assertIn("VK", html)
        self.assertIn("<video controls", html)
        self.assertIn('id="channel"', html)
        self.assertIn("visible-count", html)

    def test_draft_only(self):
        draft = "---\ntitle: t\n---\n\nFirst message <@1> here.\n\n---\n\nSecond message\nhttps://cdn.discordapp.com/attachments/1/2/clip.mp4?ex=6b267b11&is=1&hm=a\n"
        html = self.html_for(draft=draft)
        self.assertIn("Draft message cards", html)
        self.assertNotIn("Shortlist &amp; candidates", html)
        self.assertIn("Message 1 of 2", html)
        self.assertIn("Message 2 of 2", html)
        self.assertIn("Copy message 1", html)
        self.assertIn("Copy all", html)
        self.assertIn("<video controls", html)
        self.assertEqual(html.count('class="btn copy"'), 2)

    def test_combined_render(self):
        draft = "one\n\n---\n\ntwo\n\n---\n\nthree\n"
        html = self.html_for(draft=draft, items=sample_items())
        self.assertIn("Draft message cards", html)
        self.assertIn("Shortlist &amp; candidates", html)
        self.assertIn("Message 3 of 3", html)
        self.assertEqual(html.count('class="btn copy"'), 3)
        self.assertIn('data-pick="900000000000000001"', html)
        self.assertIn('data-note="900000000000000001"', html)
        self.assertIn("bndc-review:", html)

    def test_empty_run_dir(self):
        html = self.html_for()
        self.assertIn("Nothing to review yet", html)
        self.assertNotIn('class="card item"', html)

    def test_html_is_escaped(self):
        draft = "look <script>alert(1)</script> and <b>bold</b>\n"
        html = self.html_for(draft=draft)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertIn("&lt;b&gt;bold&lt;/b&gt;", html)

    def test_item_author_is_escaped(self):
        items = sample_items()
        items["items"][0]["short_name"] = "<img src=x onerror=alert(1)>"
        items["items"][0]["content"] = "hi </script> there"
        html = self.html_for(items=items)
        self.assertNotIn("<img src=x onerror", html)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)
        self.assertNotIn("</script> there", html)

    def test_char_count_badges(self):
        draft = "a" * 1500 + "\n\n---\n\n" + "b" * 2500 + "\n\n---\n\n" + "c" * 4200 + "\n"
        html = self.html_for(draft=draft)
        self.assertIn('class="count ok"', html)
        self.assertIn('class="count nitro"', html)
        self.assertIn('class="count over"', html)
        self.assertIn("1500 / 2000", html)
        self.assertIn("4200 / 4000+", html)

    def test_media_rendered_once_per_message(self):
        draft = "hello\nhttps://cdn.discordapp.com/attachments/1/2/clip.mp4?ex=6b267b11&is=1&hm=a\n"
        html = self.html_for(draft=draft)
        self.assertEqual(html.count("<video controls"), 1)
        self.assertNotIn("&amp;amp;", html)

    def test_attachment_media_rendered_out_of_band(self):
        items = sample_items()
        items["items"][0]["content"] = "no link in this text"
        items["items"][0]["media"] = [
            {"url": "https://cdn.discordapp.com/attachments/1/2/extra.mp4?ex=6b267b11", "kind": "video"}
        ]
        html = self.html_for(items=items)
        self.assertEqual(html.count("<video controls"), 1)
        self.assertIn("extra.mp4", html)
        self.assertIn('preload="none"', html)

    def test_prose_content_is_not_double_escaped(self):
        items = sample_items()
        items["items"][0]["content"] = "a & b < c > d"
        html = self.html_for(items=items)
        self.assertIn("a &amp; b &lt; c &gt; d", html)
        self.assertNotIn("&amp;amp;", html)

    def test_filter_pills_and_channels_present(self):
        items = sample_items()
        html = self.html_for(items=items)
        for label in ("Live updates", "Daily summaries", "Highlights", "Picked"):
            self.assertIn(label, html)
        self.assertIn('<option value="minimax_h3_gens">', html)
        self.assertIn('<option value="chatter">', html)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


class CliTests(unittest.TestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = bu.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_validate_passes_clean_draft(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            (run / "draft.md").write_text(
                "---\ntitle: t\n---\n\nHello <@123>, welcome!\n\n---\n\nSecond message.\n",
                encoding="utf-8",
            )
            code, out, err = self.run_cli(["validate", str(run)])
            self.assertEqual(code, 0, err)
            self.assertIn("validate: OK", out)
            self.assertIn("messages: 2", out)

    def test_validate_blocks_placeholder(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            (run / "draft.md").write_text("Hello\n\n[PICK: something]\n", encoding="utf-8")
            code, _, err = self.run_cli(["validate", str(run)])
            self.assertEqual(code, 1)
            self.assertIn("FAILED", err)
            self.assertIn("placeholder", err)

    def test_validate_nitro_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            (run / "draft.md").write_text("x" * 2500 + "\n", encoding="utf-8")
            code, _, _ = self.run_cli(["validate", str(run)])
            self.assertEqual(code, 1)
            code, out, err = self.run_cli(["validate", str(run), "--nitro"])
            self.assertEqual(code, 0, err)

    def test_validate_missing_draft(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _, err = self.run_cli(["validate", tmp])
            self.assertEqual(code, 2)
            self.assertIn("no draft found", err)
            self.assertIn("draft.md", err)

    def test_render_subcommand_writes_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            (run / "draft.md").write_text("hello\n", encoding="utf-8")
            code, out, err = self.run_cli(["render", str(run)])
            self.assertEqual(code, 0, err)
            self.assertIn("review.html", out)
            self.assertTrue((run / "review.html").is_file())

    def test_help_lists_every_subcommand(self):
        parser = bu.build_parser()
        text = parser.format_help()
        for command in (
            "collect", "check-members", "diff-last", "stage", "refresh",
            "fetch-x", "creator-posts", "render", "validate",
        ):
            self.assertIn(command, text)

    def test_no_embedded_secrets_or_personal_paths(self):
        source = (SCRIPTS / "bndc_update.py").read_text(encoding="utf-8")
        self.assertNotIn("sb_publishable_", source)
        self.assertNotIn("supabase.co", source)
        self.assertNotIn("/Users/peteromalley", source)
        review_source = (SCRIPTS / "review.py").read_text(encoding="utf-8")
        self.assertNotIn("/Users/peteromalley", review_source)
        self.assertNotIn("sb_publishable_", review_source)


# --------------------------------------------------------------------------- #
# fetch-x: URL parsing
# --------------------------------------------------------------------------- #


class StatusUrlTests(unittest.TestCase):
    def test_parses_every_supported_host(self):
        tweet_id = "2136696213718090081"
        for host in (
            "https://x.com/Alissonerdx/status/2136696213718090081",
            "https://twitter.com/Alissonerdx/status/2136696213718090081",
            "https://vxtwitter.com/Alissonerdx/status/2136696213718090081",
            "https://fxtwitter.com/Alissonerdx/status/2136696213718090081",
            "https://mobile.twitter.com/Alissonerdx/status/2136696213718090081",
            "https://www.x.com/Alissonerdx/statuses/2136696213718090081",
        ):
            self.assertEqual(bu.parse_status_url(host), ("Alissonerdx", tweet_id))

    def test_rejects_non_status_urls(self):
        for bad in ("https://x.com/Alissonerdx", "https://example.com/a/status/12345", "", None):
            self.assertIsNone(bu.parse_status_url(bad))

    def test_vxtwitter_url_and_endpoint_order(self):
        self.assertEqual(
            bu.vxtwitter_url_for("Alissonerdx", "123"),
            "https://vxtwitter.com/Alissonerdx/status/123",
        )
        urls = bu.status_api_urls("Alissonerdx", "123")
        self.assertTrue(urls[0].startswith("https://api.fxtwitter.com/"))
        self.assertTrue(urls[1].startswith("https://api.vxtwitter.com/"))


# --------------------------------------------------------------------------- #
# fetch-x: payload normalisation
# --------------------------------------------------------------------------- #

FX_PAYLOAD = {
    "code": 200,
    "message": "OK",
    "tweet": {
        "url": "https://x.com/Alissonerdx/status/2136696213718090081",
        "id": "2136696213718090081",
        "text": "Motion Transfer v2.0 for MiniMax H3\nModel: https://huggingface.co/Alissonerdx/Minimax-H3",
        "created_at": "Sat Dec 26 05:30:49 +0000 2026",
        "created_timestamp": 1798263049,
        "author": {
            "name": "NRDX",
            "screen_name": "Alissonerdx",
            "url": "https://x.com/Alissonerdx",
        },
        "facets": [
            {
                "type": "url",
                "original": "https://t.co/abc",
                "replacement": "https://buymeacoffee.com/nrdx",
            }
        ],
        "media": {
            "all": [
                {
                    "id": "2136696037016231936",
                    "url": "https://video.twimg.com/amplify_video/1/vid/avc1/1920x1080/hi.mp4?tag=29",
                    "type": "video",
                    "width": 1920,
                    "height": 1080,
                    "duration": 70,
                    "variants": [
                        {
                            "url": "https://video.twimg.com/amplify_video/1/vid/avc1/480x270/lo.mp4",
                            "bitrate": 256000,
                            "content_type": "video/mp4",
                        },
                        {
                            "url": "https://video.twimg.com/amplify_video/1/vid/avc1/1920x1080/hi.mp4?tag=29",
                            "bitrate": 10368000,
                            "content_type": "video/mp4",
                        },
                    ],
                }
            ]
        },
    },
}

VX_PAYLOAD = {
    "user_name": "NRDX",
    "user_screen_name": "Alissonerdx",
    "date": "Sat Dec 26 05:30:49 +0000 2026",
    "tweetURL": "https://twitter.com/Alissonerdx/status/2136696213718090081",
    "tweetID": "2136696213718090081",
    "text": "Motion Transfer v2.0 https://huggingface.co/Alissonerdx/Minimax-H3",
    "mediaURLs": ["https://video.twimg.com/amplify_video/1/vid/hi.mp4"],
    "media_extended": [
        {"type": "video", "url": "https://video.twimg.com/amplify_video/1/vid/hi.mp4"}
    ],
}


class NormalizeTweetTests(unittest.TestCase):
    def test_normalize_fx_extracts_author_text_links_media(self):
        tweet = bu.normalize_fx(FX_PAYLOAD, "Alissonerdx", "2136696213718090081")
        self.assertEqual(tweet["source"], "fxtwitter")
        self.assertEqual(tweet["author"]["name"], "NRDX")
        self.assertEqual(tweet["author"]["handle"], "Alissonerdx")
        self.assertIn("Motion Transfer", tweet["text"])
        self.assertEqual(
            tweet["vxtwitter_url"],
            "https://vxtwitter.com/Alissonerdx/status/2136696213718090081",
        )
        self.assertIn("https://huggingface.co/Alissonerdx/Minimax-H3", tweet["links"])
        self.assertIn("https://buymeacoffee.com/nrdx", tweet["links"])

    def test_normalize_fx_selects_highest_bitrate_mp4(self):
        tweet = bu.normalize_fx(FX_PAYLOAD, "Alissonerdx", "2136696213718090081")
        self.assertEqual(len(tweet["media"]), 1)
        video = tweet["media"][0]
        self.assertEqual(video["kind"], "video")
        self.assertIn("1920x1080", video["url"])
        self.assertNotIn("480x270", video["url"])

    def test_best_video_url_prefers_bitrate_then_falls_back(self):
        item = {
            "url": "https://video.twimg.com/default.mp4",
            "variants": [
                {"url": "https://video.twimg.com/a.mp4", "bitrate": 100},
                {"url": "https://video.twimg.com/b.mp4", "bitrate": 900},
            ],
        }
        self.assertEqual(bu.best_video_url(item), "https://video.twimg.com/b.mp4")
        self.assertEqual(bu.best_video_url({"url": "https://x/y.mp4"}), "https://x/y.mp4")

    def test_normalize_vx_fallback(self):
        tweet = bu.normalize_vx(VX_PAYLOAD, "Alissonerdx", "2136696213718090081")
        self.assertEqual(tweet["source"], "vxtwitter")
        self.assertEqual(tweet["author"]["name"], "NRDX")
        self.assertEqual(tweet["media"][0]["kind"], "video")
        self.assertEqual(
            tweet["vxtwitter_url"],
            "https://vxtwitter.com/Alissonerdx/status/2136696213718090081",
        )

    def test_normalizers_reject_garbage(self):
        self.assertIsNone(bu.normalize_fx({}, "h", "1"))
        self.assertIsNone(bu.normalize_fx("nope", "h", "1"))
        self.assertIsNone(bu.normalize_vx("nope", "h", "1"))
        self.assertIsNone(bu.normalize_vx({}, "h", "1"))

    def test_media_filename_derives_extension(self):
        self.assertEqual(
            bu.media_filename("123", 1, "https://video.twimg.com/a/b/clip.mp4?tag=29", "video"),
            "123_1.mp4",
        )
        self.assertEqual(
            bu.media_filename("123", 2, "https://pbs.twimg.com/media/abc", "image"),
            "123_2.jpg",
        )


# --------------------------------------------------------------------------- #
# creator-posts
# --------------------------------------------------------------------------- #

CREATOR_ROW = {
    "message_id": 222,
    "channel_id": 111,
    "author_id": 42,
    "content": (
        "look at this https://youtu.be/abc and "
        "https://cdn.discordapp.com/attachments/1/2/shot.png?ex=6b267b11"
    ),
    "created_at": "2026-12-20T10:00:00+00:00",
    "reaction_count": 7,
    "attachments": [{"url": "https://cdn.discordapp.com/attachments/1/2/clip.mp4?ex=6b267b11"}],
    "is_deleted": False,
    "message_type": 0,
}


class CreatorPostsTests(unittest.TestCase):
    def test_shape_extracts_media_and_permalink(self):
        post = bu.shape_creator_post(CREATOR_ROW, "top_gens")
        self.assertEqual(post["channel_name"], "top_gens")
        self.assertEqual(post["reaction_count"], 7)
        self.assertEqual(
            post["permalink"], f"https://discord.com/channels/{bu.GUILD_ID}/111/222"
        )
        kinds = {m["kind"] for m in post["media"]}
        self.assertEqual(kinds, {"link", "image", "video"})
        urls = {m["url"] for m in post["media"]}
        self.assertIn("https://youtu.be/abc", urls)
        self.assertIn("https://cdn.discordapp.com/attachments/1/2/clip.mp4?ex=6b267b11", urls)

    def test_shape_falls_back_to_channel_id(self):
        post = bu.shape_creator_post(CREATOR_ROW, None)
        self.assertEqual(post["channel_name"], "111")

    def test_media_only_filter(self):
        with_media = bu.shape_creator_post(CREATOR_ROW, "c")
        without = bu.shape_creator_post(
            {**CREATOR_ROW, "message_id": 333, "content": "just words", "attachments": []},
            "c",
        )
        self.assertEqual(len(bu.filter_creator_posts([with_media, without])), 2)
        kept = bu.filter_creator_posts([with_media, without], media_only=True)
        self.assertEqual([p["message_id"] for p in kept], [222])

    def test_params_filter_by_author_and_window(self):
        params = bu.creator_posts_params("42", "2026-12-01T00:00:00+00:00", 25)
        self.assertEqual(params["author_id"], "eq.42")
        self.assertEqual(params["created_at"], "gte.2026-12-01T00:00:00+00:00")
        self.assertEqual(params["order"], "created_at.desc")
        self.assertEqual(params["limit"], 25)
        self.assertEqual(params["is_deleted"], "is.false")

    def test_since_uses_days_window(self):
        now = bu.parse_iso("2026-12-27T00:00:00Z")
        self.assertEqual(bu.creator_posts_since(14, now=now), "2026-12-13T00:00:00+00:00")
        self.assertEqual(bu.creator_posts_since(0, now=now), "2026-12-27T00:00:00+00:00")


# --------------------------------------------------------------------------- #
# committed update records (updates/YYYY-MM-DD.md)
# --------------------------------------------------------------------------- #

UPDATE_TEXT = """# Banodoco Update — 2026-12-27

**Channel:** bndc-updates
**Formats:** showcase
**Date:** 2026-12-27
**Status:** draft

<!-- messages:start -->
Hey @everyone, welcome!

First message body.

---

Second <@123> message with a link https://example.com/a
<!-- messages:end -->

## Sources

| Msg | Creator | Source permalink / URL | Media |
|---|---|---|---|
| 1 | someone | https://example.com/a | `clip.mp4` |
"""


class UpdateRecordParsingTests(unittest.TestCase):
    def test_markers_extract_only_the_messages(self):
        parsed = review.parse_draft(UPDATE_TEXT)
        self.assertEqual(len(parsed["messages"]), 2)
        self.assertTrue(parsed["messages"][0].startswith("Hey @everyone"))
        self.assertIn("Second <@123> message", parsed["messages"][1])
        for stripped in ("Banodoco Update", "**Channel:**", "## Sources", "messages:start"):
            self.assertNotIn(stripped, parsed["body"])

    def test_markers_are_not_treated_as_placeholders(self):
        report = bu.validate_draft(review.parse_draft(UPDATE_TEXT)["messages"])
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["message_count"], 2)

    def test_html_comment_inside_message_still_blocks(self):
        text = UPDATE_TEXT.replace("First message body.", "First <!-- trim me --> body.")
        report = bu.validate_draft(review.parse_draft(text)["messages"])
        self.assertFalse(report["ok"])
        self.assertTrue(any("placeholder" in error for error in report["errors"]), report["errors"])

    def test_markerless_body_is_unchanged(self):
        self.assertEqual(review.extract_messages_block("no markers here"), "no markers here")
        # An unpaired marker leaves the text untouched, so a plain draft never breaks.
        self.assertEqual(
            review.extract_messages_block("a\n<!-- messages:start -->\nb"),
            "a\n<!-- messages:start -->\nb",
        )


class UpdateRecordCliTests(unittest.TestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = bu.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_validate_accepts_update_file_directly(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "2026-12-27.md"
            path.write_text(UPDATE_TEXT, encoding="utf-8")
            code, out, err = self.run_cli(["validate", str(path)])
            self.assertEqual(code, 0, err)
            self.assertIn("messages: 2", out)

    def test_validate_run_dir_with_explicit_draft(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "2026-12-27"
            run.mkdir()
            draft = Path(tmp) / "rec.md"
            draft.write_text(UPDATE_TEXT, encoding="utf-8")
            code, out, err = self.run_cli(["validate", str(run), "--draft", str(draft)])
            self.assertEqual(code, 0, err)
            self.assertIn("messages: 2", out)

    def test_render_run_dir_with_update_draft(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "2026-12-27"
            run.mkdir()
            (run / "items.json").write_text("{}", encoding="utf-8")
            draft = Path(tmp) / "2026-12-27.md"
            draft.write_text(UPDATE_TEXT, encoding="utf-8")
            code, out, err = self.run_cli(["render", str(run), "--draft", str(draft)])
            self.assertEqual(code, 0, err)
            self.assertIn("review.html", out)
            html = (run / "review.html").read_text(encoding="utf-8")
            self.assertIn("Message 1 of 2", html)
            self.assertIn("First message body.", html)

    def test_resolve_draft_prefers_draft_md_then_updates_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = root / ".local" / "2026-12-27"
            run.mkdir(parents=True)
            updates = root / "updates"
            updates.mkdir()
            (updates / "2026-12-27.md").write_text("x\n", encoding="utf-8")
            cwd = os.getcwd()
            os.chdir(root)
            try:
                self.assertEqual(
                    bu.resolve_draft_path(run), Path("updates") / "2026-12-27.md"
                )
                (run / "draft.md").write_text("y\n", encoding="utf-8")
                self.assertEqual(bu.resolve_draft_path(run), run / "draft.md")
                direct = updates / "2026-12-27.md"
                self.assertEqual(bu.resolve_draft_path(direct), direct)
            finally:
                os.chdir(cwd)


# --------------------------------------------------------------------------- #
# stage: bot token resolution
# --------------------------------------------------------------------------- #


class BotTokenTests(unittest.TestCase):
    def test_env_token_used_directly(self):
        with mock.patch.dict(os.environ, {bu.BOT_TOKEN_ENV: " tok "}, clear=True):
            self.assertEqual(bu.resolve_bot_token(), "tok")

    def test_command_token_used_when_env_absent(self):
        with mock.patch.dict(
            os.environ, {bu.BOT_TOKEN_CMD_ENV: "printf 'cmd-token'"}, clear=True
        ):
            self.assertEqual(bu.resolve_bot_token(), "cmd-token")

    def test_missing_token_returns_none(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(bu.resolve_bot_token())


if __name__ == "__main__":
    unittest.main(verbosity=2)
