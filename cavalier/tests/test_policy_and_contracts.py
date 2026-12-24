"""High-density offline tests covering MCP actions, leak patterns, auth/HALT matrix, and hubs."""

from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from cavalier.bridge.chrome_driver import ChromeXDriver, validate_media_path, validate_x_status_url
from cavalier.bridge.github_tools import handoff_import_media, handoff_list
from cavalier.bridge.hf_tools import hf_audit_model_card, hf_local_inventory
from cavalier.bridge.server import BridgeApp, COMPACT_DISPATCH_MAP, create_server as create_bridge_server
from cavalier.console.apps_deck import get_n8n_status
from cavalier.console.db import CavalierDB
from cavalier.console.focus_hub import get_focus_board
from cavalier.console.hud_director import HudDirector
from cavalier.console.hunts_hub import list_hunts
from cavalier.console.laya_gate import laya_status
from cavalier.console.morning_brief import build_morning_brief
from cavalier.console.oss_worker_routes import list_oss_queue
from cavalier.console.server import ConsoleApp
from cavalier.console.social_engine import score_scout_item
from cavalier.console.updates_hub import get_updates_summary
from cavalier.core.config import CavalierConfig
from cavalier.core.preflight import run_preflight
from cavalier.core.router import PinGate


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
        ("router_bin", "using " + "uai" + "-diffuser"),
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
    cases = [
        ("not_x_its_y_1", "It's not speed, it's latency."),
        ("not_x_its_y_2", "This is not a toy; it's a platform."),
        ("lets_dive_in", "Let's dive in!"),
        ("delve", "We delve deeper into logs."),
        ("delving", "Delving into kernel queues."),
        ("game_changer", "A total game-changer for ops."),
        ("fast_paced", "In today's fast-paced market."),
        ("leverage", "We leverage caching."),
        ("utilize", "We utilize threads."),
        ("seamless", "Seamless integration across nodes."),
        ("excited", "Excited to announce our update."),
        ("hope_helps", "Hope this helps!"),
        ("hashtags", "Great build #ai #llm #rust"),
    ]
    for name, text in cases:
        def _test(self: unittest.TestCase, _t: str = text) -> None:
            res = run_preflight(_t)
            self.assertIn("ai_slop_pattern", res["warnings"], f"Expected slop WARN for: {_t}")
        setattr(TestAiSlopMatrix, f"test_slop_{name}", _test)


class TestAiSlopMatrix(unittest.TestCase):
    pass


_make_slop_tests()


def _make_ai_disclosure_tests() -> None:
    cases = [
        ("bwa", "built" + " with " + "ai"),
        ("mwa", "made" + " with " + "ai"),
        ("aic", "our " + "ai" + " crew"),
        ("ait", "the " + "ai" + " team"),
    ]
    for name, text in cases:
        def _test(self: unittest.TestCase, _t: str = text) -> None:
            res = run_preflight(_t)
            self.assertFalse(res["ok"])
            chk = next(c for c in res["checks"] if c["id"] == "ai_disclosure_gate")
            self.assertEqual(chk["status"], "FAIL")
        setattr(TestAiDisclosureMatrix, f"test_disclosure_{name}", _test)


class TestAiDisclosureMatrix(unittest.TestCase):
    pass


_make_ai_disclosure_tests()


def _make_url_tests() -> None:
    good = [
        ("x_basic", "https://x.com/alice/status/123"),
        ("www_x", "https://www.x.com/bob/status/456789"),
        ("twitter", "https://twitter.com/carol/status/101112"),
        ("www_twitter", "https://www.twitter.com/dan_1/status/999"),
    ]
    bad = [
        ("http_scheme", "http://x.com/alice/status/123"),
        ("wrong_host", "https://notx.com/alice/status/123"),
        ("missing_id", "https://x.com/alice/status/"),
        ("non_numeric_id", "https://x.com/alice/status/xyz"),
        ("profile_only", "https://x.com/alice"),
        ("userinfo", "https://x.com@evil.invalid/alice/status/123"),
        ("custom_port", "https://x.com:9443/alice/status/123"),
        ("js_scheme", "javascript:alert(1)"),
    ]
    for name, url in good:
        def _tg(self: unittest.TestCase, _u: str = url) -> None:
            self.assertTrue(validate_x_status_url(_u)[0])
        setattr(TestUrlAndMediaMatrix, f"test_valid_url_{name}", _tg)
    for name, url in bad:
        def _tb(self: unittest.TestCase, _u: str = url) -> None:
            self.assertFalse(validate_x_status_url(_u)[0])
        setattr(TestUrlAndMediaMatrix, f"test_invalid_url_{name}", _tb)


