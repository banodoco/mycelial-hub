#!/usr/bin/env python3
"""Focused tests for scripts/bndc_update.py and scripts/review.py.

No live network: every Hivemind-shaped input is a literal fixture, every HTTP
probe is monkey-patched, and the privacy/length/expiry logic is exercised through
pure functions.

Run with::

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from html import unescape as html_unescape
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import bndc_update as bu  # noqa: E402
import review  # noqa: E402


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    """Run ``bndc_update.main`` and capture ``(code, stdout, stderr)``."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = bu.main(argv)
    return code, out.getvalue(), err.getvalue()


class FakeHive:
    """Stand-in for :class:`bu.Hive` with canned rows, filtered PostgREST-style."""

    def __init__(self, messages=None, reaction_log=None, reactions=None, channels=None, members=None):
        self.messages = list(messages or [])
        self.reaction_log = list(reaction_log or [])
        self.reactions = list(reactions or [])
        self.channels = dict(channels or {})
        self.members = list(members or [])
        self.calls: list[tuple[str, dict]] = []

    def try_get(self, resource, params=None, warnings=None, label=""):
        params = params or {}
        self.calls.append((resource, params))
        if resource == "discord_reaction_log":
            return list(self.reaction_log)
        if resource == "discord_reactions":
            return list(self.reactions)
        if resource == "discord_channels":
            return [
                {"channel_id": int(cid), "channel_name": name}
                for cid, name in self.channels.items()
            ]
        if resource == "members":
            wanted = str(params.get("member_id") or "")
            rows = list(self.members)
            if wanted.startswith("eq."):
                rows = [row for row in rows if str(row.get("member_id")) == wanted[3:]]
            return rows
        if resource == "discord_messages":
            return self._messages(params)
        return []

    def _messages(self, params: dict) -> list[dict]:
        rows = list(self.messages)
        for key, value in params.items():
            text = str(value)
            if key == "message_id" and text.startswith("in.("):
                wanted = {part.strip() for part in text[4:-1].split(",") if part.strip()}
                rows = [row for row in rows if str(row.get("message_id")) in wanted]
            elif key == "channel_id" and text.startswith("eq."):
                rows = [row for row in rows if str(row.get("channel_id")) == text[3:]]
            elif key == "author_id" and text.startswith("eq."):
                rows = [row for row in rows if str(row.get("author_id")) == text[3:]]
        if "desc" in str(params.get("order") or ""):
            rows.sort(key=lambda row: (str(row.get("created_at")), row.get("message_id")), reverse=True)
        cursor = re.search(
            r"created_at\.lt\.(\S+?),and\(created_at\.eq\.[^,]+,message_id\.lt\.(\d+)\)",
            str(params.get("or") or ""),
        )
        if cursor:
            cutoff, mid = cursor.group(1), int(cursor.group(2))
            rows = [
                row for row in rows
                if (str(row.get("created_at")), -int(row.get("message_id"))) < (cutoff, -mid)
            ]
        limit = params.get("limit")
        if isinstance(limit, int) and limit >= 0:
            rows = rows[:limit]
        return rows

    def calls_for(self, resource: str) -> list[dict]:
        return [params for name, params in self.calls if name == resource]


def message(message_id, channel_id=900, author_id=901, content="hello", created_at=None,
            reactions=5, attachments=None):
    """A ``discord_messages`` row with the columns the toolkit selects."""
    return {
        "message_id": message_id,
        "channel_id": channel_id,
        "author_id": author_id,
        "content": content,
        "created_at": created_at or "2026-12-18T12:00:00+00:00",
        "reaction_count": reactions,
        "attachments": attachments or [],
        "is_deleted": False,
        "message_type": 0,
    }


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
                "match_type": "exact",
                "row": {
                    "member_id": 900000000000000100,
                    "username": "vkamv",
                    "global_name": "VK (5080 128gb)",
                    "server_nick": "VK (5080 128gb)",
                    "include_in_updates": True,
                    "allow_content_sharing": True,
                },
                "candidates": [],
            },
        )
        self.assertEqual(allowed["status"], "allowed")
        self.assertEqual(allowed["match_type"], "exact")
        self.assertEqual(allowed["short_name"], "VK")
        self.assertEqual(allowed["display_name"], "VK (5080 128gb)")
        self.assertEqual(allowed["mention"], "<@900000000000000100>")

        missing = bu.member_result("nobody", {"match_type": "none", "row": None, "candidates": []})
        self.assertEqual(missing["status"], "unverified")
        self.assertIsNone(missing["mention"])
        self.assertIsNone(missing["member_id"])

        no_mention = bu.member_result(
            "x",
            {
                "match_type": "exact",
                "row": {"member_id": 7, "username": "quiet", "include_in_updates": False,
                        "allow_content_sharing": True},
                "candidates": [],
            },
        )
        self.assertEqual(no_mention["status"], "no_mention")
        self.assertEqual(no_mention["mention"], "A community member")

    def test_ambiguous_result_never_looks_allowed(self):
        resolution = bu.match_members(
            "kent", [{"member_id": 5, "username": "kenta_777", "include_in_updates": True,
                      "allow_content_sharing": True}]
        )
        result = bu.member_result("kent", resolution)
        self.assertEqual(resolution["match_type"], "partial")
        self.assertEqual(result["status"], "ambiguous")
        self.assertIsNone(result["mention"])
        self.assertIsNone(result["member_id"])
        self.assertEqual([c["username"] for c in result["candidates"]], ["kenta_777"])


class MatchMemberTests(unittest.TestCase):
    ROWS = [
        {"member_id": 111, "username": "alpha", "global_name": "Alpha One", "server_nick": None},
        {"member_id": 222, "username": "beta", "global_name": "Beta (5090)", "server_nick": "Beta (5090)"},
        {"member_id": 333, "username": "kenta_777", "global_name": "Kenta", "server_nick": "kent"},
    ]

    def test_exact_matches_resolve_directly(self):
        self.assertEqual(bu.match_members("222", self.ROWS)["row"]["username"], "beta")
        self.assertEqual(bu.match_members("Alpha One", self.ROWS)["row"]["member_id"], 111)
        self.assertEqual(bu.match_members("beta", self.ROWS)["row"]["member_id"], 222)
        self.assertEqual(bu.match_members("BETA", self.ROWS)["row"]["member_id"], 222)
        # A digits-only query that is not a member id falls through to display names.
        self.assertEqual(bu.match_members("5090", self.ROWS)["match_type"], "partial")
        # Short-name equality is exact: "Beta" matches server_nick "Beta (5090)".
        self.assertEqual(bu.match_members("Beta", self.ROWS)["row"]["member_id"], 222)
        # ...and a digits-only display name fragment still matches by nickname.
        self.assertEqual(bu.match_members("Kenta", self.ROWS)["row"]["member_id"], 333)

    def test_partial_matches_are_reported_ambiguous(self):
        resolution = bu.match_members("alph", self.ROWS)
        self.assertEqual(resolution["match_type"], "partial")
        self.assertIsNone(resolution["row"])
        self.assertEqual([c["member_id"] for c in resolution["candidates"]], [111])

        both = bu.match_members("be", self.ROWS)
        self.assertEqual(both["match_type"], "partial")
        self.assertEqual(sorted(c["member_id"] for c in both["candidates"]), [222])

    def test_no_match(self):
        self.assertEqual(bu.match_members("999", self.ROWS)["match_type"], "none")
        self.assertEqual(bu.match_members("", self.ROWS)["match_type"], "none")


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
        for message_text in parsed["messages"]:
            self.assertNotIn("\n---\n", message_text)
            self.assertFalse(message_text.startswith("---"))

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
        tokens = (
            "[PICK: 12]", "[UPLOAD LOCAL VIDEO: /tmp/x.mp4]", "[MEDIA 34]",
            "[media: 34]", "[Media: clip.mp4]", "<!-- trim me -->",
        )
        for token in tokens:
            with self.subTest(token=token):
                report = bu.validate_draft([f"hello {token} world"])
                self.assertFalse(report["ok"])
                self.assertTrue(any("placeholder" in error for error in report["errors"]))

    def test_malformed_mentions_block(self):
        for token in ("<@CREATOR_A>", "<@WAS>", "<@>", "hi <@_nope"):
            with self.subTest(token=token):
                report = bu.validate_draft([f"thanks {token} for this"])
                self.assertFalse(report["ok"])
                self.assertTrue(
                    any("malformed mention" in error for error in report["errors"]),
                    report["errors"],
                )

    def test_real_mentions_are_allowed(self):
        report = bu.validate_draft(["thanks <@123> and <@!456> for this"])
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(sorted(report["pings"]), ["123", "456"])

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
# expiry decoding, banners and URL probing
# --------------------------------------------------------------------------- #


def ex_for(moment: datetime) -> str:
    """The Discord ``ex=`` hex stamp for ``moment`` (second precision)."""
    return format(int(moment.timestamp()), "x")


def expiry_stamp(moment: datetime) -> str:
    """Exactly how ``ex=`` renders back, so assertions are timezone-proof."""
    return datetime.fromtimestamp(int(moment.timestamp()), tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M UTC"
    )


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

    def test_direct_media_url_covers_non_media_attachments(self):
        self.assertTrue(review.is_direct_media_url("https://cdn.discordapp.com/attachments/1/2/pack.zip?ex=1"))
        self.assertTrue(review.is_direct_media_url("https://cdn.discordapp.com/a/b.mp4"))
        self.assertFalse(review.is_direct_media_url("https://github.com/x/y"))

    def test_earliest_expiry_and_banner_urgency(self):
        soon = datetime.now(timezone.utc) + timedelta(hours=1)
        late = soon + timedelta(days=5)
        messages = [
            f"a https://cdn.discordapp.com/a/b.mp4?ex={ex_for(late)}&is=1",
            f"b https://cdn.discordapp.com/a/c.mp4?ex={ex_for(soon)}&is=1",
        ]
        self.assertEqual(
            review.earliest_media_expiry(messages).strftime("%Y-%m-%d %H:%M UTC"),
            expiry_stamp(soon),
        )
        banner = review.expiry_banner(messages)
        self.assertIn("Post before " + expiry_stamp(soon), banner)
        self.assertIn('class="banner warn"', banner)
        self.assertIn("expires in", banner)

    def test_banner_expired_and_absent(self):
        past = datetime.now(timezone.utc) - timedelta(minutes=5)
        expired = review.expiry_banner([f"https://cdn.discordapp.com/a/b.mp4?ex={ex_for(past)}"])
        self.assertIn('class="banner expired"', expired)
        self.assertIn("Post before ", expired)
        self.assertEqual(review.expiry_banner(["no media here"]), "")
        self.assertIsNone(review.earliest_media_expiry([]))


class UrlCheckTests(unittest.TestCase):
    FUTURE = "https://cdn.discordapp.com/attachments/1/2/x.mp4?ex=ffffffff&is=1&hm=a"
    LIVE = "https://github.com/Kentskooking/ComfyUI-MiniMaxH3-Experiment"

    def test_dead_media_url_blocks_even_with_future_expiry(self):
        errors, warnings = bu.url_checks([f"clip {self.FUTURE}"], probe=lambda url: "HTTP 404")
        self.assertEqual(warnings, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("HTTP 404", errors[0])
        self.assertIn(self.FUTURE, errors[0])

    def test_network_error_on_media_blocks(self):
        errors, _ = bu.url_checks([self.FUTURE], probe=lambda url: "error: timed out")
        self.assertEqual(len(errors), 1)

    def test_expired_expiry_blocks_without_probing(self):
        def explode(url):  # pragma: no cover - must never run
            raise AssertionError("expired URLs must not be probed")

        errors, warnings = bu.url_checks(
            ["https://cdn.discordapp.com/a/b.mp4?ex=00000001"], probe=explode
        )
        self.assertEqual(warnings, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("expired", errors[0])

    def test_expiring_soon_is_a_warning(self):
        soon = datetime.now(timezone.utc) + timedelta(minutes=45)
        messages = [f"https://cdn.discordapp.com/a/b.mp4?ex={ex_for(soon)}"]
        errors, warnings = bu.url_checks(messages, probe=lambda url: "206")
        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("< 2h away", warnings[0])

    def test_external_links_resolve_or_warn(self):
        errors, warnings = bu.url_checks([self.LIVE], probe=lambda url: "200")
        self.assertEqual((errors, warnings), ([], []))

        errors, warnings = bu.url_checks([self.LIVE], probe=lambda url: "HTTP 404")
        self.assertEqual(len(errors), 1)

        errors, warnings = bu.url_checks([self.LIVE], probe=lambda url: "HTTP 403")
        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 1)

    def test_media_without_expiry_warns(self):
        errors, warnings = bu.url_checks(
            ["https://cdn.discordapp.com/attachments/1/2/x.png"], probe=lambda url: "200"
        )
        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("no ex= expiry", warnings[0])

    def test_probe_kind_classification(self):
        self.assertEqual(bu.probe_kind("200"), "ok")
        self.assertEqual(bu.probe_kind("206"), "ok")
        self.assertEqual(bu.probe_kind("HTTP 404"), "dead")
        self.assertEqual(bu.probe_kind("HTTP 410"), "dead")
        self.assertEqual(bu.probe_kind("HTTP 500"), "error")
        self.assertEqual(bu.probe_kind("error: dns"), "error")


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
# shortlist + noisy channels
# --------------------------------------------------------------------------- #


class ShortlistTests(unittest.TestCase):
    def test_noisy_channels_detected(self):
        for name in ("introductions", "#nsfw", "nsfw-art", "introductions-2"):
            self.assertTrue(bu.is_noisy_channel(name), name)
        for name in ("general", "live_updates", "top_gens", None):
            self.assertFalse(bu.is_noisy_channel(name), name)

    def test_shortlist_ranks_pom_reactions_first(self):
        items = [
            {"id": "1", "sources": ["daily_summaries"], "reaction_count": 99,
             "created_at": "2026-12-18T01:00:00+00:00"},
            {"id": "2", "sources": ["highlights"], "reaction_count": 40,
             "created_at": "2026-12-18T02:00:00+00:00"},
            {"id": "3", "sources": ["pom_reacted"], "reaction_count": 1,
             "created_at": "2026-12-18T03:00:00+00:00"},
        ]
        chosen = bu.build_shortlist(items)
        self.assertEqual([item["id"] for item in chosen], ["3", "2", "1"])
        self.assertTrue(all(item["shortlist"] for item in chosen))
        self.assertEqual(chosen[0]["shortlist_reason"], "Pom reacted")
        self.assertIn("40 reactions", chosen[1]["shortlist_reason"])

    def test_shortlist_is_capped_and_tags_every_item(self):
        items = [
            {"id": str(index), "sources": ["highlights"], "reaction_count": index,
             "created_at": "2026-12-18T03:00:00+00:00"}
            for index in range(50)
        ]
        chosen = bu.build_shortlist(items)
        self.assertEqual(len(chosen), bu.SHORTLIST_MAX)
        self.assertEqual(sum(1 for item in items if item["shortlist"]), bu.SHORTLIST_MAX)
        self.assertFalse(any("shortlist_reason" in item for item in items if not item["shortlist"]))

    def test_reason_for_plain_activity(self):
        self.assertIn("reactions", bu.shortlist_reason({"sources": [], "reaction_count": 3}))


# --------------------------------------------------------------------------- #
# review.py rendering
# --------------------------------------------------------------------------- #

ITEM_A = {
    "id": "900000000000000001",
    "message_id": 900000000000000001,
    "channel_id": 900000000000000010,
    "channel_name": "minimax_h3_gens",
    "author_id": 900000000000000100,
    "author_name": "WAS",
    "short_name": "WAS",
    "created_at": "2026-12-09T23:57:39+00:00",
    "content": "A **great** clip\nhttps://cdn.discordapp.com/attachments/1/2/clip.mp4?ex=6b267b11&is=6b252991&hm=x",
    "permalink": "https://discord.com/channels/1076117621407223829/900000000000000010/900000000000000001",
    "reaction_count": 13,
    "shortlist": True,
    "shortlist_reason": "Pom reacted",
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
    "shortlist": False,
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
            "counts": {"items": 2, "shortlist": 1},
            "mentions": {"900000000000000100": "WAS"},
            "warnings": [],
            "items": [ITEM_A, ITEM_B],
        }
    )


