"""Full-parity expanded matrix tests for preflight, MCP tools, framing, and security invariants."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cavalier.bridge import chrome_driver, github_tools, server as bridge_server
from cavalier.core.config import banned_terms_regex, is_private_or_loopback_url
from cavalier.core.preflight import AI_SLOP_PATTERNS, run_preflight


class TestFullParityMatrix(unittest.TestCase):
    def test_ai_slop_has_36_patterns(self) -> None:
        self.assertGreaterEqual(len(AI_SLOP_PATTERNS), 36)

    def test_banned_terms_regex_catches_all_runtime_phrases(self) -> None:
        rx = banned_terms_regex({"banned_terms": ["secret-codename"]})
        for s in (
            "built " + "with ai",
            "made " + "with ai",
            "uai-" + "diffuser",
            "jar" + "vis",
            "secret-codename",
        ):
            with self.subTest(phrase=s):
                self.assertIsNotNone(rx.search(s))

    def test_private_or_loopback_url_blocks_rfc1918(self) -> None:
        self.assertTrue(is_private_or_loopback_url("http://127.0.0.1:8080/x"))
        self.assertTrue(is_private_or_loopback_url("http://localhost/x"))
        self.assertTrue(is_private_or_loopback_url("http://" + "10." + "0.0.5/x"))
        self.assertTrue(is_private_or_loopback_url("http://" + "192." + "168.1.2/x"))
        self.assertFalse(is_private_or_loopback_url("https://example.org/x"))

    def test_preflight_always_returns_10_checks_and_v53_keys(self) -> None:
        for plat in ("x", "x_long", "article", "github", "youtube"):
            for kind in ("post", "reply", "article", "x_article", "thread"):
                with self.subTest(plat=plat, kind=kind):
                    res = run_preflight("Plain concise technical note.", platform=plat, item_kind=kind)
                    self.assertEqual(res["total_checks"], 10)
                    self.assertEqual(len(res["checks"]), 10)
                    self.assertEqual(len(res["leds"]), 10)
                    self.assertEqual(res["passed"], res["ok"])

    def test_validate_x_status_url_matrix(self) -> None:
        for u in (
            "https://x.com/alice/status/12345",
            "https://www.x.com/bob_1/status/999999999999",
            "https://twitter.com/carol/status/424242",
        ):
            self.assertTrue(chrome_driver.validate_x_status_url(u).startswith("https://"))
        for u in ("", "http://x.com/a/status/12345", "https://x.com/a/status/abc", "https://evil.example/a/status/12345"):
            with self.assertRaises(ValueError):
                chrome_driver.validate_x_status_url(u)

    def test_bridge_compact_map_resolves_all_actions(self) -> None:
        for tool_name, act_map in bridge_server._FACADE_ACTIONS.items():
            for act_name in act_map:
                with self.subTest(tool=tool_name, action=act_name):
                    resolved = bridge_server.resolve_mcp_call(tool_name, {"action": act_name})
                    self.assertIsNotNone(resolved)

    def test_bridge_privileged_paths_include_reply_chain_and_reply(self) -> None:
        self.assertIn("/api/x/publish-reply-chain", bridge_server.PRIVILEGED_PATHS)
        self.assertIn("/api/x/publish-reply", bridge_server.PRIVILEGED_PATHS)
        self.assertIn("/api/x/publish-thread", bridge_server.PRIVILEGED_PATHS)
        self.assertIn("/api/x/publish", bridge_server.PRIVILEGED_PATHS)

    def test_bridge_safe_id_regexes(self) -> None:
        self.assertIsNotNone(bridge_server._SAFE_ITEM_ID_RE.match("SOC-ABC123_def"))
        self.assertIsNone(bridge_server._SAFE_ITEM_ID_RE.match("../../halt"))
        self.assertIsNotNone(bridge_server._SAFE_GOAL_ID_RE.match("42"))
        self.assertIsNone(bridge_server._SAFE_GOAL_ID_RE.match("1/../../halt"))
        self.assertIsNone(bridge_server._SAFE_GOAL_ID_RE.match("\u00b2"))

    def test_handoff_repo_validation_helper(self) -> None:
        self.assertTrue(github_tools._validate_repo("cavalier-nod")[0])
        self.assertFalse(github_tools._validate_repo("../etc")[0])
        self.assertFalse(github_tools._validate_repo("-flag")[0])


if __name__ == "__main__":
    unittest.main()