class TestUrlAndMediaMatrix(unittest.TestCase):
    def test_allowed_extensions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td)
            for ext in (".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov"):
                fp = mdir / f"a{ext}"
                fp.write_bytes(b"data")
                self.assertTrue(validate_media_path(fp.name, mdir)[0])
            for ext in (".exe", ".sh", ".py", ".svg", ".html"):
                fp = mdir / f"bad{ext}"
                fp.write_bytes(b"data")
                self.assertFalse(validate_media_path(fp.name, mdir)[0])


_make_url_tests()


def _make_mcp_dispatch_tests() -> None:
    for tool_name, action_map in COMPACT_DISPATCH_MAP.items():
        for action_name, legacy_name in action_map.items():
            def _t(
                self: unittest.TestCase,
                _tool: str = tool_name,
                _act: str = action_name,
                _leg: str = legacy_name,
            ) -> None:
                with tempfile.TemporaryDirectory() as td:
                    cfg = CavalierConfig(data_dir=Path(td), db_path=Path(td) / "d.db")
                    app = BridgeApp(cfg)
                    app.halt.set_halted(False, "ready")
                    with (
                        mock.patch.object(app, "_mfd_post", return_value=(200, {"ok": True})),
                        mock.patch.object(app, "_mfd_get", return_value=(200, {"ok": True})),
                        mock.patch.object(app.driver, "fetch_mentions", return_value={"ok": True, "items": []}),
                        mock.patch.object(app.driver, "fetch_tweet_comments", return_value={"ok": True, "items": []}),
                        mock.patch.object(app.driver, "search_niche", return_value={"ok": True, "items": []}),
                    ):
                        out = app.dispatch_tool(_tool, {"action": _act, "args": {}})
                    self.assertNotEqual(out.get("error"), "unknown_action", f"Compact {_tool}.{_act} -> {_leg} unmapped")
                    self.assertNotEqual(out.get("error"), "unknown_tool", f"Legacy {_leg} unimplemented")
            setattr(TestMcpActionMap, f"test_map_{tool_name}_{action_name}", _t)


class TestMcpActionMap(unittest.TestCase):
    pass


_make_mcp_dispatch_tests()


class TestBridgeHttpSecurity(unittest.TestCase):
    def test_non_loopback_bind_refused(self) -> None:
        cfg = CavalierConfig(bridge_host="0.0.0.0", bridge_port=0)
        app = BridgeApp(cfg)
        with self.assertRaises(ValueError):
            create_bridge_server(app)

    def test_agent_vs_operator_token_separation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            btok = tdp / "bridge.token"
            otok = tdp / "operator.token"
            btok.write_text("agent-tok-1234", encoding="utf-8")
            otok.write_text("op-tok-9999", encoding="utf-8")
            cfg = CavalierConfig(
                bridge_port=0,
                data_dir=tdp,
                db_path=tdp / "b.db",
                bridge_token_file=btok,
                operator_token_file=otok,
                audit_log_path=tdp / "audit.jsonl",
            )
            app = BridgeApp(cfg)
            app.halt.set_halted(False, "ok")
            srv = create_bridge_server(app)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                def call(method: str, path: str, body=None, tok: str = ""):
                    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    h = {}
                    if tok:
                        h["Authorization"] = f"Bearer {tok}"
                    raw = None
                    if body is not None:
                        raw = json.dumps(body).encode("utf-8")
                        h["Content-Type"] = "application/json"
                    c.request(method, path, body=raw, headers=h)
                    r = c.getresponse()
                    d = r.read()
                    c.close()
                    return r.status, json.loads(d)

                self.assertEqual(call("GET", "/health")[0], 200)
                self.assertEqual(call("GET", "/api/x/status")[0], 401)
                self.assertEqual(call("GET", "/api/x/status", tok="agent-tok-1234")[0], 200)
                # Agent token cannot call operator HTTP override route
                self.assertEqual(
                    call("POST", "/api/x/window-override", {"enabled": True, "minutes": 30}, tok="agent-tok-1234")[0],
                    401,
                )
                # Operator token succeeds
                st_op, body_op = call(
                    "POST", "/api/x/window-override", {"enabled": True, "minutes": 30, "reason": "test"}, tok="op-tok-9999"
                )
                self.assertEqual(st_op, 200)
                self.assertTrue(body_op["active"])
            finally:
                srv.shutdown()
                srv.server_close()


