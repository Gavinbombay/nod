"""Offline unit tests for CavalierDB migrations, Console routes, auth, HALT, and parallel Nod bundle."""

from __future__ import annotations

import http.client
import io
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from cavalier.console.db import CavalierDB
from cavalier.console.nod_bridge import NodBridge
from cavalier.console.playbook_hub import build_public_playbook
from cavalier.console.server import ConsoleApp, create_server
from cavalier.core.config import CavalierConfig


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
            db.init_schema()  # second call must be idempotent
            item = db.get_social_item("legacy-1")
            self.assertIsNotNone(item)
            self.assertEqual(item["source_text"], "preserved row")
            self.assertEqual(item["format_kind"], "post")
            self.assertEqual(item["article_title"], "")
            self.assertEqual(item["cover_path"], "")

    def test_article_crud_and_buckets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "c.db")
            created = db.create_social_item({
                "kind": "studio",
                "format_kind": "article",
                "article_title": "Benchmarks",
                "cover_path": "cover.png",
                "user_reply": "# Heading\n\nBody",
                "status": "SAVED",
            })
            self.assertEqual(created["format_kind"], "article")
            self.assertEqual(created["article_title"], "Benchmarks")
            studio = db.list_social_items(bucket="studio")
            self.assertEqual(len(studio), 1)
            db.bulk_archive_social([created["id"]])
            self.assertEqual(len(db.list_social_items(bucket="studio")), 0)


