"""Offline unit tests for lazy Playwright, sequential reply-chain publisher, and Bridge MCP."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cavalier.bridge.chrome_driver import ChromeXDriver, validate_media_path, validate_x_status_url
from cavalier.bridge.github_tools import build_gh_comment_command, github_post_approved_comment, handoff_read, read_regular_nofollow
from cavalier.bridge.hf_tools import audit_card_text, read_card_nofollow
from cavalier.bridge.server import BridgeApp, COMPACT_TOOL_DEFS
from cavalier.core.config import CavalierConfig


class _FakeLocator:
    def __init__(self, page: "_FakePage", selector: str) -> None:
        self.page = page
        self.selector = selector

    @property
    def first(self) -> "_FakeLocator":
        return self

    def nth(self, idx: int) -> "_FakeLocator":
        return self

    def locator(self, sub: str) -> "_FakeLocator":
        return _FakeLocator(self.page, sub)

    def wait_for(self, state: str = "visible", timeout: int = 1000) -> None:
        return None

    def click(self) -> None:
        if "tweetButton" in self.selector:
            self.page.on_post_click()
        elif self.selector == '[data-testid="reply"]':
            self.page.events.append(("reply_click", self.page.url))

    def set_input_files(self, path: str) -> None:
        self.page.media_attached = True
        self.page.media_polls = 0
        self.page.events.append(("attach_media", Path(path).name))

    def count(self) -> int:
        if 'input[type="file"]' in self.selector:
            return 1
        if "attachments" in self.selector:
            if not self.page.media_attached:
                return 0
            self.page.media_polls += 1
            return 1 if self.page.media_polls >= self.page.media_ready_after_polls else 0
        return 1

    def is_disabled(self, timeout: int = 1000) -> bool:
        if "tweetButton" in self.selector:
            if self.page.media_attached and self.page.media_polls < self.page.media_ready_after_polls:
                return True
            return False
        return False

    def get_attribute(self, name: str, timeout: int = 1000) -> str:
        if name == "href" and "toast" in self.selector:
            return self.page.next_toast_href
        if name == "aria-disabled":
            return "true" if self.is_disabled() else "false"
        return ""

    def is_visible(self, timeout: int = 1000) -> bool:
        if "toast" in self.selector:
            return bool(self.page.next_toast_href)
        return True

    def inner_text(self, timeout: int = 1000) -> str:
        return self.page.body_text


class _FakeKeyboard:
    def __init__(self, page: "_FakePage") -> None:
        self.page = page

    def insert_text(self, text: str) -> None:
        self.page.inserted.append(text)

    def press(self, key: str) -> None:
        self.page.inserted.append(f"<{key}>")


class _FakePage:
    def __init__(self, toast_sequence: list[str], *, fail_on_hop: int | None = None, challenge_on_hop: int | None = None, media_ready_after_polls: int = 2) -> None:
        self.url = "about:blank"
        self.events: list[tuple[str, str]] = []
        self.inserted: list[str] = []
        self.keyboard = _FakeKeyboard(self)
        self.toast_sequence = list(toast_sequence)
        self.fail_on_hop = fail_on_hop
        self.challenge_on_hop = challenge_on_hop
        self.media_ready_after_polls = media_ready_after_polls
        self.hop_idx = 0
        self.next_toast_href = ""
        self.body_text = "normal timeline"
        self.media_attached = False
        self.media_polls = 0

    def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 25000) -> None:
        self.url = url
        self.media_attached = False
        self.media_polls = 0
        self.events.append(("goto", url))
        if self.challenge_on_hop is not None and self.hop_idx == self.challenge_on_hop and url != "about:blank":
            self.url = "https://x.com/account/access"
            self.body_text = "verify your identity"

    def locator(self, selector: str) -> _FakeLocator:
        return _FakeLocator(self, selector)

    def on_post_click(self) -> None:
        self.events.append(("post_click", str(self.hop_idx)))
        if self.fail_on_hop is not None and self.hop_idx == self.fail_on_hop:
            self.next_toast_href = ""
            self.body_text = "Whoops! character limit exceeded"
        else:
            self.next_toast_href = self.toast_sequence[self.hop_idx] if self.hop_idx < len(self.toast_sequence) else ""
        self.hop_idx += 1

    def close(self) -> None:
        self.events.append(("close", ""))


class TestLazyPlaywrightAndValidators(unittest.TestCase):
    def test_bridge_imports_without_playwright(self) -> None:
        self.assertNotIn("playwright", sys.modules)

    def test_validate_x_status_url(self) -> None:
        ok, url = validate_x_status_url("https://x.com/example_user/status/1234567890?s=20")
        self.assertTrue(ok)
        self.assertEqual(url, "https://x.com/example_user/status/1234567890")
        self.assertFalse(validate_x_status_url("http://x.com/u/status/1")[0])
        self.assertFalse(validate_x_status_url("https://evil.example/u/status/1")[0])
        self.assertFalse(validate_x_status_url("https://x.com/home")[0])

    def test_validate_media_path_blocks_symlinks_and_escape(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            media_dir = Path(td) / "media"
            media_dir.mkdir()
            good = media_dir / "chart.png"
            good.write_bytes(b"pngdata")
            outside = Path(td) / "outside.png"
            outside.write_bytes(b"secret")
            link = media_dir / "escape.png"
            link.symlink_to(outside)

            ok_g, res_g = validate_media_path("chart.png", media_dir)
            self.assertTrue(ok_g)
            self.assertEqual(res_g, good.resolve())
            self.assertFalse(validate_media_path("escape.png", media_dir)[0])
            self.assertFalse(validate_media_path("../outside.png", media_dir)[0])
            self.assertFalse(validate_media_path("script.sh", media_dir)[0])


class TestSequentialReplyChainPublisher(unittest.TestCase):
    def test_chains_3_posts_one_by_one_and_waits_for_media(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "media"
            mdir.mkdir()
            (mdir / "clip.mp4").write_bytes(b"mp4bytes")
            fake = _FakePage(
                toast_sequence=[
                    "/example_user/status/1001",
                    "/example_user/status/1002",
                    "/example_user/status/1003",
                ],
                media_ready_after_polls=3,
            )
            sleeps: list[float] = []
            drv = ChromeXDriver(
                profile_dir=Path(td) / "prof",
                media_dir=mdir,
                proofs_dir=Path(td) / "proofs",
                sleep_fn=sleeps.append,
                hop_delay_fn=lambda prev: 180 if prev is None else 260,
                page_session_factory=lambda: fake,
            )
            res = drv.publish_thread([
                {"text": "Post 1 exact text"},
                {"text": "Post 2 with media", "media_path": "clip.mp4"},
                {"text": "Post 3 closing thought"},
            ])
            self.assertTrue(res["ok"])
            self.assertEqual(res["mode"], "sequential_reply_chain")
            self.assertEqual(res["shipped_urls"], [
                "https://x.com/example_user/status/1001",
                "https://x.com/example_user/status/1002",
                "https://x.com/example_user/status/1003",
            ])
            gotos = [v for k, v in fake.events if k == "goto" and v != "about:blank"]
            self.assertEqual(gotos, [
                "https://x.com/compose/post",
                "https://x.com/example_user/status/1001",
                "https://x.com/example_user/status/1002",
            ])
            self.assertEqual(fake.inserted, [
                "Post 1 exact text",
                "Post 2 with media",
                "Post 3 closing thought",
            ])
            self.assertIn(180, sleeps)
            self.assertIn(260, sleeps)

    def test_mid_chain_rejection_stops_immediately_without_rewording(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake = _FakePage(
                toast_sequence=["/u/status/2001", "/u/status/2002", "/u/status/2003"],
                fail_on_hop=1,
            )
            drv = ChromeXDriver(
                profile_dir=Path(td) / "prof",
                media_dir=Path(td),
                proofs_dir=Path(td) / "proofs",
                sleep_fn=lambda _: None,
                hop_delay_fn=lambda _: 120,
                page_session_factory=lambda: fake,
            )
            res = drv.publish_thread([
                {"text": "First approved"},
                {"text": "Second approved"},
                {"text": "Third approved"},
            ])
            self.assertFalse(res["ok"])
            self.assertEqual(res["failed_at_index"], 1)
            self.assertEqual(res["error"], "length_rejected")
            self.assertEqual(res["shipped_urls"], ["https://x.com/u/status/2001"])
            self.assertNotIn("Third approved", fake.inserted)

    def test_challenge_trips_circuit_breaker(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake = _FakePage(
                toast_sequence=["/u/status/3001", "/u/status/3002"],
                challenge_on_hop=1,
            )
            drv = ChromeXDriver(
                profile_dir=Path(td) / "prof",
                media_dir=Path(td),
                proofs_dir=Path(td) / "proofs",
                sleep_fn=lambda _: None,
                hop_delay_fn=lambda _: 120,
                page_session_factory=lambda: fake,
            )
            res = drv.publish_thread([
                {"text": "Root post"},
                {"text": "Follow up"},
            ])
            self.assertFalse(res["ok"])
            self.assertTrue(res["circuit_tripped"])
            self.assertEqual(drv.session_state, "CIRCUIT_OPEN")
            self.assertEqual(res["shipped_urls"], ["https://x.com/u/status/3001"])
            # Subsequent call immediately refuses while circuit is open
            res2 = drv.publish_thread([{"text": "Retry"}])
            self.assertEqual(res2["error"], "circuit_open")
            drv.reset_circuit()
            self.assertEqual(drv.session_state, "UNCHECKED")

    def test_empty_thread_and_invalid_media_rejected_early(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            drv = ChromeXDriver(profile_dir=Path(td), media_dir=Path(td), proofs_dir=Path(td))
            self.assertEqual(drv.publish_thread([])["error"], "empty_thread")
            self.assertEqual(drv.publish_thread([{"text": ""}])["error"], "empty_post_text")
            self.assertFalse(drv.publish_thread([{"text": "hi", "media_path": "../nope.png"}])["ok"])


class TestContainmentAndFlagInjection(unittest.TestCase):
    def test_gh_comment_uses_equals_body_and_double_dash(self) -> None:
        ok, argv = build_gh_comment_command(
            "https://github.com/org/repo/issues/12",
            "--delete-everything",
        )
        self.assertTrue(ok)
        self.assertIn("--body=--delete-everything", argv)
        self.assertIn("--", argv)
        st, res = github_post_approved_comment(
            "https://github.com/org/repo/pull/9",
            "-flag-like body",
            runner=lambda a: (True, "ok", ""),
        )
        self.assertEqual(st, 200)
        self.assertTrue(res["ok"])

    def test_gh_comment_rejects_bad_url_and_em_dash(self) -> None:
        self.assertFalse(build_gh_comment_command("https://evil.example/a/b/issues/1", "ok")[0])
        self.assertFalse(build_gh_comment_command("https://github.com/o/r/issues/1", "bad\u2014dash")[0])

    def test_nofollow_blocks_symlink_and_fifo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            root.mkdir()
            real = root / "doc.md"
            real.write_text("---\nlicense: apache-2.0\n---\nClean card.\n", encoding="utf-8")
            link = root / "link.md"
            link.symlink_to(real)
            self.assertIn("Clean card", read_card_nofollow(real))
            with self.assertRaises(OSError):
                read_card_nofollow(link)
            with self.assertRaises(OSError):
                read_regular_nofollow(link)
            self.assertFalse(handoff_read(root, "link.md")["ok"])
            self.assertFalse(handoff_read(root, "../escape.md")["ok"])
            if hasattr(os, "mkfifo"):
                fifo = root / "pipe"
                os.mkfifo(fifo)
                with self.assertRaises(OSError):
                    read_card_nofollow(fifo)

    def test_hf_audit_card_text_catches_leaks(self) -> None:
        bad = "Hosted on 10." + "0.0.5 with " + "built" + " with " + "ai"
        findings = audit_card_text(bad)
        ids = {f["id"] for f in findings}
        self.assertIn("private_ip_leak", ids)
        self.assertIn("ai_disclosure", ids)
        self.assertIn("yaml_frontmatter", ids)


class TestBridgeMCP(unittest.TestCase):
    def test_compact_6_tools_and_legacy_dispatch(self) -> None:
        self.assertEqual(len(COMPACT_TOOL_DEFS), 6)
        with tempfile.TemporaryDirectory() as td:
            cfg = CavalierConfig(
                data_dir=Path(td),
                db_path=Path(td) / "cavalier.db",
                media_dir=Path(td) / "media",
                proofs_dir=Path(td) / "proofs",
                profile_dir=Path(td) / "prof",
                audit_log_path=Path(td) / "audit.jsonl",
            )
            app = BridgeApp(cfg)
            init = app.handle_mcp({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
            self.assertEqual(init["result"]["serverInfo"]["name"], "cavalier-bridge")
            lst = app.handle_mcp({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            names = {t["name"] for t in lst["result"]["tools"]}
            self.assertEqual(names, {
                "cavalier_social", "cavalier_hud", "cavalier_code",
                "cavalier_fleet", "cavalier_hunts", "cavalier_focus",
            })
            # Compact metrics_snapshot + metrics_summary
            snap_rpc = app.handle_mcp({
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {
                    "name": "cavalier_social",
                    "arguments": {"action": "metrics_snapshot", "args": {"surfaces": ["x"], "override_data": {"x": {"followers": 12}}}},
                },
            })
            self.assertFalse(snap_rpc["result"]["isError"])
            summ_rpc = app.handle_mcp({
                "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                "params": {"name": "cavalier_social", "arguments": {"action": "metrics_summary"}},
            })
            self.assertFalse(summ_rpc["result"]["isError"])
            # Legacy x_status tool still works
            leg = app.handle_mcp({
                "jsonrpc": "2.0", "id": 5, "method": "tools/call",
                "params": {"name": "x_status", "arguments": {}},
            })
            self.assertFalse(leg["result"]["isError"])
            # Unknown compact action fails cleanly
            bad = app.dispatch_tool("cavalier_social", {"action": "nonexistent"})
            self.assertFalse(bad["ok"])

    def test_mcp_window_override_and_stage_article(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = CavalierConfig(
                data_dir=Path(td),
                db_path=Path(td) / "cavalier.db",
                media_dir=Path(td) / "media",
                proofs_dir=Path(td) / "proofs",
                profile_dir=Path(td) / "prof",
                audit_log_path=Path(td) / "audit.jsonl",
            )
            app = BridgeApp(cfg)
            app.halt.set_halted(False, "ready")
            out = app.dispatch_tool("cavalier_social", {
                "action": "window_override",
                "args": {"enabled": True, "minutes": 45, "reason": "late reply check"},
            })
            self.assertTrue(out["ok"])
            self.assertTrue(out["active"])
            with mock.patch.object(app, "_mfd_post", return_value=(200, {"ok": True, "staged": True})) as mpost:
                st = app.dispatch_tool("cavalier_social", {
                    "action": "stage_article",
                    "args": {"title": "Test Article", "body": "# Heading\n\nBody"},
                })
            self.assertTrue(st["ok"])
            self.assertEqual(mpost.call_args[0][1]["format_kind"], "article")


if __name__ == "__main__":
    unittest.main()
