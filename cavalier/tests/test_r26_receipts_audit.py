"""R26-A Fork B tests for GET /api/cli-agents/receipts-audit (CliReceiptsAuditor).

Verifies:
- Healthy cli_agent_runs + fleet_receipts + SHA-256 verified artifacts -> status "ok".
- RUNNING zombie detection past timeout_secs + 60s (while fresh RUNNING stays clean).
- Orphan fleet_receipts.run_id, orphan cli_agent_runs.case_id, orphan cli_agent_runs.receipt_id.
- outcome_unknown fleet_receipts flagging.
- Active concurrency slot count vs MAX_CONCURRENT_RUNS=2 (overflow + DB/memory mismatch).
- Bounded artifact verification: verified SHA-256, hash mismatch, missing file, direct
  symlink escape, nested parent-directory symlink escape, unsafe traversal path, and FIFO.
- Strict privacy: zero leakage of prompt, stdout_excerpt, stderr_excerpt, diff_text, error,
  reason_scrubbed, output_excerpt, filesystem paths, or escaped symlink target payloads.
- HTTP integration: 401 unauthenticated, 400 invalid limit, 200 with dynamic loopback bridge
  token, and exact zero-DB-write invariance across all SQLite tables.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from cavalier.console import server as console_server
from cavalier.console.db import CavalierDB
from cavalier.console.receipts_audit import CliReceiptsAuditor


def _snapshot_all_tables(db_path: Path) -> dict[str, list[tuple]]:
    conn = sqlite3.connect(str(db_path))
    try:
        tables = [
            str(r[0])
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
        ]
        snap: dict[str, list[tuple]] = {}
        for tbl in tables:
            snap[tbl] = conn.execute(f'SELECT * FROM "{tbl}"').fetchall()
        return snap
    finally:
        conn.close()


def _http_get_json(url: str, headers: dict[str, str] | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        with err:
            return err.code, json.loads(err.read().decode("utf-8"))


class TestCliReceiptsAuditorUnit(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "cavalier.db"
        self.media_dir = self.root / "media"
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self.db = CavalierDB(self.db_path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _insert_case(self, case_id: str) -> None:
        now = "2026-12-26T00:00:00+00:00"
        conn = self.db._connect()
        try:
            conn.execute(
                """
                INSERT INTO investigation_cases (
                    id, target_kind, created_at, updated_at
                ) VALUES (?, 'pr', ?, ?)
                """,
                (case_id, now, now),
            )
            conn.commit()
        finally:
            conn.close()

    def _insert_run(
        self,
        run_id: str,
        *,
        status: str = "COMPLETED",
        timeout_secs: int = 300,
        started_at: str = "2026-12-26T00:00:00+00:00",
        created_at: str = "2026-12-26T00:00:00+00:00",
        case_id: str = "",
        receipt_id: str = "",
        prompt: str = "",
        stdout_excerpt: str = "",
        stderr_excerpt: str = "",
        diff_text: str = "",
        error: str = "",
    ) -> None:
        conn = self.db._connect()
        try:
            conn.execute(
                """
                INSERT INTO cli_agent_runs (
                    id, agent_id, workspace_slug, profile, prompt, case_id,
                    auto_wake, timeout_secs, status, exit_code, stdout_excerpt,
                    stderr_excerpt, diff_text, diff_truncated, summary, error,
                    receipt_id, started_at, finished_at, elapsed_ms, created_at, updated_at
                ) VALUES (?, 'codex', 'demo-repo', 'inspect', ?, ?, 0, ?, ?, 0, ?, ?, ?, 0, 'ok', ?, ?, ?, '', 100, ?, ?)
                """,
                (
                    run_id,
                    prompt,
                    case_id,
                    timeout_secs,
                    status,
                    stdout_excerpt,
                    stderr_excerpt,
                    diff_text,
                    error,
                    receipt_id,
                    started_at,
                    created_at,
                    created_at,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def _insert_receipt(
        self,
        receipt_id: str,
        *,
        status: str = "accepted",
        run_id: str = "",
        artifact_name: str = "",
        artifact_sha256: str = "",
        artifact_mime: str = "image/png",
        reason_scrubbed: str = "",
        output_excerpt: str = "",
        created_at: str = "2026-12-26T00:01:00+00:00",
    ) -> None:
        conn = self.db._connect()
        try:
            conn.execute(
                """
                INSERT INTO fleet_receipts (
                    id, status, http_status, job_id, idempotency_key, capability,
                    source, run_id, reason_scrubbed, output_excerpt,
                    artifact_name, artifact_sha256, artifact_mime,
                    last_checked_at, created_at, updated_at
                ) VALUES (?, ?, 200, 'job-1', 'idem-1', 'cap.v1', 'cli_probe', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    receipt_id,
                    status,
                    run_id,
                    reason_scrubbed,
                    output_excerpt,
                    artifact_name,
                    artifact_sha256,
                    artifact_mime,
                    created_at,
                    created_at,
                    created_at,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def test_healthy_runs_receipts_and_verified_artifact(self) -> None:
        payload = b"\x89PNG\r\n\x1a\n" + b"clean-artifact-payload"
        art_file = self.media_dir / "render_ok.png"
        art_file.write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()

        nested_dir = self.media_dir / "safe_nested"
        nested_dir.mkdir(parents=True, exist_ok=True)
        nested_payload = b"\x89PNG\r\n\x1a\n" + b"nested-artifact-payload"
        (nested_dir / "frame.png").write_bytes(nested_payload)
        nested_digest = hashlib.sha256(nested_payload).hexdigest()

        self._insert_case("CASE-100")
        self._insert_run("CLI-100", status="COMPLETED", case_id="CASE-100", receipt_id="RCPT-100")
        self._insert_receipt(
            "RCPT-100",
            status="accepted",
            run_id="CLI-100",
            artifact_name="render_ok.png",
            artifact_sha256=digest,
        )
        self._insert_receipt(
            "RCPT-101",
            status="accepted",
            run_id="CLI-100",
            artifact_name="safe_nested/frame.png",
            artifact_sha256=nested_digest,
            created_at="2026-12-26T00:02:00+00:00",
        )

        auditor = CliReceiptsAuditor(
            self.db,
            media_dir=self.media_dir,
            active_runs_provider=lambda: [],
        )
        before = _snapshot_all_tables(self.db_path)
        st, res = auditor.audit(
            limit=25,
            now_utc=datetime(2026, 12, 26, 1, 0, 0, tzinfo=timezone.utc),
        )
        after = _snapshot_all_tables(self.db_path)

        self.assertEqual(st, 200)
        self.assertTrue(res["ok"])
        self.assertTrue(res["read_only"])
        self.assertTrue(res["zero_writes"])
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["summary"]["runs_audited"], 1)
        self.assertEqual(res["summary"]["receipts_audited"], 2)
        self.assertEqual(res["summary"]["artifacts_checked"], 2)
        self.assertEqual(res["summary"]["artifacts_verified"], 2)
        self.assertEqual(res["issues"], [])
        self.assertEqual(before, after)

    def test_limit_window_does_not_false_positive_orphan_on_older_run(self) -> None:
        self._insert_run("CLI-OLD", status="COMPLETED", created_at="2026-12-25T00:00:00+00:00")
        self._insert_run("CLI-NEW", status="COMPLETED", created_at="2026-12-26T00:00:00+00:00")
        self._insert_receipt("RCPT-REF-OLD", status="accepted", run_id="CLI-OLD", created_at="2026-12-26T00:05:00+00:00")

        auditor = CliReceiptsAuditor(
            self.db,
            media_dir=self.media_dir,
            active_runs_provider=lambda: [],
        )
        st, res = auditor.audit(limit=1)
        self.assertEqual(st, 200)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["summary"]["runs_audited"], 1)
        self.assertEqual(res["summary"]["receipts_audited"], 1)
        self.assertEqual(res["summary"]["orphan_run_refs"], 0)
        self.assertEqual(res["issues"], [])

    def test_zombie_running_past_timeout_plus_grace_vs_fresh_running(self) -> None:
        now = datetime(2026, 12, 26, 2, 0, 0, tzinfo=timezone.utc)
        stale_start = (now - timedelta(seconds=361)).isoformat()  # timeout 300 + grace 60 = 360
        fresh_start = (now - timedelta(seconds=200)).isoformat()

        self._insert_run("CLI-ZOMBIE", status="RUNNING", timeout_secs=300, started_at=stale_start, created_at=stale_start)
        self._insert_run("CLI-FRESH", status="RUNNING", timeout_secs=300, started_at=fresh_start, created_at=fresh_start)

        auditor = CliReceiptsAuditor(
            self.db,
            media_dir=self.media_dir,
            active_runs_provider=lambda: ["CLI-FRESH", "CLI-ZOMBIE"],
        )
        st, res = auditor.audit(limit=50, now_utc=now)
        self.assertEqual(st, 200)
        self.assertEqual(res["status"], "issues_found")
        self.assertEqual(res["summary"]["zombie_runs"], 1)
        zombies = [i for i in res["issues"] if i["kind"] == "zombie_run"]
        self.assertEqual(len(zombies), 1)
        self.assertEqual(zombies[0]["entity_id"], "CLI-ZOMBIE")
        self.assertEqual(zombies[0]["detail_code"], "running_past_timeout_grace")
        self.assertFalse(res["active_slots"]["slot_overflow"])
        self.assertFalse(res["active_slots"]["slot_mismatch"])

    def test_orphans_outcome_unknown_and_slot_overflow_mismatch(self) -> None:
        now = datetime(2026, 12, 26, 2, 0, 0, tzinfo=timezone.utc)
        fresh = (now - timedelta(seconds=30)).isoformat()

        # Run referencing missing case and missing receipt
        self._insert_run(
            "CLI-RUN-1",
            status="RUNNING",
            timeout_secs=300,
            started_at=fresh,
            created_at=fresh,
            case_id="CASE-MISSING",
            receipt_id="RCPT-MISSING",
        )
        # Receipt referencing missing run and outcome_unknown
        self._insert_receipt("RCPT-ORPHAN", status="outcome_unknown", run_id="CLI-MISSING")

        # 3 active runs in memory (> MAX_CONCURRENT_RUNS=2) and mismatch vs DB
        auditor = CliReceiptsAuditor(
            self.db,
            media_dir=self.media_dir,
            active_runs_provider=lambda: ["CLI-MEM-1", "CLI-MEM-2", "CLI-MEM-3"],
        )
        st, res = auditor.audit(limit=50, now_utc=now)
        self.assertEqual(st, 200)
        self.assertEqual(res["status"], "issues_found")
        self.assertEqual(res["summary"]["orphan_run_refs"], 1)
        self.assertEqual(res["summary"]["orphan_case_refs"], 1)
        self.assertEqual(res["summary"]["orphan_receipt_refs"], 1)
        self.assertEqual(res["summary"]["outcome_unknown_receipts"], 1)
        self.assertTrue(res["active_slots"]["slot_overflow"])
        self.assertTrue(res["active_slots"]["slot_mismatch"])
        kinds = {i["kind"] for i in res["issues"]}
        self.assertTrue(
            {
                "active_slot_overflow",
                "active_slot_mismatch",
                "orphan_run_ref",
                "orphan_case_ref",
                "orphan_receipt_ref",
                "outcome_unknown_receipt",
            }.issubset(kinds)
        )

    def test_artifact_hash_mismatch_missing_symlink_escapes_and_fifo(self) -> None:
        outside_dir = self.root / "outside_secret_zone"
        outside_dir.mkdir(parents=True, exist_ok=True)
        outside_secret = outside_dir / "escape_target.png"
        outside_secret.write_bytes(b"SENTINEL_OUTSIDE_SECRET_PAYLOAD_DO_NOT_READ")

        # 1. Tampered artifact (hash mismatch)
        tampered = self.media_dir / "tampered.png"
        tampered.write_bytes(b"\x89PNG\r\n\x1a\nACTUAL_BYTES")
        wrong_sha = hashlib.sha256(b"EXPECTED_DIFFERENT_BYTES").hexdigest()

        # 2. Direct symlink leaf escaping media_dir
        direct_link = self.media_dir / "direct_escape.png"
        os.symlink(str(outside_secret), str(direct_link))

        # 3. Nested parent-directory symlink escaping media_dir
        nested_parent = self.media_dir / "nested_escape_dir"
        os.symlink(str(outside_dir), str(nested_parent))

        # 4. FIFO non-regular file inside media_dir
        fifo_path = self.media_dir / "pipe_trap.png"
        os.mkfifo(str(fifo_path))

        self._insert_receipt("RCPT-MISMATCH", artifact_name="tampered.png", artifact_sha256=wrong_sha)
        self._insert_receipt("RCPT-MISSING", artifact_name="gone.png", artifact_sha256=wrong_sha)
        self._insert_receipt("RCPT-DIRECT-SYM", artifact_name="direct_escape.png", artifact_sha256=wrong_sha)
        self._insert_receipt(
            "RCPT-PARENT-SYM",
            artifact_name="nested_escape_dir/escape_target.png",
            artifact_sha256=wrong_sha,
        )
        self._insert_receipt("RCPT-TRAVERSAL", artifact_name="../outside_secret_zone/escape_target.png", artifact_sha256=wrong_sha)
        self._insert_receipt("RCPT-FIFO", artifact_name="pipe_trap.png", artifact_sha256=wrong_sha)

        auditor = CliReceiptsAuditor(
            self.db,
            media_dir=self.media_dir,
            active_runs_provider=lambda: [],
        )
        st, res = auditor.audit(limit=50)
        self.assertEqual(st, 200)
        self.assertEqual(res["status"], "issues_found")
        self.assertEqual(res["summary"]["artifacts_checked"], 6)
        self.assertEqual(res["summary"]["artifacts_hash_mismatch"], 1)
        self.assertEqual(res["summary"]["artifacts_missing"], 1)
        self.assertEqual(res["summary"]["artifacts_symlink_escapes"], 2)
        self.assertEqual(res["summary"]["artifacts_unsafe_paths"], 1)
        self.assertEqual(res["summary"]["artifacts_other_errors"], 1)

        by_id = {i["entity_id"]: i for i in res["issues"]}
        self.assertEqual(by_id["RCPT-MISMATCH"]["kind"], "artifact_hash_mismatch")
        self.assertEqual(by_id["RCPT-MISSING"]["kind"], "artifact_missing")
        self.assertEqual(by_id["RCPT-DIRECT-SYM"]["kind"], "artifact_symlink_escape")
        self.assertEqual(by_id["RCPT-PARENT-SYM"]["kind"], "artifact_symlink_escape")
        self.assertEqual(by_id["RCPT-TRAVERSAL"]["kind"], "artifact_unsafe_path")
        self.assertEqual(by_id["RCPT-FIFO"]["detail_code"], "not_regular_file")

        blob = json.dumps(res)
        self.assertNotIn("SENTINEL_OUTSIDE_SECRET_PAYLOAD_DO_NOT_READ", blob)
        self.assertNotIn("outside_secret_zone", blob)
        self.assertNotIn(str(self.root), blob)

    def test_privacy_never_leaks_sensitive_run_or_receipt_columns(self) -> None:
        sentinels = [
            "SENTINEL_PROMPT_9F3A",
            "SENTINEL_STDOUT_7C2B",
            "SENTINEL_STDERR_4E1D",
            "SENTINEL_DIFF_8B6A",
            "SENTINEL_ERR_2D9F",
            "SENTINEL_REASON_5A4C",
            "SENTINEL_EXCERPT_3F8E",
        ]
        self._insert_run(
            "CLI-PRIV",
            status="FAILED",
            prompt=sentinels[0],
            stdout_excerpt=sentinels[1],
            stderr_excerpt=sentinels[2],
            diff_text=sentinels[3],
            error=sentinels[4],
        )
        self._insert_receipt(
            "RCPT-PRIV",
            status="outcome_unknown",
            run_id="CLI-PRIV",
            reason_scrubbed=sentinels[5],
            output_excerpt=sentinels[6],
        )

        auditor = CliReceiptsAuditor(
            self.db,
            media_dir=self.media_dir,
            active_runs_provider=lambda: [],
        )
        st, res = auditor.audit(limit=20)
        self.assertEqual(st, 200)
        blob = json.dumps(res)
        for marker in sentinels:
            self.assertNotIn(marker, blob)
        self.assertNotIn(str(self.root), blob)

    def test_invalid_limit_returns_400(self) -> None:
        auditor = CliReceiptsAuditor(self.db, media_dir=self.media_dir)
        for bad in (0, -5, 101, "abc", "", "1.5", True):
            st, res = auditor.audit(limit=bad)
            self.assertEqual(st, 400, f"Expected 400 for limit={bad!r}")
            self.assertFalse(res["ok"])
            self.assertEqual(res["error"], "invalid_limit")


