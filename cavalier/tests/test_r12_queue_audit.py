"""Unit & HTTP tests for R12-B Fork B Read-Only Social Queue Hygiene & Readiness Audit."""

from __future__ import annotations

import http.client
import json
import os
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from cavalier.console import server as console_server
from cavalier.console.db import CavalierDB
from cavalier.console.queue_audit import SocialQueueAuditor


def _write_fake_png(path: Path, width: int, height: int) -> None:
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_len = struct.pack(">I", 13)
    ihdr_body = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(sig + ihdr_len + b"IHDR" + ihdr_body + b"\x00\x00\x00\x00")


def _table_counts(db: CavalierDB) -> dict[str, int]:
    tables = ("social_items", "audit_log", "comms_items", "fleet_receipts", "system_state")
    out: dict[str, int] = {}
    with db._connect() as con:
        for t in tables:
            try:
                out[t] = int(con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
            except Exception:
                out[t] = -1
    return out


class TestSocialQueueAudit(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.db_path = self.root / "cavalier.db"
        self.media_dir = self.root / "media"
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self.db = CavalierDB(self.db_path)
        self.persona = {
            "handle": "@example_builder",
            "banned_terms": ["TopSecretCodenameXYZ"],
            "receipts": [
                {"claim": "throughput", "value": "42 tok/s", "source": "bench-2026"},
            ],
            "brand_rules": {"max_images_per_x_post": 1, "bug_image_names": ["bug.png"]},
        }
        self.auditor = SocialQueueAuditor(
            self.db,
            media_dir=self.media_dir,
            persona=self.persona,
        )

    def tearDown(self) -> None:
        self._td.cleanup()

    def _insert_draft(
        self,
        *,
        item_id: str,
        text: str,
        status: str = "SAVED",
        kind: str = "studio",
        format_kind: str = "post",
        article_title: str = "",
        media_path: str = "",
        cover_path: str = "",
        platform: str = "x",
    ) -> None:
        now = "2026-12-25T18:00:00Z"
        with self.db._connect() as con:
            con.execute(
                """
                INSERT INTO social_items (
                    id, platform, kind, format_kind, article_title, cover_path,
                    user_reply, final_text, media_path, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item_id,
                    platform,
                    kind,
                    format_kind,
                    article_title,
                    cover_path,
                    text,
                    text,
                    media_path,
                    status,
                    now,
                    now,
                ),
            )
            con.commit()

    def test_01_clean_draft_is_ready_and_shipped_excluded(self) -> None:
        img = self.media_dir / "chart.png"
        _write_fake_png(img, 1600, 900)
        self._insert_draft(
            item_id="SOC-CLEAN1",
            text="Local inference reached 42 tok/s with clean ASCII punctuation.",
            media_path="chart.png",
            status="SAVED",
        )
        self._insert_draft(
            item_id="SOC-SHIPPED1",
            text="Already shipped \u2014 should never be audited.",
            status="SHIPPED",
        )
        code, res = self.auditor.audit_queue()
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        self.assertTrue(res["read_only"])
        self.assertTrue(res["zero_writes"])
        self.assertTrue(res["zero_auto_post"])
        self.assertEqual(res["audited_count"], 1)
        self.assertEqual(res["summary"]["ready"], 1)
        self.assertEqual(res["drafts"][0]["id"], "SOC-CLEAN1")
        self.assertEqual(res["drafts"][0]["readiness"], "ready")
        self.assertEqual(res["drafts"][0]["findings"], [])

    def test_02_dashes_length_and_article_h1_checks(self) -> None:
        self._insert_draft(
            item_id="SOC-DASH1",
            text="Bad dash \u2014 and en dash \u2013 here.",
            status="SAVED",
        )
        self._insert_draft(
            item_id="SOC-LONG1",
            text="word " * 90,
            kind="comment",
            status="QUEUED",
        )
        cover = self.media_dir / "banner.png"
        _write_fake_png(cover, 1500, 600)
        self._insert_draft(
            item_id="SOC-ART1",
            text="## Subheading flattens on mobile\nBody text with clean punctuation.",
            kind="studio",
            format_kind="article",
            article_title="Clean Article Title",
            cover_path="banner.png",
            status="SAVED",
        )
        code, res = self.auditor.audit_queue()
        self.assertEqual(code, 200)
        by_id = {d["id"]: d for d in res["drafts"]}
        dash_gates = {f["gate"]: f for f in by_id["SOC-DASH1"]["findings"]}
        self.assertEqual(by_id["SOC-DASH1"]["readiness"], "failed")
        self.assertEqual(dash_gates["no_typographic_dashes"]["status"], "failed")
        self.assertEqual(dash_gates["no_typographic_dashes"]["count"], 2)

        long_gates = {f["gate"]: f for f in by_id["SOC-LONG1"]["findings"]}
        self.assertEqual(by_id["SOC-LONG1"]["readiness"], "failed")
        self.assertEqual(long_gates["length_budget"]["status"], "failed")

        art_gates = {f["gate"]: f for f in by_id["SOC-ART1"]["findings"]}
        self.assertIn("article_h2_flattening", art_gates)
        self.assertIn("article_missing_h1", art_gates)
        self.assertEqual(by_id["SOC-ART1"]["readiness"], "warning")

    def test_03_distinguishes_missing_evidence_from_failed_and_blocks_symlinks(self) -> None:
        self._insert_draft(
            item_id="SOC-MISSMEDIA",
            text="Clean draft referencing missing chart file.",
            media_path="does-not-exist.png",
            status="SAVED",
        )
        self._insert_draft(
            item_id="SOC-UNRECEIPTED",
            text="Cut p99 latency by 87% down to 12ms across 24GB VRAM.",
            status="SAVED",
        )
        outside = self.root / "outside.png"
        _write_fake_png(outside, 1600, 900)
        escape_link = self.media_dir / "escape.png"
        escape_link.symlink_to(outside)
        self._insert_draft(
            item_id="SOC-SYMLINK",
            text="Draft pointing to symlink escaping media_dir.",
            media_path="escape.png",
            status="SAVED",
        )
        self._insert_draft(
            item_id="SOC-TRAV",
            text="Draft with dotdot traversal.",
            media_path="../outside.png",
            status="SAVED",
        )

        code, res = self.auditor.audit_queue()
        self.assertEqual(code, 200)
        by_id = {d["id"]: d for d in res["drafts"]}
        self.assertEqual(by_id["SOC-MISSMEDIA"]["readiness"], "missing_evidence")
        self.assertEqual(by_id["SOC-MISSMEDIA"]["findings"][0]["gate"], "media_missing")
        self.assertEqual(by_id["SOC-MISSMEDIA"]["findings"][0]["status"], "missing_evidence")

        self.assertEqual(by_id["SOC-UNRECEIPTED"]["readiness"], "missing_evidence")
        claims_f = [f for f in by_id["SOC-UNRECEIPTED"]["findings"] if f["gate"] == "claims_receipt_sweep"][0]
        self.assertEqual(claims_f["status"], "missing_evidence")
        self.assertGreaterEqual(claims_f["count"], 2)

        self.assertEqual(by_id["SOC-SYMLINK"]["readiness"], "failed")
        self.assertEqual(by_id["SOC-SYMLINK"]["findings"][0]["gate"], "media_path_unsafe")

        self.assertEqual(by_id["SOC-TRAV"]["readiness"], "failed")
        self.assertEqual(by_id["SOC-TRAV"]["findings"][0]["gate"], "media_path_unsafe")

    def test_04_banned_phrase_and_secret_zero_leak_guarantee(self) -> None:
        secret_tok = "sk-SuperSecretLeakToken9988776655"
        lan_ip = "10." + "0.0." + "248"
        banned_phrase = "Built " + "with AI"
        self._insert_draft(
            item_id="SOC-LEAK1",
            text=f"{banned_phrase} using {secret_tok} on {lan_ip} codename TopSecretCodenameXYZ",
            status="SAVED",
        )
        code, res = self.auditor.audit_queue()
        self.assertEqual(code, 200)
        d = res["drafts"][0]
        self.assertEqual(d["readiness"], "failed")
        gates = {f["gate"] for f in d["findings"]}
        self.assertIn("privacy_leak_gate", gates)
        self.assertIn("banned_public_phrase", gates)
        dumped = json.dumps(res)
        self.assertNotIn(secret_tok, dumped)
        self.assertNotIn(lan_ip, dumped)
        self.assertNotIn("TopSecretCodenameXYZ", dumped)
        self.assertNotIn(banned_phrase, dumped)
        self.assertNotIn("\u2014", dumped)
        self.assertNotIn("\u2013", dumped)

    def test_05_zero_sqlite_writes_and_zero_outbound_calls(self) -> None:
        self._insert_draft(item_id="SOC-RO1", text="Clean draft text.", status="SAVED")
        self._insert_draft(item_id="SOC-RO2", text="Dash \u2014 fail.", status="QUEUED")
        before = _table_counts(self.db)
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("outbound network forbidden")):
            code, res = self.auditor.audit_queue()
        self.assertEqual(code, 200)
        self.assertEqual(res["audited_count"], 2)
        after = _table_counts(self.db)
        self.assertEqual(before, after)

    def test_06_invalid_bucket_returns_400(self) -> None:
        code, res = self.auditor.audit_queue(bucket="shipped")
        self.assertEqual(code, 400)
        self.assertFalse(res["ok"])

    def test_07_http_route_unauth_401_and_bridge_read_200(self) -> None:
        self._insert_draft(item_id="SOC-HTTP1", text="Clean draft on 42 tok/s.", status="SAVED")
        prev_workers = os.environ.get("CAVALIER_DISABLE_BACKGROUND_WORKERS")
        os.environ["CAVALIER_DISABLE_BACKGROUND_WORKERS"] = "1"
        pin_json = self.root / "pin.json"
        pin_ref = self.root / "pin.ref"
        static_dir = self.root / "static"
        static_dir.mkdir(exist_ok=True)
        app = console_server.CavalierApp(self.db_path, pin_json, pin_ref, static_dir)
        app.queue_auditor = self.auditor
        srv = console_server.ThreadingHTTPServer(("127.0.0.1", 0), console_server.make_handler(app))
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with mock.patch.object(
                console_server,
                "read_x_bridge_token",
                return_value="bridge-test-token-r12-audit-0001",
            ):
                c1 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c1.request("GET", "/api/social/queue-audit")
                r1 = c1.getresponse()
                r1.read()
                c1.close()
                self.assertEqual(r1.status, 401)

                before = _table_counts(self.db)
                c2 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c2.request(
                    "GET",
                    "/api/social/queue-audit?bucket=queue&limit=20",
                    headers={"X-Cavalier-Bridge-Token": "bridge-test-token-r12-audit-0001"},
                )
                r2 = c2.getresponse()
                body = r2.read().decode("utf-8")
                c2.close()
                self.assertEqual(r2.status, 200)
                payload = json.loads(body)
                self.assertTrue(payload["ok"])
                self.assertTrue(payload["zero_writes"])
                self.assertTrue(payload["zero_auto_post"])
                self.assertEqual(payload["audited_count"], 1)
                self.assertEqual(before, _table_counts(self.db))
        finally:
            srv.shutdown()
            srv.server_close()
            if prev_workers is None:
                os.environ.pop("CAVALIER_DISABLE_BACKGROUND_WORKERS", None)
            else:
                os.environ["CAVALIER_DISABLE_BACKGROUND_WORKERS"] = prev_workers

    def test_08_latency_benchmark_50_calls(self) -> None:
        for idx in range(5):
            self._insert_draft(
                item_id=f"SOC-BENCH{idx}",
                text=f"Benchmark draft {idx} reached 42 tok/s cleanly.",
                status="SAVED",
            )
        t0 = time.monotonic()
        for _ in range(50):
            code, res = self.auditor.audit_queue()
            self.assertEqual(code, 200)
            self.assertEqual(res["audited_count"], 5)
        avg_ms = ((time.monotonic() - t0) * 1000.0) / 50.0
        self.assertLess(avg_ms, 25.0)


if __name__ == "__main__":
    unittest.main()
