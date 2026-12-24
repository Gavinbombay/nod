"""Targeted regression tests for SEC-01 through SEC-08 against the full-parity port."""

from __future__ import annotations

import http.client
import io
import json
import tempfile
import threading
import unittest
from http.client import HTTPMessage
from pathlib import Path
from unittest import mock

from cavalier.bridge import github_tools, server as bridge_server
from cavalier.console import server as console_server, social_engine
from cavalier.core.router import HttpRouter


class TestSec01FramingAndMediaTypes(unittest.TestCase):
    def _router(self) -> HttpRouter:
        r = HttpRouter()

        @r.route("POST", r"/api/upload", auth="public", max_bytes=4096)
        def _up(ctx):
            return 200, {"ok": True, "size": len(ctx.raw_body)}

        return r

    def test_rejects_transfer_encoding_with_close(self) -> None:
        hdrs = HTTPMessage()
        hdrs.add_header("Transfer-Encoding", "chunked")
        hdrs.add_header("Content-Length", "5")
        resp, should_close = self._router().dispatch(
            method="POST", path="/api/upload", query={}, headers=hdrs,
            remote_addr="127.0.0.1", rfile=io.BytesIO(b"5\r\nhello\r\n0\r\n\r\n"),
            is_pin_auth=lambda: True, is_bridge_auth=lambda: False,
            is_operator_auth=lambda: False, is_halted=lambda: False,
        )
        self.assertEqual(resp.status, 400)
        self.assertTrue(should_close)

    def test_rejects_duplicate_and_comma_content_length(self) -> None:
        hdrs1 = HTTPMessage()
        hdrs1.add_header("Content-Length", "4")
        hdrs1.add_header("Content-Length", "10")
        resp1, sc1 = self._router().dispatch(
            method="POST", path="/api/upload", query={}, headers=hdrs1,
            remote_addr="127.0.0.1", rfile=io.BytesIO(b"abcd"),
            is_pin_auth=lambda: True, is_bridge_auth=lambda: False,
            is_operator_auth=lambda: False, is_halted=lambda: False,
        )
        self.assertEqual(resp1.status, 400)
        self.assertTrue(sc1)

        hdrs2 = HTTPMessage()
        hdrs2.add_header("Content-Length", "4, 4")
        resp2, sc2 = self._router().dispatch(
            method="POST", path="/api/upload", query={}, headers=hdrs2,
            remote_addr="127.0.0.1", rfile=io.BytesIO(b"abcd"),
            is_pin_auth=lambda: True, is_bridge_auth=lambda: False,
            is_operator_auth=lambda: False, is_halted=lambda: False,
        )
        self.assertEqual(resp2.status, 400)
        self.assertTrue(sc2)

    def test_skips_json_parse_for_image_and_video(self) -> None:
        for ctype in ("image/png", "video/mp4", "application/octet-stream"):
            raw = b"\x89PNG\r\n\x1a\nraw"
            hdrs = HTTPMessage()
            hdrs.add_header("Content-Type", ctype)
            hdrs.add_header("Content-Length", str(len(raw)))
            resp, sc = self._router().dispatch(
                method="POST", path="/api/upload", query={}, headers=hdrs,
                remote_addr="127.0.0.1", rfile=io.BytesIO(raw),
                is_pin_auth=lambda: True, is_bridge_auth=lambda: False,
                is_operator_auth=lambda: False, is_halted=lambda: False,
            )
            self.assertEqual(resp.status, 200, ctype)
            self.assertFalse(sc)


