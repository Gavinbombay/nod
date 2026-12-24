"""Targeted regression tests for security audit findings SEC-01 through SEC-08."""

from __future__ import annotations

import http.client
import io
import json
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from http.client import HTTPMessage
from pathlib import Path
from unittest import mock

from cavalier.bridge.github_tools import handoff_import_media
from cavalier.bridge.server import BridgeApp, create_server as create_bridge_server
from cavalier.console.db import CavalierDB
from cavalier.console.server import ConsoleApp, create_server
from cavalier.core.config import CavalierConfig
from cavalier.core.router import HttpRouter, PinGate


class TestSec01FramingAndMediaTypes(unittest.TestCase):
    def _router(self) -> HttpRouter:
        r = HttpRouter()

        @r.route("POST", r"/api/upload", auth="public", max_bytes=4096)
        def _up(ctx):
            return 200, {"ok": True, "size": len(ctx.raw_body)}

        return r

    def test_rejects_transfer_encoding_with_close(self) -> None:
        r = self._router()
        hdrs = HTTPMessage()
        hdrs.add_header("Transfer-Encoding", "chunked")
        hdrs.add_header("Content-Length", "5")
        resp, should_close = r.dispatch(
            method="POST", path="/api/upload", query={}, headers=hdrs,
            remote_addr="127.0.0.1", rfile=io.BytesIO(b"5\r\nhello\r\n0\r\n\r\n"),
            is_pin_auth=lambda: True, is_bridge_auth=lambda: False,
            is_operator_auth=lambda: False, is_halted=lambda: False,
        )
        self.assertEqual(resp.status, 400)
        self.assertEqual(resp.payload["error"], "ambiguous_framing")
        self.assertTrue(should_close)

    def test_rejects_duplicate_content_length_with_close(self) -> None:
        r = self._router()
        hdrs = HTTPMessage()
        hdrs.add_header("Content-Length", "4")
        hdrs.add_header("Content-Length", "10")
        resp, should_close = r.dispatch(
            method="POST", path="/api/upload", query={}, headers=hdrs,
            remote_addr="127.0.0.1", rfile=io.BytesIO(b"abcd"),
            is_pin_auth=lambda: True, is_bridge_auth=lambda: False,
            is_operator_auth=lambda: False, is_halted=lambda: False,
        )
        self.assertEqual(resp.status, 400)
        self.assertTrue(should_close)

    def test_rejects_comma_separated_content_length(self) -> None:
        r = self._router()
        hdrs = HTTPMessage()
        hdrs.add_header("Content-Length", "4, 4")
        resp, should_close = r.dispatch(
            method="POST", path="/api/upload", query={}, headers=hdrs,
            remote_addr="127.0.0.1", rfile=io.BytesIO(b"abcd"),
            is_pin_auth=lambda: True, is_bridge_auth=lambda: False,
            is_operator_auth=lambda: False, is_halted=lambda: False,
        )
        self.assertEqual(resp.status, 400)
        self.assertTrue(should_close)

    def test_skips_json_parse_for_image_and_video_content_types(self) -> None:
        r = self._router()
        for ctype in ("image/png", "video/mp4", "application/octet-stream"):
            raw = b"\x89PNG\r\n\x1a\nrawbytes"
            hdrs = HTTPMessage()
            hdrs.add_header("Content-Type", ctype)
            hdrs.add_header("Content-Length", str(len(raw)))
            resp, should_close = r.dispatch(
                method="POST", path="/api/upload", query={}, headers=hdrs,
                remote_addr="127.0.0.1", rfile=io.BytesIO(raw),
                is_pin_auth=lambda: True, is_bridge_auth=lambda: False,
                is_operator_auth=lambda: False, is_halted=lambda: False,
            )
            self.assertEqual(resp.status, 200, ctype)
            self.assertEqual(resp.payload["size"], len(raw))
            self.assertFalse(should_close)