def review_markup(page: str) -> str:
    """The review page without its inline ``<script>``.

    Card markup is what the render tests assert on: the script block is code, and
    its JS mirror of the renderer legitimately mentions the same tag names.
    """
    return re.sub(r"<script>.*?</script>", "", page, flags=re.S)


class ReviewRenderTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.run_dir = self.root / ".local" / "2026-12-18"
        self.run_dir.mkdir(parents=True)
        self.record = self.root / "updates" / "2026-12-18.md"

    def tearDown(self):
        self._tmp.cleanup()

    def html_for(self, draft: str | None = None, items: dict | None = None,
                 draft_name: str | None = None) -> str:
        if draft is not None:
            record = self.root / "updates" / (draft_name or "2026-12-18.md")
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text(draft, encoding="utf-8")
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
        self.assertIn("WAS", html)
        self.assertIn("<video controls", html)
        self.assertIn('id="channel"', html)
        self.assertIn("visible-count", html)

    def test_draft_record_renders_cards(self):
        draft = (
            "---\ntitle: t\n---\n\nFirst message from <@900000000000000100> here.\n\n---\n\n"
            "Second message\nhttps://cdn.discordapp.com/attachments/1/2/clip.mp4?ex=6b267b11&is=1&hm=a\n"
        )
        html = self.html_for(draft=draft, items=sample_items())
        self.assertIn("Draft message cards", html)
        self.assertIn("Shortlist &amp; candidates", html)
        self.assertIn("Message 1 of 2", html)
        self.assertIn("Message 2 of 2", html)
        self.assertIn("Copy message 1", html)
        self.assertIn("Copy edited messages", html)
        self.assertIn("<video controls", html)
        self.assertEqual(html.count('class="btn copy"'), 2)
        self.assertIn('data-pick="900000000000000001"', html)
        self.assertIn('data-note="900000000000000001"', html)
        self.assertIn("bndc-review:", html)

    def test_mentions_resolve_to_short_names(self):
        draft = "thanks <@900000000000000100> for the guide\n"
        html = self.html_for(draft=draft, items=sample_items())
        prose = re.search(r'<div class="prose" id="prose-1">(.*?)</div>', html, re.S).group(1)
        self.assertIn(">@WAS</span>", prose)
        self.assertNotIn("&lt;@900000000000000100&gt;", prose)
        # The raw token survives verbatim in the editor, ready to re-post.
        editor = re.search(r'<textarea class="msg-editor"[^>]*>(.*?)</textarea>', html, re.S)
        self.assertEqual(
            html_unescape(editor.group(1)), "thanks <@900000000000000100> for the guide"
        )

    def test_unknown_mention_falls_back_to_raw_id(self):
        html = self.html_for(draft="thanks <@424242> for the guide\n")
        self.assertIn("&lt;@424242&gt;", html)

    def test_link_forms_render(self):
        draft = (
            "[Guide](<https://huggingface.co/x/y.md>) · [Model](https://huggingface.co/x/m)\n"
            "auto <https://github.com/kent/repo> and bare https://example.com/a).\n"
        )
        html = self.html_for(draft=draft)
        self.assertIn('<a href="https://huggingface.co/x/y.md" target="_blank" rel="noopener">Guide</a>', html)
        self.assertIn('<a href="https://huggingface.co/x/m" target="_blank" rel="noopener">Model</a>', html)
        self.assertIn('<a href="https://github.com/kent/repo" target="_blank" rel="noopener">github.com/kent/repo</a>', html)
        self.assertIn('<a href="https://example.com/a" target="_blank" rel="noopener">example.com/a</a>)', html)

    def test_post_before_banner_uses_earliest_expiry(self):
        soon = datetime.now(timezone.utc) + timedelta(hours=1)
        later = soon + timedelta(days=3)
        draft = (
            f"one https://cdn.discordapp.com/a/b.mp4?ex={ex_for(later)}&is=1\n\n---\n\n"
            f"two https://cdn.discordapp.com/a/c.mp4?ex={ex_for(soon)}&is=1\n"
        )
        html = self.html_for(draft=draft)
        self.assertIn(f"<b>Post before {expiry_stamp(soon)}</b>", html)
        self.assertIn('class="banner warn"', html)

    def test_no_banner_without_media_expiry(self):
        html = self.html_for(draft="just prose, no media\n")
        self.assertNotIn('class="banner', html)

    def test_shortlist_pill_is_active_by_default(self):
        html = self.html_for(items=sample_items())
        self.assertIn('data-filter="shortlist" aria-pressed="true"', html)
        self.assertIn('data-filter="all" aria-pressed="false"', html)
        self.assertIn('data-shortlist="1"', html)
        self.assertIn('data-shortlist="0"', html)
        self.assertIn("★ Pom reacted", html)

    def test_empty_shortlist_falls_back_to_all(self):
        items = sample_items()
        for item in items["items"]:
            item["shortlist"] = False
        html = self.html_for(items=items)
        self.assertIn('data-filter="all" aria-pressed="true"', html)
        self.assertIn('data-filter="shortlist" aria-pressed="false"', html)

    def test_picked_counter_id_is_unique(self):
        draft = "hello\n"
        html = self.html_for(draft=draft, items=sample_items())
        self.assertEqual(html.count('id="picked-count"'), 1)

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
        html = review_markup(self.html_for(draft=draft))
        self.assertEqual(html.count("<video controls"), 1)
        self.assertNotIn("&amp;amp;", html)

    def test_attachment_media_rendered_out_of_band(self):
        items = sample_items()
        items["items"][0]["content"] = "no link in this text"
        items["items"][0]["media"] = [
            {"url": "https://cdn.discordapp.com/attachments/1/2/extra.mp4?ex=6b267b11", "kind": "video"}
        ]
        html = review_markup(self.html_for(items=items))
        self.assertEqual(html.count("<video controls"), 1)
        self.assertIn("extra.mp4", html)
        self.assertIn('preload="none"', html)

    def test_draft_video_shows_first_frame_eagerly(self):
        raw = "https://cdn.discordapp.com/attachments/1/2/clip.mp4?ex=6b267b11&is=1&hm=a"
        still = "https://cdn.discordapp.com/attachments/1/2/pic.png"
        draft = f"look at this\n{raw}\n\n---\n\n{still}\n"
        page = self.html_for(draft=draft, items=sample_items())
        html = review_markup(page)
        self.assertIn(
            '<video controls playsinline preload="metadata" '
            f'src="https://cdn.discordapp.com/attachments/1/2/clip.mp4?ex=6b267b11&amp;is=1&amp;hm=a#t=0.001">'
            "</video>",
            html,
        )
        # Frame one only: the fragment lands on the draft player, never on the feed
        # card beside it (which waits behind the observer).
        self.assertEqual(html.count("#t=0.001"), 1)
        self.assertEqual(html.count('preload="metadata"'), 1)
        self.assertEqual(html.count('data-lazy-preview="1"'), 1)
        # The caption link ("Open media") and the raw editor text — what Copy ships —
        # keep the original URL, fragment-free.
        self.assertIn(
            '<figcaption><a href="https://cdn.discordapp.com/attachments/1/2/clip.mp4'
            '?ex=6b267b11&amp;is=1&amp;hm=a" target="_blank" rel="noopener">clip.mp4</a>',
            html,
        )
        # A draft-card image shows straight away too; feed images still lazy-load.
        self.assertIn(f'<img src="{still}" alt="">', html)
        self.assertNotIn(f'<img loading="lazy" src="{still}"', html)
        editors = re.findall(r'<textarea class="msg-editor"[^>]*>(.*?)</textarea>', page, re.S)
        self.assertEqual([html_unescape(e) for e in editors], [f"look at this\n{raw}", still])
        self.assertNotIn("#t=0.001", html_unescape(editors[0]))

    def test_shortlist_videos_stay_lazy_until_scrolled_into_view(self):
        items = sample_items()
        items["items"] = [
            {
                "message_id": 900000000000100000 + index,
                "channel_name": "minimax_h3_gens",
                "short_name": "WAS",
                "content": f"clip {index}\nhttps://cdn.discordapp.com/attachments/1/2/c{index}.mp4?ex=6b267b11",
                "media": [
                    {
                        "url": f"https://cdn.discordapp.com/attachments/1/2/c{index}.mp4?ex=6b267b11",
                        "kind": "video",
                    }
                ],
                "shortlist": True,
                "shortlist_reason": "Pom reacted",
                "sources": ["pom_reacted"],
                "privacy": {"status": "allowed"},
            }
            for index in range(800)
        ]
        html = review_markup(self.html_for(items=items))
        self.assertEqual(html.count("<video controls"), 800)
        # Nothing is eager on load: no metadata preload, no fragment, every player
        # waits behind the observer hook.
        self.assertEqual(html.count('data-lazy-preview="1"'), 800)
        self.assertEqual(html.count('preload="none"'), 800)
        self.assertNotIn("preload=\"metadata\"", html)
        self.assertNotIn("#t=0.001", html)
        self.assertIn('class="card item"', html)
        # Feed images keep their own lazy hint instead of loading on sight.
        items["items"][0]["media"].append(
            {"url": "https://cdn.discordapp.com/attachments/1/2/pic.png", "kind": "image"}
        )
        self.assertIn(
            '<img loading="lazy" src="https://cdn.discordapp.com/attachments/1/2/pic.png" alt="">',
            review_markup(self.html_for(items=items)),
        )

    def test_rendered_page_inline_script_passes_node_check(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        rendered = (
            Path(__file__).resolve().parents[1] / ".local" / "2026-12-27" / "review.html"
        )
        if not rendered.is_file():
            self.skipTest(f"{rendered} is not rendered yet")
        page = rendered.read_text(encoding="utf-8")
        script = re.search(r"<script>\n(.*?)\n</script>", page, re.S).group(1)
        with tempfile.TemporaryDirectory() as tmp:
            script_file = Path(tmp) / "review.js"
            script_file.write_text(script, encoding="utf-8")
            result = subprocess.run(
                [node, "--check", str(script_file)], capture_output=True, text=True, check=False
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("IntersectionObserver", script)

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

    def test_local_draft_md_is_not_a_draft_source(self):
        (self.run_dir / "draft.md").write_text("stale local draft\n", encoding="utf-8")
        self.html_for(items=sample_items())
        html = (self.run_dir / "review.html").read_text(encoding="utf-8")
        self.assertNotIn("Draft message cards", html)
        self.assertNotIn("stale local draft", html)

    # -- inline draft editing ---------------------------------------------- #

    def test_draft_cards_expose_inline_editors(self):
        draft = (
            "First message from <@900000000000000100> here.\n\n---\n\n"
            "Second message\n"
        )
        html = self.html_for(draft=draft, items=sample_items())
        self.assertEqual(html.count('class="msg-editor"'), 2)
        self.assertIn('data-msg-index="1"', html)
        self.assertIn('data-msg-index="2"', html)
        self.assertIn('data-edit="1"', html)
        self.assertIn(">Edit</button>", html)
        self.assertIn('data-reset-msg="2"', html)
        self.assertIn('id="count-1"', html)
        self.assertIn('id="edited-1"', html)
        self.assertIn('id="prose-1"', html)
        self.assertIn("Copy edited messages", html)
        self.assertIn("Reset edits", html)
        self.assertIn("Download 2026-12-18.md", html)
        self.assertIn('data-filename="2026-12-18.md"', html)
        # The editor carries the mention map, so a live edit keeps resolving ids.
        self.assertIn('const MENTIONS = {"900000000000000100": "WAS"', html)

    def test_editor_holds_the_exact_raw_message(self):
        draft = (
            "thanks <@900000000000000100> for <b>x</b> & \"quotes\"\n\n---\n\nplain tail\n"
        )
        html = self.html_for(draft=draft, items=sample_items())
        bodies = re.findall(
            r'<textarea class="msg-editor"[^>]*>(.*?)</textarea>', html, re.S
        )
        self.assertEqual(
            [html_unescape(body) for body in bodies],
            ["thanks <@900000000000000100> for <b>x</b> & \"quotes\"", "plain tail"],
        )
        self.assertIn("&lt;@900000000000000100&gt;", html)
        self.assertNotIn("<b>x</b>", html)

    def test_copy_steps_use_the_current_raw_editor_value(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        page = self.html_for(draft="Original")
        self.assertIn('id="copies-1"', review_markup(page))
        script = re.search(r"<script>\n(.*?)\n</script>", page, re.S).group(1)
        # Drive the actual button listeners, including a change and a reset.
        harness = r"""
const assert = require("node:assert/strict");
let buttons, copied;
globalThis.document = {
  addEventListener() {},
  getElementById() { return {replaceChildren(...args) { buttons = args; }}; },
  createElement() { return {dataset: {}, addEventListener(type, cb) { this.click = cb; }}; }
};
"""
        checks = r"""
copyText = text => { copied = text; };
const plain = "Hi <@123> & **you**\n\n[guide](<https://example.com/a.mp4>)\n" +
  "See https://example.com/more for details\n<https://example.com/no-embed>";
const clip = "https://cdn.discordapp.com/attachments/1/2/f.mp4?ex=example&is=x&hm=y&";
const post = "https://vxtwitter.com/example/status/123456?s=20";
function check(value, labels, expected) {
  syncCopyButtons(1, value);
  assert.deepEqual(buttons.map(b => b.textContent), labels);
  assert.deepEqual(buttons.map(b => { b.click(); return copied; }), expected);
}
check(plain, ["Copy message 1"], [plain]);
check(plain + "\r\n\r\n  " + clip + "  ", ["Copy text", "Copy URL"], [plain, clip]);
check("edit\n" + post, ["Copy text", "Copy URL"], ["edit", post]);
check(clip + "\n\nmiddle\n" + post + "\ntail",
  ["Copy URL", "Copy text", "Copy URL", "Copy text"], [clip, "middle", post, "tail"]);
check(post, ["Copy message 1"], [post]);
check(msgOriginal(1), ["Copy message 1"], ["Original"]);
assert.equal(VX_POST_RE.exec(post)[2], "123456");
assert(!VX_POST_RE.test("https://example.com/vxtwitter.com/example/status/123456"));
"""
        result = subprocess.run(
            [node], input=harness + script + checks, capture_output=True, text=True, check=False
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_embedded_json_cannot_close_the_script_block(self):
        draft = "nasty </script><script>alert(1)</script> message\n"
        html = self.html_for(draft=draft, items=sample_items())
        self.assertEqual(html.count("</script>"), 1)
        self.assertIn("<\\/script>", html)
        self.assertNotIn("<script>alert(1)</script>", html)

    def test_run_payload_carries_the_record_for_download(self):
        record = (
            "# Banodoco Update — 2026-12-18\n\n**Status:** draft\n\n"
            "<!-- messages:start -->\nhello <@900000000000000100>\n\n---\n\nbye\n"
            "<!-- messages:end -->\n\n## Sources\n\n| Msg |\n"
        )
        html = self.html_for(draft=record, items=sample_items())
        payload = json.loads(
            re.search(r"const RUN = (\{.*\});", html).group(1).replace("<\\/", "</")
        )
        self.assertEqual(payload["draft"]["filename"], "2026-12-18.md")
        self.assertEqual(payload["draft"]["messages"], ["hello <@900000000000000100>", "bye"])
        self.assertTrue(payload["draft"]["prefix"].endswith(review.MESSAGES_START))
        self.assertTrue(payload["draft"]["suffix"].startswith(review.MESSAGES_END))
        self.assertIn("## Sources", payload["draft"]["suffix"])
        self.assertEqual(payload["mentions"]["900000000000000100"], "WAS")
        self.assertFalse(payload["nitro"])
        # Download rebuilds the record byte for byte when nothing was edited.
        rebuilt = (
            payload["draft"]["prefix"]
            + "\n"
            + "\n\n---\n\n".join(payload["draft"]["messages"])
            + "\n"
            + payload["draft"]["suffix"]
        )
        self.assertEqual(rebuilt, record)

    def payload_of(self, html: str) -> dict:
        return json.loads(
            re.search(r"const RUN = (\{.*\});", html).group(1).replace("<\\/", "</")
        )

    def store_probe(self, html: str, seed: dict) -> dict:
        """Run the page's inline script under node and report what ``store`` loaded."""
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        script = re.search(r"<script>\n(.*?)\n</script>", html, re.S).group(1)
        harness = (
            "const SEED = " + json.dumps(seed) + ";\n"
            "globalThis.localStorage = {"
            "getItem: (k) => (k in SEED ? SEED[k] : null), setItem: () => {}};\n"
            "globalThis.document = {\n"
            "  addEventListener() {},\n"
            "  querySelectorAll() { return []; },\n"
            "  getElementById() { return null; },\n"
            "};\n"
            + script
            + "\nconst edit = store.edit(1);\n"
            "console.log(JSON.stringify("
            "{live: store.live, edit: edit === undefined ? null : edit, pick: store.pick(\"1\")}));\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            probe = Path(tmp) / "probe.js"
            probe.write_text(harness, encoding="utf-8")
            result = subprocess.run(
                [node, str(probe)], capture_output=True, text=True, check=False
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.strip().splitlines()[-1])

    def test_draft_hash_separates_messages_and_tracks_content(self):
        digest = review.draft_hash(["one", "two"])
        self.assertRegex(digest, r"^[0-9a-f]{8}$")
        self.assertEqual(digest, review.draft_hash(["one", "two"]))
        self.assertNotEqual(digest, review.draft_hash(["one", "two!"]))
        # The NUL separator stops ["ab", "c"] and ["a", "bc"] colliding.
        self.assertNotEqual(review.draft_hash(["ab", "c"]), review.draft_hash(["a", "bc"]))
        self.assertEqual(review.draft_hash(None), review.draft_hash([]))

    def test_run_payload_carries_the_draft_hash_and_the_live_endpoint(self):
        record = (
            "# Banodoco Update — 2026-12-18\n\n**Status:** draft\n\n"
            "<!-- messages:start -->\nhello\n\n---\n\nbye\n<!-- messages:end -->\n"
        )
        static = self.html_for(draft=record)
        payload = self.payload_of(static)
        self.assertEqual(
            payload["draft"]["hash"], review.draft_hash(payload["draft"]["messages"])
        )
        self.assertIsNone(payload["save_endpoint"])
        self.assertIsNone(payload["save_token"])
        self.assertNotIn('id="save-status"', static)

        edited = record.replace("hello", "hello there")
        self.assertNotEqual(
            self.payload_of(self.html_for(draft=edited))["draft"]["hash"],
            payload["draft"]["hash"],
        )

        live = review.render_review_html(
            self.run_dir, draft_path=self.record, save_endpoint="/api/draft",
            save_token="test-token",
        )
        live_payload = self.payload_of(live)
        self.assertEqual(live_payload["save_endpoint"], "/api/draft")
        self.assertEqual(live_payload["save_token"], "test-token")
        self.assertIn('<span class="save-status" id="save-status" data-state="live">', live)
        self.assertIn("Live · edits save directly to ", live)
        self.assertIn("updates/2026-12-18.md", live)

    def test_offline_edits_rehydrate_only_for_the_matching_draft_hash(self):
        first = self.html_for(
            draft="<!-- messages:start -->\nalpha\n<!-- messages:end -->\n"
        )
        second = self.html_for(
            draft="<!-- messages:start -->\nalpha\n\n---\n\nbeta\n<!-- messages:end -->\n"
        )
        payload = self.payload_of(first)
        run_key = payload["key"]
        self.assertNotEqual(payload["draft"]["hash"], self.payload_of(second)["draft"]["hash"])
        seed = {
            f"bndc-review:{run_key}": json.dumps(
                {"picks": {"1": 1}, "notes": {"1": "keep me"}}
            ),
            f"bndc-review-edits:{run_key}:{payload['draft']['hash']}": json.dumps(
                {"1": "edit for this draft"}
            ),
            f"bndc-review-edits:{run_key}:deadbeef": json.dumps({"1": "edit for an older draft"}),
        }

        same = self.store_probe(first, seed)
        self.assertFalse(same["live"])
        self.assertEqual(same["edit"], "edit for this draft")
        self.assertTrue(same["pick"])

        # A re-rendered record hashes differently, so the older draft's edit is
        # never resurrected — only the run-scoped picks and notes come back.
        stale = self.store_probe(second, seed)
        self.assertIsNone(stale["edit"])
        self.assertTrue(stale["pick"])

    def test_live_mode_ignores_localstorage_edits(self):
        draft = "<!-- messages:start -->\nalpha\n<!-- messages:end -->\n"
        live = review.render_review_html(
            self.run_dir, draft_path=self.html_record(draft), save_endpoint="/api/draft",
            save_token="test-token",
        )
        payload = self.payload_of(live)
        key = f"bndc-review-edits:{payload['key']}:{payload['draft']['hash']}"
        probe = self.store_probe(live, {key: json.dumps({"1": "stale from an older page"})})
        self.assertTrue(probe["live"])
        self.assertIsNone(probe["edit"])

    def html_record(self, text: str) -> Path:
        self.record.parent.mkdir(parents=True, exist_ok=True)
        self.record.write_text(text, encoding="utf-8")
        return self.record

    def test_live_mode_inline_script_passes_node_check(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        live = review.render_review_html(
            self.run_dir,
            draft_path=self.html_record("<!-- messages:start -->\nalpha\n<!-- messages:end -->\n"),
            save_endpoint="/api/draft",
            save_token="test-token",
        )
        script = re.search(r"<script>\n(.*?)\n</script>", live, re.S).group(1)
        with tempfile.TemporaryDirectory() as tmp:
            script_file = Path(tmp) / "review.js"
            script_file.write_text(script, encoding="utf-8")
            result = subprocess.run(
                [node, "--check", str(script_file)], capture_output=True, text=True, check=False
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("saveDraft", script)
        self.assertIn("X-Review-Token", script)

    def test_record_wrappers_are_empty_without_markers(self):
        self.assertEqual(review.record_wrappers("just a plain draft\n"), ("", ""))
        self.assertEqual(review.record_wrappers(review.MESSAGES_END + review.MESSAGES_START), ("", ""))

    def test_char_badge_warn_band_near_the_limit(self):
        self.assertEqual(review.char_badge(1800), ("ok", "1800 / 2000"))
        self.assertEqual(review.char_badge(1900), ("warn", "1900 / 2000"))
        self.assertEqual(review.char_badge(2001), ("nitro", "2001 / 4000"))
        self.assertEqual(review.char_badge(1900, nitro=True), ("ok", "1900 / 2000"))
        self.assertEqual(review.char_badge(4001), ("over", "4001 / 4000+"))

    def test_inline_script_passes_node_check(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        html = self.html_for(
            draft="hello <@900000000000000100> https://example.com/a)\n", items=sample_items()
        )
        script = re.search(r"<script>\n(.*?)\n</script>", html, re.S).group(1)
        with tempfile.TemporaryDirectory() as tmp:
            script_file = Path(tmp) / "review.js"
            script_file.write_text(script, encoding="utf-8")
            result = subprocess.run(
                [node, "--check", str(script_file)], capture_output=True, text=True, check=False
            )
        self.assertEqual(result.returncode, 0, result.stderr)


# --------------------------------------------------------------------------- #
# committed update records + close-last / diff-last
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

    def test_set_status_and_messages_block_round_trip(self):
        updated = bu.set_status(UPDATE_TEXT, "posted")
        self.assertIn("**Status:** posted", updated)
        self.assertNotIn("**Status:** draft", updated)

        replaced = bu.replace_messages_block(UPDATE_TEXT, ["one", "two"])
        self.assertIn("<!-- messages:start -->\none\n\n---\n\ntwo\n<!-- messages:end -->", replaced)
        self.assertIn("## Sources", replaced)

    def test_status_helpers_reject_records_without_status(self):
        with self.assertRaises(ValueError):
            bu.set_status("# nothing here", "posted")
        with self.assertRaises(ValueError):
            bu.replace_messages_block("no markers", ["x"])

    def test_durable_text_swaps_signed_urls_for_permalinks(self):
        signed = "clip https://cdn.discordapp.com/a/b.mp4?ex=6b267b11&is=1&hm=a end"
        durable = bu.durable_message_text(signed, 9001)
        self.assertEqual(
            durable,
            "clip [posted media]("
            f"{bu.permalink(bu.CHANNEL_UPDATES, 9001)}) end",
        )
        self.assertEqual(bu.durable_message_text("plain https://example.com/x", 1),
                         "plain https://example.com/x")

    def test_record_posted_permalinks_is_idempotent(self):
        links = ["https://discord.com/channels/1/2/3"]
        once = bu.record_posted_permalinks(UPDATE_TEXT, links)
        twice = bu.record_posted_permalinks(once, links)
        self.assertEqual(once, twice)
        self.assertIn(bu.POSTED_HEADER, once)
        self.assertEqual(once.count(links[0]), 1)

    def test_candidates_markdown_has_no_dictation_section(self):
        payload = {
            "run_dir": "x",
            "generated_at": "2026-12-27T00:00:00Z",
            "guild_id": 1,
            "curator_id": 2,
            "window": {"since": "2026-12-20T00:00:00Z", "until": "2026-12-27T00:00:00Z"},
            "counts": {"items": 0, "shortlist": 0, "pom_reacted": 0, "live_updates": 0,
                       "daily_summaries": 0, "highlights": 0},
            "warnings": [],
            "items": [],
        }
        text = bu.render_candidates(payload, window=(bu.parse_iso("2026-12-20T00:00:00Z"),
                                                     bu.parse_iso("2026-12-27T00:00:00Z")))
        self.assertNotIn("Dictation", text)
        self.assertNotIn("§D", text)
        self.assertIn("§C Media map", text)
        self.assertIn("Shortlist: 0 items", text)


class CloseLastTests(unittest.TestCase):
    RECORD = UPDATE_TEXT

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.updates = self.root / "updates"
        self.updates.mkdir()
        self.record = self.updates / "2026-12-27.md"
        self.record.write_text(self.RECORD, encoding="utf-8")
        self.posted = [
            message(
                9001,
                channel_id=bu.CHANNEL_UPDATES,
                author_id=bu.CURATOR_ID,
                content=(
                    "Hey @everyone, welcome!\n\nFirst message body, tidied up."
                ),
                created_at="2026-12-27T10:00:00+00:00",
            ),
            message(
                9002,
                channel_id=bu.CHANNEL_UPDATES,
                author_id=bu.CURATOR_ID,
                content=(
                    "Second <@123> message with a link https://example.com/a\n"
                    "https://cdn.discordapp.com/attachments/1/2/clip.mp4?ex=6b267b11&is=1&hm=a"
                ),
                created_at="2026-12-27T10:05:00+00:00",
            ),
        ]

    def tearDown(self):
        self._tmp.cleanup()

    def run_close(self, *extra, hive=None):
        fake = hive if hive is not None else FakeHive(messages=self.posted)
        with mock.patch.object(bu, "hive_from_env", return_value=fake):
            return run_cli(["close-last", "--updates-dir", str(self.updates), *extra])

    def test_archives_posted_chain_and_flips_status(self):
        code, out, err = self.run_close()
        self.assertEqual(code, 0, err)
        self.assertIn("posted chain: 2 message(s)", out)

        text = self.record.read_text(encoding="utf-8")
        self.assertIn("**Status:** posted", text)
        self.assertNotIn("**Status:** draft", text)
        self.assertIn("First message body, tidied up.", text)
        # Signed CDN URLs become durable permalinks; the permalinks get recorded.
        self.assertIn("[posted media](" + bu.permalink(bu.CHANNEL_UPDATES, 9002) + ")", text)
        self.assertNotIn("?ex=6b267b11", text)
        self.assertIn(bu.POSTED_HEADER, text)
        self.assertIn(bu.permalink(bu.CHANNEL_UPDATES, 9001), text)
        self.assertIn("## Sources", text)
        # The word-level diff is what the human reads.
        self.assertIn("--- message 1", out)

    def test_dry_run_writes_nothing(self):
        before = self.record.read_text(encoding="utf-8")
        code, out, err = self.run_close("--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("dry run", out)
        self.assertEqual(self.record.read_text(encoding="utf-8"), before)

    def test_nothing_posted_guides_towards_mark_skipped(self):
        code, _, err = self.run_close(hive=FakeHive())
        self.assertEqual(code, 1)
        self.assertIn("--mark-skipped", err)
        self.assertIn("**Status:** draft", self.record.read_text(encoding="utf-8"))

    def test_mark_skipped_closes_abandoned_draft(self):
        code, out, err = self.run_close("--mark-skipped", hive=FakeHive())
        self.assertEqual(code, 0, err)
        self.assertIn("skipped", out)
        self.assertIn("**Status:** skipped", self.record.read_text(encoding="utf-8"))

    def test_posts_before_the_record_date_are_ignored(self):
        stale = [dict(row, created_at="2026-12-20T10:00:00+00:00") for row in self.posted]
        code, _, err = self.run_close(hive=FakeHive(messages=stale))
        self.assertEqual(code, 1)
        self.assertIn("--mark-skipped", err)

    def test_no_draft_record(self):
        self.record.write_text(self.RECORD.replace("**Status:** draft", "**Status:** posted"),
                               encoding="utf-8")
        code, _, err = self.run_close()
        self.assertEqual(code, 1)
        self.assertIn("no draft record", err)

    def test_find_latest_draft_document_skips_posted_and_readme(self):
        (self.updates / "README.md").write_text("# records\n", encoding="utf-8")
        (self.updates / "2026-12-20.md").write_text(
            self.RECORD.replace("2026-12-27", "2026-12-20").replace("draft", "posted"),
            encoding="utf-8",
        )
        self.assertEqual(bu.find_latest_draft_document(self.updates), self.record)
        self.assertEqual(bu.draft_status(self.RECORD), "draft")
        self.assertIsNone(bu.draft_status("# no status"))
        self.assertIsNone(bu.find_latest_draft_document(self.root / "nope"))


class DiffLastTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.updates = self.root / "updates"
        self.updates.mkdir()
        self.posted = [
            message(9001, channel_id=555, author_id=999, content="Hello there everyone",
                    created_at="2026-12-27T10:00:00+00:00"),
            message(9002, channel_id=555, author_id=999, content="Second message here",
                    created_at="2026-12-27T10:05:00+00:00"),
        ]

    def tearDown(self):
        self._tmp.cleanup()

    def run_diff(self, *extra, hive=None):
        fake = hive if hive is not None else FakeHive(messages=self.posted)
        args = ["diff-last", "--updates-dir", str(self.updates), "--channel-id", "555",
                "--curator-id", "999", *extra]
        with mock.patch.object(bu, "hive_from_env", return_value=fake):
            code, out, err = run_cli(args)
        return code, out, err, fake

    def test_matches_record_by_posted_chain_date(self):
        (self.updates / "2026-12-27.md").write_text(
            "**Date:** 2026-12-27\n**Status:** draft\n\n"
            "<!-- messages:start -->\nHello there folks\n\n---\n\nSecond message here\n"
            "<!-- messages:end -->\n",
            encoding="utf-8",
        )
        (self.updates / "2026-12-31.md").write_text("**Status:** draft\nnewer unrelated draft\n",
                                                    encoding="utf-8")
        code, out, err, fake = self.run_diff()
        self.assertEqual(code, 0, err)
        self.assertIn("2026-12-27.md", out)
        self.assertIn("--- message 1 (draft vs posted)", out)
        self.assertIn("-folks", out)
        self.assertIn("+everyone", out)
        params = fake.calls_for("discord_messages")[0]
        self.assertEqual(params["channel_id"], "eq.555")
        self.assertEqual(params["author_id"], "eq.999")

    def test_shows_posted_chain_when_no_record(self):
        code, out, err, _ = self.run_diff()
        self.assertEqual(code, 0, err)
        self.assertIn("Hello there everyone", out)
        self.assertIn("no draft record", err)

    def test_no_posted_chain(self):
        code, _, err, _ = self.run_diff(hive=FakeHive())
        self.assertEqual(code, 1)
        self.assertIn("No posted messages", err)

    def test_explicit_draft_wins(self):
        draft = self.root / "custom.md"
        draft.write_text("Hello there everyone\n\n---\n\nSecond message here\n", encoding="utf-8")
        code, out, err, _ = self.run_diff("--draft", str(draft))
        self.assertEqual(code, 0, err)
        self.assertIn("No differences", out)

    def test_word_diff_is_readable(self):
        draft = self.root / "d.md"
        draft.write_text("Hello there you all\n", encoding="utf-8")
        code, out, err, _ = self.run_diff("--draft", str(draft))
        self.assertEqual(code, 0, err)
        self.assertIn("--- message 1 (draft vs posted)", out)
        self.assertIn("-you", out)
        self.assertIn("+everyone", out)


# --------------------------------------------------------------------------- #
# draft resolution
# --------------------------------------------------------------------------- #


class ResolveDraftPathTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        # A date with no record in the real repository, so a cwd fallback cannot
        # accidentally satisfy an assertion here.
        self.run = self.root / ".local" / "2027-01-05"
        self.run.mkdir(parents=True)
        self.updates = self.root / "updates"
        self.updates.mkdir()
        self.record = self.updates / "2027-01-05.md"

    def tearDown(self):
        self._tmp.cleanup()

    def test_run_folder_resolves_to_updates_record(self):
        self.record.write_text("**Status:** draft\n", encoding="utf-8")
        self.assertEqual(bu.resolve_draft_path(self.run), self.record)

    def test_local_draft_md_is_never_preferred(self):
        (self.run / "draft.md").write_text("stale\n", encoding="utf-8")
        self.assertIsNone(bu.resolve_draft_path(self.run))
        self.record.write_text("**Status:** draft\n", encoding="utf-8")
        self.assertEqual(bu.resolve_draft_path(self.run), self.record)

    def test_direct_file_and_explicit_draft(self):
        self.record.write_text("**Status:** draft\n", encoding="utf-8")
        self.assertEqual(bu.resolve_draft_path(self.record), self.record)
        other = self.root / "explicit.md"
        other.write_text("x\n", encoding="utf-8")
        self.assertEqual(bu.resolve_draft_path(self.run, draft=other), other)
        self.assertIsNone(bu.resolve_draft_path(self.run, draft=self.root / "missing.md"))

    def test_candidates_include_repo_relative_dir(self):
        candidates = review.draft_candidates(self.run)
        self.assertEqual(candidates[0], self.record)
        self.assertIn(Path("updates") / "2027-01-05.md", candidates)

    def test_validate_run_folder_uses_record(self):
        self.record.write_text(UPDATE_TEXT, encoding="utf-8")
        code, out, err = run_cli(["validate", str(self.run), "--offline"])
        self.assertEqual(code, 0, err)
        self.assertIn(str(self.record), out)
        self.assertIn("messages: 2", out)

    def test_validate_missing_draft(self):
        code, _, err = run_cli(["validate", str(self.run), "--offline"])
        self.assertEqual(code, 2)
        self.assertIn("no draft found", err)
        self.assertIn("updates", err)

    def test_render_subcommand_writes_html(self):
        self.record.write_text("hello\n", encoding="utf-8")
        code, out, err = run_cli(["render", str(self.run)])
        self.assertEqual(code, 0, err)
        self.assertIn("review.html", out)
        self.assertTrue((self.run / "review.html").is_file())


# --------------------------------------------------------------------------- #
# validate: network-gated checks
# --------------------------------------------------------------------------- #


class ValidateCliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.run = self.root / ".local" / "2026-12-18"
        self.run.mkdir(parents=True)
        self.record = self.root / "updates" / "2026-12-18.md"
        self.record.parent.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, text: str) -> None:
        self.record.write_text(text, encoding="utf-8")

    def test_validate_passes_clean_draft(self):
        self.write("---\ntitle: t\n---\n\nHello there, welcome!\n\n---\n\nSecond message.\n")
        code, out, err = run_cli(["validate", str(self.run), "--offline"])
        self.assertEqual(code, 0, err)
        self.assertIn("validate: OK", out)
        self.assertIn("messages: 2", out)
        self.assertIn("offline: privacy and URL checks skipped", out)

    def test_validate_blocks_placeholder(self):
        self.write("Hello\n\n[PICK: something]\n")
        code, _, err = run_cli(["validate", str(self.run), "--offline"])
        self.assertEqual(code, 1)
        self.assertIn("FAILED", err)
        self.assertIn("placeholder", err)

    def test_validate_blocks_malformed_mention_and_lowercase_media(self):
        self.write("thanks <@CREATOR_A> for [media: clip.mp4]\n")
        code, _, err = run_cli(["validate", str(self.run), "--offline"])
        self.assertEqual(code, 1)
        self.assertIn("malformed mention", err)
        self.assertIn("[MEDIA", err)

    def test_validate_nitro_flag(self):
        self.write("x" * 2500 + "\n")
        code, _, _ = run_cli(["validate", str(self.run), "--offline"])
        self.assertEqual(code, 1)
        code, out, err = run_cli(["validate", str(self.run), "--nitro", "--offline"])
        self.assertEqual(code, 0, err)

    def test_online_checks_run_by_default_and_fail_on_dead_media(self):
        self.write(f"clip https://cdn.discordapp.com/a/b.mp4?ex={ex_for(datetime.now(timezone.utc) + timedelta(days=30))}&is=1\n")
        with mock.patch.object(bu, "verify_url", return_value="HTTP 404"):
            code, _, err = run_cli(["validate", str(self.run)])
        self.assertEqual(code, 1)
        self.assertIn("HTTP 404", err)

    def test_online_expired_media_fails(self):
        self.write("clip https://cdn.discordapp.com/a/b.mp4?ex=00000001\n")
        with mock.patch.object(bu, "verify_url", return_value="200"):
            code, _, err = run_cli(["validate", str(self.run)])
        self.assertEqual(code, 1)
        self.assertIn("expired", err)

    def test_offline_skips_the_network_entirely(self):
        self.write("clip https://cdn.discordapp.com/a/b.mp4?ex=00000001 and ping <@123>\n")
        with mock.patch.object(bu, "hive_from_env", side_effect=AssertionError("no network")):
            with mock.patch.object(bu, "verify_url", side_effect=AssertionError("no network")):
                code, out, err = run_cli(["validate", str(self.run), "--offline"])
        self.assertEqual(code, 0, err)
        self.assertIn("offline:", out)

    def test_privacy_check_blocks_unverified_ping(self):
        self.write("thanks <@123> for this\n")
        hive = FakeHive(members=[])
        with mock.patch.object(bu, "hive_from_env", return_value=hive):
            code, _, err = run_cli(["validate", str(self.run)])
        self.assertEqual(code, 1)
        self.assertIn("unverified", err)

    def test_privacy_check_passes_allowed_ping(self):
        self.write("thanks <@123> for this\n")
        hive = FakeHive(members=[{"member_id": 123, "username": "was", "server_nick": "WAS",
                                  "include_in_updates": True, "allow_content_sharing": True}])
        with mock.patch.object(bu, "hive_from_env", return_value=hive):
            code, out, err = run_cli(["validate", str(self.run)])
        self.assertEqual(code, 0, err)
        self.assertIn("validate: OK", out)

    def test_deprecated_flags_are_accepted_no_ops(self):
        self.write("hello <@1>\n")
        with mock.patch.object(bu, "hive_from_env", return_value=FakeHive()):
            code, _, err = run_cli(
                ["validate", str(self.run), "--check-urls", "--check-privacy"]
            )
        self.assertEqual(code, 1)  # <@1> is still an unknown member, not a crash
        self.assertIn("unverified", err)


# --------------------------------------------------------------------------- #
# check-members CLI
# --------------------------------------------------------------------------- #


class CheckMembersCliTests(unittest.TestCase):
    ROWS = [
        {"member_id": 111, "username": "was", "global_name": "WAS", "server_nick": "WAS",
         "include_in_updates": True, "allow_content_sharing": True},
        {"member_id": 222, "username": "kenta_777", "global_name": "Kenta",
         "server_nick": "kenta_777", "include_in_updates": True, "allow_content_sharing": True},
    ]

    def run_checks(self, *queries):
        hive = FakeHive(members=self.ROWS)
        with mock.patch.object(bu, "hive_from_env", return_value=hive):
            return run_cli(["check-members", *queries, "--json"])

    def test_exact_match_resolves_allowed(self):
        code, out, _ = self.run_checks("WAS")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "allowed")
        self.assertEqual(payload["match_type"], "exact")
        self.assertEqual(payload["member_id"], 111)

    def test_ambiguous_partial_never_looks_allowed(self):
        code, out, _ = self.run_checks("kent")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "ambiguous")
        self.assertEqual(payload["match_type"], "partial")
        self.assertIsNone(payload["member_id"])
        self.assertEqual([c["username"] for c in payload["candidates"]], ["kenta_777"])

    def test_unknown_query_is_unverified(self):
        code, out, _ = self.run_checks("nobody")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "unverified")
        self.assertEqual(payload["candidates"], [])

    def test_multiple_queries_return_a_list(self):
        code, out, _ = self.run_checks("WAS", "kent")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual([entry["query"] for entry in payload], ["WAS", "kent"])

    def test_text_output_lists_candidates(self):
        hive = FakeHive(members=self.ROWS)
        with mock.patch.object(bu, "hive_from_env", return_value=hive):
            code, out, _ = run_cli(["check-members", "kent"])
        self.assertEqual(code, 0)
        self.assertIn("kent: ambiguous", out)
        self.assertIn("candidate: 222", out)


# --------------------------------------------------------------------------- #
# collect: window, noisy channels, shortlist
# --------------------------------------------------------------------------- #


class CollectTests(unittest.TestCase):
    ROWS = [
        message(1001, channel_id=10, author_id=901, content="epic H3 clip", reactions=40,
                created_at="2026-12-18T10:00:00+00:00"),
        message(1002, channel_id=11, author_id=902, content="welcome me", reactions=99,
                created_at="2026-12-18T11:00:00+00:00"),
        message(1003, channel_id=12, author_id=903, content="nsfw chatter", reactions=50,
                created_at="2026-12-18T12:00:00+00:00"),
        message(1004, channel_id=13, author_id=904, content="daily summary", reactions=5,
                created_at="2026-12-18T13:00:00+00:00"),
    ]
    CHANNELS = {10: "top_gens", 11: "introductions", 12: "nsfw", 13: "daily_summaries"}

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.run = Path(self._tmp.name) / ".local" / "2026-12-18"

    def tearDown(self):
        self._tmp.cleanup()

    def collect(self, hive, *extra):
        with mock.patch.object(bu, "hive_from_env", return_value=hive):
            code, out, err = run_cli([
                "collect", "--run-dir", str(self.run),
                "--since", "2026-12-18T00:00:00Z", "--until", "2026-12-19T00:00:00Z", *extra,
            ])
        return code, out, err

    def payload(self) -> dict:
        return json.loads((self.run / "items.json").read_text(encoding="utf-8"))

    def test_noisy_channels_excluded_and_shortlist_tagged(self):
        hive = FakeHive(
            messages=self.ROWS,
            reaction_log=[{"message_id": 1001, "user_id": bu.CURATOR_ID, "emoji": "🔥",
                           "action": "add", "created_at": "2026-12-18T10:05:00+00:00"}],
            reactions=[{"message_id": 1001, "user_id": bu.CURATOR_ID, "emoji": "🔥",
                        "removed_at": None}],
            channels=self.CHANNELS,
        )
        code, out, err = self.collect(hive)
        self.assertEqual(code, 0, err)

        payload = self.payload()
        names = {item["channel_name"] for item in payload["items"]}
        self.assertNotIn("introductions", names)
        self.assertNotIn("nsfw", names)
        self.assertIn("top_gens", names)

        shortlisted = [item for item in payload["items"] if item["shortlist"]]
        self.assertEqual([item["message_id"] for item in shortlisted], [1001, 1004])
        self.assertEqual(shortlisted[0]["shortlist_reason"], "Pom reacted")
        self.assertEqual(payload["counts"]["shortlist"], 2)
        self.assertEqual(payload["mentions"]["901"], "user 901")

        html = (self.run / "review.html").read_text(encoding="utf-8")
        self.assertIn('data-filter="shortlist" aria-pressed="true"', html)

    def test_include_noisy_keeps_them(self):
        hive = FakeHive(messages=self.ROWS, channels=self.CHANNELS)
        code, out, err = self.collect(hive, "--include-noisy")
        self.assertEqual(code, 0, err)
        names = {item["channel_name"] for item in self.payload()["items"]}
        self.assertIn("introductions", names)
        self.assertIn("nsfw", names)

    def test_window_defaults_to_last_posted_chain(self):
        hive = FakeHive(
            messages=self.ROWS
            + [message(2001, channel_id=bu.CHANNEL_UPDATES, author_id=bu.CURATOR_ID,
                       content="last update", created_at="2026-12-17T09:30:00+00:00")],
            channels=self.CHANNELS,
        )
        with mock.patch.object(bu, "hive_from_env", return_value=hive):
            code, out, err = run_cli(["collect", "--run-dir", str(self.run), "--until",
                                      "2026-12-19T00:00:00Z"])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.payload()["window"]["since"], "2026-12-17T09:30:00Z")

    def test_window_falls_back_to_seven_days(self):
        hive = FakeHive(messages=self.ROWS, channels=self.CHANNELS)
        with mock.patch.object(bu, "hive_from_env", return_value=hive):
            code, out, err = run_cli(["collect", "--run-dir", str(self.run), "--until",
                                      "2026-12-19T00:00:00Z"])
        self.assertEqual(code, 0, err)
        self.assertIn("defaulting to 7 days", err)
        self.assertEqual(self.payload()["window"]["since"], "2026-12-12T00:00:00Z")

    def test_explicit_days_wins(self):
        hive = FakeHive(messages=self.ROWS, channels=self.CHANNELS)
        with mock.patch.object(bu, "hive_from_env", return_value=hive):
            code, out, err = run_cli(["collect", "--run-dir", str(self.run), "--days", "3",
                                      "--until", "2026-12-19T00:00:00Z"])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.payload()["window"]["since"], "2026-12-16T00:00:00Z")

    def test_run_folder_layout_matches_the_documented_artefacts(self):
        hive = FakeHive(messages=self.ROWS, channels=self.CHANNELS)
        code, out, err = self.collect(hive)
        self.assertEqual(code, 0, err)
        for name in ("items.json", "candidates.md", "review.html"):
            self.assertTrue((self.run / name).is_file(), name)
        for folder in ("transcripts", "media"):
            self.assertTrue((self.run / folder).is_dir(), folder)
        candidates = (self.run / "candidates.md").read_text(encoding="utf-8")
        for section in ("§A Hivemind highlights", "§B Pom reactions", "§C Media map + privacy audit"):
            self.assertIn(section, candidates)

    def test_render_picks_up_the_committed_record(self):
        record = Path(self._tmp.name) / "updates" / "2026-12-18.md"
        record.parent.mkdir(parents=True)
        record.write_text("<!-- messages:start -->\nhello from the record\n<!-- messages:end -->\n",
                          encoding="utf-8")
        hive = FakeHive(messages=self.ROWS, channels=self.CHANNELS)
        code, out, err = self.collect(hive)
        self.assertEqual(code, 0, err)
        self.assertIn(str(record), out)
        self.assertIn("hello from the record",
                      (self.run / "review.html").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- #
# stage / refresh: token plumbing and Discord REST upload
# --------------------------------------------------------------------------- #


class FakeResponse:
    def __init__(self, payload: dict):
        self._payload = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class UploadToStageTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.file = Path(self._tmp.name) / "clip.mp4"
        self.file.write_bytes(b"\x00\x01binary")

    def tearDown(self):
        self._tmp.cleanup()

    def test_multipart_upload_returns_message_metadata(self):
        captured = {}

        def fake_urlopen(request, timeout=None):
            captured["request"] = request
            return FakeResponse({
                "id": "555",
                "channel_id": "1320120559425818655",
                "attachments": [{"url": "https://cdn.discordapp.com/attachments/1/2/clip.mp4?ex=1",
                                 "filename": "clip.mp4"}],
            })

        with mock.patch.object(bu.urllib.request, "urlopen", side_effect=fake_urlopen):
            staged = bu.upload_to_stage(self.file, 1320120559425818655, "caption here", token="tok")

        request = captured["request"]
        self.assertEqual(request.full_url, f"{bu.DISCORD_API}/channels/1320120559425818655/messages")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), "Bot tok")
        self.assertIn("multipart/form-data; boundary=", request.get_header("Content-type"))
        body = request.data
        self.assertIn(b'name="content"', body)
        self.assertIn(b"caption here", body)
        self.assertIn(b'filename="clip.mp4"', body)
        self.assertIn(b"\x00\x01binary", body)

        self.assertEqual(staged["message_id"], "555")
        self.assertEqual(staged["filename"], "clip.mp4")
        self.assertEqual(
            staged["permalink"],
            bu.permalink(1320120559425818655, "555"),
        )
        self.assertIn("cdn.discordapp.com", staged["url"])

    def test_upload_without_token_prints_hint(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            staged = bu.upload_to_stage(self.file, 1, token=None)
        self.assertIsNone(staged)
        self.assertIn(bu.BOT_TOKEN_CMD_ENV, err.getvalue())
        self.assertIn("railway variables --json", err.getvalue())

    def test_upload_reports_http_errors(self):
        def boom(request, timeout=None):
            raise bu.urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, io.BytesIO(b"nope"))

        err = io.StringIO()
        with mock.patch.object(bu.urllib.request, "urlopen", side_effect=boom):
            with contextlib.redirect_stderr(err):
                staged = bu.upload_to_stage(self.file, 1, token="tok")
        self.assertIsNone(staged)
        self.assertIn("403", err.getvalue())

    def _raise_413(self, request, timeout=None):
        raise bu.urllib.error.HTTPError(
            request.full_url, 413, "Payload Too Large", {}, io.BytesIO(b"too big")
        )

    def test_http_413_steps_down_and_retries_until_discord_accepts(self):
        requests = []

        def fake_urlopen(request, timeout=None):
            requests.append(request)
            if len(requests) == 1:
                self._raise_413(request)
            return FakeResponse({
                "id": "777",
                "channel_id": "1320120559425818655",
                "attachments": [{"url": "https://cdn.discordapp.com/attachments/1/2/clip_fit.mp4",
                                 "filename": "clip_fit.mp4"}],
            })

        tiers = []

        def fake_transcode(path, max_mb, warnings):
            tiers.append(max_mb)
            smaller = path.with_name(f"{path.stem}-{max_mb:g}{path.suffix}")
            smaller.write_bytes(b"x" * 1000)
            return smaller

        with mock.patch.object(bu.urllib.request, "urlopen", side_effect=fake_urlopen):
            with mock.patch.object(bu, "transcode_to_fit", side_effect=fake_transcode):
                with contextlib.redirect_stderr(io.StringIO()):
                    staged = bu.stage_file(
                        self.file, 1320120559425818655, "caption", token="tok"
                    )

        self.assertEqual(tiers, [48.0])  # the top tier already fit
        self.assertEqual(len(requests), 2)  # original, then the shrunken retry
        self.assertEqual(staged["filename"], "clip_fit.mp4")
        self.assertEqual(staged["message_id"], "777")
        self.assertEqual(staged["bytes"], 1000)

    def test_http_413_walks_every_tier_before_giving_up(self):
        tiers = []

        def fake_transcode(path, max_mb, warnings):
            tiers.append(max_mb)
            smaller = path.with_name(f"{path.stem}-{max_mb:g}{path.suffix}")
            smaller.write_bytes(b"x" * int(max_mb))
            return smaller

        warnings = []
        with mock.patch.object(bu.urllib.request, "urlopen", side_effect=self._raise_413):
            with mock.patch.object(bu, "transcode_to_fit", side_effect=fake_transcode):
                with contextlib.redirect_stderr(io.StringIO()):
                    staged = bu.stage_file(self.file, 1, token="tok", warnings=warnings)

        self.assertIsNone(staged)
        self.assertEqual(tiers, [48.0, 24.0, 9.5])
        self.assertTrue(any("still too large" in w for w in warnings))

    def test_non_413_http_error_is_not_retried(self):
        def forbidden(request, timeout=None):
            raise bu.urllib.error.HTTPError(
                request.full_url, 403, "Forbidden", {}, io.BytesIO(b"nope")
            )

        with mock.patch.object(bu.urllib.request, "urlopen", side_effect=forbidden):
            with mock.patch.object(bu, "transcode_to_fit") as fit:
                with contextlib.redirect_stderr(io.StringIO()):
                    staged = bu.stage_file(self.file, 1, token="tok")
        self.assertIsNone(staged)
        fit.assert_not_called()

    def test_missing_file_is_a_clean_error(self):
        with self.assertRaises(SystemExit):
            bu.upload_to_stage(Path(self._tmp.name) / "nope.mp4", 1, token="tok")

    def test_cmd_stage_prints_permalink(self):
        self.assertEqual(bu.BOT_TOKEN_ENV, "DISCORD_BOT_TOKEN")
        with mock.patch.object(bu, "resolve_bot_token", return_value="tok"):
            with mock.patch.object(bu, "upload_to_stage",
                                   return_value={"url": "https://cdn/x.mp4", "filename": "clip.mp4",
                                                 "message_id": "555", "channel_id": "1",
                                                 "permalink": "https://discord.com/channels/1/1/555"}):
                code, out, err = run_cli(["stage", str(self.file), "--caption", "hi"])
        self.assertEqual(code, 0, err)
        self.assertIn("https://cdn/x.mp4", out)
        self.assertIn("https://discord.com/channels/1/1/555", out)

    def test_cmd_stage_without_token_exits_two(self):
        with mock.patch.object(bu, "resolve_bot_token", return_value=None):
            code, _, err = run_cli(["stage", str(self.file)])
        self.assertEqual(code, 2)
        self.assertIn(bu.BOT_TOKEN_CMD_ENV, err)


class FetchXStageTests(unittest.TestCase):
    TWEET = {
        "id": "2136696213718090081",
        "vxtwitter_url": "https://vxtwitter.com/Alissonerdx/status/2136696213718090081",
        "author": {"name": "NRDX", "handle": "Alissonerdx"},
        "text": "Motion Transfer v2.0",
        "created_at": "Sat Dec 26 05:30:49 +0000 2026",
        "links": [],
        "media": [{"url": "https://video.twimg.com/a.mp4", "kind": "video"}],
    }
    URL = "https://x.com/Alissonerdx/status/2136696213718090081"
    STAGED = {
        "url": "https://cdn.discordapp.com/attachments/1/2/x.mp4?ex=1",
        "filename": "x.mp4",
        "message_id": "777",
        "channel_id": "1320120559425818655",
        "permalink": "https://discord.com/channels/1076117621407223829/1320120559425818655/777",
    }

    def fetch(self, *extra):
        with mock.patch.object(bu, "fetch_tweet", return_value=dict(self.TWEET)):
            with mock.patch.object(bu, "download_tweet_media",
                                   return_value=[{"url": "https://video.twimg.com/a.mp4",
                                                  "kind": "video", "path": "/tmp/x.mp4",
                                                  "download": "/tmp/x.mp4", "bytes": 10}]):
                with mock.patch.object(bu, "upload_to_stage", return_value=self.STAGED) as upload:
                    code, out, err = run_cli(["fetch-x", self.URL, "--stage", *extra])
        return code, out, err, upload

    def test_token_from_env_reaches_the_upload(self):
        with mock.patch.dict(os.environ, {bu.BOT_TOKEN_ENV: "env-token"}, clear=True):
            code, out, err, upload = self.fetch()
        self.assertEqual(code, 0, err)
        self.assertEqual(upload.call_args.kwargs["token"], "env-token")
        self.assertIn("staged: https://discord.com/channels/1076117621407223829/1320120559425818655/777", out)

    def test_token_from_command_reaches_the_upload(self):
        env = {bu.BOT_TOKEN_CMD_ENV: "printf 'cmd-token'"}
        with mock.patch.dict(os.environ, env, clear=True):
            code, out, err, upload = self.fetch()
        self.assertEqual(code, 0, err)
        self.assertEqual(upload.call_args.kwargs["token"], "cmd-token")

    def test_missing_token_exits_two_with_hint(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch.object(bu, "fetch_tweet", return_value=dict(self.TWEET)):
                code, _, err = run_cli(["fetch-x", self.URL, "--stage"])
        self.assertEqual(code, 2)
        self.assertIn(bu.BOT_TOKEN_ENV, err)

    def test_json_output_includes_staged_metadata(self):
        with mock.patch.dict(os.environ, {bu.BOT_TOKEN_ENV: "tok"}, clear=True):
            code, out, err, _ = self.fetch("--json")
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["staged"]["message_id"], "777")

    def test_default_max_mb_keeps_hd_clips(self):
        args = bu.build_parser().parse_args(
            ["fetch-x", "https://x.com/kentskooking/status/2136374875509895171"]
        )
        self.assertEqual(args.max_mb, 95.0)
        # Still inside the boosted-server ceiling: no needless crush of a 56 MB clip.
        self.assertLess(args.max_mb, 100.0)

    def test_json_output_includes_quality_probe(self):
        probe = {"width": 1024, "height": 1408, "video_bitrate_bps": 10_400_000,
                 "duration": 12.5, "bytes": 17_000_000}
        with mock.patch.dict(os.environ, {bu.BOT_TOKEN_ENV: "tok"}, clear=True):
            with mock.patch.object(bu, "fetch_tweet", return_value=dict(self.TWEET)):
                with mock.patch.object(bu, "download_tweet_media",
                                       return_value=[{"url": "u", "kind": "video",
                                                      "path": "/tmp/x.mp4", "download": "/tmp/x.mp4",
                                                      "bytes": 10}]):
                    with mock.patch.object(bu, "upload_to_stage", return_value=self.STAGED):
                        with mock.patch.object(bu, "probe_video_quality", return_value=probe):
                            code, out, err = run_cli(["fetch-x", self.URL, "--stage", "--json"])
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["quality"]["width"], 1024)
        self.assertEqual(payload["quality_warnings"], [])


class VideoQualityTests(unittest.TestCase):
    def probe(self, payload, returncode=0, which="/usr/bin/ffprobe"):
        completed = subprocess.CompletedProcess([], returncode, json.dumps(payload), "")
        with mock.patch.object(bu.shutil, "which", return_value=which):
            with mock.patch.object(bu.subprocess, "run", return_value=completed):
                return bu.probe_video_quality(Path("/tmp/clip.mp4"))

    def test_probe_reads_dimensions_bitrate_and_size(self):
        probe = self.probe({
            "streams": [{"width": 1024, "height": 1408, "bit_rate": "10400000"}],
            "format": {"duration": "12.5", "size": "17000000", "bit_rate": "10880000"},
        })
        self.assertEqual((probe["width"], probe["height"]), (1024, 1408))
        self.assertEqual(probe["video_bitrate_bps"], 10_400_000)
        self.assertAlmostEqual(probe["duration"], 12.5)
        self.assertEqual(probe["bytes"], 17_000_000)

    def test_probe_falls_back_to_format_bitrate(self):
        probe = self.probe({
            "streams": [{"width": 640, "height": 480}],
            "format": {"duration": "5", "size": "1000", "bit_rate": "900000"},
        })
        self.assertEqual(probe["video_bitrate_bps"], 900_000)

    def test_probe_returns_none_without_ffprobe(self):
        self.assertIsNone(self.probe({"streams": [{"width": 1, "height": 1}]}, which=None))

    def test_probe_returns_none_for_non_video_and_bad_output(self):
        self.assertIsNone(self.probe({"streams": [], "format": {}}))
        self.assertIsNone(self.probe({}, returncode=1))

    def test_quality_warnings_flag_low_res_and_low_bitrate(self):
        low = bu.quality_warnings({"width": 480, "height": 864, "video_bitrate_bps": 900_000})
        self.assertEqual(len(low), 2)
        self.assertTrue(all("HD/upscaled version" in warning for warning in low))

    def test_quality_warnings_clean_for_hd_source(self):
        self.assertEqual(
            bu.quality_warnings({"width": 1024, "height": 1408, "video_bitrate_bps": 10_000_000}),
            [],
        )

    def test_quality_warnings_are_silent_without_a_probe(self):
        self.assertEqual(bu.quality_warnings(None), [])

    def test_quality_summary_formats_megabits_and_mebibytes(self):
        summary = bu.quality_summary(
            {"width": 1024, "height": 1408, "video_bitrate_bps": 10_400_000, "bytes": 17_000_000}
        )
        self.assertEqual(summary, "1024x1408 · 10.40 Mbps · 16.2 MiB")


class FitMediaWarningTests(unittest.TestCase):
    def test_validate_warns_on_transcoded_fit_media(self):
        report = bu.validate_draft(
            ["Look at this https://cdn.discordapp.com/attachments/1/2/clip_fit.mp4"]
        )
        self.assertTrue(report["ok"])
        self.assertTrue(any("_fit." in warning for warning in report["warnings"]))

    def test_validate_is_quiet_without_fit_media(self):
        report = bu.validate_draft(
            ["Look at this https://cdn.discordapp.com/attachments/1/2/clip.mp4"]
        )
        self.assertFalse(any("_fit." in warning for warning in report["warnings"]))


class RefreshTests(unittest.TestCase):
    def test_discord_route_used_with_channel_and_token(self):
        fresh = ["https://cdn.discordapp.com/attachments/1/2/x.mp4?ex=6b267b11"]
        with mock.patch.object(bu, "resolve_bot_token", return_value="tok"):
            with mock.patch.object(bu, "fetch_message_media", return_value=fresh) as fetch:
                with mock.patch.object(bu, "verify_url", return_value="200"):
                    code, out, err = run_cli(["refresh", "9001", "--channel-id", "555", "--json"])
        self.assertEqual(code, 0, err)
        fetch.assert_called_once_with("9001", 555, "tok")
        payload = json.loads(out)
        self.assertEqual(payload["source"], "discord")
        self.assertEqual(payload["urls"][0]["url"], fresh[0])

    def test_hivemind_route_without_channel(self):
        with mock.patch.object(bu, "refresh_via_hivemind",
                               return_value={"9001": ["https://cdn.discordapp.com/a.mp4"]}) as hive:
            with mock.patch.object(bu, "verify_url", return_value="200"):
                code, out, err = run_cli(["refresh", "9001"])
        self.assertEqual(code, 0, err)
        hive.assert_called_once_with(["9001"])
        self.assertIn("source: hivemind", out)


# --------------------------------------------------------------------------- #
# refresh-items: shortlist media renewal
# --------------------------------------------------------------------------- #


def cdn_url(message_id, *, ex, name="clip.mp4", host="cdn.discordapp.com") -> str:
    """A signed Discord CDN attachment URL for ``message_id``."""
    return f"https://{host}/attachments/10/{message_id}/{name}?ex={ex}&is=abc123&hm=deadbeef"


def shortlist_item(message_id=1001, channel_id=10, *, shortlist=True, ex=None) -> dict:
    """A ``collect`` item shaped like ``items.json`` entries."""
    url = cdn_url(message_id, ex=ex or ex_for(datetime.now(timezone.utc) + timedelta(hours=24)))
    return {
        "id": str(message_id),
        "message_id": message_id,
        "channel_id": channel_id,
        "shortlist": shortlist,
        "content": url,
        "media": [{"url": url, "kind": "video"}],
    }


class RefreshShortlistItemsTests(unittest.TestCase):
    def setUp(self):
        self.expired_ex = ex_for(datetime.now(timezone.utc) - timedelta(hours=3))
        self.fresh_ex = ex_for(datetime.now(timezone.utc) + timedelta(hours=24))
        self.expired = cdn_url(1001, ex=self.expired_ex)
        self.fresh = cdn_url(1001, ex=self.fresh_ex)

    def test_discord_api_refreshes_expired_shortlist_media(self):
        item = shortlist_item(ex=self.expired_ex)
        with mock.patch.object(bu, "fetch_message_media", return_value=[self.fresh]) as fetch:
            report = bu.refresh_shortlist_items([item], token="tok")
        fetch.assert_called_once_with("1001", "10", "tok")
        self.assertEqual(report, {"refreshed_messages": 1, "updated_urls": 1,
                                 "skipped_fresh": 0, "errors": []})
        self.assertEqual(item["media"][0]["url"], self.fresh)
        self.assertEqual(item["content"], self.fresh)

    def test_already_fresh_items_are_skipped_without_a_fetch(self):
        item = shortlist_item(ex=self.fresh_ex)
        with mock.patch.object(bu, "fetch_message_media") as fetch:
            report = bu.refresh_shortlist_items([item], token="tok")
        fetch.assert_not_called()
        self.assertEqual(report["skipped_fresh"], 1)
        self.assertEqual(report["refreshed_messages"], 0)
        self.assertEqual(report["updated_urls"], 0)
        self.assertEqual(item["media"][0]["url"], self.fresh)

    def test_url_expiring_within_the_hour_is_refreshed(self):
        soon = ex_for(datetime.now(timezone.utc) + timedelta(minutes=30))
        item = shortlist_item(ex=soon)
        with mock.patch.object(bu, "fetch_message_media", return_value=[self.fresh]) as fetch:
            report = bu.refresh_shortlist_items([item], token="tok")
        fetch.assert_called_once()
        self.assertEqual(report["updated_urls"], 1)

    def test_non_shortlist_items_only_refreshed_with_all_items(self):
        item = shortlist_item(shortlist=False, ex=self.expired_ex)
        with mock.patch.object(bu, "fetch_message_media") as fetch:
            report = bu.refresh_shortlist_items([item], token="tok")
        fetch.assert_not_called()
        self.assertEqual((report["refreshed_messages"], report["skipped_fresh"]), (0, 0))
        with mock.patch.object(bu, "fetch_message_media", return_value=[self.fresh]) as fetch:
            report = bu.refresh_shortlist_items([item], token="tok", all_items=True)
        fetch.assert_called_once()
        self.assertEqual(report["updated_urls"], 1)
        self.assertEqual(item["media"][0]["url"], self.fresh)

    def test_force_refreshes_fresh_urls_too(self):
        item = shortlist_item(ex=self.fresh_ex)
        newer = cdn_url(1001, ex=ex_for(datetime.now(timezone.utc) + timedelta(hours=48)))
        with mock.patch.object(bu, "fetch_message_media", return_value=[newer]) as fetch:
            report = bu.refresh_shortlist_items([item], token="tok", force=True)
        fetch.assert_called_once()
        self.assertEqual(report["updated_urls"], 1)
        self.assertEqual(item["media"][0]["url"], newer)

    def test_http_error_is_reported_not_raised(self):
        item = shortlist_item(ex=self.expired_ex)
        error = urllib.error.HTTPError("u", 404, "Not Found", {}, None)
        with mock.patch.object(bu, "fetch_message_media", side_effect=error):
            report = bu.refresh_shortlist_items([item], token="tok")
        self.assertEqual(report["refreshed_messages"], 0)
        self.assertEqual(report["updated_urls"], 0)
        self.assertEqual(len(report["errors"]), 1)
        self.assertEqual(report["errors"][0]["message_id"], "1001")
        self.assertIn("404", report["errors"][0]["error"])
        self.assertEqual(item["media"][0]["url"], self.expired)

    def test_rate_limited_message_is_retried_after_retry_after(self):
        item = shortlist_item(ex=self.expired_ex)
        limited = urllib.error.HTTPError(
            "u", 429, "Too Many Requests", {}, io.BytesIO(b'{"retry_after": 0.25}')
        )
        attempts = []

        def fetch(message_id, channel_id, token):
            attempts.append(1)
            if len(attempts) == 1:
                raise limited
            return [self.fresh]

        with mock.patch.object(bu, "fetch_message_media", side_effect=fetch), \
                mock.patch.object(bu.time, "sleep") as sleep:
            report = bu.refresh_shortlist_items([item], token="tok")
        sleep.assert_called_once_with(0.25)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["updated_urls"], 1)
        self.assertEqual(item["media"][0]["url"], self.fresh)

    def test_forum_post_404_retries_as_the_thread_channel(self):
        item = shortlist_item(ex=self.expired_ex)  # collected as channel 10, message 1001
        error = urllib.error.HTTPError("u", 404, "Not Found", {}, None)
        calls = []

        def fetch(message_id, channel_id, token):
            calls.append((str(message_id), str(channel_id)))
            if str(channel_id) == "10":
                raise error
            return [self.fresh]

        with mock.patch.object(bu, "fetch_message_media", side_effect=fetch):
            report = bu.refresh_shortlist_items([item], token="tok")
        self.assertEqual(calls, [("1001", "10"), ("1001", "1001")])
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["updated_urls"], 1)
        self.assertEqual(item["media"][0]["url"], self.fresh)

    def test_hivemind_fallback_when_no_token(self):
        item = shortlist_item(ex=self.expired_ex)
        with mock.patch.object(bu, "refresh_via_hivemind",
                               return_value={"1001": [self.fresh]}) as fallback:
            report = bu.refresh_shortlist_items([item])
        fallback.assert_called_once_with(["1001"])
        self.assertEqual(report["updated_urls"], 1)
        self.assertEqual(item["media"][0]["url"], self.fresh)

    def test_missing_hivemind_binary_is_reported_not_raised(self):
        item = shortlist_item(ex=self.expired_ex)
        with mock.patch.object(bu, "refresh_via_hivemind",
                               side_effect=FileNotFoundError("hivemind")):
            report = bu.refresh_shortlist_items([item])
        self.assertEqual(report["updated_urls"], 0)
        self.assertEqual(len(report["errors"]), 1)
        self.assertIn("hivemind unavailable", report["errors"][0]["error"])

    def test_each_unique_message_is_fetched_once(self):
        first = shortlist_item(ex=self.expired_ex)
        second = copy.deepcopy(first)
        with mock.patch.object(bu, "fetch_message_media", return_value=[self.fresh]) as fetch:
            report = bu.refresh_shortlist_items([first, second], token="tok")
        fetch.assert_called_once()
        self.assertEqual(report["refreshed_messages"], 1)
        self.assertEqual(report["updated_urls"], 2)
        self.assertEqual(first["media"][0]["url"], self.fresh)
        self.assertEqual(second["media"][0]["url"], self.fresh)


class CollectRefreshTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.run = Path(self._tmp.name) / ".local" / "2026-12-18"
        self.expired_ex = ex_for(datetime.now(timezone.utc) - timedelta(hours=3))
        self.fresh_ex = ex_for(datetime.now(timezone.utc) + timedelta(hours=24))
        self.expired = cdn_url(1001, ex=self.expired_ex)
        self.fresh = cdn_url(1001, ex=self.fresh_ex)
        self.hive = FakeHive(
            messages=[message(1001, channel_id=10, author_id=901, content=self.expired,
                              reactions=40, created_at="2026-12-18T10:00:00+00:00")],
            channels={10: "top_gens"},
        )

    def tearDown(self):
        self._tmp.cleanup()

    def collect(self, *extra):
        with mock.patch.object(bu, "hive_from_env", return_value=self.hive), \
                mock.patch.object(bu, "resolve_bot_token", return_value="tok"), \
                mock.patch.object(bu, "fetch_message_media", return_value=[self.fresh]) as fetch:
            code, out, err = run_cli([
                "collect", "--run-dir", str(self.run),
                "--since", "2026-12-18T00:00:00Z", "--until", "2026-12-19T00:00:00Z", *extra,
            ])
        return code, out, err, fetch

    def payload(self) -> dict:
        return json.loads((self.run / "items.json").read_text(encoding="utf-8"))

    def test_collect_refreshes_expired_shortlist_media_by_default(self):
        code, out, err, fetch = self.collect()
        self.assertEqual(code, 0, err)
        fetch.assert_called_once_with("1001", "10", "tok")
        self.assertEqual(self.payload()["items"][0]["media"][0]["url"], self.fresh)
        html = html_unescape((self.run / "review.html").read_text(encoding="utf-8"))
        self.assertIn(f"ex={self.fresh_ex}", html)
        self.assertNotIn(f"ex={self.expired_ex}", html)
        self.assertIn("media refresh", out)

    def test_no_refresh_flag_skips_the_media_refresh(self):
        code, out, err, fetch = self.collect("--no-refresh")
        self.assertEqual(code, 0, err)
        fetch.assert_not_called()
        self.assertEqual(self.payload()["items"][0]["media"][0]["url"], self.expired)
        html = html_unescape((self.run / "review.html").read_text(encoding="utf-8"))
        self.assertIn(f"ex={self.expired_ex}", html)
        self.assertNotIn(f"ex={self.fresh_ex}", html)


class RefreshItemsCliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.run = Path(self._tmp.name) / ".local" / "2026-12-18"
        self.run.mkdir(parents=True)
        self.expired_ex = ex_for(datetime.now(timezone.utc) - timedelta(hours=3))
        self.fresh_ex = ex_for(datetime.now(timezone.utc) + timedelta(hours=24))
        self.expired = cdn_url(1001, ex=self.expired_ex)
        self.fresh = cdn_url(1001, ex=self.fresh_ex)

    def tearDown(self):
        self._tmp.cleanup()

    def write_items(self, *items) -> None:
        payload = {"run_dir": str(self.run), "counts": {"items": len(items)}, "items": list(items)}
        (self.run / "items.json").write_text(json.dumps(payload), encoding="utf-8")

    def refresh(self, *extra):
        with mock.patch.object(bu, "resolve_bot_token", return_value="tok"), \
                mock.patch.object(bu, "fetch_message_media", return_value=[self.fresh]) as fetch:
            code, out, err = run_cli(["refresh-items", str(self.run), *extra])
        return code, out, err, fetch

    def payload(self) -> dict:
        return json.loads((self.run / "items.json").read_text(encoding="utf-8"))

    def test_updates_items_json_and_rerenders_review(self):
        self.write_items(shortlist_item(ex=self.expired_ex))
        code, out, err, fetch = self.refresh()
        self.assertEqual(code, 0, err)
        fetch.assert_called_once_with("1001", "10", "tok")
        self.assertEqual(self.payload()["items"][0]["media"][0]["url"], self.fresh)
        html_path = self.run / "review.html"
        self.assertIn(str(html_path), out)
        html = html_unescape(html_path.read_text(encoding="utf-8"))
        self.assertIn(f"ex={self.fresh_ex}", html)
        self.assertNotIn(f"ex={self.expired_ex}", html)

    def test_json_flag_reports_the_refresh(self):
        self.write_items(shortlist_item(ex=self.expired_ex))
        code, out, err, fetch = self.refresh("--json")
        self.assertEqual(code, 0, err)
        report = json.loads(out[out.index("{"):])
        self.assertEqual(report["updated_urls"], 1)
        self.assertEqual(report["refreshed_messages"], 1)

    def test_all_flag_includes_non_shortlist_items(self):
        self.write_items(shortlist_item(shortlist=False, ex=self.expired_ex))
        code, out, err, fetch = self.refresh()
        self.assertEqual(code, 0, err)
        fetch.assert_not_called()
        code, out, err, fetch = self.refresh("--all")
        self.assertEqual(code, 0, err)
        fetch.assert_called_once()
        self.assertEqual(self.payload()["items"][0]["media"][0]["url"], self.fresh)

    def test_sources_flag_includes_the_named_tabs(self):
        item = shortlist_item(shortlist=False, ex=self.expired_ex)
        item["sources"] = ["highlights"]
        self.write_items(item)
        code, out, err, fetch = self.refresh("--sources", "pom_reacted")
        self.assertEqual(code, 0, err)
        fetch.assert_not_called()
        code, out, err, fetch = self.refresh("--sources", "highlights", "pom_reacted")
        self.assertEqual(code, 0, err)
        fetch.assert_called_once()
        self.assertEqual(self.payload()["items"][0]["media"][0]["url"], self.fresh)

    def test_missing_items_json_is_a_clean_error(self):
        with self.assertRaises(SystemExit):
            run_cli(["refresh-items", str(self.run)])