class TestNodBridgeParallel(unittest.TestCase):
    def test_workspace_bundle_fetches_in_parallel(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tok = Path(td) / "nod.token"
            tok.write_text("dummy-token", encoding="utf-8")
            cfg = CavalierConfig(nod_token_file=tok)
            nb = NodBridge(cfg)

            def fake_req(method, path, body=None, timeout=10.0):
                time.sleep(0.06)
                if path == "/api/apps":
                    return 200, [{"id": "a1"}]
                if path == "/api/state":
                    return 200, {"verificationRequests": ["v1"]}
                return 200, {}

            t0 = time.monotonic()
            with mock.patch.object(nb, "request", side_effect=fake_req):
                bundle = nb.get_nod_workspace_bundle()
            elapsed = time.monotonic() - t0
            self.assertEqual(bundle["apps"], [{"id": "a1"}])
            self.assertEqual(bundle["verifications"], ["v1"])
            self.assertLess(elapsed, 0.30)


class TestConsoleEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        td = Path(self._td.name)
        ui = td / "ui"
        ui.mkdir()
        (ui / "index.html").write_text("<h1>Cavalier UI</h1>", encoding="utf-8")
        (td / "media").mkdir()
        (td / "media" / "demo.mp4").write_bytes(b"0123456789ABCDEF")
        pin_file = td / "pin.json"
        btok = td / "bridge.token"
        btok.write_text("test-bridge-tok", encoding="utf-8")
        self.cfg = CavalierConfig(
            mfd_port=0,
            data_dir=td,
            db_path=td / "cavalier.db",
            media_dir=td / "media",
            static_dir=ui,
            pin_file=pin_file,
            bridge_token_file=btok,
            persona={
                "handle": "@demo_handle",
                "display_name": "Demo Builder",
                "banned_terms": ["never-expose-this"],
                "repeat_targets": [{"handle": "@peer"}],
                "brand_rules": {"link_drop_daily_cap": 2},
                "metrics_milestones": {"x_followers": [100]},
            },
        )
        self.app = ConsoleApp(self.cfg)
        self.app.pin_gate.set_pin("1357", iterations=10_000)
        self.app.halt.set_halted(False, "running")
        self.srv = create_server(self.app)
        self.port = self.srv.server_address[1]
        self._thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self._td.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdrs = dict(headers or {})
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        rh = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, rh, data

    def _unlock_cookie(self) -> str:
        st, rh, _ = self._req("POST", "/api/auth/unlock", {"pin": "1357"})
        self.assertEqual(st, 200)
        return rh["set-cookie"].split(";")[0]

    def test_public_health_and_unauth_401_everywhere(self) -> None:
        st, rh, _ = self._req("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertEqual(rh["x-frame-options"], "DENY")
        for p in ("/api/status", "/api/social", "/api/social/metrics", "/api/social/playbook", "/api/comms", "/api/focus", "/api/hud/state"):
            s, _, _ = self._req("GET", p)
            self.assertEqual(s, 401, f"Expected 401 on unauth {p}")

    def test_persona_never_leaks_banned_terms(self) -> None:
        cookie = self._unlock_cookie()
        for ep in ("/api/status", "/api/social/playbook"):
            st, _, data = self._req("GET", ep, headers={"Cookie": cookie})
            self.assertEqual(st, 200)
            self.assertNotIn(b"never-expose-this", data)
            self.assertIn(b"@demo_handle", data)
        pb = build_public_playbook(self.cfg.persona)
        self.assertNotIn("banned_terms", pb["persona"])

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
            "POST",
            "/api/social/metrics/snapshot",
            {"surfaces": ["x"], "override_data": {"x": {"followers": 105}}},
            headers={"Cookie": cookie},
        )
        self.assertEqual(st2, 200)
        self.assertFalse(json.loads(data2)["quiet"])
        st3, _, data3 = self._req("GET", "/api/social/metrics", headers={"Cookie": cookie})
        self.assertEqual(st3, 200)
        self.assertEqual(json.loads(data3)["latest"]["x"]["metrics"]["followers"], 105)
        st4, rh4, data4 = self._req("GET", "/api/social/metrics/export", headers={"Cookie": cookie})
        self.assertEqual(st4, 200)
        self.assertIn("text/markdown", rh4["content-type"])
        self.assertIn(b"Quiet Daily Metrics Log", data4)

    def test_halt_returns_423_on_mutations(self) -> None:
        cookie = self._unlock_cookie()
        st_h, _, _ = self._req("POST", "/api/halt", {"halted": True, "reason": "pause"}, headers={"Cookie": cookie})
        self.assertEqual(st_h, 200)
        for path, body in (
            ("/api/social/new", {"text": "blocked"}),
            ("/api/social/metrics/snapshot", {"surfaces": ["x"]}),
            ("/api/focus/goals", {"title": "blocked"}),
            ("/api/hud/direct", {"title": "blocked"}),
            ("/api/comms/ingest", {"id": "c1"}),
        ):
            st, _, _ = self._req("POST", path, body, headers={"Cookie": cookie})
            self.assertEqual(st, 423, f"Expected 423 on halted {path}")
        # Unhalt works even while halted
        st_u, _, _ = self._req("POST", "/api/halt", {"halted": False}, headers={"Cookie": cookie})
        self.assertEqual(st_u, 200)

    def test_media_byte_range_streaming_and_static_containment(self) -> None:
        cookie = self._unlock_cookie()
        st, rh, data = self._req("GET", "/api/social/media/demo.mp4", headers={"Cookie": cookie, "Range": "bytes=0-3"})
        self.assertEqual(st, 206)
        self.assertEqual(data, b"0123")
        self.assertEqual(rh["content-range"], "bytes 0-3/16")
        st_t, _, _ = self._req("GET", "/api/social/media/..%2Fpin.json", headers={"Cookie": cookie})
        self.assertEqual(st_t, 400)
        st_s, _, body_s = self._req("GET", "/")
        self.assertEqual(st_s, 200)
        self.assertIn(b"Cavalier UI", body_s)

    def test_bridge_token_allows_scoped_posts_only_on_loopback(self) -> None:
        st, _, _ = self._req("POST", "/api/hud/direct", {"title": "hi"}, headers={"X-Cavalier-Bridge-Token": "test-bridge-tok"})
        self.assertEqual(st, 200)
        st_bad, _, _ = self._req("POST", "/api/hud/clear", {}, headers={"X-Cavalier-Bridge-Token": "test-bridge-tok"})
        self.assertEqual(st_bad, 401)

    def test_auth_aliases_and_sse_stream(self) -> None:
        st_pre, _, d_pre = self._req("GET", "/api/auth/status")
        self.assertEqual(st_pre, 200)
        pre = json.loads(d_pre)
        self.assertFalse(pre["unlocked"])
        self.assertFalse(pre["authenticated"])
        self.assertIn("retry_after_secs", pre)

        st_u, rh_u, d_u = self._req("POST", "/api/auth/unlock", {"pin": "1357"})
        self.assertEqual(st_u, 200)
        un = json.loads(d_u)
        self.assertTrue(un["unlocked"])
        self.assertTrue(un["authenticated"])
        cookie = rh_u["set-cookie"].split(";")[0]

        st_unauth, _, _ = self._req("GET", "/api/stream")
        self.assertEqual(st_unauth, 401)
        st_sse, rh_sse, d_sse = self._req("GET", "/api/stream", headers={"Cookie": cookie})
        self.assertEqual(st_sse, 200)
        self.assertIn("text/event-stream", rh_sse["content-type"])
        self.assertIn(b"event: status", d_sse)

    def test_verifier_added_social_ops_comms_and_upload_routes(self) -> None:
        cookie = self._unlock_cookie()
        # Raw upload via os.fdopen
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        raw_img = b"\x89PNG\r\n\x1a\n" + b"X" * 4096
        conn.request(
            "POST",
            "/api/social/media/upload",
            body=raw_img,
            headers={"Cookie": cookie, "X-Filename": "uploaded.png", "Content-Type": "application/octet-stream"},
        )
        r = conn.getresponse()
        up = json.loads(r.read())
        conn.close()
        self.assertEqual(r.status, 200)
        self.assertEqual(up["bytes"], len(raw_img))
        self.assertEqual((Path(self._td.name) / "media" / "uploaded.png").read_bytes(), raw_img)

        # Social item accept / hold / archive / delta-draft
        st_c, _, d_c = self._req("POST", "/api/social/new", {"text": "Clean concise post."}, headers={"Cookie": cookie})
        self.assertEqual(st_c, 200)
        iid = json.loads(d_c)["item"]["id"]
        self.assertEqual(self._req("POST", f"/api/social/{iid}/hold", {}, headers={"Cookie": cookie})[0], 200)
        self.assertEqual(self._req("POST", f"/api/social/{iid}/delta-draft", {"draft": "Updated clean draft."}, headers={"Cookie": cookie})[0], 200)
        self.assertEqual(self._req("POST", f"/api/social/{iid}/accept", {}, headers={"Cookie": cookie})[0], 200)
        self.assertEqual(self._req("POST", f"/api/social/{iid}/archive", {}, headers={"Cookie": cookie})[0], 200)

        # Scout / playbook / hunts / GitHub routes
        for get_path in (
            "/api/social/github/issues",
            "/api/social/github/audit",
            "/api/social/github/priority-replies",
            "/api/projects/board",
            "/api/memory/graph",
        ):
            self.assertEqual(self._req("GET", get_path, headers={"Cookie": cookie})[0], 200, get_path)
            self.assertEqual(self._req("GET", get_path)[0], 401, f"unauth {get_path}")

        self.assertEqual(self._req("POST", "/api/social/scout", {"query": "test"}, headers={"Cookie": cookie})[0], 200)
        self.assertEqual(self._req("POST", "/api/social/scout/pass-stale", {}, headers={"Cookie": cookie})[0], 200)
        self.assertEqual(self._req("POST", "/api/social/playbook/repeat-targets", {"repeat_targets": [{"handle": "@peer2"}]}, headers={"Cookie": cookie})[0], 200)
        self.assertEqual(self._req("POST", "/api/social/hunts/run-now", {}, headers={"Cookie": cookie})[0], 200)
        self.assertEqual(self._req("POST", "/api/social/github/triage", {"id": "gh-t1", "title": "Fix bug"}, headers={"Cookie": cookie})[0], 200)
        self.assertEqual(self._req("POST", "/api/apps/updates/run", {}, headers={"Cookie": cookie})[0], 200)

        # Comms approve/dismiss/archive
        self.assertEqual(self._req("POST", "/api/comms/gh-t1/approve", {}, headers={"Cookie": cookie})[0], 200)
        self.assertEqual(self._req("POST", "/api/comms/gh-t1/dismiss", {}, headers={"Cookie": cookie})[0], 200)
        self.assertEqual(self._req("POST", "/api/comms/gh-t1/archive", {}, headers={"Cookie": cookie})[0], 200)

        # Nod approvals accept decision string
        with mock.patch.object(self.app.nod, "decide_approval", return_value=(200, {"ok": True})) as mdec:
            st_nd, _, _ = self._req("POST", "/api/nod/approvals/appr_1234/decide", {"decision": "approve"}, headers={"Cookie": cookie})
            self.assertEqual(st_nd, 200)
            self.assertTrue(mdec.call_args[0][1])


if __name__ == "__main__":
    unittest.main()
