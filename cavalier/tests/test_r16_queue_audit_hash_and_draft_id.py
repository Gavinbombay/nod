"""Round 16 unit tests: R16-C canonical inspected_sha256 and ?draft_id= queue audit filter."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from cavalier.console import server as mfd_server
from cavalier.console.db import CavalierDB
from cavalier.console.queue_audit import (
    PRIVACY_LEAK_CATEGORIES,
    SocialQueueAuditor,
    compute_inspected_sha256,
)
from cavalier.console.server import CavalierApp, make_handler


def _snapshot_all_tables(db_path: Path) -> dict[str, int]:
    conn = sqlite3.connect(str(db_path))
    try:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        counts: dict[str, int] = {}
        for tbl in tables:
            counts[tbl] = int(conn.execute(f'SELECT COUNT(*) FROM "{tbl}"').fetchone()[0])
        return counts
    finally:
        conn.close()


class TestR16CQueueAuditHashAndDraftId(unittest.TestCase):
    def _seed(
        self,
        db: CavalierDB,
        *,
        text: str,
        status: str = "SAVED",
        article_title: str = "",
        media_path: str = "",
        cover_path: str = "",
        format_kind: str = "post",
    ) -> str:
        res = db.ingest_social_items([{
            "platform": "x",
            "kind": "article" if format_kind == "article" else "studio",
            "format_kind": format_kind,
            "status": status,
            "user_reply": text,
            "article_title": article_title,
            "media_path": media_path,
            "cover_path": cover_path,
        }], allow_privileged=True)
        return res["ids"][0]

    def test_01_canonical_hash_normalization_and_delimiter_boundary_safety(self) -> None:
        h_lf = compute_inspected_sha256("Release Note", "Line 1\nLine 2", "img.png", "cover.png")
        h_crlf = compute_inspected_sha256("  Release Note \r\n", "\r\nLine 1\r\nLine 2  \r\n", " img.png ", "\tcover.png\r")
        h_cr = compute_inspected_sha256("Release Note", "Line 1\rLine 2", "img.png", "cover.png")
        self.assertEqual(len(h_lf), 64)
        self.assertEqual(h_lf, h_crlf)
        self.assertEqual(h_lf, h_cr)

        # Matches compact UTF-8 JSON array serialization identically to JS JSON.stringify
        expected_raw = json.dumps(
            ["Release Note", "Line 1\nLine 2", "img.png", "cover.png"],
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        self.assertEqual(h_lf, hashlib.sha256(expected_raw).hexdigest())

        # Any edit to title, body, media_path, or cover_path changes the digest
        self.assertNotEqual(h_lf, compute_inspected_sha256("Release Note v2", "Line 1\nLine 2", "img.png", "cover.png"))
        self.assertNotEqual(h_lf, compute_inspected_sha256("Release Note", "Line 1\nLine 3", "img.png", "cover.png"))
        self.assertNotEqual(h_lf, compute_inspected_sha256("Release Note", "Line 1\nLine 2", "img2.png", "cover.png"))
        self.assertNotEqual(h_lf, compute_inspected_sha256("Release Note", "Line 1\nLine 2", "img.png", "cover2.png"))

        # Boundary safety: "---" moved across fields MUST NOT collide!
        h_split_a = compute_inspected_sha256("alpha", "---\nbeta", "", "")
        h_split_b = compute_inspected_sha256("alpha\n---", "beta", "", "")
        self.assertNotEqual(h_split_a, h_split_b)

    def test_02_single_draft_id_filter_404_400_privacy_and_zero_db_writes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "cav.db"
            db = CavalierDB(db_path)
            media = root / "media"
            media.mkdir()

            lan_ip = ".".join(["10", "99", "44", "55"])
            banned_term = "SecretCodenameR16"
            persona = {"handle": "@example_builder", "banned_terms": [banned_term], "receipts": []}

            id_clean = self._seed(
                db,
                text="Shipped deterministic build checks today.\r\nAll local tests pass.\r\n",
                article_title="  Build Notes  ",
            )
            id_flagged = self._seed(
                db,
                text=f"Node {lan_ip} leaked {banned_term} in log output.",
            )

            before_tables = _snapshot_all_tables(db_path)
            self.assertGreaterEqual(len(before_tables), 17)

            auditor = SocialQueueAuditor(db, media_dir=media, persona=persona)

            # Single clean draft lookup
            st_ok, res_ok = auditor.audit_queue(draft_id=id_clean)
            self.assertEqual(st_ok, 200)
            self.assertTrue(res_ok["ok"])
            self.assertTrue(res_ok["read_only"])
            self.assertTrue(res_ok["zero_writes"])
            self.assertEqual(res_ok["draft_id"], id_clean)
            self.assertEqual(res_ok["audited_count"], 1)
            self.assertEqual(len(res_ok["drafts"]), 1)
            self.assertEqual(res_ok["draft"]["id"], id_clean)
            self.assertEqual(res_ok["draft"], res_ok["drafts"][0])
            expected_clean_hash = compute_inspected_sha256(
                "Build Notes",
                "Shipped deterministic build checks today.\nAll local tests pass.",
                "",
                "",
            )
            self.assertEqual(res_ok["draft"]["inspected_sha256"], expected_clean_hash)
            self.assertEqual(res_ok["draft"]["readiness"], "ready")
            self.assertEqual(res_ok["draft"]["findings"], [])

            # Single flagged draft lookup: allowlist-only categories, zero raw echoes
            st_flag, res_flag = auditor.audit_queue(draft_id=id_flagged)
            self.assertEqual(st_flag, 200)
            self.assertEqual(res_flag["draft"]["id"], id_flagged)
            self.assertEqual(res_flag["draft"]["readiness"], "failed")
            pfs = [f for f in res_flag["draft"]["findings"] if f["gate"] == "privacy_leak_gate"]
            self.assertEqual(len(pfs), 1)
            self.assertEqual(pfs[0]["categories"], ["persona_banned_term", "private_ip"])
            for cat in pfs[0]["categories"]:
                self.assertIn(cat, PRIVACY_LEAK_CATEGORIES)
            dumped = json.dumps(res_flag)
            for forbidden in (lan_ip, banned_term, "banned_term:"):
                self.assertNotIn(forbidden, dumped)

            # Unknown valid-format draft_id -> 404
            st_404, res_404 = auditor.audit_queue(draft_id="SOC-DEADBEEF")
            self.assertEqual(st_404, 404)
            self.assertFalse(res_404["ok"])
            self.assertEqual(res_404["error"], "draft_not_found")
            self.assertTrue(res_404["zero_writes"])

            # Malformed draft_id inputs -> 400
            for bad_id in ("", "   ", "../etc/passwd", "SOC-123;DROP", "SOC-123\nX", "A" * 65, "SOC..123"):
                st_400, res_400 = auditor.audit_queue(draft_id=bad_id)
                self.assertEqual(st_400, 400, f"Expected 400 for {bad_id!r}")
                self.assertEqual(res_400["error"], "invalid_draft_id")

            # Verify zero DB writes across ALL tables
            after_tables = _snapshot_all_tables(db_path)
            self.assertEqual(before_tables, after_tables)

    def test_03_http_route_draft_id_auth_401_400_404_200(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "cav.db"
            pin_state = root / "pin_state.json"
            pin_ref = root / "pin_hash.json"
            static_dir = root / "ui"
            static_dir.mkdir()
            (static_dir / "index.html").write_text("<html></html>", encoding="utf-8")

            prev_workers = os.environ.get("CAVALIER_DISABLE_BACKGROUND_WORKERS")
            os.environ["CAVALIER_DISABLE_BACKGROUND_WORKERS"] = "1"
            try:
                app = CavalierApp(db_path, pin_state, pin_ref, static_dir)
                draft_id = self._seed(app.db, text="Clean release update with no leaks.")
                before_tables = _snapshot_all_tables(db_path)

                srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
                port = srv.server_address[1]
                th = threading.Thread(target=srv.serve_forever, daemon=True)
                th.start()
                base = f"http://127.0.0.1:{port}"
                bridge_tok = "".join(["r16", "-", "bridge", "-", "test", "-", "tok", "-", "123456"])
                try:
                    # Unauth -> 401
                    with self.assertRaises(urllib.error.HTTPError) as ctx401:
                        urllib.request.urlopen(f"{base}/api/social/queue-audit?draft_id={draft_id}", timeout=5)
                    self.assertEqual(ctx401.exception.code, 401)
                    ctx401.exception.close()

                    with patch.object(mfd_server, "read_x_bridge_token", return_value=bridge_tok):
                        headers = {"X-Cavalier-Bridge-Token": bridge_tok}

                        # Valid draft_id -> 200
                        req_ok = urllib.request.Request(f"{base}/api/social/queue-audit?draft_id={draft_id}", headers=headers)
                        with urllib.request.urlopen(req_ok, timeout=5) as resp:
                            self.assertEqual(resp.status, 200)
                            body = json.loads(resp.read().decode("utf-8"))
                        self.assertEqual(body["draft_id"], draft_id)
                        self.assertEqual(body["draft"]["id"], draft_id)
                        self.assertEqual(
                            body["draft"]["inspected_sha256"],
                            compute_inspected_sha256("", "Clean release update with no leaks.", "", ""),
                        )

                        # Unknown draft_id -> 404
                        req_404 = urllib.request.Request(f"{base}/api/social/queue-audit?draft_id=SOC-99999999", headers=headers)
                        with self.assertRaises(urllib.error.HTTPError) as ctx404:
                            urllib.request.urlopen(req_404, timeout=5)
                        self.assertEqual(ctx404.exception.code, 404)
                        ctx404.exception.close()

                        # Blank ?draft_id= -> 400
                        req_blank = urllib.request.Request(f"{base}/api/social/queue-audit?draft_id=", headers=headers)
                        with self.assertRaises(urllib.error.HTTPError) as ctx400:
                            urllib.request.urlopen(req_blank, timeout=5)
                        self.assertEqual(ctx400.exception.code, 400)
                        ctx400.exception.close()
                finally:
                    srv.shutdown()
                    srv.server_close()
                    th.join(timeout=3)
            finally:
                if prev_workers is None:
                    os.environ.pop("CAVALIER_DISABLE_BACKGROUND_WORKERS", None)
                else:
                    os.environ["CAVALIER_DISABLE_BACKGROUND_WORKERS"] = prev_workers

            self.assertEqual(before_tables, _snapshot_all_tables(db_path))


if __name__ == "__main__":
    unittest.main()