# --------------------------------------------------------------------------- #
# fetch-x: URL parsing and payload normalisation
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
        self.assertTrue(post["has_media"])

    def test_plain_link_only_post_is_not_media(self):
        row = {**CREATOR_ROW, "content": "just https://youtu.be/abc", "attachments": []}
        self.assertFalse(bu.shape_creator_post(row, "c")["has_media"])
        self.assertTrue(bu.row_has_media(CREATOR_ROW))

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
        self.assertEqual(params["order"], "created_at.desc,message_id.desc")
        self.assertEqual(params["limit"], 25)
        self.assertEqual(params["is_deleted"], "is.false")
        self.assertNotIn("or", params)

    def test_params_keyset_cursor(self):
        params = bu.creator_posts_params(
            "42", "2026-12-01T00:00:00+00:00", 100, before=("2026-12-20T10:00:00+00:00", 222)
        )
        self.assertEqual(
            params["or"],
            "(created_at.lt.2026-12-20T10:00:00+00:00,"
            "and(created_at.eq.2026-12-20T10:00:00+00:00,message_id.lt.222))",
        )

    def test_media_only_paginates_before_the_limit(self):
        text_only = [
            message(1000 + index, author_id=42, content=f"words {index}",
                    created_at=f"2026-12-20T09:{index:02d}:00+00:00")
            for index in range(bu.CREATOR_PAGE)
        ]
        media_row = message(4000, author_id=42,
                            content="watch https://cdn.discordapp.com/attachments/1/2/x.mp4?ex=1",
                            created_at="2026-12-19T09:00:00+00:00")
        hive = FakeHive(messages=text_only + [media_row])
        warnings: list[str] = []
        rows = bu.fetch_creator_posts(hive, 42, "2026-12-01T00:00:00+00:00", warnings,
                                     limit=1, media_only=True)
        self.assertEqual([row["message_id"] for row in rows if bu.row_has_media(row)], [4000])
        self.assertEqual(len(hive.calls_for("discord_messages")), 2)
        self.assertIn("or", hive.calls_for("discord_messages")[1])

    def test_since_uses_days_window(self):
        now = bu.parse_iso("2026-12-27T00:00:00Z")
        self.assertEqual(bu.creator_posts_since(14, now=now), "2026-12-13T00:00:00+00:00")
        self.assertEqual(bu.creator_posts_since(0, now=now), "2026-12-27T00:00:00+00:00")

    def test_cli_media_only_lists_media_posts(self):
        hive = FakeHive(
            members=[{"member_id": 42, "username": "was", "server_nick": "WAS",
                      "include_in_updates": True, "allow_content_sharing": True}],
            messages=[CREATOR_ROW,
                      message(333, author_id=42, content="just words",
                              created_at="2026-12-19T10:00:00+00:00")],
            channels={111: "top_gens"},
        )
        with mock.patch.object(bu, "hive_from_env", return_value=hive):
            code, out, err = run_cli(["creator-posts", "WAS", "--media-only", "--json"])
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["posts"][0]["message_id"], 222)

    def test_cli_ambiguous_query_refuses(self):
        hive = FakeHive(members=[
            {"member_id": 42, "username": "kent_one", "server_nick": "kent_one",
             "include_in_updates": True, "allow_content_sharing": True},
            {"member_id": 43, "username": "kent_two", "server_nick": "kent_two",
             "include_in_updates": True, "allow_content_sharing": True},
        ])
        with mock.patch.object(bu, "hive_from_env", return_value=hive):
            code, _, err = run_cli(["creator-posts", "kent"])
        self.assertEqual(code, 1)
        self.assertIn("ambiguous", err)

    def test_cli_unknown_query_refuses(self):
        with mock.patch.object(bu, "hive_from_env", return_value=FakeHive()):
            code, _, err = run_cli(["creator-posts", "nobody"])
        self.assertEqual(code, 1)
        self.assertIn("no member matched", err)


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


