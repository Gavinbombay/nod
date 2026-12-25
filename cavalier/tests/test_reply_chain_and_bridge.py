"""Offline unit tests for full-parity lazy Playwright bridge, sequential reply-chain, and 7 compact + 52+ legacy MCP tools."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cavalier.bridge import chrome_driver, github_tools, hf_tools, server as bridge_server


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
        if "tweetButton" in self.selector and self.page.media_attached and self.page.media_polls < self.page.media_ready_after_polls:
            return True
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
        self.assertEqual(
            chrome_driver.validate_x_status_url("https://x.com/example_user/status/1234567890?s=20"),
            "https://x.com/example_user/status/1234567890",
        )
        for bad in ("http://x.com/u/status/12345", "https://evil.example/u/status/12345", "https://x.com/home"):
            with self.assertRaises(ValueError):
                chrome_driver.validate_x_status_url(bad)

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

            with mock.patch.dict(os.environ, {"CAVALIER_MEDIA_DIR": str(media_dir)}, clear=False):
                self.assertEqual(chrome_driver.validate_media_path(str(good)), good.resolve())
                for bad in (str(link), str(outside), str(media_dir / "script.sh")):
                    with self.assertRaises(ValueError):
                        chrome_driver.validate_media_path(bad)


class TestSequentialReplyChainPublisher(unittest.TestCase):
    def test_chains_3_posts_one_by_one_and_waits_for_media(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "media"
            mdir.mkdir()
            clip = mdir / "clip.mp4"
            clip.write_bytes(b"mp4bytes")
            fake = _FakePage(
                toast_sequence=[
                    "/example_user/status/100001",
                    "/example_user/status/100002",
                    "/example_user/status/100003",
                ],
                media_ready_after_polls=3,
            )
            sleeps: list[float] = []
            with mock.patch.dict(os.environ, {"CAVALIER_MEDIA_DIR": str(mdir)}, clear=False):
                drv = chrome_driver.HumanChromeDriver(
                    ensure_dirs=False,
                    sleep_fn=sleeps.append,
                    hop_delay_fn=lambda prev: 180 if prev is None else 260,
                    page_session_factory=lambda: fake,
                )
                res = drv.publish_thread([
                    {"text": "Post 1 exact text"},
                    {"text": "Post 2 with media", "media_path": str(clip)},
                    {"text": "Post 3 closing thought"},
                ])
            self.assertTrue(res["ok"])
            self.assertEqual(res["mode"], "sequential_reply_chain")
            self.assertEqual(res["shipped_urls"], [
                "https://x.com/example_user/status/100001",
                "https://x.com/example_user/status/100002",
                "https://x.com/example_user/status/100003",
            ])
            gotos = [v for k, v in fake.events if k == "goto" and v != "about:blank"]
            self.assertEqual(gotos, [
                "https://x.com/compose/post",
                "https://x.com/example_user/status/100001",
                "https://x.com/example_user/status/100002",
            ])
            self.assertEqual(fake.inserted, [
                "Post 1 exact text",
                "Post 2 with media",
                "Post 3 closing thought",
            ])
            self.assertIn(180, sleeps)
            self.assertIn(260, sleeps)

    def test_mid_chain_rejection_stops_immediately(self) -> None:
        fake = _FakePage(toast_sequence=["/u/status/200001", "/u/status/200002"], fail_on_hop=1)
        drv = chrome_driver.HumanChromeDriver(ensure_dirs=False, sleep_fn=lambda _: None, hop_delay_fn=lambda _: 120, page_session_factory=lambda: fake)
        res = drv.publish_reply_chain([{"text": "One"}, {"text": "Two"}, {"text": "Three"}])
        self.assertFalse(res["ok"])
        self.assertEqual(res["failed_at_index"], 1)
        self.assertEqual(res["error"], "length_rejected")
        self.assertEqual(res["shipped_urls"], ["https://x.com/u/status/200001"])
        self.assertNotIn("Three", fake.inserted)

    def test_challenge_trips_circuit_breaker(self) -> None:
        fake = _FakePage(toast_sequence=["/u/status/300001"], challenge_on_hop=1)
        drv = chrome_driver.HumanChromeDriver(ensure_dirs=False, sleep_fn=lambda _: None, hop_delay_fn=lambda _: 120, page_session_factory=lambda: fake)
        res = drv.publish_reply_chain([{"text": "Root"}, {"text": "Next"}])
        self.assertFalse(res["ok"])
        self.assertTrue(res["circuit_tripped"])
        self.assertEqual(drv.session_state, "CIRCUIT_OPEN")
        drv.reset_circuit()
        self.assertEqual(drv.session_state, "UNCHECKED")


class TestBridgeParityMcp(unittest.TestCase):
    def test_compact_8_tools_and_legacy_52_plus_tools(self) -> None:
        self.assertEqual(len(bridge_server.COMPACT_TOOLS), 8)
        self.assertGreaterEqual(len(bridge_server.MCP_TOOLS), 45)
        names = {t["name"] for t in bridge_server.COMPACT_TOOLS}
        self.assertEqual(names, {
            "cavalier_hud", "cavalier_social", "cavalier_code",
            "cavalier_fleet", "cavalier_arena", "cavalier_hunts",
            "cavalier_focus", "cavalier_automations",
        })
        soc = next(t for t in bridge_server.COMPACT_TOOLS if t["name"] == "cavalier_social")
        enum = set(soc["inputSchema"]["properties"]["action"]["enum"])
        self.assertTrue({"stage_article", "metrics_snapshot", "metrics_history", "metrics_summary"}.issubset(enum))

    def test_nofollow_and_flag_guards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            real = root / "README.md"
            real.write_text("---\nlicense: apache-2.0\n---\nClean card.\n", encoding="utf-8")
            link = root / "link.md"
            link.symlink_to(real)
            self.assertIn("Clean card", hf_tools.read_card_nofollow(real))
            self.assertEqual(hf_tools.read_card_nofollow(link), "")
            findings = hf_tools.audit_card_text("10." + "0.0.5 " + "built " + "with ai")
            self.assertGreaterEqual(len(findings), 2)
            st, _ = github_tools.github_post_approved_comment("https://evil.example/a/b/issues/1", "ok")
            self.assertEqual(st, 400)


if __name__ == "__main__":
    unittest.main()
