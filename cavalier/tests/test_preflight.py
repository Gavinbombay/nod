"""Offline unit tests for 10-check preflight engine and PNG/JPEG header reader."""

from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from cavalier.core.preflight import inspect_image_dimensions, run_preflight


def _make_png(width: int, height: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00" + b"\x00" * 4


def _make_jpeg(width: int, height: int) -> bytes:
    # Minimal SOI + SOF0 frame header
    sof_body = struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x11\x00"
    seg = b"\xff\xc0" + struct.pack(">H", len(sof_body) + 2) + sof_body
    return b"\xff\xd8" + seg + b"\xff\xd9"


SAMPLE_PERSONA = {
    "handle": "@example_builder",
    "banned_terms": ["secret-project-codename"],
    "skip_authors": ["@spammer_example"],
    "repeat_targets": [{"handle": "@peer_builder"}],
    "brand_rules": {
        "max_images_per_x_post": 1,
        "link_drop_daily_cap": 2,
        "bug_image_names": ["bug.png"],
    },
    "receipts": [
        {"id": "r1", "claim": "42 ms p95 latency and 98.5% pass rate", "value": "42 ms"},
    ],
}


class TestImageDimensions(unittest.TestCase):
    def test_png_dimensions(self) -> None:
        self.assertEqual(inspect_image_dimensions(_make_png(1500, 600)), (1500, 600))

    def test_jpeg_dimensions(self) -> None:
        self.assertEqual(inspect_image_dimensions(_make_jpeg(1280, 720)), (1280, 720))

    def test_png_from_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fp = Path(td) / "cover.png"
            fp.write_bytes(_make_png(1500, 600))
            self.assertEqual(inspect_image_dimensions(fp), (1500, 600))

    def test_invalid_bytes_returns_none(self) -> None:
        self.assertIsNone(inspect_image_dimensions(b"not an image"))


class TestTenCheckPreflight(unittest.TestCase):
    def _check_map(self, res: dict) -> dict[str, dict]:
        self.assertEqual(res["total_checks"], 10)
        return {c["id"]: c for c in res["checks"]}

    def test_clean_post_passes_all_10(self) -> None:
        res = run_preflight("Measured 42 ms p95 latency on the new cache path.", persona=SAMPLE_PERSONA)
        self.assertTrue(res["ok"])
        self.assertEqual(res["overall"], "PASS")
        self.assertEqual(res["fail_count"], 0)
        self.assertEqual(res["warn_count"], 0)
        cm = self._check_map(res)
        self.assertEqual(len(cm), 10)

    def test_em_dash_and_en_dash_fail(self) -> None:
        res_em = run_preflight("Bad" + "\u2014" + "dash", persona=SAMPLE_PERSONA)
        self.assertFalse(res_em["ok"])
        self.assertEqual(self._check_map(res_em)["no_typographic_dashes"]["status"], "FAIL")

        res_en = run_preflight("Bad" + "\u2013" + "dash", persona=SAMPLE_PERSONA)
        self.assertFalse(res_en["ok"])
        self.assertEqual(self._check_map(res_en)["no_typographic_dashes"]["status"], "FAIL")

    def test_private_ip_leak_fails(self) -> None:
        ip = "10." + "0.0.42"
        res = run_preflight(f"Host running at {ip}", persona=SAMPLE_PERSONA)
        self.assertFalse(res["ok"])
        self.assertEqual(self._check_map(res)["privacy_leak_gate"]["status"], "FAIL")

    def test_internal_path_leak_fails(self) -> None:
        p = "/home/" + "alice/private/key.txt"
        res = run_preflight(f"Stored in {p}", persona=SAMPLE_PERSONA)
        self.assertFalse(res["ok"])
        self.assertEqual(self._check_map(res)["privacy_leak_gate"]["status"], "FAIL")

    def test_secret_token_leak_fails(self) -> None:
        tok = "ghp_" + "A" * 24
        res = run_preflight(f"Oops {tok}", persona=SAMPLE_PERSONA)
        self.assertFalse(res["ok"])
        self.assertEqual(self._check_map(res)["privacy_leak_gate"]["status"], "FAIL")

    def test_internal_router_name_fails(self) -> None:
        bad = "uai" + "-diffuser"
        res = run_preflight(f"Running {bad} locally", persona=SAMPLE_PERSONA)
        self.assertFalse(res["ok"])
        self.assertEqual(self._check_map(res)["privacy_leak_gate"]["status"], "FAIL")

    def test_banned_term_fails(self) -> None:
        res = run_preflight("Testing secret-project-codename today", persona=SAMPLE_PERSONA)
        self.assertFalse(res["ok"])
        self.assertEqual(self._check_map(res)["privacy_leak_gate"]["status"], "FAIL")

    def test_ai_disclosure_fails(self) -> None:
        phrase = "built" + " with " + "ai"
        res = run_preflight(f"This tool was {phrase}.", persona=SAMPLE_PERSONA)
        self.assertFalse(res["ok"])
        self.assertEqual(self._check_map(res)["ai_disclosure_gate"]["status"], "FAIL")

    def test_ai_slop_patterns_warn(self) -> None:
        cases = [
            "It's not speed, it's reliability.",
            "Let's dive in to the numbers.",
            "Today we delve into routing.",
            "This release is a game-changer.",
            "In today's fast-paced world, latency matters.",
            "Check out #ai #ml #devops",
        ]
        for txt in cases:
            res = run_preflight(txt, persona=SAMPLE_PERSONA)
            self.assertIn("ai_slop_pattern", res["warnings"], f"missed slop for: {txt}")
            self.assertEqual(self._check_map(res)["ai_slop_sweep"]["status"], "WARN")

    def test_generic_praise_reply_warns(self) -> None:
        res = run_preflight("Great post!", item_kind="reply", persona=SAMPLE_PERSONA)
        self.assertEqual(self._check_map(res)["ai_slop_sweep"]["status"], "WARN")

    def test_emoji_only_reply_warns(self) -> None:
        res = run_preflight("!!!", item_kind="reply", persona=SAMPLE_PERSONA)
        self.assertEqual(self._check_map(res)["ai_slop_sweep"]["status"], "WARN")

    def test_claims_receipt_sweep_backs_or_warns(self) -> None:
        backed = run_preflight("Saw 42 ms p95 latency and 98.5% pass rate.", persona=SAMPLE_PERSONA)
        self.assertEqual(self._check_map(backed)["claims_receipt_sweep"]["status"], "PASS")
        unbacked = run_preflight("We got 7.4x throughput at 312 tok/s on v9.9.9.", persona=SAMPLE_PERSONA)
        self.assertIn("claim_needs_receipt", unbacked["warnings"])
        self.assertEqual(len(unbacked["claims_unbacked"]), 3)

    def test_max_one_image_per_x_post(self) -> None:
        res = run_preflight(
            "Two charts attached",
            attachments=[{"name": "a.png", "aspect": "16:9"}, {"name": "b.png", "aspect": "16:9"}],
            persona=SAMPLE_PERSONA,
        )
        self.assertFalse(res["ok"])
        self.assertEqual(self._check_map(res)["format_media_gate"]["status"], "FAIL")

    def test_bug_png_blocked_on_positive_copy_allowed_on_bug(self) -> None:
        pos = run_preflight("Launched a clean release!", attachments=["art/bug.png"], persona=SAMPLE_PERSONA)
        self.assertFalse(pos["ok"])
        self.assertEqual(self._check_map(pos)["format_media_gate"]["status"], "FAIL")
        bug = run_preflight("Postmortem for yesterday's OOM regression.", attachments=["art/bug.png"], persona=SAMPLE_PERSONA)
        self.assertTrue(bug["ok"])

    def test_x_article_cover_5x2_pass_and_fail(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            good_cov = Path(td) / "good.png"
            good_cov.write_bytes(_make_png(1500, 600))
            bad_cov = Path(td) / "bad.png"
            bad_cov.write_bytes(_make_png(1280, 720))
            near_cov = Path(td) / "near.png"
            near_cov.write_bytes(_make_png(1510, 600))

            res_ok = run_preflight("# Main Heading\n\nBody text.", item_kind="article", cover_path=str(good_cov), persona=SAMPLE_PERSONA)
            self.assertEqual(self._check_map(res_ok)["format_media_gate"]["status"], "PASS")

            res_near = run_preflight("# Main Heading\n\nBody text.", item_kind="article", cover_path=str(near_cov), persona=SAMPLE_PERSONA)
            self.assertEqual(self._check_map(res_near)["format_media_gate"]["status"], "PASS")

            res_bad = run_preflight("# Main Heading\n\nBody text.", item_kind="article", cover_path=str(bad_cov), persona=SAMPLE_PERSONA)
            self.assertFalse(res_bad["ok"])
            self.assertEqual(self._check_map(res_bad)["format_media_gate"]["status"], "FAIL")

    def test_x_article_h2_heading_warning(self) -> None:
        res = run_preflight(
            "## Flattened Section\n\nBody paragraph.",
            item_kind="article",
            cover_dimensions=(1500, 600),
            persona=SAMPLE_PERSONA,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(self._check_map(res)["format_media_gate"]["status"], "WARN")
        self.assertIn("mobile dark mode", self._check_map(res)["format_media_gate"]["detail"])

    def test_length_budget_and_x_long_fold(self) -> None:
        over = run_preflight("a" * 281, platform="x", persona=SAMPLE_PERSONA)
        self.assertFalse(over["ok"])
        self.assertEqual(self._check_map(over)["length_budget"]["status"], "FAIL")

        fold_warn = run_preflight("a" * 400, platform="x_long", persona=SAMPLE_PERSONA)
        self.assertTrue(fold_warn["ok"])
        self.assertEqual(self._check_map(fold_warn)["length_budget"]["status"], "WARN")

    def test_link_drop_cap_and_skip_author_and_hype(self) -> None:
        lk = run_preflight("See https://example.org", item_kind="reply", persona=SAMPLE_PERSONA)
        self.assertEqual(self._check_map(lk)["link_drop_cap"]["status"], "WARN")

        sk = run_preflight("Reply text", author_handle="@spammer_example", persona=SAMPLE_PERSONA)
        self.assertFalse(sk["ok"])
        self.assertEqual(self._check_map(sk)["target_roster"]["status"], "FAIL")

        rp = run_preflight("Measured reply.", author_handle="@peer_builder", persona=SAMPLE_PERSONA)
        self.assertIn("Repeat target", self._check_map(rp)["target_roster"]["detail"])

        hy = run_preflight("This is revolutionary and guaranteed.", persona=SAMPLE_PERSONA)
        self.assertEqual(self._check_map(hy)["voice_anti_hype"]["status"], "WARN")


if __name__ == "__main__":
    unittest.main()