# --------------------------------------------------------------------------- #
# source hygiene
# --------------------------------------------------------------------------- #


class SourceHygieneTests(unittest.TestCase):
    def sources(self) -> str:
        return "\n".join(
            (SCRIPTS / name).read_text(encoding="utf-8")
            for name in ("bndc_update.py", "review.py")
        )

    def test_no_embedded_secrets_or_personal_paths(self):
        source = self.sources()
        self.assertNotIn("sb_publishable_", source)
        self.assertNotIn("supabase.co", source)
        self.assertNotIn("/Users/peteromalley", source)

    def test_no_bot_repo_checkout_required(self):
        source = self.sources()
        self.assertNotIn("discord_tools", source)
        self.assertNotIn("BNDC_BOT_REPO", source)
        self.assertNotIn("BOT_REPO_FALLBACK", source)

    def test_deadweight_constants_removed(self):
        source = self.sources()
        self.assertNotIn("CHANNEL_TOP_GENS", source)
        self.assertNotIn("CHANNEL_MICROGRANTS", source)

    def test_help_lists_every_subcommand(self):
        text = bu.build_parser().format_help()
        for command in (
            "collect", "check-members", "close-last", "diff-last", "stage", "refresh",
            "refresh-items", "fetch-x", "creator-posts", "render", "serve", "validate",
        ):
            self.assertIn(command, text)