class TestSec02To04And07ConsoleHardening(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        td = Path(self._td.name)
        ui = td / "ui"
        ui.mkdir()
        (ui / "index.html").write_text("<h1>UI</h1>", encoding="utf-8")
        mdir = td / "media"
        mdir.mkdir()
        (mdir / "safe.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (mdir / "legacy.html").write_text("<script>alert(1)</script>", encoding="utf-8")
        (mdir / "vector.svg").write_text("<svg></svg>", encoding="utf-8")
        btok = td / "bridge.token"
        btok.write_text("bridge-tok-sec", encoding="utf-8")
        self.cfg = CavalierConfig(
            mfd_port=0,
            data_dir=td,
            db_path=td / "c.db",
            media_dir=mdir,
            static_dir=ui,
            pin_file=td / "pin.json",
            bridge_token_file=btok,
        )
        self.app = ConsoleApp(self.cfg)
        self.app.pin_gate.set_pin("2468", iterations=10_000)
        self.app.halt.set_halted(False, "ok")
        self.srv = create_server(self.app)
        self.port = self.srv.server_address[1]
        self._th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self._th.start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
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
        st, rh, _ = self._call("POST", "/api/auth/unlock", {"pin": "2468"})
        self.assertEqual(st, 200)
        return rh["set-cookie"].split(";")[0]

    def test_sec02_bulk_archive_rejects_non_archived_status(self) -> None:
        cookie = self._pin_cookie()
        item = self.app.db.create_social_item({"text": "draft", "status": "SAVED"})
        for bad_status in ("QUEUED", "SCHEDULED", "SHIPPED", "APPROVED", "PASSED"):
            st, _, _ = self._call(
                "POST", "/api/social/bulk-archive",
                {"ids": [item["id"]], "status": bad_status},
                headers={"X-Cavalier-Bridge-Token": "bridge-tok-sec"},
            )
            self.assertEqual(st, 400, bad_status)
        with self.assertRaises(ValueError):
            self.app.db.bulk_archive_social([item["id"]], status="QUEUED")
        st_ok, _, _ = self._call(
            "POST", "/api/social/bulk-archive",
            {"ids": [item["id"]], "status": "ARCHIVED"},
            headers={"Cookie": cookie},
        )
        self.assertEqual(st_ok, 200)
        self.assertEqual(self.app.db.get_social_item(item["id"])["status"], "ARCHIVED")

    def test_sec03_non_pin_new_and_ingest_cannot_forge_status_or_verdicts(self) -> None:
        st, _, data = self._call(
            "POST", "/api/social/new",
            {
                "text": "bridge draft",
                "status": "QUEUED",
                "final_text": "forged",
                "approval_receipt": {"ok": True},
                "laya_verdict": {"score": 1.0},
            },
            headers={"X-Cavalier-Bridge-Token": "bridge-tok-sec"},
        )
        self.assertEqual(st, 200)
        item = json.loads(data)["item"]
        self.assertNotIn(item["status"], ("QUEUED", "SCHEDULED", "SHIPPED", "APPROVED"))
        self.assertEqual(item["final_text"], "")
        self.assertEqual(item["laya_verdict"], {})

        st_i, _, _ = self._call(
            "POST", "/api/social/ingest",
            {"items": [{"external_id": "ext-sec-1", "kind": "comment", "status": "SHIPPED", "final_text": "forged"}]},
            headers={"X-Cavalier-Bridge-Token": "bridge-tok-sec"},
        )
        self.assertEqual(st_i, 200)
        ingested = [i for i in self.app.db.list_social_items(limit=50) if i.get("external_id") == "ext-sec-1"][0]
        self.assertEqual(ingested["status"], "INBOX")
        self.assertEqual(ingested["final_text"], "")

        # PIN caller cannot queue a draft failing preflight (em dash)
        cookie = self._pin_cookie()
        st_pf, _, _ = self._call(
            "POST", "/api/social/new",
            {"text": "bad\u2014dash", "status": "QUEUED"},
            headers={"Cookie": cookie},
        )
        self.assertEqual(st_pf, 409)

    def test_sec04_comms_ingest_cannot_forge_or_overwrite_terminal_rows(self) -> None:
        st, _, data = self._call(
            "POST", "/api/comms/ingest",
            {"id": "c-sec-1", "status": "APPROVED", "draft_text": "initial", "approval_receipt": {"forged": True}},
            headers={"X-Cavalier-Bridge-Token": "bridge-tok-sec"},
        )
        self.assertEqual(st, 200)
        row = json.loads(data)["item"]
        self.assertEqual(row["status"], "PENDING")
        self.assertIsNone(row["approval_receipt_json"])

        cookie = self._pin_cookie()
        self.assertEqual(self._call("POST", "/api/comms/c-sec-1/approve", {}, headers={"Cookie": cookie})[0], 200)

        # Ingest conflict must NOT overwrite APPROVED row
        st2, _, data2 = self._call(
            "POST", "/api/comms/ingest",
            {"id": "c-sec-1", "status": "PENDING", "draft_text": "tampered"},
            headers={"X-Cavalier-Bridge-Token": "bridge-tok-sec"},
        )
        self.assertEqual(st2, 200)
        row2 = json.loads(data2)["item"]
        self.assertEqual(row2["status"], "APPROVED")
        self.assertEqual(row2["draft_text"], "initial")

    def test_sec07_upload_extension_allowlist_and_media_disposition(self) -> None:
        cookie = self._pin_cookie()
        for bad_name in ("evil.html", "x.htm", "y.xhtml", "z.svg", "a.js", "b.bin"):
            st, _, _ = self._call(
                "POST", "/api/social/media/upload",
                raw_bytes=b"hello",
                headers={"Cookie": cookie, "X-Filename": bad_name, "Content-Type": "application/octet-stream"},
            )
            self.assertEqual(st, 400, bad_name)

        # image/png upload works even with Content-Type: image/png
        st_ok, _, _ = self._call(
            "POST", "/api/social/media/upload",
            raw_bytes=b"\x89PNG\r\n\x1a\n1234",
            headers={"Cookie": cookie, "X-Filename": "good.png", "Content-Type": "image/png"},
        )
        self.assertEqual(st_ok, 200)

        # Serving existing .html / .svg from media dir forces Content-Disposition: attachment
        st_h, rh_h, _ = self._call("GET", "/api/social/media/legacy.html", headers={"Cookie": cookie})
        self.assertEqual(st_h, 200)
        self.assertEqual(rh_h.get("content-disposition"), "attachment")
        st_s, rh_s, _ = self._call("GET", "/api/social/media/vector.svg", headers={"Cookie": cookie})
        self.assertEqual(st_s, 200)
        self.assertEqual(rh_s.get("content-disposition"), "attachment")
        st_p, rh_p, _ = self._call("GET", "/api/social/media/safe.png", headers={"Cookie": cookie})
        self.assertEqual(st_p, 200)
        self.assertNotIn("content-disposition", rh_p)
        # Static index.html must stay inline (NOT attachment)
        st_idx, rh_idx, _ = self._call("GET", "/")
        self.assertEqual(st_idx, 200)
        self.assertNotIn("content-disposition", rh_idx)


class TestSec05_06_08BridgeHardening(unittest.TestCase):
    def test_sec05_handoff_import_operator_only_and_target_ext_validated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hdir = root / "handoff"
            mdir = root / "media"
            hdir.mkdir()
            mdir.mkdir()
            (hdir / "src.png").write_bytes(b"\x89PNG\r\n\x1a\ndata")

            # Reject bad target extension
            res_bad = handoff_import_media(hdir, mdir, "src.png", "evil.html")
            self.assertFalse(res_bad["ok"])
            self.assertEqual(res_bad["error"], "unsupported_target_extension")

            # Valid target extension works
            res_ok = handoff_import_media(hdir, mdir, "src.png", "clean.png")
            self.assertTrue(res_ok["ok"])
            self.assertTrue((mdir / "clean.png").is_file())

            # Agent token blocked on MCP dispatch
            cfg = CavalierConfig(data_dir=root, db_path=root / "b.db", handoff_dir=hdir, media_dir=mdir)
            app = BridgeApp(cfg)
            ag = app.dispatch_tool("handoff_import_media", {"rel_path": "src.png", "target_name": "a.png"}, auth_scope="agent")
            self.assertFalse(ag["ok"])
            self.assertEqual(ag["error"], "operator_required")
            op = app.dispatch_tool("handoff_import_media", {"rel_path": "src.png", "target_name": "a.png"}, auth_scope="operator")
            self.assertTrue(op["ok"])

    def test_sec06_bridge_id_validation_blocks_path_injection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = CavalierConfig(data_dir=Path(td), db_path=Path(td) / "b.db")
            app = BridgeApp(cfg)
            with mock.patch.object(app, "_mfd_post") as mp:
                r1 = app.dispatch_tool("social_update_post", {"id": "../../halt", "user_reply": "x"})
                r2 = app.dispatch_tool("focus_complete_goal", {"id": "1/../../halt"})
                self.assertEqual(r1["error"], "invalid_id")
                self.assertEqual(r2["error"], "invalid_id")
                mp.assert_not_called()

    def test_sec08_metrics_override_operator_only_and_publish_reply_shaker_gate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            otok = tdp / "operator.token"
            otok.write_text("op-sec-tok", encoding="utf-8")
            cfg = CavalierConfig(
                bridge_port=0,
                data_dir=tdp,
                db_path=tdp / "b.db",
                operator_token_file=otok,
                audit_log_path=tdp / "audit.jsonl",
            )
            app = BridgeApp(cfg)
            app.halt.set_halted(False, "ok")

            # Agent cannot inject override_data
            ag = app.dispatch_tool("metrics_snapshot", {"surfaces": ["x"], "override_data": {"x": {"followers": 99999}}}, auth_scope="agent")
            self.assertEqual(ag["snapshots"][0]["metrics"]["status"], "unavailable")
            # Operator can inject override_data
            op = app.dispatch_tool("metrics_snapshot", {"surfaces": ["x"], "override_data": {"x": {"followers": 42}}}, auth_scope="operator")
            self.assertEqual(op["snapshots"][0]["metrics"]["followers"], 42)

            # publish-reply enforces Shaker governor when not dry_run
            srv = create_bridge_server(app)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                app.governor.publishes_today = app.governor.daily_publish_cap
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                payload = json.dumps({"parent_url": "https://x.com/u/status/1", "text": "hi", "dry_run": False}).encode("utf-8")
                c.request("POST", "/api/x/publish-reply", body=payload, headers={"Authorization": "Bearer op-sec-tok", "Content-Type": "application/json"})
                r = c.getresponse()
                d = json.loads(r.read())
                c.close()
                self.assertEqual(r.status, 429)
                self.assertEqual(d["error"], "shaker_hold")
            finally:
                srv.shutdown()
                srv.server_close()


class TestPinGateLegacySchema(unittest.TestCase):
    def test_legacy_pin_json_auth_status_unlock_max_age_and_lockout(self) -> None:
        import hashlib
        import secrets
        from cavalier.core.config import CavalierConfig
        from cavalier.console.server import ConsoleApp, create_server
        from cavalier.core.router import PinGate

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pin_val = "246810"
            salt_hex = secrets.token_hex(16)
            hash_hex = hashlib.pbkdf2_hmac(
                "sha256",
                pin_val.encode("utf-8"),
                bytes.fromhex(salt_hex),
                1000,
                dklen=32,
            ).hex()
            pin_file = root / "pin.json"
            pin_file.write_text(json.dumps({
                "algorithm": "pbkdf2_hmac_sha256",
                "iterations": 1000,
                "salt_hex": salt_hex,
                "hash_hex": hash_hex,
                "pin_length": 6,
                "session_secret": secrets.token_hex(32),
            }), encoding="utf-8")
            pin_file.chmod(0o600)

            cfg = CavalierConfig(
                mfd_host="127.0.0.1",
                mfd_port=0,
                bridge_host="127.0.0.1",
                bridge_port=0,
                db_path=root / "cavalier.db",
                pin_file=pin_file,
                bridge_token_file=root / "bridge.token",
                operator_token_file=root / "operator.token",
                nod_token_file=root / "nod.token",
                nod_url="http://127.0.0.1:9",
                gateway_url="http://127.0.0.1:9",
            )
            gate = PinGate(pin_file, max_attempts=3, lockout_secs=60, session_ttl_secs=43200)
            app = ConsoleApp(cfg, pin_gate=gate)
            self.assertTrue(gate.is_configured())
            self.assertEqual(gate.pin_length(), 6)

            srv = create_server(app)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c.request("GET", "/api/auth/status")
                r = c.getresponse()
                d = json.loads(r.read())
                c.close()
                self.assertEqual(r.status, 200)
                self.assertTrue(d["configured"])
                self.assertEqual(d["pin_length"], 6)
                self.assertFalse(d["unlocked"])

                # Valid legacy PIN unlocks and sets Max-Age cookie
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c.request(
                    "POST",
                    "/api/auth/unlock",
                    body=json.dumps({"pin": pin_val}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                r = c.getresponse()
                cookie_hdr = r.getheader("Set-Cookie") or ""
                d = json.loads(r.read())
                c.close()
                self.assertEqual(r.status, 200)
                self.assertTrue(d["unlocked"])
                self.assertIn("Max-Age=43200", cookie_hdr)
                self.assertIn("HttpOnly", cookie_hdr)
                self.assertIn("SameSite=Strict", cookie_hdr)

                # Wrong PIN returns 401 then 429 after max_attempts
                for i in range(3):
                    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    c.request(
                        "POST",
                        "/api/auth/unlock",
                        body=json.dumps({"pin": "999999"}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-Real-IP": "198.51.100.7"},
                    )
                    r = c.getresponse()
                    d = json.loads(r.read())
                    c.close()
                    self.assertEqual(r.status, 401)
                    self.assertEqual(d["error"], "invalid_pin")
                    if i < 2:
                        self.assertEqual(d["lockout_remaining"], 0)
                    else:
                        self.assertEqual(d["lockout_remaining"], 60)

                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c.request(
                    "POST",
                    "/api/auth/unlock",
                    body=json.dumps({"pin": pin_val}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Real-IP": "198.51.100.7"},
                )
                r = c.getresponse()
                d = json.loads(r.read())
                c.close()
                self.assertEqual(r.status, 429)
                self.assertEqual(d["error"], "locked_out")
                self.assertGreater(d["lockout_remaining"], 0)
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
