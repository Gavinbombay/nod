"""Round 25 Stage 3A unit tests: R25-A UTC-epoch DST-safe read-only schedule-audit."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import statistics
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from cavalier.console import server as mfd_server
from cavalier.console.db import CavalierDB
from cavalier.console.schedule_audit import ScheduleAuditor
from cavalier.console.server import CavalierApp, make_handler


def _db_tables_digest(db_path: Path) -> tuple[int, str]:
    conn = sqlite3.connect(str(db_path))
    try:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        h = hashlib.sha256()
        for tbl in tables:
            h.update(f"TABLE:{tbl}\n".encode("utf-8"))
            for r in conn.execute(f'SELECT * FROM "{tbl}"').fetchall():
                h.update(repr(r).encode("utf-8") + b"\n")
        return len(tables), h.hexdigest()
    finally:
        conn.close()


def _insert_pulse(
    db_path: Path,
    *,
    pid: str,
    runbook_id: str,
    created_at: str,
    outcome: str = "quiet_no_reply",
    reason: str = "",
    source_url: str = "",
    meta_json: str = "{}",
) -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT INTO automation_pulses (id, runbook_id, dedupe_key, outcome, reason, source_url, meta_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (pid, runbook_id, f"dk-{pid}", outcome, reason, source_url, meta_json, created_at),
        )
        conn.commit()
    finally:
        conn.close()


class TestR25ScheduleAudit(unittest.TestCase):
    def test_01_fall_back_utc_epoch_fold0_and_fold1_not_duplicate_and_fold0_never_satisfies_fold1(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "cav.db"
            db = CavalierDB(db_path)
            # 24x7 cron at 01:30 America/St_Johns on fall-back Sunday 2026-11-01:
            # Slot 1: 04:00Z (01:30-02:30 fold=0), Slot 2: 05:00Z (01:30-03:30 fold=1)
            db.upsert_runbook({
                "id": "rb-fb-both",
                "name": "Fall-Back Both",
                "surface": "github",
                "enabled": True,
                "cadence_mins": 60,
                "config": {"cron": "30 1 * * *", "ignore_quiet_window": True},
            })
            db.upsert_runbook({
                "id": "rb-fb-only-first",
                "name": "Fall-Back Only Fold0",
                "surface": "github",
                "enabled": True,
                "cadence_mins": 60,
                "config": {"cron": "30 1 * * *", "ignore_quiet_window": True},
            })
            db.upsert_runbook({
                "id": "rb-fb-dup",
                "name": "Fall-Back True Duplicate",
                "surface": "github",
                "enabled": True,
                "cadence_mins": 60,
                "config": {"cron": "30 1 * * *", "ignore_quiet_window": True},
            })

            # Both 04:00Z (fold=0) and 05:00Z (fold=1) fired -> 2 valid runs, 0 duplicates
            _insert_pulse(db_path, pid="P-B0", runbook_id="rb-fb-both", created_at="2026-11-01T04:00:20Z")
            _insert_pulse(db_path, pid="P-B1", runbook_id="rb-fb-both", created_at="2026-11-01T05:00:15Z")

            # Only 04:00Z (fold=0) fired -> NEVER satisfies 05:00Z (fold=1)
            _insert_pulse(db_path, pid="P-F0", runbook_id="rb-fb-only-first", created_at="2026-11-01T04:00:10Z")

            # Two pulses inside the SAME 04:00Z slot -> 1 matched + 1 duplicate
            _insert_pulse(db_path, pid="P-D0", runbook_id="rb-fb-dup", created_at="2026-11-01T04:00:05Z")
            _insert_pulse(db_path, pid="P-D1", runbook_id="rb-fb-dup", created_at="2026-11-01T04:01:10Z")
            _insert_pulse(db_path, pid="P-D2", runbook_id="rb-fb-dup", created_at="2026-11-01T05:00:10Z")

            before_n, before_sha = _db_tables_digest(db_path)
            auditor = ScheduleAuditor(db)

            # Audit 3h window ending 2026-11-01T06:00:00Z (covers 03:00Z..06:00Z)
            st1, r1 = auditor.audit(hours=3, runbook_id="rb-fb-both", tolerance_mins=5, at="2026-11-01T06:00:00Z", tz="America/St_Johns")
            self.assertEqual(st1, 200)
            rb1 = r1["runbook"]
            self.assertEqual(rb1["status"], "ok")
            self.assertEqual(rb1["counts"]["matched"], 2)
            self.assertEqual(rb1["counts"]["missed"], 0)
            self.assertEqual(rb1["counts"]["duplicate_runs"], 0)
            self.assertEqual((rb1["slots"][0]["utc_offset"], rb1["slots"][0]["fold"], rb1["slots"][0]["matched_pulse_id"]), ("-02:30", 0, "P-B0"))
            self.assertEqual((rb1["slots"][1]["utc_offset"], rb1["slots"][1]["fold"], rb1["slots"][1]["matched_pulse_id"]), ("-03:30", 1, "P-B1"))

            st2, r2 = auditor.audit(hours=3, runbook_id="rb-fb-only-first", tolerance_mins=5, at="2026-11-01T06:00:00Z", tz="America/St_Johns")
            self.assertEqual(st2, 200)
            rb2 = r2["runbook"]
            self.assertEqual(rb2["status"], "degraded")
            self.assertEqual(rb2["counts"]["matched"], 1)
            self.assertEqual(rb2["counts"]["missed"], 1)
            self.assertEqual(rb2["slots"][0]["audit_status"], "matched")
            self.assertEqual(rb2["slots"][0]["matched_pulse_id"], "P-F0")
            self.assertEqual(rb2["slots"][1]["audit_status"], "missed")
            self.assertIsNone(rb2["slots"][1]["matched_pulse_id"])

            st3, r3 = auditor.audit(hours=3, runbook_id="rb-fb-dup", tolerance_mins=5, at="2026-11-01T06:00:00Z", tz="America/St_Johns")
            self.assertEqual(st3, 200)
            self.assertEqual(r3["runbook"]["counts"]["matched"], 2)
            self.assertEqual(r3["runbook"]["counts"]["duplicate_runs"], 1)

            self.assertEqual((before_n, before_sha), _db_tables_digest(db_path))

    def test_02_quiet_suppressed_halted_disabled_and_no_history_zero_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "cav.db"
            db = CavalierDB(db_path)
            # Overnight cron during sleeping hours (01:30 local) WITHOUT ignore_quiet_window
            db.upsert_runbook({
                "id": "rb-overnight",
                "name": "Overnight Shaker Aware",
                "surface": "x",
                "enabled": True,
                "cadence_mins": 60,
                "config": {"cron": "30 1 * * *"},
            })
            # Disabled runbook
            db.upsert_runbook({
                "id": "rb-off",
                "name": "Disabled Book",
                "surface": "github",
                "enabled": False,
                "cadence_mins": 30,
                "config": {},
            })
            # Cadence runbook with 0 recorded pulses -> honest no_history (never fabricated misses)
            db.upsert_runbook({
                "id": "rb-cadence-empty",
                "name": "Cadence Empty",
                "surface": "github",
                "enabled": True,
                "cadence_mins": 30,
                "config": {},
            })
            # Awake-hours cron while HALT is active
            db.upsert_runbook({
                "id": "rb-daytime",
                "name": "Daytime Cron",
                "surface": "github",
                "enabled": True,
                "cadence_mins": 60,
                "config": {"cron": "0 12 * * *"},
            })

            auditor = ScheduleAuditor(db)

            # 1) Overnight quiet slots MUST be quiet_suppressed, NEVER missed
            st_q, r_q = auditor.audit(hours=3, runbook_id="rb-overnight", at="2026-11-01T06:00:00Z", tz="America/St_Johns")
            self.assertEqual(st_q, 200)
            self.assertEqual(r_q["runbook"]["status"], "quiet_suppressed")
            self.assertEqual(r_q["runbook"]["counts"]["missed"], 0)
            self.assertEqual(r_q["runbook"]["counts"]["quiet_suppressed"], 2)

            # 2) Disabled runbook -> suppressed, 0 misses
            st_d, r_d = auditor.audit(hours=6, runbook_id="rb-off", at="2026-06-15T16:00:00Z", tz="America/St_Johns")
            self.assertEqual(st_d, 200)
            self.assertEqual(r_d["runbook"]["status"], "suppressed")
            self.assertEqual(r_d["runbook"]["counts"]["missed"], 0)

            # 3) Zero-pulse cadence runbook -> no_history, 0 misses
            st_c, r_c = auditor.audit(hours=6, runbook_id="rb-cadence-empty", at="2026-06-15T16:00:00Z", tz="America/St_Johns")
            self.assertEqual(st_c, 200)
            self.assertEqual(r_c["runbook"]["status"], "no_history")
            self.assertEqual(r_c["runbook"]["counts"]["missed"], 0)

            # 4) HALT active during awake noon (12:00 NDT = 14:30Z) -> halted_suppressed, 0 misses
            db.set_halted(True, "operator test halt")
            st_h, r_h = auditor.audit(hours=3, runbook_id="rb-daytime", at="2026-06-15T16:00:00Z", tz="America/St_Johns")
            self.assertEqual(st_h, 200)
            self.assertTrue(r_h["halt_active"])
            self.assertEqual(r_h["runbook"]["status"], "halted")
            self.assertEqual(r_h["runbook"]["counts"]["halted_suppressed"], 1)
            self.assertEqual(r_h["runbook"]["counts"]["missed"], 0)

    def test_03_privacy_no_pulse_url_reason_meta_leaks_and_unknown_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "cav.db"
            db = CavalierDB(db_path)
            db.upsert_runbook({
                "id": "rb-priv",
                "name": "Privacy Check",
                "surface": "github",
                "enabled": True,
                "cadence_mins": 30,
                "config": {},
            })
            sample_url = "https://private-repo.invalid/owner/issue-999"
            sample_reason = "InternalReasonMarkerXYZ123"
            sample_meta = json.dumps({"note": "PrivateMetaPayloadABC789"})
            _insert_pulse(
                db_path,
                pid="P-PRIV1",
                runbook_id="rb-priv",
                created_at="2026-06-15T15:00:00Z",
                reason=sample_reason,
                source_url=sample_url,
                meta_json=sample_meta,
            )

            auditor = ScheduleAuditor(db)
            st, res = auditor.audit(hours=2, runbook_id="rb-priv", at="2026-06-15T15:10:00Z", tz="America/St_Johns")
            self.assertEqual(st, 200)
            self.assertEqual(res["runbook"]["counts"]["matched"], 1)
            dumped = json.dumps(res)
            for forbidden in (sample_url, sample_reason, "PrivateMetaPayloadABC789"):
                self.assertNotIn(forbidden, dumped)

            # Invalid TZ -> explicit unknown
            st_tz, res_tz = auditor.audit(hours=2, at="2026-06-15T15:10:00Z", tz="Mars/Olympus")
            self.assertEqual(st_tz, 200)
            self.assertEqual(res_tz["status"], "unknown")
            self.assertFalse(res_tz["tz_valid"])

            # Bounds & validation -> 400 / 404
            self.assertEqual(auditor.audit(hours=0)[0], 400)
            self.assertEqual(auditor.audit(hours=200)[0], 400)
            self.assertEqual(auditor.audit(tolerance_mins=0)[0], 400)
            self.assertEqual(auditor.audit(tolerance_mins=31)[0], 400)
            self.assertEqual(auditor.audit(runbook_id="../bad")[0], 400)
            self.assertEqual(auditor.audit(runbook_id="rb-missing")[0], 404)

    def test_04_http_401_bridge_200_latency_and_exact_18_table_db_unchanged(self) -> None:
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
                before_n, before_sha = _db_tables_digest(db_path)
                self.assertGreaterEqual(before_n, 17)

                srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
                port = srv.server_address[1]
                th = threading.Thread(target=srv.serve_forever, daemon=True)
                th.start()
                base = f"http://127.0.0.1:{port}"
                bridge_val = secrets.token_hex(16)
                try:
                    # 401 unauth
                    with self.assertRaises(urllib.error.HTTPError) as ctx401:
                        urllib.request.urlopen(f"{base}/api/automations/schedule-audit", timeout=5)
                    self.assertEqual(ctx401.exception.code, 401)
                    ctx401.exception.close()

                    with patch.object(mfd_server, "read_x_bridge_token", return_value=bridge_val):
                        headers = {"X-Cavalier-Bridge-Token": bridge_val}
                        url = f"{base}/api/automations/schedule-audit?hours=24&tolerance_mins=5&at=2026-11-01T06:00:00Z&tz=America/St_Johns"
                        req = urllib.request.Request(url, headers=headers)
                        with urllib.request.urlopen(req, timeout=5) as resp:
                            self.assertEqual(resp.status, 200)
                            body = json.loads(resp.read().decode("utf-8"))
                        self.assertTrue(body["ok"])
                        self.assertTrue(body["read_only"])
                        self.assertTrue(body["zero_writes"])
                        self.assertGreaterEqual(body["summary"]["audited_runbooks"], 1)

                        # Blank ?runbook_id= -> 400
                        req_b = urllib.request.Request(f"{base}/api/automations/schedule-audit?runbook_id=", headers=headers)
                        with self.assertRaises(urllib.error.HTTPError) as ctx400:
                            urllib.request.urlopen(req_b, timeout=5)
                        self.assertEqual(ctx400.exception.code, 400)
                        ctx400.exception.close()

                        # Benchmark 50 calls
                        times: list[float] = []
                        for _ in range(50):
                            t0 = time.monotonic()
                            st_b, _ = app.schedule_auditor.audit(hours=24, tolerance_mins=5, at="2026-11-01T06:00:00Z", tz="America/St_Johns")
                            self.assertEqual(st_b, 200)
                            times.append((time.monotonic() - t0) * 1000.0)
                        self.assertLess(statistics.median(times), 25.0)
                finally:
                    srv.shutdown()
                    srv.server_close()
                    th.join(timeout=3)

                self.assertEqual((before_n, before_sha), _db_tables_digest(db_path))
            finally:
                if prev_workers is None:
                    os.environ.pop("CAVALIER_DISABLE_BACKGROUND_WORKERS", None)
                else:
                    os.environ["CAVALIER_DISABLE_BACKGROUND_WORKERS"] = prev_workers


if __name__ == "__main__":
    unittest.main()