# --------------------------------------------------------------------------- #
# serve — live, disk-backed editing over loopback HTTP
# --------------------------------------------------------------------------- #

SERVE_RECORD = """# Banodoco Update — 2026-12-27

**Channel:** bndc-updates
**Formats:** showcase
**Date:** 2026-12-27
**Status:** draft

<!-- messages:start -->
First draft message.

---

Second draft message with <@123> and https://example.com/a
<!-- messages:end -->

## Sources

| Msg | Creator | Source permalink / URL | Media |
|---|---|---|---|
| 1 | someone | https://example.com/a | `clip.mp4` |
"""


class ServeTests(unittest.TestCase):
    """`bndc_update.py serve`: a real loopback server writing a real record."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.run_dir = self.root / ".local" / "2026-12-27"
        self.run_dir.mkdir(parents=True)
        self.record = self.root / "updates" / "2026-12-27.md"
        self.record.parent.mkdir(parents=True)
        self.record.write_text(SERVE_RECORD, encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    @contextlib.contextmanager
    def running(self):
        httpd, url, token, draft_path = bu.make_review_server(self.run_dir)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield httpd, url, token, draft_path
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=10)

    def get(self, url: str) -> tuple[int, str, dict]:
        with urllib.request.urlopen(url, timeout=10) as response:
            return response.status, response.read().decode("utf-8"), dict(response.headers)

    def post(self, url: str, body, token=None, raw=False, path="api/draft") -> tuple[int, dict]:
        data = body if raw else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(url + path, data=data, method="POST")
        request.add_header("Content-Type", "application/json")
        if token is not None:
            request.add_header(bu.REVIEW_TOKEN_HEADER, token)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            payload = exc.read().decode("utf-8")
            try:
                return exc.code, json.loads(payload)
            except ValueError:
                return exc.code, {"raw": payload}

    def test_binds_loopback_and_serves_the_live_page(self):
        with self.running() as (httpd, url, token, draft_path):
            self.assertEqual(httpd.server_address[0], "127.0.0.1")
            self.assertTrue(url.startswith("http://127.0.0.1:"))
            self.assertEqual(draft_path, self.record)
            status, page, headers = self.get(url)
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/html; charset=utf-8"))
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("Draft message cards", page)
        self.assertIn("Live · edits save directly to ", page)
        self.assertIn("updates/2026-12-27.md", page)
        payload = json.loads(
            re.search(r"const RUN = (\{.*\});", page).group(1).replace("<\\/", "</")
        )
        self.assertEqual(payload["save_endpoint"], "/api/draft")
        self.assertEqual(payload["save_token"], token)
        self.assertEqual(payload["draft"]["messages"][0], "First draft message.")
        self.assertEqual(payload["draft"]["messages"][1], "Second draft message with <@123> and https://example.com/a")
        self.assertEqual(payload["draft"]["hash"], review.draft_hash(payload["draft"]["messages"]))

    def test_wrong_or_missing_token_is_forbidden_and_leaves_the_record_alone(self):
        with self.running() as (_httpd, url, token, _draft):
            self.assertNotEqual(token, "not-the-token")
            for supplied in (None, "not-the-token"):
                status, body = self.post(url, {"messages": ["hijacked"]}, token=supplied)
                self.assertEqual(status, 403, supplied)
                self.assertFalse(body["ok"])
        self.assertEqual(self.record.read_text(encoding="utf-8"), SERVE_RECORD)

    def test_valid_token_rewrites_only_the_messages_block_then_the_page_follows(self):
        edited = ["Rewritten first message.", "Rewritten second with <@123>"]
        with self.running() as (_httpd, url, token, _draft):
            status, body = self.post(url, {"messages": edited}, token=token)
            self.assertEqual(status, 200)
            self.assertTrue(body["ok"])
            self.assertEqual(body["messages"], 2)
            self.assertTrue(body["path"].endswith("updates/2026-12-27.md"), body["path"])
            self.assertTrue(body["saved_at"].endswith("+00:00"), body["saved_at"])

            on_disk = self.record.read_text(encoding="utf-8")
            self.assertEqual(on_disk, bu.replace_messages_block(SERVE_RECORD, edited))
            self.assertTrue(
                on_disk.startswith(SERVE_RECORD.split("<!-- messages:start -->")[0])
            )
            self.assertIn("| 1 | someone | https://example.com/a | `clip.mp4` |", on_disk)
            self.assertNotIn("First draft message.", on_disk)
            self.assertFalse((self.record.parent / "2026-12-27.md.tmp").exists())

            status, page, _headers = self.get(url)
            self.assertEqual(status, 200)
            self.assertIn("Rewritten first message.", page)
            self.assertNotIn("First draft message.", page)

        # The static file:// page next to the run folder is refreshed, edit included.
        static = (self.run_dir / "review.html").read_text(encoding="utf-8")
        self.assertIn("Rewritten first message.", static)
        self.assertNotIn('id="save-status"', static)
        self.assertIsNone(
            json.loads(
                re.search(r"const RUN = (\{.*\});", static).group(1).replace("<\\/", "</")
            )["save_endpoint"]
        )

    def test_bad_bodies_are_rejected_without_touching_the_record(self):
        with self.running() as (_httpd, url, token, _draft):
            for payload in ({}, {"messages": []}, {"messages": "nope"}, {"messages": ["  "]},
                            {"messages": [1]}, {"messages": None}):
                status, body = self.post(url, payload, token=token)
                self.assertEqual(status, 400, payload)
                self.assertFalse(body["ok"])
            status, _body = self.post(url, b"not json at all", token=token, raw=True)
            self.assertEqual(status, 400)
        self.assertEqual(self.record.read_text(encoding="utf-8"), SERVE_RECORD)

    def test_unknown_paths_404(self):
        with self.running() as (_httpd, url, token, _draft):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.get(url + "nope")
            self.assertEqual(caught.exception.code, 404)
            status, _body = self.post(url, {"messages": ["x"]}, token=token, path="nope")
        self.assertEqual(status, 404)
        self.assertEqual(self.record.read_text(encoding="utf-8"), SERVE_RECORD)

    def test_preview_serves_only_referenced_post_videos_and_supports_seeking(self):
        post = "https://vxtwitter.com/example/status/123456?s=20"
        self.record.write_text(bu.replace_messages_block(SERVE_RECORD, ["See this\n\n" + post]))
        media = self.run_dir / "media"
        media.mkdir()
        clip = media / "123456_preview.mp4"
        clip.write_bytes(b"0123456789")
        (media / "654321_1.mp4").write_bytes(b"other")
        with self.running() as (_, url, _, _):
            _, page, _ = self.get(url)
            self.assertIn('"123456": "media/123456_preview.mp4"', page)
            self.assertNotIn("654321_1.mp4", page)
            self.assertIn(post, review_markup(page))
            src = url + "media/" + clip.name
            for byte_range, data in [("2-4", b"234"), ("8-", b"89"), ("-1", b"9")]:
                req = urllib.request.Request(src, headers={"Range": "bytes=" + byte_range})
                with urllib.request.urlopen(req, timeout=5) as response:
                    self.assertEqual(response.status, 206)
                    self.assertEqual(response.headers["Content-Type"], "video/mp4")
                    self.assertEqual(response.read(), data)
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(urllib.request.Request(src, headers={"Range": "bytes=10-"}))
            self.assertEqual(caught.exception.code, 416)
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.get(url + "media/654321_1.mp4")
            self.assertEqual(caught.exception.code, 404)
            self.record.write_text(SERVE_RECORD)
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.get(src)
            self.assertEqual(caught.exception.code, 404)

    def test_serve_refuses_a_run_folder_without_a_record(self):
        orphan = self.root / ".local" / "1999-01-01"
        orphan.mkdir(parents=True)
        code, _out, err = run_cli(["serve", str(orphan), "--no-open"])
        self.assertEqual(code, 2)
        self.assertIn("no draft record", err)

    def test_serve_prints_the_ready_line_and_opens_the_browser_once(self):
        opened: list[str] = []
        with mock.patch.object(
            bu.http.server.ThreadingHTTPServer, "serve_forever"
        ), mock.patch.object(bu.webbrowser, "open", side_effect=opened.append):
            code, out, _err = run_cli(["serve", str(self.run_dir)])
            self.assertEqual(code, 0)
            self.assertRegex(
                out,
                r"review server: http://127\.0\.0\.1:\d+/ "
                r"\(editing .*updates/2026-12-27\.md — Ctrl\+C to stop\)",
            )
            self.assertEqual(sorted(opened), [out.split()[2]])
            opened.clear()
            self.assertEqual(run_cli(["serve", str(self.run_dir), "--no-open"])[0], 0)
        self.assertEqual(opened, [])


class CollectRefreshScopeTests(unittest.TestCase):
    """`collect` widens the media refresh to the hidden review tabs when it can."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.run = Path(self._tmp.name) / ".local" / "2026-12-18"
        self.expired_ex = ex_for(datetime.now(timezone.utc) - timedelta(hours=3))
        self.fresh_ex = ex_for(datetime.now(timezone.utc) + timedelta(hours=24))

    def tearDown(self):
        self._tmp.cleanup()

    def expired(self, message_id: int) -> str:
        return cdn_url(message_id, ex=self.expired_ex)

    def hive(self) -> FakeHive:
        reacted = list(range(2001, 2021))  # 20 pom-reacted -> the whole top-20 shortlist
        extra = [3001, 3002]  # highlights, ranked below every pom reaction
        messages = [
            message(mid, channel_id=10, author_id=901, content=self.expired(mid),
                    reactions=100 - index, created_at="2026-12-18T10:00:00+00:00")
            for index, mid in enumerate(reacted + extra)
        ]
        log = [
            {"message_id": mid, "user_id": 1, "emoji": "⭐", "action": "add",
             "created_at": "2026-12-18T11:00:00+00:00"}
            for mid in reacted
        ]
        active = [
            {"message_id": mid, "user_id": 1, "emoji": "⭐", "removed_at": None}
            for mid in reacted
        ]
        return FakeHive(messages=messages, reaction_log=log, reactions=active,
                        channels={10: "top_gens"})

    def run_collect(self, *, token: str | None) -> tuple[dict, list[str]]:
        fetched: list[str] = []

        def fetch(message_id, channel_id, tok):
            fetched.append(str(message_id))
            return [cdn_url(int(message_id), ex=self.fresh_ex)]

        def hivemind(ids):
            fetched.extend(str(i) for i in ids)
            return {str(i): [cdn_url(int(i), ex=self.fresh_ex)] for i in ids}

        with mock.patch.object(bu, "hive_from_env", return_value=self.hive()), \
                mock.patch.object(bu, "resolve_bot_token", return_value=token), \
                mock.patch.object(bu, "fetch_message_media", side_effect=fetch), \
                mock.patch.object(bu, "refresh_via_hivemind", side_effect=hivemind):
            code, out, err = run_cli([
                "collect", "--run-dir", str(self.run),
                "--since", "2026-12-18T00:00:00Z", "--until", "2026-12-19T00:00:00Z",
            ])
        self.assertEqual(code, 0, err)
        payload = json.loads((self.run / "items.json").read_text(encoding="utf-8"))
        items = {str(item["message_id"]): item for item in payload["items"]}
        return items, fetched

    def test_token_also_renews_the_highlights_and_pom_reacted_tabs(self):
        items, fetched = self.run_collect(token="tok")
        # The two highlights fall outside the top-20 shortlist yet are still renewed,
        # so switching tabs in review.html shows no dead clips.
        self.assertFalse(items["3001"]["shortlist"])
        self.assertFalse(items["3002"]["shortlist"])
        self.assertIn("3001", fetched)
        self.assertIn("3002", fetched)
        self.assertEqual(items["3001"]["media"][0]["url"], cdn_url(3001, ex=self.fresh_ex))
        self.assertEqual(items["3002"]["media"][0]["url"], cdn_url(3002, ex=self.fresh_ex))

    def test_no_token_keeps_the_refresh_on_the_shortlist_cap(self):
        items, fetched = self.run_collect(token=None)
        # Off-shortlist highlights stay expired: the paced fallback never bursts past
        # its per-run cap, and never touches a non-shortlist message.
        self.assertEqual(items["3001"]["media"][0]["url"], self.expired(3001))
        self.assertEqual(items["3002"]["media"][0]["url"], self.expired(3002))
        self.assertNotIn("3001", fetched)
        self.assertNotIn("3002", fetched)
        self.assertLessEqual(len(fetched), bu.REFRESH_MAX_HIVEMIND)


