"""Offline unit tests for cavalier.core.config, halt, http_pool, and router."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from cavalier.core.config import CavalierConfig, load_persona, public_persona_view
from cavalier.core.halt import HaltManager
from cavalier.core.http_pool import LoopbackClient, parallel_fetch
from cavalier.core.router import (
    HttpRouter,
    PinGate,
    SECURITY_CSP,
    drain_request_body,
    extract_client_ip,
)


class TestConfigAndPersona(unittest.TestCase):
    def test_defaults_when_env_unset(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            cfg = CavalierConfig.from_env()
        self.assertEqual(cfg.mfd_port, 5845)
        self.assertEqual(cfg.bridge_port, 5843)
        self.assertEqual(cfg.timezone, "America/St_Johns")
        self.assertEqual(cfg.persona["handle"], "@example_builder")
        self.assertEqual(cfg.static_dir.name, "ui")

    def test_load_persona_missing_file_falls_back(self) -> None:
        p = load_persona("/tmp/nonexistent-persona-file-xyz.json")
        self.assertEqual(p["handle"], "@example_builder")
        self.assertEqual(p["repeat_targets"], [])

    def test_load_persona_merges_valid_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fp = Path(td) / "persona.json"
            fp.write_text(json.dumps({
                "handle": "@custom_dev",
                "display_name": "Custom Dev",
                "banned_terms": ["secret-term-1"],
                "repeat_targets": [{"handle": "@peer_a", "name": "Peer A"}],
                "brand_rules": {"link_drop_daily_cap": 3},
            }), encoding="utf-8")
            p = load_persona(fp)
        self.assertEqual(p["handle"], "@custom_dev")
        self.assertEqual(p["brand_rules"]["link_drop_daily_cap"], 3)
        self.assertEqual(p["brand_rules"]["max_images_per_x_post"], 1)
        pub = public_persona_view(p)
        self.assertNotIn("banned_terms", pub)
        self.assertNotIn("skip_authors", pub)
        self.assertEqual(pub["repeat_targets"][0]["handle"], "@peer_a")

    def test_load_persona_invalid_json_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fp = Path(td) / "bad.json"
            fp.write_text("{not-json", encoding="utf-8")
            p = load_persona(fp)
        self.assertEqual(p["handle"], "@example_builder")

    def test_config_from_env_overrides_ports_and_urls(self) -> None:
        env = {
            "CAVALIER_MFD_PORT": "6100",
            "CAVALIER_BRIDGE_PORT": "6101",
            "CAVALIER_NOD_URL": "http://127.0.0.1:6102/",
            "CAVALIER_TIMEZONE": "UTC",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            cfg = CavalierConfig.from_env()
        self.assertEqual(cfg.mfd_port, 6100)
        self.assertEqual(cfg.bridge_port, 6101)
        self.assertEqual(cfg.nod_url, "http://127.0.0.1:6102")
        self.assertEqual(cfg.timezone, "UTC")


class TestHaltManager(unittest.TestCase):
    def test_unconfigured_is_not_halted(self) -> None:
        hm = HaltManager()
        self.assertFalse(hm.is_halted())

    def test_missing_configured_db_fails_closed(self) -> None:
        hm = HaltManager(db_path="/tmp/does-not-exist-cavalier-halt.db")
        self.assertTrue(hm.is_halted())

    def test_sqlite_halt_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "halt.db"
            flag = Path(td) / "HALT"
            hm = HaltManager(db_path=db, halt_file=flag)
            hm.set_halted(False, "init")
            self.assertFalse(hm.is_halted())
            self.assertFalse(flag.exists())
            hm.set_halted(True, "manual stop")
            self.assertTrue(hm.is_halted())
            self.assertTrue(flag.exists())
            self.assertEqual(hm.state()["reason"], "manual stop")
            hm.set_halted(False, "resume")
            self.assertFalse(hm.is_halted())
            self.assertFalse(flag.exists())

    def test_corrupt_db_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "corrupt.db"
            db.write_bytes(b"not a sqlite db")
            hm = HaltManager(db_path=db)
            self.assertTrue(hm.is_halted())

    def test_halt_file_alone_halts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            flag = Path(td) / "HALT"
            flag.write_text("1\n", encoding="utf-8")
            hm = HaltManager(halt_file=flag)
            self.assertTrue(hm.is_halted())

    def test_missing_system_state_table_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "empty.db"
            conn = sqlite3.connect(str(db))
            conn.execute("CREATE TABLE other (x INTEGER)")
            conn.close()
            hm = HaltManager(db_path=db)
            self.assertTrue(hm.is_halted())


class TestHttpPool(unittest.TestCase):
    def test_blocks_non_loopback_host(self) -> None:
        cli = LoopbackClient(loopback_only=True)
        st, body = cli.request_json("GET", "https://example.invalid/test")
        self.assertEqual(st, 400)
        self.assertEqual(body["error"], "non_loopback_host_blocked")

    def test_blocks_invalid_scheme(self) -> None:
        cli = LoopbackClient()
        st, body = cli.request_json("GET", "file:///etc/passwd")
        self.assertEqual(st, 400)
        self.assertEqual(body["error"], "invalid_scheme")

    def test_blocks_3xx_redirect_and_enforces_size_cap(self) -> None:
        class H(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):
                if self.path == "/redir":
                    self.send_response(302)
                    self.send_header("Location", "http://127.0.0.1:9/evil")
                    self.end_headers()
                    return
                if self.path == "/big":
                    data = b'{"x":"' + (b"a" * 5000) + b'"}'
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                data = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        srv = HTTPServer(("127.0.0.1", 0), H)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            cli = LoopbackClient(max_bytes=1024, block_redirects=True, loopback_only=True)
            st_ok, ok_body = cli.request_json("GET", f"http://127.0.0.1:{port}/ok")
            self.assertEqual(st_ok, 200)
            self.assertTrue(ok_body["ok"])
            st_r, r_body = cli.request_json("GET", f"http://127.0.0.1:{port}/redir")
            self.assertEqual(st_r, 502)
            self.assertEqual(r_body["error"], "redirect_blocked")
            st_b, b_body = cli.request_json("GET", f"http://127.0.0.1:{port}/big")
            self.assertEqual(st_b, 502)
            self.assertEqual(b_body["error"], "response_too_large")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_parallel_fetch_runs_concurrently(self) -> None:
        def slow(val: str) -> str:
            time.sleep(0.08)
            return val

        t0 = time.monotonic()
        res = parallel_fetch({f"k{i}": (lambda i=i: slow(f"v{i}")) for i in range(6)}, max_workers=6)
        elapsed = time.monotonic() - t0
        self.assertEqual(len(res), 6)
        self.assertEqual(res["k0"], "v0")
        self.assertLess(elapsed, 0.35)

    def test_parallel_fetch_isolates_exception(self) -> None:
        def boom():
            raise RuntimeError("kaboom")

        res = parallel_fetch({"ok": lambda: 42, "bad": boom})
        self.assertEqual(res["ok"], 42)
        self.assertEqual(res["bad"]["error"], "task_failed")


class TestRouterAndPinGate(unittest.TestCase):
    def test_extract_client_ip_prefers_x_real_ip_on_loopback(self) -> None:
        self.assertEqual(extract_client_ip({"X-Real-IP": "198.51.100.7"}, "127.0.0.1"), "198.51.100.7")
        self.assertEqual(extract_client_ip({"X-Forwarded-For": "203.0.113.1, 198.51.100.9"}, "127.0.0.1"), "198.51.100.9")
        self.assertEqual(extract_client_ip({"X-Real-IP": "198.51.100.7"}, "203.0.113.5"), "203.0.113.5")

    def test_drain_request_body_consumes_exact_bytes(self) -> None:
        buf = io.BytesIO(b"hello world!NEXT")
        drained = drain_request_body(buf, {"Content-Length": "12"})
        self.assertTrue(drained)
        self.assertEqual(buf.read(), b"NEXT")

    def test_drain_request_body_rejects_huge_length(self) -> None:
        buf = io.BytesIO(b"")
        self.assertFalse(drain_request_body(buf, {"Content-Length": str(50 * 1024 * 1024)}, max_drain=1024))

    def test_router_drains_body_on_401_and_413_and_423(self) -> None:
        r = HttpRouter()

        @r.route("POST", r"/api/mut", auth="pin", halt_guarded=True, max_bytes=1024)
        def _mut(ctx):
            return 200, {"ok": True, "echo": ctx.body}

        # 401 drain
        payload = b'{"a":1}'
        buf = io.BytesIO(payload + b"TRAIL")
        resp, should_close = r.dispatch(
            method="POST", path="/api/mut", query={},
            headers={"Content-Length": str(len(payload)), "Sec-Fetch-Site": "same-origin"},
            remote_addr="127.0.0.1", rfile=buf,
            is_pin_auth=lambda: False, is_bridge_auth=lambda: False,
            is_operator_auth=lambda: False, is_halted=lambda: False,
        )
        self.assertEqual(resp.status, 401)
        self.assertFalse(should_close)
        self.assertEqual(buf.read(), b"TRAIL")
        hdrs = dict(resp.headers)
        self.assertEqual(hdrs["X-Content-Type-Options"], "nosniff")
        self.assertEqual(hdrs["X-Frame-Options"], "DENY")
        self.assertEqual(hdrs["Content-Security-Policy"], SECURITY_CSP)

        # 423 HALT drain
        buf2 = io.BytesIO(payload + b"AFTER")
        resp2, sc2 = r.dispatch(
            method="POST", path="/api/mut", query={},
            headers={"Content-Length": str(len(payload))},
            remote_addr="127.0.0.1", rfile=buf2,
            is_pin_auth=lambda: True, is_bridge_auth=lambda: False,
            is_operator_auth=lambda: False, is_halted=lambda: True,
        )
        self.assertEqual(resp2.status, 423)
        self.assertFalse(sc2)
        self.assertEqual(buf2.read(), b"AFTER")

        # 413 drain
        big = b"x" * 2048
        buf3 = io.BytesIO(big + b"END")
        resp3, sc3 = r.dispatch(
            method="POST", path="/api/mut", query={},
            headers={"Content-Length": str(len(big))},
            remote_addr="127.0.0.1", rfile=buf3,
            is_pin_auth=lambda: True, is_bridge_auth=lambda: False,
            is_operator_auth=lambda: False, is_halted=lambda: False,
        )
        self.assertEqual(resp3.status, 413)
        self.assertFalse(sc3)
        self.assertEqual(buf3.read(), b"END")

    def test_pin_gate_lockout_and_session_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            gate = PinGate(Path(td) / "pin.json", max_attempts=3, lockout_secs=60)
            gate.set_pin("2468", iterations=10_000)
            self.assertTrue(gate.is_configured())
            for _ in range(3):
                ok, err, _ = gate.verify_pin("0000", "198.51.100.1")
                self.assertFalse(ok)
                self.assertEqual(err, "invalid_pin")
            ok_lock, err_lock, rem = gate.verify_pin("2468", "198.51.100.1")
            self.assertFalse(ok_lock)
            self.assertEqual(err_lock, "locked_out")
            self.assertGreater(rem, 0)
            # Different IP is unaffected
            ok_other, tok, _ = gate.verify_pin("2468", "198.51.100.2")
            self.assertTrue(ok_other)
            self.assertTrue(gate.verify_session_token(tok))
            gate.revoke_session(tok)
            self.assertFalse(gate.verify_session_token(tok))

    def test_router_invalid_json_returns_400(self) -> None:
        r = HttpRouter()

        @r.route("POST", r"/api/x", auth="public")
        def _x(ctx):
            return 200, {"ok": True}

        raw = b"[1,2,3]"
        resp, _ = r.dispatch(
            method="POST", path="/api/x", query={},
            headers={"Content-Length": str(len(raw)), "Content-Type": "application/json"},
            remote_addr="127.0.0.1", rfile=io.BytesIO(raw),
            is_pin_auth=lambda: False, is_bridge_auth=lambda: False,
            is_operator_auth=lambda: False, is_halted=lambda: False,
        )
        self.assertEqual(resp.status, 400)
        self.assertEqual(resp.payload["error"], "invalid_json")

    def test_router_path_param_extraction(self) -> None:
        r = HttpRouter()

        @r.route("GET", r"/api/items/(?P<item_id>[a-z0-9-]+)", auth="public")
        def _get(ctx):
            return 200, {"id": ctx.params["item_id"]}

        resp, _ = r.dispatch(
            method="GET", path="/api/items/abc-123", query={}, headers={},
            remote_addr="127.0.0.1", rfile=io.BytesIO(b""),
            is_pin_auth=lambda: False, is_bridge_auth=lambda: False,
            is_operator_auth=lambda: False, is_halted=lambda: False,
        )
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.payload["id"], "abc-123")


if __name__ == "__main__":
    unittest.main()