class TestSec02To04And07ConsoleHardening(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        td = Path(self._td.name)
        ui = td / "ui"
        ui.mkdir()
        (ui / "index.html").write_text("<h1>UI</h1>", encoding="utf-8")
        mdir = td / "media"
        mdir.mkdir()
        (mdir / "legacy.html").write_text("<script>1</script>", encoding="utf-8")
        btok = td / "bridge.token"
        btok.write_text("bridge-tok-sec", encoding="utf-8")
        self._env = mock.patch.dict(
            "os.environ",
            {
                "CAVALIER_MFD_PIN": "246810",
                "CAVALIER_X_TOKEN_FILE": str(btok),
                "CAVALIER_MEDIA_DIR": str(mdir),
                "CAVALIER_DISABLE_BACKGROUND_WORKERS": "1",
            },
            clear=False,
        )
        self._env.start()
        self._tok_patch = mock.patch.object(social_engine, "X_BRIDGE_TOKEN_FILE", btok)
        self._tok_patch.start()
        self.app = console_server.CavalierApp(
            db_path=td / "c.db",
            pin_json_path=td / "pin.json",
            pin_ref_path=td / "pin.txt",
            static_dir=ui,
        )
        self.app.media_dir = mdir
        self.srv = console_server.ThreadingHTTPServer(("127.0.0.1", 0), console_server.make_handler(self.app))
        self.port = self.srv.server_address[1]
        self._th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self._th.start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self._tok_patch.stop()
        self._env.stop()
        self._td.cleanup()

    def _call(self, method: str, path: str, body=None, headers=None, raw_bytes: bytes | None = None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = dict(headers or {})
        payload = raw_bytes
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            h.setdefault("Content-Type", "application/json")
        c.request(method, path, body=payload, headers=h)
        r = c.getresponse()
        data = r.read()
        rh = {k.lower(): v for k, v in r.getheaders()}
        c.close()
        return r.status, rh, data

    def _pin_cookie(self) -> str:
        st, rh, _ = self._call("POST", "/api/auth/unlock", {"pin": "246810"})
        self.assertEqual(st, 200)
        return rh["set-cookie"].split(";")[0]

    def test_sec02_bulk_archive_rejects_non_archived_status(self) -> None:
        res = self.app.db.ingest_social_items([{"text": "draft", "status": "SAVED"}])
        iid = res["ids"][0]
        for bad in ("QUEUED", "SCHEDULED", "SHIPPED", "APPROVED", "PASSED"):
            st, _, _ = self._call(
                "POST", "/api/social/bulk-archive",
                {"ids": [iid], "status": bad},
                headers={"X-Cavalier-Bridge-Token": "bridge-tok-sec"},
            )
            self.assertEqual(st, 400, bad)

    def test_sec03_non_pin_new_and_ingest_cannot_forge(self) -> None:
        st, _, data = self._call(
            "POST", "/api/social/new",
            {"text": "bridge draft", "status": "QUEUED", "final_text": "forged", "approval_receipt": {"ok": True}},
            headers={"X-Cavalier-Bridge-Token": "bridge-tok-sec"},
        )
        self.assertEqual(st, 200)
        item = json.loads(data)["item"]
        self.assertNotIn(item["status"], ("QUEUED", "SCHEDULED", "SHIPPED", "APPROVED"))
        self.assertEqual(item["final_text"], "")

        cookie = self._pin_cookie()
        st_pf, _, _ = self._call(
            "POST", "/api/social/new",
            {"text": "bad\u2014dash", "status": "QUEUED"},
            headers={"Cookie": cookie},
        )
        self.assertEqual(st_pf, 409)

    def test_sec04_comms_ingest_cannot_overwrite_terminal_rows(self) -> None:
        st, _, data = self._call(
            "POST", "/api/comms/ingest",
            {"id": "CM-SEC1", "source_body": "hello", "draft_text": "init", "status": "APPROVED", "approval_receipt": {"x": 1}},
            headers={"X-Cavalier-Bridge-Token": "bridge-tok-sec"},
        )
        self.assertEqual(st, 201)
        row = json.loads(data)["item"]
        self.assertEqual(row["status"], "PENDING")
        # Simulate terminal state APPROVED directly
        conn = self.app.db._connect()
        conn.execute("UPDATE comms_items SET status = 'APPROVED' WHERE id = 'CM-SEC1'")
        conn.commit()
        conn.close()
        st2, _, data2 = self._call(
            "POST", "/api/comms/ingest",
            {"id": "CM-SEC1", "source_body": "tamper", "draft_text": "tampered", "status": "PENDING"},
            headers={"X-Cavalier-Bridge-Token": "bridge-tok-sec"},
        )
        self.assertEqual(st2, 201)
        row2 = json.loads(data2)["item"]
        self.assertEqual(row2["status"], "APPROVED")
        self.assertEqual(row2["draft_text"], "init")

    def test_sec07_media_extension_and_attachment_header(self) -> None:
        cookie = self._pin_cookie()
        for bad in ("a.html", "b.svg", "c.js", "d.bin"):
            st, _, _ = self._call(
                "POST", "/api/social/media/upload",
                raw_bytes=b"abc",
                headers={"Cookie": cookie, "X-Filename": bad, "Content-Type": "application/octet-stream"},
            )
            self.assertEqual(st, 400, bad)
        _, rh, _ = self._call("GET", "/api/social/media/legacy.html", headers={"Cookie": cookie})
        self.assertEqual(rh.get("content-disposition"), "attachment")


class TestSec05_06_08FullBridgeHardening(unittest.TestCase):
    def test_sec05_handoff_import_operator_only_and_excl(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hdir = root / "handoff"
            mdir = root / "media"
            hdir.mkdir()
            mdir.mkdir()
            (hdir / "src.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82")
            with (
                mock.patch.object(github_tools, "HANDOFF_ROOT", hdir.resolve()),
                mock.patch.object(github_tools, "MEDIA_DIR", mdir),
            ):
                res_bad = github_tools.handoff_import_media("src.png", "evil.html")
                self.assertFalse(res_bad["ok"])
                res_ok = github_tools.handoff_import_media("src.png", "clean.png")
                self.assertTrue(res_ok["ok"])
                # O_EXCL rejects overwrite
                res_dup = github_tools.handoff_import_media("src.png", "clean.png")
                self.assertFalse(res_dup["ok"])

            app = bridge_server.BridgeApp()
            rpc_agent = app.handle_mcp(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "handoff_import_media", "arguments": {"rel_path": "src.png"}}},
                auth_scope="agent",
            )
            self.assertIn("operator_required", json.dumps(rpc_agent))

    def test_sec06_bridge_id_validation(self) -> None:
        app = bridge_server.BridgeApp()
        with mock.patch.object(bridge_server, "_post_mfd_internal") as mp:
            r1 = app.handle_mcp(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "social_update_post", "arguments": {"item_id": "../../halt", "text": "x"}}},
                auth_scope="agent",
            )
            self.assertIn("invalid_id", json.dumps(r1))
            r2 = bridge_server._focus_mcp("complete_goal", {"id": "1/../../halt"})
            self.assertEqual(r2["error"], "invalid_goal")
            mp.assert_not_called()

    def test_sec08_metrics_override_operator_only_and_health_parity(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dbp = Path(td) / "b.db"
            btok = Path(td) / "bridge.token"
            otok = Path(td) / "op.token"
            btok.write_text("agent-t", encoding="utf-8")
            otok.write_text("op-t", encoding="utf-8")
            with mock.patch.dict(
                "os.environ",
                {"CAVALIER_DB_PATH": str(dbp), "CAVALIER_X_TOKEN_FILE": str(btok), "CAVALIER_X_OPERATOR_TOKEN_FILE": str(otok)},
                clear=False,
            ):
                app = bridge_server.BridgeApp()
                app.token = "agent-t"
                app.operator_token = "op-t"
                r_ag = app.handle_mcp(
                    {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "metrics_snapshot", "arguments": {"surfaces": ["x"], "override_data": {"x": {"followers": 999}}}}},
                    auth_scope="agent",
                )
                self.assertIn("unavailable", json.dumps(r_ag))
                r_op = app.handle_mcp(
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "metrics_snapshot", "arguments": {"surfaces": ["x"], "override_data": {"x": {"followers": 42}}}}},
                    auth_scope="operator",
                )
                self.assertIn("42", json.dumps(r_op))

                # Verify /health parity
                srv = bridge_server.ThreadingHTTPServer(("127.0.0.1", 0), bridge_server.make_handler(app))
                port = srv.server_address[1]
                t = threading.Thread(target=srv.serve_forever, daemon=True)
                t.start()
                try:
                    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    c.request("GET", "/health")
                    h = json.loads(c.getresponse().read())
                    c.close()
                    self.assertEqual(h["mcp_mode"], "compact")
                    self.assertEqual(h["exposed_tool_count"], 7)
                    self.assertTrue(h["token_split"])
                finally:
                    srv.shutdown()
                    srv.server_close()


if __name__ == "__main__":
    unittest.main()