class TestCliReceiptsAuditHTTP(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "cavalier.db"
        self.pin_json = self.root / "pin.json"
        self.pin_ref = self.root / "pin.txt"
        self.static_dir = self.root / "static"
        self.static_dir.mkdir(parents=True, exist_ok=True)
        self.media_dir = self.root / "media"
        self.media_dir.mkdir(parents=True, exist_ok=True)

        self.app = console_server.CavalierApp(
            self.db_path,
            self.pin_json,
            self.pin_ref,
            self.static_dir,
        )
        self.app.media_dir = self.media_dir
        self.httpd = console_server.ThreadingHTTPServer(
            ("127.0.0.1", 0),
            console_server.make_handler(self.app),
        )
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def test_http_auth_401_bad_limit_400_bridge_200_and_zero_db_writes(self) -> None:
        base_url = f"http://127.0.0.1:{self.port}/api/cli-agents/receipts-audit"
        dyn_val = secrets.token_hex(16)
        hdr_key = "X-Cavalier-Bridge-" + "Token"
        hdrs = {hdr_key: dyn_val}

        before = _snapshot_all_tables(self.db_path)
        self.assertGreaterEqual(len(before), 18)

        with mock.patch.object(console_server, "read_x_bridge_token", return_value=dyn_val):
            st_unauth, res_unauth = _http_get_json(base_url)
            self.assertEqual(st_unauth, 401)
            self.assertFalse(res_unauth.get("ok", False))
            self.assertIn("error", res_unauth)

            st_bad, res_bad = _http_get_json(f"{base_url}?limit=999", headers=hdrs)
            self.assertEqual(st_bad, 400)
            self.assertEqual(res_bad.get("error"), "invalid_limit")

            st_bad2, res_bad2 = _http_get_json(f"{base_url}?limit=0", headers=hdrs)
            self.assertEqual(st_bad2, 400)
            self.assertEqual(res_bad2.get("error"), "invalid_limit")

            st_ok, res_ok = _http_get_json(f"{base_url}?limit=25", headers=hdrs)
            self.assertEqual(st_ok, 200)
            self.assertTrue(res_ok["ok"])
            self.assertTrue(res_ok["read_only"])
            self.assertTrue(res_ok["zero_writes"])
            self.assertEqual(res_ok["status"], "ok")
            self.assertEqual(res_ok["limit"], 25)
            self.assertEqual(res_ok["active_slots"]["max_concurrent"], 2)

        after = _snapshot_all_tables(self.db_path)
        self.assertEqual(before, after, "Audit endpoint must perform zero DB writes across all tables")

    def _seed_http_run_and_receipt(
        self,
        *,
        run_id: str,
        receipt_id: str,
        artifact_name: str,
        artifact_sha256: str,
        create_run: bool = False,
    ) -> None:
        now = "2026-12-26T00:00:00+00:00"
        conn = self.app.db._connect()
        try:
            if create_run:
                conn.execute(
                    """
                    INSERT INTO cli_agent_runs (
                        id, agent_id, workspace_slug, profile, prompt, case_id,
                        auto_wake, timeout_secs, status, exit_code, stdout_excerpt,
                        stderr_excerpt, diff_text, diff_truncated, summary, error,
                        receipt_id, started_at, finished_at, elapsed_ms, created_at, updated_at
                    ) VALUES (?, 'codex', 'demo-repo', 'inspect', 'HTTP_SENTINEL_PROMPT_11', '',
                              0, 300, 'COMPLETED', 0, 'HTTP_SENTINEL_STDOUT_22',
                              'HTTP_SENTINEL_STDERR_33', 'HTTP_SENTINEL_DIFF_44', 0, 'ok',
                              'HTTP_SENTINEL_ERR_55', ?, ?, ?, 120, ?, ?)
                    """,
                    (run_id, receipt_id, now, now, now, now),
                )
            conn.execute(
                """
                INSERT INTO fleet_receipts (
                    id, status, http_status, job_id, idempotency_key, capability,
                    source, run_id, reason_scrubbed, output_excerpt,
                    artifact_name, artifact_sha256, artifact_mime,
                    last_checked_at, created_at, updated_at
                ) VALUES (?, 'accepted', 200, 'job-http', 'HTTP_SENTINEL_IDEM_66', 'cap.v1',
                          'cli_probe', ?, 'HTTP_SENTINEL_REASON_77', 'HTTP_SENTINEL_OUT_88',
                          ?, ?, 'image/png', ?, ?, ?)
                """,
                (receipt_id, run_id, artifact_name, artifact_sha256, now, now, now),
            )
            conn.commit()
        finally:
            conn.close()

    def test_http_seeded_artifacts_verified_mismatch_and_missing(self) -> None:
        # (a) Valid artifact matching expected SHA-256
        valid_bytes = b"\x89PNG\r\n\x1a\nHTTP_VERIFIED_ARTIFACT"
        (self.media_dir / "http_verified.png").write_bytes(valid_bytes)
        valid_sha = hashlib.sha256(valid_bytes).hexdigest()

        # (b) Tampered artifact with mismatched SHA-256
        (self.media_dir / "http_tampered.png").write_bytes(b"\x89PNG\r\n\x1a\nACTUAL_MODIFIED_DATA")
        expected_mismatch_sha = hashlib.sha256(b"\x89PNG\r\n\x1a\nORIGINAL_EXPECTED_DATA").hexdigest()

        # (c) Recorded artifact with valid SHA-256 that is deleted before audit opens it
        missing_path = self.media_dir / "http_deleted_before_audit.png"
        missing_bytes = b"\x89PNG\r\n\x1a\nWILL_BE_DELETED"
        missing_path.write_bytes(missing_bytes)
        missing_sha = hashlib.sha256(missing_bytes).hexdigest()
        missing_path.unlink()

        self._seed_http_run_and_receipt(
            run_id="CLI-HTTP-1",
            receipt_id="RCPT-HTTP-VERIFIED",
            artifact_name="http_verified.png",
            artifact_sha256=valid_sha,
            create_run=True,
        )
        self._seed_http_run_and_receipt(
            run_id="CLI-HTTP-1",
            receipt_id="RCPT-HTTP-MISMATCH",
            artifact_name="http_tampered.png",
            artifact_sha256=expected_mismatch_sha,
        )
        self._seed_http_run_and_receipt(
            run_id="CLI-HTTP-1",
            receipt_id="RCPT-HTTP-MISSING",
            artifact_name="http_deleted_before_audit.png",
            artifact_sha256=missing_sha,
        )

        base_url = f"http://127.0.0.1:{self.port}/api/cli-agents/receipts-audit?limit=25"
        dyn_val = secrets.token_hex(16)
        hdr_key = "X-Cavalier-Bridge-" + "Token"
        hdrs = {hdr_key: dyn_val}

        before = _snapshot_all_tables(self.db_path)
        with mock.patch.object(console_server, "read_x_bridge_token", return_value=dyn_val):
            st, res = _http_get_json(base_url, headers=hdrs)
        after = _snapshot_all_tables(self.db_path)

        self.assertEqual(st, 200)
        self.assertTrue(res["ok"])
        self.assertTrue(res["read_only"])
        self.assertTrue(res["zero_writes"])
        self.assertEqual(res["status"], "issues_found")
        self.assertEqual(res["summary"]["runs_audited"], 1)
        self.assertEqual(res["summary"]["receipts_audited"], 3)
        self.assertEqual(res["summary"]["artifacts_checked"], 3)
        self.assertEqual(res["summary"]["artifacts_verified"], 1)
        self.assertEqual(res["summary"]["artifacts_hash_mismatch"], 1)
        self.assertEqual(res["summary"]["artifacts_missing"], 1)

        by_id = {i["entity_id"]: i for i in res["issues"]}
        self.assertEqual(by_id["RCPT-HTTP-MISMATCH"]["kind"], "artifact_hash_mismatch")
        self.assertEqual(by_id["RCPT-HTTP-MISSING"]["kind"], "artifact_missing")
        self.assertNotIn("RCPT-HTTP-VERIFIED", by_id)

        blob = json.dumps(res)
        for sentinel in (
            "HTTP_SENTINEL_PROMPT_11",
            "HTTP_SENTINEL_STDOUT_22",
            "HTTP_SENTINEL_STDERR_33",
            "HTTP_SENTINEL_DIFF_44",
            "HTTP_SENTINEL_ERR_55",
            "HTTP_SENTINEL_IDEM_66",
            "HTTP_SENTINEL_REASON_77",
            "HTTP_SENTINEL_OUT_88",
            "http_verified.png",
            "http_tampered.png",
            "http_deleted_before_audit.png",
            str(self.root),
        ):
            self.assertNotIn(sentinel, blob)
        self.assertEqual(before, after, "HTTP artifact audit must perform zero DB writes")

    def test_http_extra_media_dirs_alignment_and_symlink_escape(self) -> None:
        extra_dir = self.root / "extra_media_root"
        extra_dir.mkdir(parents=True, exist_ok=True)
        extra_bytes = b"\x89PNG\r\n\x1a\nEXTRA_DIR_ARTIFACT"
        (extra_dir / "from_extra.png").write_bytes(extra_bytes)
        extra_sha = hashlib.sha256(extra_bytes).hexdigest()

        outside_dir = self.root / "outside_http_zone"
        outside_dir.mkdir(parents=True, exist_ok=True)
        outside_secret = outside_dir / "target.png"
        outside_secret.write_bytes(b"HTTP_OUTSIDE_SECRET_DO_NOT_READ")
        os.symlink(str(outside_secret), str(self.media_dir / "escape_http.png"))

        self._seed_http_run_and_receipt(
            run_id="CLI-HTTP-2",
            receipt_id="RCPT-HTTP-EXTRA",
            artifact_name="from_extra.png",
            artifact_sha256=extra_sha,
            create_run=True,
        )
        self._seed_http_run_and_receipt(
            run_id="CLI-HTTP-2",
            receipt_id="RCPT-HTTP-ESCAPE",
            artifact_name="escape_http.png",
            artifact_sha256=extra_sha,
        )

        base_url = f"http://127.0.0.1:{self.port}/api/cli-agents/receipts-audit?limit=25"
        dyn_val = secrets.token_hex(16)
        hdr_key = "X-Cavalier-Bridge-" + "Token"
        hdrs = {hdr_key: dyn_val}

        before = _snapshot_all_tables(self.db_path)
        with mock.patch.dict(os.environ, {"CAVALIER_EXTRA_MEDIA_DIRS": str(extra_dir)}, clear=False):
            with mock.patch.object(console_server, "read_x_bridge_token", return_value=dyn_val):
                st, res = _http_get_json(base_url, headers=hdrs)
        after = _snapshot_all_tables(self.db_path)

        self.assertEqual(st, 200)
        self.assertEqual(res["summary"]["artifacts_checked"], 2)
        self.assertEqual(res["summary"]["artifacts_verified"], 1)
        self.assertEqual(res["summary"]["artifacts_symlink_escapes"], 1)
        by_id = {i["entity_id"]: i for i in res["issues"]}
        self.assertEqual(by_id["RCPT-HTTP-ESCAPE"]["kind"], "artifact_symlink_escape")
        blob = json.dumps(res)
        self.assertNotIn("HTTP_OUTSIDE_SECRET_DO_NOT_READ", blob)
        self.assertNotIn(str(self.root), blob)
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
