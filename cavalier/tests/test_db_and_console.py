"""Offline unit tests for full-parity CavalierDB migrations, Console routes, PinGate, and parallel Nod bundle."""

from __future__ import annotations

import http.client
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from cavalier.console import nod_bridge, playbook_hub, preflight as console_preflight, server as console_server
from cavalier.console.db import CavalierDB
from cavalier.core.config import load_persona, public_persona_view
from cavalier.core.router import PinGate as CorePinGate


class TestDatabaseMigrations(unittest.TestCase):
    def test_migrates_legacy_social_items_table_idempotently(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "legacy.db"
            conn = sqlite3.connect(str(db_path))
            conn.execute("""
                CREATE TABLE social_items (
                    id TEXT PRIMARY KEY,
                    platform TEXT NOT NULL DEFAULT 'x',
                    kind TEXT NOT NULL DEFAULT 'comment',
                    external_id TEXT UNIQUE,
                    author_handle TEXT NOT NULL DEFAULT '',
                    author_name TEXT NOT NULL DEFAULT '',
                    source_text TEXT NOT NULL DEFAULT '',
                    source_url TEXT NOT NULL DEFAULT '',
                    parent_url TEXT NOT NULL DEFAULT '',
                    source_created_at TEXT NOT NULL DEFAULT '',
                    user_reply TEXT NOT NULL DEFAULT '',
                    proofed_reply TEXT NOT NULL DEFAULT '',
                    proof_notes_json TEXT NOT NULL DEFAULT '[]',
                    proof_preflight_json TEXT NOT NULL DEFAULT '{}',
                    laya_verdict_json TEXT NOT NULL DEFAULT '{}',
                    final_text TEXT NOT NULL DEFAULT '',
                    media_path TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'INBOX',
                    scheduled_at_utc TEXT NOT NULL DEFAULT '',
                    scheduled_delta_secs INTEGER NOT NULL DEFAULT 0,
                    shipped_at_utc TEXT NOT NULL DEFAULT '',
                    live_url TEXT NOT NULL DEFAULT '',
                    proof_screenshot TEXT NOT NULL DEFAULT '',
                    error_message TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    niche_tag TEXT NOT NULL DEFAULT '',
                    scout_score INTEGER NOT NULL DEFAULT 0,
                    scout_angle TEXT NOT NULL DEFAULT '',
                    metrics_json TEXT NOT NULL DEFAULT '{}',
                    laya_label TEXT NOT NULL DEFAULT '',
                    laya_ms INTEGER NOT NULL DEFAULT 0
                )
            """)
            conn.execute(
                "INSERT INTO social_items (id, source_text, created_at, updated_at) VALUES (?, ?, ?, ?)",
                ("legacy-1", "preserved row", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
            )
            conn.commit()
            conn.close()

            db = CavalierDB(db_path)
            db._init_schema()  # second call must be idempotent
            item = db.get_social_item("legacy-1")
            self.assertIsNotNone(item)
            self.assertEqual(item["source_text"], "preserved row")
            # Confirm additive v1.0 columns exist
            conn2 = sqlite3.connect(str(db_path))
            cols = {r[1] for r in conn2.execute("PRAGMA table_info(social_items)").fetchall()}
            tbls = {r[0] for r in conn2.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            conn2.close()
            self.assertTrue({"format_kind", "article_title", "cover_path"}.issubset(cols))
            self.assertIn("metrics_snapshots", tbls)

    def test_article_fields_persist_in_full_db(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "c.db")
            res = db.ingest_social_items([
                {
                    "kind": "studio",
                    "format_kind": "x_article",
                    "article_title": "Benchmarks",
                    "cover_path": "cover.png",
                    "user_reply": "# Heading\n\nBody",
                    "status": "SAVED",
                }
            ])
            self.assertEqual(res["added"], 1)
            item = db.get_social_item(res["ids"][0])
            self.assertEqual(item["format_kind"], "x_article")
            self.assertEqual(item["article_title"], "Benchmarks")
            self.assertEqual(item["cover_path"], "cover.png")


class TestNodBridgeParallel(unittest.TestCase):
    def test_workspace_bundle_fetches_in_parallel(self) -> None:
        def fake_api(method, path, body=None, timeout=6.0):
            time.sleep(0.06)
            if path == "/api/apps":
                return 200, [{"id": "a1"}]
            if path == "/api/state":
                return 200, {"verificationRequests": ["v1"]}
            return 200, {}

        t0 = time.monotonic()
        with mock.patch.object(nod_bridge, "nod_api", side_effect=fake_api):
            bundle = nod_bridge.get_nod_workspace_bundle()
        elapsed = time.monotonic() - t0
        self.assertEqual(bundle["apps"], [{"id": "a1"}])
        self.assertEqual(bundle["verifications"], ["v1"])
        self.assertLess(elapsed, 0.35)


class TestLegacyAndNewPinGate(unittest.TestCase):
    def test_core_pin_gate_supports_legacy_salt_hex_and_session_secret(self) -> None:
        import hashlib
        with tempfile.TemporaryDirectory() as td:
            fp = Path(td) / "pin.json"
            salt = "11" * 16
            dk = hashlib.pbkdf2_hmac("sha256", b"135790", bytes.fromhex(salt), 10_000, dklen=32).hex()
            fp.write_text(json.dumps({
                "algorithm": "pbkdf2_hmac_sha256",
                "iterations": 10_000,
                "salt_hex": salt,
                "hash_hex": dk,
                "pin_length": 6,
                "session_secret": "ab" * 32,
            }), encoding="utf-8")
            pg = CorePinGate(fp)
            self.assertTrue(pg.is_configured())
            self.assertEqual(pg.pin_length, 6)
            ok, tok, _ = pg.verify_pin("135790", "198.51.100.1")
            self.assertTrue(ok)
            self.assertEqual(tok.count("."), 2)
            self.assertTrue(pg.verify_session_token(tok))
            # Stateless HMAC verification survives a fresh PinGate instance!
            pg2 = CorePinGate(fp)
            self.assertTrue(pg2.verify_session_token(tok))
            pg2.revoke_session(tok)
            self.assertFalse(pg2.verify_session_token(tok))


class TestConsoleEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        td = Path(self._td.name)
        ui = td / "ui"
        ui.mkdir()
        (ui / "index.html").write_text("<h1>Cavalier Optical Holo</h1>", encoding="utf-8")
        mdir = td / "media"
        mdir.mkdir()
        (mdir / "demo.mp4").write_bytes(b"0123456789ABCDEF")
        (mdir / "legacy.html").write_text("<script>x</script>", encoding="utf-8")
        (mdir / "vec.svg").write_text("<svg></svg>", encoding="utf-8")
        (mdir / "safe.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        self.pin_file = td / "pin.json"
        self.pin_ref = td / "pin.txt"
        self.btok_file = td / "bridge.token"
        self.btok_file.write_text("test-bridge-tok", encoding="utf-8")
        self._env_patch = mock.patch.dict(
            "os.environ",
            {
                "CAVALIER_MFD_PIN": "246810",
                "CAVALIER_X_TOKEN_FILE": str(self.btok_file),
                "CAVALIER_MEDIA_DIR": str(mdir),
                "CAVALIER_DISABLE_BACKGROUND_WORKERS": "1",
            },
            clear=False,
        )
        self._env_patch.start()
        self.app = console_server.CavalierApp(
            db_path=td / "cavalier.db",
            pin_json_path=self.pin_file,
            pin_ref_path=self.pin_ref,
            static_dir=ui,
        )
        self.app.media_dir = mdir
        self.srv = console_server.ThreadingHTTPServer(("127.0.0.1", 0), console_server.make_handler(self.app))
        self.port = self.srv.server_address[1]
        self._thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self._env_patch.stop()
        self._td.cleanup()

    def _req(self, method: str, path: str, body=None, headers=None, raw_bytes: bytes | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdrs = dict(headers or {})
        payload = raw_bytes
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        rh = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, rh, data

    def _unlock_cookie(self) -> str:
        st, rh, d = self._req("POST", "/api/auth/unlock", {"pin": "246810"})
        self.assertEqual(st, 200)
        parsed = json.loads(d)
        self.assertTrue(parsed["authenticated"])
        self.assertTrue(parsed["unlocked"])
        self.assertIn("Max-Age=", rh["set-cookie"])
        return rh["set-cookie"].split(";")[0]

    def test_public_health_and_unauth_401_everywhere(self) -> None:
        st, rh, _ = self._req("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertEqual(rh["x-frame-options"], "DENY")
        for p in ("/api/status", "/api/social", "/api/social/metrics", "/api/social/playbook", "/api/comms", "/api/focus", "/api/hud/state"):
            s, _, _ = self._req("GET", p)
            self.assertEqual(s, 401, f"Expected 401 on unauth {p}")

    def test_status_exposes_public_persona_and_no_banned_terms(self) -> None:
        cookie = self._unlock_cookie()
        persona = {"handle": "@demo_handle", "display_name": "Demo", "banned_terms": ["never-leak-me"]}
        with mock.patch("cavalier.core.config.load_persona", return_value=persona):
            st, _, data = self._req("GET", "/api/status", headers={"Cookie": cookie})
        self.assertEqual(st, 200)
        self.assertNotIn(b"never-leak-me", data)
        self.assertEqual(json.loads(data)["persona"]["handle"], "@demo_handle")

    def test_preflight_returns_both_v53_and_v1_keys(self) -> None:
        cookie = self._unlock_cookie()
        st, _, data = self._req("POST", "/api/preflight", {"text": "Clean measured note."}, headers={"Cookie": cookie})
        self.assertEqual(st, 200)
        pf = json.loads(data)
        self.assertTrue(pf["ok"])
        self.assertTrue(pf["passed"])
        self.assertEqual(pf["total_checks"], 10)
        self.assertEqual(len(pf["checks"]), 10)
        self.assertEqual(len(pf["leds"]), 10)

    def test_metrics_endpoints_and_export(self) -> None:
        cookie = self._unlock_cookie()
        st, _, data = self._req(
            "POST",
            "/api/social/metrics/snapshot",
            {"surfaces": ["x"], "override_data": {"x": {"followers": 80}}},
            headers={"Cookie": cookie},
        )
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(data)["quiet"])
        st2, _, data2 = self._req(
            "GET",
            "/api/social/metrics",
            headers={"Cookie": cookie},
        )
        self.assertEqual(st2, 200)
        self.assertEqual(json.loads(data2)["latest"]["x"]["metrics"]["followers"], 80)
        st3, rh3, d3 = self._req("GET", "/api/social/metrics/export", headers={"Cookie": cookie})
        self.assertEqual(st3, 200)
        self.assertIn("text/markdown", rh3["content-type"])
        self.assertIn(b"Quiet Daily Metrics Log", d3)

    def test_media_upload_raw_and_attachment_disposition(self) -> None:
        cookie = self._unlock_cookie()
        # Reject .html upload
        st_bad, _, _ = self._req(
            "POST", "/api/social/media/upload",
            raw_bytes=b"<script>",
            headers={"Cookie": cookie, "X-Filename": "evil.html", "Content-Type": "application/octet-stream"},
        )
        self.assertEqual(st_bad, 400)
        # Accept raw PNG via image/png
        raw_png = b"\x89PNG\r\n\x1a\n1234"
        st_ok, _, d_ok = self._req(
            "POST", "/api/social/media/upload",
            raw_bytes=raw_png,
            headers={"Cookie": cookie, "X-Filename": "up.png", "Content-Type": "image/png"},
        )
        self.assertEqual(st_ok, 200)
        self.assertEqual(json.loads(d_ok)["bytes"], len(raw_png))
        # Content-Disposition: attachment on legacy.html & vec.svg
        _, rh_h, _ = self._req("GET", "/api/social/media/legacy.html", headers={"Cookie": cookie})
        self.assertEqual(rh_h.get("content-disposition"), "attachment")
        _, rh_s, _ = self._req("GET", "/api/social/media/vec.svg", headers={"Cookie": cookie})
        self.assertEqual(rh_s.get("content-disposition"), "attachment")
        _, rh_p, _ = self._req("GET", "/api/social/media/safe.png", headers={"Cookie": cookie})
        self.assertNotIn("content-disposition", rh_p)
        # Range streaming on mp4
        st_r, rh_r, d_r = self._req("GET", "/api/social/media/demo.mp4", headers={"Cookie": cookie, "Range": "bytes=0-3"})
        self.assertEqual(st_r, 206)
        self.assertEqual(d_r, b"0123")
        self.assertEqual(rh_r["content-range"], "bytes 0-3/16")

    def test_console_preflight_bridge_delegates_to_core(self) -> None:
        pf = console_preflight.run_preflight("It's not speed, it's latency.")
        self.assertEqual(pf["total_checks"], 10)
        self.assertIn("ai_slop_pattern", pf["warnings"])

    def test_playbook_public_view_never_leaks_banned(self) -> None:
        pub = public_persona_view({"handle": "@x", "banned_terms": ["secret-tok"]})
        self.assertNotIn("banned_terms", pub)
        self.assertIsNotNone(playbook_hub.get_playbook())


if __name__ == "__main__":
    unittest.main()
