"""High-density offline tests covering leak patterns, AI-slop sweep, and URL/extension matrices."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cavalier.bridge import chrome_driver, server as bridge_server
from cavalier.core.preflight import AI_SLOP_PATTERNS, run_preflight


def _make_preflight_leak_tests() -> None:
    cases = [
        ("ip_10", "host " + "10." + "12.34.56"),
        ("ip_192", "host " + "192." + "168.1.10"),
        ("ip_172", "host " + "172." + "16.5.4"),
        ("ip_loopback", "host " + "127." + "0.0.1:8080"),
        ("path_etc", "see /" + "etc/shadow"),
        ("path_var", "see /" + "var/lib/app/db"),
        ("path_home", "see /" + "home/alice/secrets.txt"),
        ("path_srv", "see /" + "sr" + "v/app/config.yaml"),
        ("tok_sk", "sk-" + "a1b2c3d4e5f6g7h8i9"),
        ("tok_ghp", "ghp_" + "Z" * 24),
        ("tok_gho", "gho_" + "Y" * 24),
        ("tok_hf", "hf_" + "X" * 24),
        ("tok_aiza", "AIza" + "0" * 22),
        ("tok_xoxb", "xoxb-" + "1234567890-abc"),
        ("tok_jwt", "eyJ" + "a" * 12 + "." + "b" * 12 + "." + "c" * 12),
        ("tok_kv", "api_key=" + "supersecretvalue999"),
        ("router_bin", "using " + "uai-" + "diffuser"),
    ]
    for name, text in cases:
        def _test(self: unittest.TestCase, _t: str = text) -> None:
            res = run_preflight(_t)
            self.assertFalse(res["ok"], f"Expected leak FAIL for: {_t}")
            chk = next(c for c in res["checks"] if c["id"] == "privacy_leak_gate")
            self.assertEqual(chk["status"], "FAIL")
        setattr(TestPreflightLeakMatrix, f"test_leak_{name}", _test)


class TestPreflightLeakMatrix(unittest.TestCase):
    pass


_make_preflight_leak_tests()


def _make_slop_tests() -> None:
    samples = [
        ("not_x_its_y", "It's not speed, it's latency."),
        ("lets_dive_in", "Let's dive in!"),
        ("delve", "We delve deeper into logs."),
        ("game_changer", "A total game-changer."),
        ("fast_paced", "In today's fast-paced world."),
        ("in_todays_landscape", "In today's landscape we ship."),
        ("leverage", "We leverage caching."),
        ("utilize", "We utilize threads."),
        ("synergy", "Great synergy here."),
        ("unlock_power", "Unlock the power of Rust."),
        ("seamless", "Seamless integration."),
        ("excited_to_announce", "Excited to announce v1."),
        ("hope_this_helps", "Hope this helps!"),
        ("robust", "A robust pipeline."),
        ("tapestry", "A rich tapestry of logs."),
        ("testament", "A testament to craft."),
        ("pivotal", "A pivotal update."),
        ("crucial", "Crucial to note this."),
        ("multifaceted", "A multifaceted issue."),
        ("groundbreaking", "Groundbreaking speedup."),
        ("transformative", "A transformative tool."),
        ("paradigm_shift", "A real paradigm shift."),
        ("cutting_edge", "Cutting-edge design."),
        ("state_of_the_art", "State-of-the-art speed."),
        ("deep_dive", "A quick deep dive."),
        ("unpack", "Let's unpack that."),
        ("at_the_end_of_the_day", "At the end of the day."),
        ("needless_to_say", "Needless to say."),
        ("worth_noting", "It's worth noting."),
        ("holistic", "A holistic view."),
        ("empower", "Empower developers."),
        ("elevate", "Elevate your workflow."),
        ("navigate_complex", "Navigate the complexity."),
        ("ever_evolving", "Ever-evolving stack."),
        ("fast_forward", "Fast forward to today."),
        ("heres_the_kicker", "Here's the kicker."),
    ]
    for name, text in samples:
        def _test(self: unittest.TestCase, _t: str = text) -> None:
            res = run_preflight(_t)
            self.assertIn("ai_slop_pattern", res["warnings"], f"Expected slop WARN for: {_t}")
        setattr(TestAiSlop36Matrix, f"test_slop_{name}", _test)


class TestAiSlop36Matrix(unittest.TestCase):
    def test_count(self) -> None:
        self.assertEqual(len(AI_SLOP_PATTERNS), 36)


_make_slop_tests()


def _make_mcp_resolution_tests() -> None:
    for tool_name, action_map in bridge_server._FACADE_ACTIONS.items():
        for action_name, legacy_name in action_map.items():
            def _t(self: unittest.TestCase, _tool=tool_name, _act=action_name, _leg=legacy_name) -> None:
                res = bridge_server.resolve_mcp_call(_tool, {"action": _act})
                self.assertIsNotNone(res)
                self.assertEqual(res[0], _leg)
            setattr(TestCompact7ActionMap, f"test_map_{tool_name}_{action_name}", _t)


class TestCompact7ActionMap(unittest.TestCase):
    pass


_make_mcp_resolution_tests()


class TestMediaExtensionSecurity(unittest.TestCase):
    def test_allowed_and_blocked_extensions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td)
            with mock.patch.dict("os.environ", {"CAVALIER_MEDIA_DIR": str(mdir)}, clear=False):
                for ext in (".png", ".jpg", ".jpeg", ".webp", ".mp4"):
                    fp = mdir / f"a{ext}"
                    fp.write_bytes(b"data")
                    self.assertEqual(chrome_driver.validate_media_path(str(fp)), fp.resolve())
                for ext in (".exe", ".sh", ".py", ".svg", ".html"):
                    fp = mdir / f"bad{ext}"
                    fp.write_bytes(b"data")
                    with self.assertRaises(ValueError):
                        chrome_driver.validate_media_path(str(fp))


if __name__ == "__main__":
    unittest.main()
