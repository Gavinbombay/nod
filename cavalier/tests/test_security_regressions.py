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
                    self.assertEqual(h["exposed_tool_count"], 8)
                    self.assertTrue(h["token_split"])
                finally:
                    srv.shutdown()
                    srv.server_close()


class TestMuse2ParityRegressions(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        td = Path(self._td.name)
        ui = td / "ui"
        ui.mkdir()
        (ui / "index.html").write_text("<h1>UI</h1>", encoding="utf-8")
        mdir = td / "media"
        mdir.mkdir()
        btok = td / "bridge.token"
        btok.write_text("bridge-tok-m2", encoding="utf-8")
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
        from cavalier.console import social_engine
        self._tok_patch = mock.patch.object(social_engine, "X_BRIDGE_TOKEN_FILE", btok)
        self._tok_patch.start()
        self.app = console_server.CavalierApp(
            db_path=td / "m2.db",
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

    def _call(self, method: str, path: str, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = dict(headers or {})
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        if payload is not None:
            h.setdefault("Content-Type", "application/json")
        c.request(method, path, body=payload, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, json.loads(data) if data else {}

    def test_w2_01_bridge_save_reply_blocks_queued_and_halted(self) -> None:
        res = self.app.db.ingest_social_items([{"kind": "studio", "text": "orig", "status": "SAVED"}], allow_privileged=True)
        iid = res["ids"][0]
        self.app.db.update_social_item(iid, {"status": "QUEUED", "final_text": "approved"})
        st, body = self._call(
            "POST", f"/api/social/{iid}/save-reply",
            {"user_reply": "tampered"},
            headers={"X-Cavalier-Bridge-Token": "bridge-tok-m2"},
        )
        self.assertEqual(st, 409)
        self.assertEqual(body["error"], "item_locked")
        self.assertEqual(self.app.db.get_social_item(iid)["final_text"], "approved")

        # HALT=1 blocks bridge edit even on SAVED draft
        res2 = self.app.db.ingest_social_items([{"kind": "studio", "text": "draft", "status": "SAVED"}])
        iid2 = res2["ids"][0]
        self.app.db.set_halted(True, "pause")
        st_h, _ = self._call(
            "POST", f"/api/social/{iid2}/save-reply",
            {"user_reply": "edit while halted"},
            headers={"X-Cavalier-Bridge-Token": "bridge-tok-m2"},
        )
        self.assertEqual(st_h, 423)
        self.app.db.set_halted(False, "resume")

    def test_w2_02_reorder_checks_thread_membership_and_locked_status(self) -> None:
        r1 = self.app.db.ingest_social_items([
            {"kind": "studio", "niche_tag": "thread-a", "user_reply": "a1", "status": "SAVED"},
            {"kind": "studio", "niche_tag": "thread-b", "user_reply": "b1", "status": "SAVED"},
        ])
        id_a, id_b = r1["ids"][0], r1["ids"][1]
        st_m, b_m = self._call(
            "POST", "/api/social/thread/reorder",
            {"thread_key": "thread-a", "ordered_ids": [id_a], "edits": {id_b: {"user_reply": "hijack"}}},
            headers={"X-Cavalier-Bridge-Token": "bridge-tok-m2"},
        )
        self.assertEqual(st_m, 403)
        self.assertEqual(b_m["error"], "thread_membership_mismatch")
        self.assertEqual(self.app.db.get_social_item(id_b)["user_reply"], "b1")

    def test_w3_01_and_w3_03_terminal_state_guards(self) -> None:
        r = self.app.db.ingest_social_items([{"kind": "studio", "user_reply": "shipped", "status": "SAVED"}])
        iid = r["ids"][0]
        self.app.db.update_social_item(iid, {"status": "SHIPPED"})
        self.assertIsNone(self.app.db.update_social_item(iid, {"user_reply": "rewritten"}))
        self.assertEqual(self.app.db.get_social_item(iid)["status"], "SHIPPED")

        c = self.app.db.ingest_comms({"id": "CM-TERM", "source_body": "hi", "draft_text": "d1"})
        self.assertEqual(c["status"], "PENDING")
        self.app.db.set_comms_status("CM-TERM", "APPROVED")
        self.assertIsNone(self.app.db.update_comms_draft("CM-TERM", "tamper"))
        self.assertIsNone(self.app.db.set_comms_status("CM-TERM", "PENDING"))

    def test_w3_04_laya_fails_closed_on_missing_keys(self) -> None:
        from cavalier.console import laya_gate, social_engine

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({"answers": []}).encode("utf-8")

        with tempfile.TemporaryDirectory() as td:
            tf = Path(td) / "laya.token"
            tf.write_text("tok", encoding="utf-8")
            with (
                mock.patch.object(laya_gate, "enabled", return_value=True),
                mock.patch.object(social_engine, "LAYA_TOKEN_FILE", tf),
                mock.patch("urllib.request.urlopen", return_value=_FakeResp()),
            ):
                out = social_engine._run_laya_safety_check("hello")
        self.assertTrue(out["ok"])
        self.assertEqual(out["verdict"], "REVIEW")

    def test_w4_01_nod_api_blocks_traversal(self) -> None:
        from cavalier.console import nod_bridge
        st1, _ = nod_bridge.nod_api("GET", "/api/../etc/passwd")
        st2, _ = nod_bridge.nod_api("GET", "/api/foo\\bar")
        self.assertEqual(st1, 400)
        self.assertEqual(st2, 400)

    def test_w6_01_w6_02_w6_03_w6_04_bridge_fixes(self) -> None:
        # W6-03: _hunt_https no longer raises NameError
        self.assertIsNone(bridge_server._hunt_https("https://127.0.0.1/bad"))
        self.assertEqual(bridge_server._hunt_https("https://example.org/ok"), "https://example.org/ok")
        # W6-01/W6-02: _sanitize_media_ref rejects traversal & disallowed ext
        self.assertFalse(bridge_server._sanitize_media_ref("../secret.png")[0])
        self.assertFalse(bridge_server._sanitize_media_ref("evil.html")[0])
        self.assertTrue(bridge_server._sanitize_media_ref("good.png")[0])
        # W6-04: homelab_diffuser_dispatch respects HALT 423
        app = bridge_server.BridgeApp()
        with mock.patch.object(app, "_is_mfd_halted", return_value=(True, "paused")):
            rpc = app.handle_mcp(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "homelab_diffuser_dispatch", "arguments": {"capability": "local.llm"}}},
                auth_scope="agent",
            )
        self.assertIn("423", json.dumps(rpc))

    def test_w1_03_router_rejects_get_with_content_length(self) -> None:
        r = HttpRouter()

        @r.route("GET", r"/api/ping", auth="public")
        def _ping(_ctx):
            return 200, {"ok": True}

        hdrs = HTTPMessage()
        hdrs.add_header("Content-Length", "5")
        resp, should_close = r.dispatch(
            method="GET", path="/api/ping", query={}, headers=hdrs,
            remote_addr="127.0.0.1", rfile=io.BytesIO(b"hello"),
            is_pin_auth=lambda: False, is_bridge_auth=lambda: False,
            is_operator_auth=lambda: False, is_halted=lambda: False,
        )
        self.assertEqual(resp.status, 400)
        self.assertEqual(resp.payload["error"], "unexpected_request_body")
        self.assertTrue(should_close)

    def test_w1_02_set_window_override_respects_halt_and_audit(self) -> None:
        from cavalier.core.shaker import BurstGovernor
        with tempfile.TemporaryDirectory() as td:
            audit_fp = Path(td) / "audit.jsonl"
            gov = BurstGovernor(audit_log_path=audit_fp, halt_checker=lambda: True)
            out = gov.set_window_override(30)
            self.assertFalse(out["active"])
            self.assertEqual(out["error"], "system_halted")
            self.assertFalse(audit_fp.exists())

    def test_parity_sec07_strict_basename_only_media_paths(self) -> None:
        from cavalier.console.db import _safe_media_path_value
        for bad in ("/etc/passwd.png", "sub/foo.png", "../foo.png", "foo/bar.png", ".hidden.png", "evil.html", "a\\b.png"):
            self.assertEqual(_safe_media_path_value(bad), "", f"db should reject {bad}")
            self.assertFalse(bridge_server._sanitize_media_ref(bad)[0], f"bridge should reject {bad}")
        self.assertEqual(_safe_media_path_value("chart.png"), "chart.png")
        self.assertEqual(_safe_media_path_value("/api/social/media/chart.png"), "chart.png")
        self.assertEqual(bridge_server._sanitize_media_ref("chart.png"), (True, "chart.png"))
        self.assertEqual(bridge_server._sanitize_media_ref("/api/social/media/chart.png"), (True, "chart.png"))
        # Legacy absolute path strictly inside CAVALIER_MEDIA_DIR strips to basename
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "media"
            mdir.mkdir()
            with mock.patch.dict("os.environ", {"CAVALIER_MEDIA_DIR": str(mdir)}, clear=False):
                self.assertEqual(_safe_media_path_value(str(mdir / "chart.png")), "chart.png")
                self.assertEqual(bridge_server._sanitize_media_ref(str(mdir / "chart.png")), (True, "chart.png"))
                self.assertEqual(_safe_media_path_value(str(Path(td) / "other" / "chart.png")), "")
                self.assertFalse(bridge_server._sanitize_media_ref(str(Path(td) / "other" / "chart.png"))[0])
        # Endpoint-level save-reply rejects /etc/passwd.png with 400 and normalizes /api/social/media/chart.png -> chart.png
        r = self.app.db.ingest_social_items([{"kind": "studio", "user_reply": "draft", "status": "SAVED"}])
        iid = r["ids"][0]
        st_bad, _ = self._call(
            "POST", f"/api/social/{iid}/save-reply",
            {"user_reply": "draft", "media_path": "/etc/passwd.png"},
            headers={"X-Cavalier-Bridge-Token": "bridge-tok-m2"},
        )
        self.assertEqual(st_bad, 400)
        st_ok, b_ok = self._call(
            "POST", f"/api/social/{iid}/save-reply",
            {"user_reply": "draft", "media_path": "/api/social/media/chart.png"},
            headers={"X-Cavalier-Bridge-Token": "bridge-tok-m2"},
        )
        self.assertEqual(st_ok, 200)
        self.assertEqual(b_ok["item"]["media_path"], "chart.png")


if __name__ == "__main__":
    unittest.main()