class TestHubsAndHelpers(unittest.TestCase):
    def test_scout_scoring(self) -> None:
        persona = {"repeat_targets": [{"handle": "@peer"}], "skip_authors": ["@bad"]}
        self.assertEqual(score_scout_item({"author_handle": "@bad", "source_text": "hello"}, persona), 0)
        self.assertGreaterEqual(score_scout_item({"author_handle": "@peer", "source_text": "x" * 100}, persona), 80)

    def test_focus_hunts_brief_oss_hud_updates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "hub.db")
            g = db.add_goal("Ship release", "proj-1")
            self.assertEqual(g["status"], "open")
            db.update_goal_status(g["id"], "done")
            self.assertEqual(get_focus_board(db)["goals"][0]["status"], "done")

            db.upsert_opportunity({"slug": "gpu-grant", "title": "GPU Grant", "status": "watching"})
            self.assertEqual(len(list_hunts(db)["opportunities"]), 1)

            db.upsert_comms({"id": "gh-1", "platform": "github", "source_title": "PR #1"})
            self.assertEqual(len(list_oss_queue(db)["items"]), 1)

            brief = build_morning_brief(db, halted=False)
            self.assertTrue(brief["ok"])
            self.assertFalse(brief["halted"])
            self.assertIn("waiting operator approval", brief["summary"])

            hud = HudDirector()
            self.assertFalse(hud.snapshot()["active"])
            hud.direct({"title": "Card A", "kind": "card"})
            self.assertTrue(hud.snapshot()["active"])
            hud.clear()
            self.assertFalse(hud.snapshot()["active"])

            self.assertTrue(get_updates_summary()["ok"])

    def test_laya_and_n8n_offline_graceful(self) -> None:
        cfg = CavalierConfig(laya_url="http://127.0.0.1:9", n8n_url="http://127.0.0.1:9")
        self.assertFalse(laya_status(cfg)["online"])
        self.assertFalse(get_n8n_status(cfg)["online"])

    def test_handoff_and_hf_inventory_helpers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hdir = root / "handoff"
            mdir = root / "media"
            edir = root / "exports"
            cdir = root / "cache"
            for d in (hdir, mdir, edir / "model-a", cdir / "models--org--m1"):
                d.mkdir(parents=True)
            (hdir / "img.png").write_bytes(b"png")
            (edir / "model-a" / "README.md").write_text("---\nlicense: apache-2.0\n---\nClean model card.\n", encoding="utf-8")

            self.assertTrue(handoff_list(hdir)["ok"])
            imp = handoff_import_media(hdir, mdir, "img.png", "imported.png")
            self.assertTrue(imp["ok"])
            self.assertTrue((mdir / "imported.png").is_file())

            inv = hf_local_inventory(edir, cdir)
            self.assertEqual(inv["exports"][0]["name"], "model-a")
            self.assertEqual(inv["cached_models"], ["org/m1"])
            aud = hf_audit_model_card("model-a", export_dir=edir)
            self.assertTrue(aud["ok"])

    def test_console_rejects_non_loopback_bind(self) -> None:
        from cavalier.console.server import create_server as create_console_server
        with tempfile.TemporaryDirectory() as td:
            cfg = CavalierConfig(mfd_host="0.0.0.0", data_dir=Path(td), db_path=Path(td) / "c.db")
            app = ConsoleApp(cfg)
            with self.assertRaises(ValueError):
                create_console_server(app)

    def test_pin_gate_rejects_short_pin(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pg = PinGate(Path(td) / "pin.json")
            with self.assertRaises(ValueError):
                pg.set_pin("12")

    def test_chrome_driver_status_dict(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = ChromeXDriver(profile_dir=Path(td), media_dir=Path(td), proofs_dir=Path(td), cdp_port=9)
            st = d.status_dict()
            self.assertEqual(st["session_state"], "UNCHECKED")
            self.assertFalse(st["cdp_alive"])


if __name__ == "__main__":
    unittest.main()