class MediaExpiredBadgeTests(unittest.TestCase):
    """Expired CDN media names its own fix instead of rendering a dead black box."""

    def expired_url(self) -> str:
        return cdn_url(1001, ex=ex_for(datetime.now(timezone.utc) - timedelta(hours=3)))

    def fresh_url(self) -> str:
        return cdn_url(1001, ex=ex_for(datetime.now(timezone.utc) + timedelta(hours=24)))

    def test_expired_cdn_url_gets_the_run_refresh_items_badge(self):
        html = review.media_embed(self.expired_url())
        self.assertIn('<span class="badge expired"', html)
        self.assertIn("Expired — run refresh-items", html)

    def test_fresh_cdn_url_keeps_the_expiry_caption_without_the_badge(self):
        html = review.media_embed(self.fresh_url())
        self.assertNotIn("badge expired", html)
        self.assertNotIn("run refresh-items", html)
        self.assertIn('<span class="exp">expires ', html)

    def test_rendered_page_carries_the_badge_and_its_css(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / ".local" / "2026-12-18"
            run.mkdir(parents=True)
            url = self.expired_url()
            items = {
                "run_dir": str(run),
                "items": [{
                    "message_id": 1001, "channel_id": 10, "short_name": "WAS",
                    "content": url, "media": [{"url": url, "kind": "video"}],
                    "shortlist": True, "sources": ["highlights"],
                    "privacy": {"status": "allowed"},
                }],
            }
            (run / "items.json").write_text(json.dumps(items), encoding="utf-8")
            page = review.render_review(run).read_text(encoding="utf-8")
        self.assertIn(".badge.expired{", page)
        self.assertIn("Expired — run refresh-items", review_markup(page))


if __name__ == "__main__":
    unittest.main(verbosity=2)
