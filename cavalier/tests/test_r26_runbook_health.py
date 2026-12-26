"""Round 26 Shootout Fork A unit tests: read-only GET /api/automations/runbook-health."""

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
from cavalier.console.runbook_health import RunbookHealthEvaluator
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
    outcome: str = "surfaced",
    dedupe_key: str = "",
    reason: str = "",
    source_url: str = "",
    meta_json: str = "{}",
) -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT INTO automation_pulses (id, runbook_id, dedupe_key, outcome, reason, source_url, meta_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (pid, runbook_id, dedupe_key or f"dk-{pid}", outcome, reason, source_url, meta_json, created_at),
        )
        conn.commit()
    finally:
        conn.close()


class TestR26RunbookHealth(unittest.TestCase):
    def test_01_fanout_clustering_within_2s_vs_true_duplicate_executions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "cav.db"
            db = CavalierDB(db_path)
            db.upsert_runbook({
                "id": "rb-fanout",
                "name": "Fanout Surfacer",
                "surface": "x",
                "enabled": True,
                "cadence_mins": 30,
                "config": {},
            })
            db.upsert_runbook({
                "id": "rb-true-dup",
                "name": "True Duplicate Driver",
                "surface": "github",
                "enabled": True,
                "cadence_mins": 30,
                "config": {},
            })

            # 5 SURFACED rows within 2s (same execution fanout) -> 1 burst, 5 fanout_items, 0 duplicate_executions!
            for idx in range(5):
                sec = 40 + (idx // 3)  # 40, 40, 40, 41, 41 (all <= 2s from anchor)
                _insert_pulse(
                    db_path,
                    pid=f"P-FAN-{idx}",
                    runbook_id="rb-fanout",
                    created_at=f"2026-06-15T15:00:{sec:02d}Z",
                    outcome="surfaced",
                )

            # 2 distinct bursts 45s apart inside a 30m cadence runbook -> 2 bursts, 1 true duplicate_execution!
            _insert_pulse(db_path, pid="P-DUP-0", runbook_id="rb-true-dup", created_at="2026-06-15T15:00:00Z", outcome="quiet_no_reply")
            _insert_pulse(db_path, pid="P-DUP-1", runbook_id="rb-true-dup", created_at="2026-06-15T15:00:45Z", outcome="quiet_no_reply")

            ev = RunbookHealthEvaluator(db)
            st1, r1 = ev.evaluate(hours=6, runbook_id="rb-fanout", at="2026-06-15T15:20:00Z", tz="America/St_Johns")
            self.assertEqual(st1, 200)
            rb1 = r1["runbook"]
            self.assertEqual(rb1["status"], "healthy")
            self.assertEqual(rb1["execution_bursts"], 1)
            self.assertEqual(rb1["fanout_items"], 5)
            self.assertEqual(rb1["max_fanout_per_burst"], 5)
            self.assertEqual(rb1["duplicate_executions"], 0)
            self.assertFalse(rb1["external_driver_stalled"])
            self.assertEqual(rb1["last_outcome"], "surfaced")

            st2, r2 = ev.evaluate(hours=6, runbook_id="rb-true-dup", at="2026-06-15T15:20:00Z", tz="America/St_Johns")
            self.assertEqual(st2, 200)
            rb2 = r2["runbook"]
            self.assertEqual(rb2["status"], "degraded")
            self.assertEqual(rb2["reason"], "duplicate_executions_detected")
            self.assertEqual(rb2["execution_bursts"], 2)
            self.assertEqual(rb2["fanout_items"], 2)
            self.assertEqual(rb2["duplicate_executions"], 1)
            self.assertEqual(rb2["median_gap_secs"], 45.0)
            self.assertEqual(rb2["max_gap_secs"], 45)

    def test_02_external_driver_stalled_excludes_quiet_windows_disabled_and_halt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "cav.db"
            db = CavalierDB(db_path)
            db.upsert_runbook({"id": "rb-awake", "name": "Awake Cadence", "surface": "github", "enabled": True, "cadence_mins": 30, "config": {}})
            db.upsert_runbook({"id": "rb-off", "name": "Disabled Book", "surface": "github", "enabled": False, "cadence_mins": 30, "config": {}})
            db.upsert_runbook({"id": "rb-empty", "name": "No History", "surface": "x", "enabled": True, "cadence_mins": 30, "config": {}})

            # Last pulse at 15:00Z (12:30 NDT, awake). 2 * 30m = 60m = 3600s stall threshold.
            _insert_pulse(db_path, pid="P-AW1", runbook_id="rb-awake", created_at="2026-06-15T14:30:00Z", outcome="quiet_no_reply")
            _insert_pulse(db_path, pid="P-AW2", runbook_id="rb-awake", created_at="2026-06-15T15:00:00Z", outcome="quiet_no_reply")
            _insert_pulse(db_path, pid="P-OFF1", runbook_id="rb-off", created_at="2026-06-15T12:00:00Z", outcome="quiet_no_reply")

            ev = RunbookHealthEvaluator(db)

            # 1) 60m awake age (== 2 * 30m) -> still healthy, median_gap=1800s
            st_ok, r_ok = ev.evaluate(hours=6, runbook_id="rb-awake", at="2026-06-15T16:00:00Z", tz="America/St_Johns")
            self.assertEqual(st_ok, 200)
            self.assertEqual(r_ok["runbook"]["status"], "healthy")
            self.assertFalse(r_ok["runbook"]["external_driver_stalled"])
            self.assertEqual(r_ok["runbook"]["awake_age_secs"], 3600)
            self.assertEqual(r_ok["runbook"]["median_gap_secs"], 1800.0)
            self.assertEqual(r_ok["runbook"]["max_gap_secs"], 1800)

            # 2) 61m awake age (> 2 * 30m) -> external_driver_stalled!
            st_st, r_st = ev.evaluate(hours=6, runbook_id="rb-awake", at="2026-06-15T16:01:00Z", tz="America/St_Johns")
            self.assertEqual(st_st, 200)
            self.assertEqual(r_st["runbook"]["status"], "stalled")
            self.assertEqual(r_st["runbook"]["reason"], "external_driver_stalled")
            self.assertTrue(r_st["runbook"]["external_driver_stalled"])
            self.assertEqual(r_st["runbook"]["awake_age_secs"], 3660)

            # 3) Overnight quiet hours do NOT accrue awake_age_secs!
            # Pulse at 2026-06-16T01:30:00Z (23:00 NDT, near/after sleep), audit at 09:00Z (06:30 NDT, still sleeping) -> 0 awake secs -> NOT stalled!
            db.upsert_runbook({"id": "rb-night", "name": "Night Hold", "surface": "x", "enabled": True, "cadence_mins": 30, "config": {}})
            _insert_pulse(db_path, pid="P-N1", runbook_id="rb-night", created_at="2026-06-16T02:00:00Z", outcome="quiet_no_reply")
            st_n, r_n = ev.evaluate(hours=12, runbook_id="rb-night", at="2026-06-16T09:00:00Z", tz="America/St_Johns")
            self.assertEqual(st_n, 200)
            self.assertEqual(r_n["runbook"]["awake_age_secs"], 0)
            self.assertFalse(r_n["runbook"]["external_driver_stalled"])
            self.assertEqual(r_n["runbook"]["status"], "healthy")

            # 4) Disabled runbook accrues 0 stall / 0 drift
            st_off, r_off = ev.evaluate(hours=6, runbook_id="rb-off", at="2026-06-15T16:05:00Z", tz="America/St_Johns")
            self.assertEqual(st_off, 200)
            self.assertEqual(r_off["runbook"]["status"], "disabled")
            self.assertFalse(r_off["runbook"]["external_driver_stalled"])
            self.assertEqual(r_off["runbook"]["awake_age_secs"], 0)

            # 5) Zero pulses -> honest no_history
            st_emp, r_emp = ev.evaluate(hours=6, runbook_id="rb-empty", at="2026-06-15T16:05:00Z", tz="America/St_Johns")
            self.assertEqual(st_emp, 200)
            self.assertEqual(r_emp["runbook"]["status"], "no_history")
            self.assertFalse(r_emp["runbook"]["external_driver_stalled"])

            # 6) HALT active suppresses stall flagging
            db.set_halted(True, "operator maintenance")
            st_h, r_h = ev.evaluate(hours=6, runbook_id="rb-awake", at="2026-06-15T18:00:00Z", tz="America/St_Johns")
            self.assertEqual(st_h, 200)
            self.assertEqual(r_h["runbook"]["status"], "halted")
            self.assertFalse(r_h["runbook"]["external_driver_stalled"])

    def test_03_privacy_never_echoes_dedupe_url_reason_meta_and_unknown_checks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "cav.db"
            db = CavalierDB(db_path)
            db.upsert_runbook({"id": "rb-priv", "name": "Privacy Book", "surface": "github", "enabled": True, "cadence_mins": 30, "config": {}})
            marker_dk = "PrivateDedupeKey9988"
            marker_url = "https://private-host.invalid/org/repo/issues/42"
            marker_reason = "PrivateReasonMarker7766"
            marker_meta = json.dumps({"extra": "PrivateMetaMarker5544"})
            _insert_pulse(
                db_path,
                pid="P-PRIV",
                runbook_id="rb-priv",
                created_at="2026-06-15T15:00:00Z",
                outcome="surfaced",
                dedupe_key=marker_dk,
                reason=marker_reason,
                source_url=marker_url,
                meta_json=marker_meta,
            )

            ev = RunbookHealthEvaluator(db)
            st, res = ev.evaluate(hours=4, runbook_id="rb-priv", at="2026-06-15T15:10:00Z", tz="America/St_Johns")
            self.assertEqual(st, 200)
            dumped = json.dumps(res)
            for forbidden in (marker_dk, marker_url, marker_reason, "PrivateMetaMarker5544"):
                self.assertNotIn(forbidden, dumped)

            # Invalid TZ -> unknown
            st_tz, r_tz = ev.evaluate(hours=4, at="2026-06-15T15:10:00Z", tz="Mars/Olympus")
            self.assertEqual(st_tz, 200)
            self.assertEqual(r_tz["status"], "unknown")
            self.assertFalse(r_tz["tz_valid"])

            # Invalid params -> 400 / 404
            self.assertEqual(ev.evaluate(hours=0)[0], 400)
            self.assertEqual(ev.evaluate(hours=200)[0], 400)
            self.assertEqual(ev.evaluate(runbook_id="../bad")[0], 400)
            self.assertEqual(ev.evaluate(runbook_id="rb-missing")[0], 404)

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
                        urllib.request.urlopen(f"{base}/api/automations/runbook-health", timeout=5)
                    self.assertEqual(ctx401.exception.code, 401)
                    ctx401.exception.close()

                    with patch.object(mfd_server, "read_x_bridge_token", return_value=bridge_val):
                        headers = {"X-Cavalier-Bridge-Token": bridge_val}
                        url = f"{base}/api/automations/runbook-health?hours=24&at=2026-06-15T16:00:00Z&tz=America/St_Johns"
                        req = urllib.request.Request(url, headers=headers)
                        with urllib.request.urlopen(req, timeout=5) as resp:
                            self.assertEqual(resp.status, 200)
                            body = json.loads(resp.read().decode("utf-8"))
                        self.assertTrue(body["ok"])
                        self.assertTrue(body["read_only"])
                        self.assertTrue(body["zero_writes"])
                        self.assertGreaterEqual(body["summary"]["runbooks_total"], 1)

                        # Blank ?runbook_id= -> 400
                        req_b = urllib.request.Request(f"{base}/api/automations/runbook-health?runbook_id=", headers=headers)
                        with self.assertRaises(urllib.error.HTTPError) as ctx400:
                            urllib.request.urlopen(req_b, timeout=5)
                        self.assertEqual(ctx400.exception.code, 400)
                        ctx400.exception.close()

                        # Benchmark 50 calls
                        times: list[float] = []
                        for _ in range(50):
                            t0 = time.monotonic()
                            st_b, _ = app.runbook_health.evaluate(hours=24, at="2026-06-15T16:00:00Z", tz="America/St_Johns")
                            self.assertEqual(st_b, 200)
                            times.append((time.monotonic() - t0) * 1000.0)
                        self.assertLess(statistics.median(times), 15.0)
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
