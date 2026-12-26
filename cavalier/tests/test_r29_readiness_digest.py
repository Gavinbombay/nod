"""Round 29 Shootout Fork A unit tests: read-only GET /api/brief/readiness-digest."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import statistics
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

from cavalier.console import fleet_vitals
from cavalier.console import server as mfd_server
from cavalier.console.db import CavalierDB
from cavalier.console.fleet_runway import FleetRunwayEvaluator
from cavalier.console.readiness_digest import (
    ALLOWED_REASON_CODES,
    ReadinessDigestBuilder,
    rollup_severity,
)
from cavalier.console.receipts_audit import CliReceiptsAuditor
from cavalier.console.runbook_health import RunbookHealthEvaluator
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


class TestR29ReadinessDigest(unittest.TestCase):
    def test_01_strict_severity_precedence_matrix(self) -> None:
        # Strict ladder: blocked > degraded > warn > unknown > ok
        self.assertEqual(rollup_severity(["ok", "ok", "ok", "ok"]), "ok")
        self.assertEqual(rollup_severity(["unknown", "ok", "ok", "ok"]), "unknown")
        self.assertEqual(rollup_severity(["warn", "unknown", "ok"]), "warn")
        self.assertEqual(rollup_severity(["degraded", "warn", "unknown"]), "degraded")
        self.assertEqual(rollup_severity(["unknown", "blocked", "ok", "ok"]), "blocked")
        self.assertEqual(rollup_severity(["blocked", "degraded", "warn", "unknown", "ok"]), "blocked")
        # HALT ALWAYS forces blocked
        self.assertEqual(rollup_severity(["ok", "ok", "ok", "ok"], halt_active=True), "blocked")
        # Unrecognized status fails closed to unknown
        self.assertEqual(rollup_severity(["mystery_state", "ok"]), "unknown")

    def test_02_in_process_composition_unknown_blocked_and_closed_enum_reasons(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "cav.db")

            # Case A: receipts_audit raises -> unknown, runbook_health returns halted -> blocked => overall MUST be blocked!
            fr = MagicMock(spec=FleetRunwayEvaluator)
            fr.evaluate.return_value = (200, {"ok": True, "status": "ready", "telemetry": {"gpu_count": 1, "fresh_gpu_count": 1, "stale": False}, "colab": {"status": "ok", "above_floor": True}})
            sa = MagicMock(spec=ScheduleAuditor)
            sa.audit.return_value = (200, {"ok": True, "status": "ok", "tz_valid": True, "summary": {"audited_runbooks": 2, "matched": 2, "missed": 0, "duplicate_runs": 0, "unknown_runbooks": 0}})
            rh = MagicMock(spec=RunbookHealthEvaluator)
            rh.evaluate.return_value = (200, {"ok": True, "status": "blocked", "tz_valid": True, "summary": {"runbooks_total": 2, "stalled": 0, "degraded": 0, "unknown": 0}})
            ra = MagicMock(spec=CliReceiptsAuditor)
            ra.audit.side_effect = RuntimeError("/internal/path/secret.db leaked_exception_text")

            builder = ReadinessDigestBuilder(db, fleet_runway=fr, schedule_auditor=sa, runbook_health=rh, receipts_auditor=ra)
            st, res = builder.build(hours=24, at="2026-06-15T16:00:00Z", tz="America/St_Johns")
            self.assertEqual(st, 200)
            self.assertEqual(res["status"], "blocked")
            self.assertEqual(res["inspectors"]["receipts_audit"]["status"], "unknown")
            self.assertEqual(res["inspectors"]["runbook_health"]["status"], "blocked")
            # Closed static enum reason codes only, ZERO raw exception path echoes!
            for code in res["reason_codes"]:
                self.assertIn(code, ALLOWED_REASON_CODES)
            dumped = json.dumps(res)
            self.assertNotIn("leaked_exception_text", dumped)
            self.assertNotIn("/internal/path", dumped)

            # Case B: fleet_runway stale (unknown) + other 3 ok => overall MUST be unknown (NEVER ok!)
            fr.evaluate.return_value = (200, {"ok": True, "status": "unknown", "telemetry": {"gpu_count": 0, "fresh_gpu_count": 0, "stale": True}, "colab": {"status": "unknown", "above_floor": False}})
            rh.evaluate.return_value = (200, {"ok": True, "status": "healthy", "tz_valid": True, "summary": {"runbooks_total": 2, "healthy": 2, "stalled": 0, "degraded": 0, "unknown": 0}})
            ra.audit.side_effect = None
            ra.audit.return_value = (200, {"ok": True, "status": "ok", "summary": {"runs_audited": 1, "receipts_audited": 1, "issue_counts": {"error": 0, "warn": 0}}, "active_slots": {"active_count": 0, "max_concurrent": 2, "slot_overflow": False}})
            st_u, res_u = builder.build(hours=24, at="2026-06-15T16:00:00Z", tz="America/St_Johns")
            self.assertEqual(st_u, 200)
            self.assertEqual(res_u["status"], "unknown")
            self.assertIn("telemetry_stale_or_missing", res_u["reason_codes"])

            # Case C: HALT active forces blocked even when all 4 inspectors are ok!
            fr.evaluate.return_value = (200, {"ok": True, "status": "ready", "telemetry": {"gpu_count": 1, "fresh_gpu_count": 1, "stale": False}, "colab": {"status": "ok", "above_floor": True}})
            db.set_halted(True, "operator halt test")
            st_h, res_h = builder.build(hours=24, at="2026-06-15T16:00:00Z", tz="America/St_Johns")
            self.assertEqual(st_h, 200)
            self.assertEqual(res_h["status"], "blocked")
            self.assertTrue(res_h["halt_active"])
            self.assertIn("halt_active", res_h["reason_codes"])

    def test_03_http_401_bridge_200_zero_subprocesses_latency_and_exact_db_unchanged(self) -> None:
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

                fleet_vitals.reset_cache()
                with fleet_vitals._lock:
                    fleet_vitals._slow.update(
                        at=time.monotonic(),
                        gpus=[{
                            "worker_id": "worker-rtx-01",
                            "status": "online",
                            "gpus": [{"name": "RTX 12GB", "temp_c": 58, "vram_free_mb": 10240, "vram_total_mb": 12288}],
                        }],
                    )
                    fleet_vitals._colab_cache.update(
                        at=time.monotonic(),
                        value={"available": True, "balance_cu": 250.0, "usage_rate_hr": 5.0, "active_assignments": 0, "accelerators": ["G4"]},
                    )

                try:
                    # 401 unauth
                    with self.assertRaises(urllib.error.HTTPError) as ctx401:
                        urllib.request.urlopen(f"{base}/api/brief/readiness-digest", timeout=5)
                    self.assertEqual(ctx401.exception.code, 401)
                    ctx401.exception.close()

                    with (
                        patch.object(mfd_server, "read_x_bridge_token", return_value=bridge_val),
                        patch.object(subprocess, "run", side_effect=AssertionError("zero_subprocesses")),
                        patch.object(subprocess, "Popen", side_effect=AssertionError("zero_subprocesses")),
                        patch.object(app.power_hub, "get_power_status", side_effect=AssertionError("zero_power_http")),
                        patch.object(app.power_hub, "wake", side_effect=AssertionError("zero_wol")),
                        patch.object(fleet_vitals, "_cpu_pct", side_effect=AssertionError("zero_cpu_sleep")),
                    ):
                        headers = {"X-Cavalier-Bridge-Token": bridge_val}
                        url = f"{base}/api/brief/readiness-digest?hours=24&tolerance_mins=5&receipts_limit=50&at=2026-06-15T16:00:00Z&tz=America/St_Johns"
                        req = urllib.request.Request(url, headers=headers)
                        with urllib.request.urlopen(req, timeout=5) as resp:
                            self.assertEqual(resp.status, 200)
                            body = json.loads(resp.read().decode("utf-8"))
                        self.assertTrue(body["ok"])
                        self.assertTrue(body["read_only"])
                        self.assertTrue(body["zero_writes"])
                        self.assertTrue(body["zero_subprocesses"])
                        self.assertTrue(body["zero_wol"])
                        self.assertEqual(body["status"], "ok")
                        self.assertEqual(body["reason_codes"], ["ok"])
                        self.assertEqual(set(body["inspectors"].keys()), {"fleet_runway", "schedule_audit", "runbook_health", "receipts_audit"})

                        # Bounds -> 400
                        for bad_q in ("hours=0", "hours=999", "tolerance_mins=0", "receipts_limit=0", "receipts_limit=101", "at=naive"):
                            req_b = urllib.request.Request(f"{base}/api/brief/readiness-digest?{bad_q}", headers=headers)
                            with self.assertRaises(urllib.error.HTTPError) as ctx400:
                                urllib.request.urlopen(req_b, timeout=5)
                            self.assertEqual(ctx400.exception.code, 400, f"Expected 400 for {bad_q}")
                            ctx400.exception.close()

                        # Benchmark 50 calls
                        times: list[float] = []
                        for _ in range(50):
                            t0 = time.monotonic()
                            st_b, _ = app.readiness_digest.build(hours=24, tolerance_mins=5, receipts_limit=50, at="2026-06-15T16:00:00Z", tz="America/St_Johns")
                            self.assertEqual(st_b, 200)
                            times.append((time.monotonic() - t0) * 1000.0)
                        self.assertLess(statistics.median(times), 10.0)
                finally:
                    fleet_vitals.reset_cache()
                    with fleet_vitals._lock:
                        fleet_vitals._colab_cache.update(at=0.0, value=None)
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
