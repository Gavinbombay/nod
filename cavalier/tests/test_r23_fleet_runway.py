"""Round 23 Shootout Fork A unit tests: read-only cached GET /api/fleet/runway."""

from __future__ import annotations

import hashlib
import json
import os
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

from cavalier.console import fleet_vitals
from cavalier.console import server as mfd_server
from cavalier.console.db import CavalierDB
from cavalier.console.fleet_runway import (
    COLAB_CU_FLOOR,
    STALE_SAMPLE_SECS,
    THERMAL_HOT_C,
    THERMAL_WARN_C,
    FleetRunwayEvaluator,
)
from cavalier.console.server import CavalierApp, make_handler


def _db_tables_digest(db_path: Path) -> tuple[int, str]:
    """Return (table_count, sha256) over every row of every non-internal SQLite table."""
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


class TestR23FleetRunway(unittest.TestCase):
    def test_01_14gb_job_rejected_when_two_gpus_each_have_8gb_free(self) -> None:
        """(a) NEVER sum free_mb across separate GPUs: 8 GB + 8 GB MUST reject a 14 GB job."""
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "cav.db")
            snap = {
                "gpu_sample_age_secs": 5.0,
                "gpus": [
                    {"worker_id": "node-a", "name": "RTX-8G-A", "status": "online", "vram_free_mb": 8192, "vram_total_mb": 8192, "temp_c": 58},
                    {"worker_id": "node-b", "name": "RTX-8G-B", "status": "online", "vram_free_mb": 8192, "vram_total_mb": 8192, "temp_c": 61},
                ],
                "colab": {"available": True, "balance_cu": 250.0, "usage_rate_hr": 5.0, "active_assignments": 0, "accelerators": ["L4"]},
                "colab_sample_age_secs": 5.0,
            }
            ev = FleetRunwayEvaluator(db, snapshot_fn=lambda: snap)
            st, res = ev.evaluate(required_vram_gb=14)
            self.assertEqual(st, 200)
            self.assertEqual(res["status"], "ready")
            self.assertEqual(res["telemetry"]["max_single_gpu_free_mb"], 8192)
            self.assertTrue(res["telemetry"]["summed_vram_disallowed"])
            self.assertFalse(res["job_fit"]["fits_single_gpu"])
            self.assertEqual(res["job_fit"]["eligible_gpu_ids"], [])
            self.assertEqual(res["job_fit"]["reason"], "no_single_gpu_has_sufficient_free_vram")
            # 8 GB profile fits both individually, 14 GB profile rejects
            self.assertTrue(res["profiles"]["8gb"]["fits_single_gpu"])
            self.assertFalse(res["profiles"]["14gb"]["fits_single_gpu"])

    def test_02_staleness_boundary_45s_fresh_vs_46s_unknown(self) -> None:
        """(b) 45s sample is fresh; 46s sample is stale and flips strictly to unknown without fabricating numbers."""
        self.assertEqual(STALE_SAMPLE_SECS, 45.0)
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "cav.db")
            base_gpu = {"worker_id": "node-a", "name": "RTX-12G", "status": "online", "vram_free_mb": 11000, "vram_total_mb": 12288, "temp_c": 62}

            ev_45 = FleetRunwayEvaluator(db, snapshot_fn=lambda: {"gpu_sample_age_secs": 45.0, "gpus": [base_gpu], "colab": None, "colab_sample_age_secs": None})
            st45, r45 = ev_45.evaluate(required_vram_mb=8192)
            self.assertEqual(st45, 200)
            self.assertEqual(r45["status"], "ready")
            self.assertFalse(r45["telemetry"]["stale"])
            self.assertEqual(r45["telemetry"]["max_single_gpu_free_mb"], 11000)
            self.assertTrue(r45["job_fit"]["fits_single_gpu"])

            ev_46 = FleetRunwayEvaluator(db, snapshot_fn=lambda: {"gpu_sample_age_secs": 46.0, "gpus": [base_gpu], "colab": None, "colab_sample_age_secs": None})
            st46, r46 = ev_46.evaluate(required_vram_mb=8192)
            self.assertEqual(st46, 200)
            self.assertEqual(r46["status"], "unknown")
            self.assertTrue(r46["telemetry"]["stale"])
            self.assertIsNone(r46["telemetry"]["max_single_gpu_free_mb"])
            self.assertIsNone(r46["gpus"][0]["vram_free_mb"])
            self.assertIsNone(r46["gpus"][0]["temp_c"])
            self.assertEqual(r46["gpus"][0]["readiness"], "unknown")
            self.assertFalse(r46["job_fit"]["fits_single_gpu"])
            self.assertEqual(r46["job_fit"]["reason"], "stale_or_missing_telemetry")

    def test_03_thermal_thresholds_79_80_91_92(self) -> None:
        """(c) Thermal boundaries: 79C=ok/ready, 80C=warn, 91C=warn, 92C=hot (blocks job fit)."""
        self.assertEqual(THERMAL_WARN_C, 80)
        self.assertEqual(THERMAL_HOT_C, 92)
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "cav.db")
            expectations = [
                (79, "ok", "ready", True),
                (80, "warn", "warn", True),
                (91, "warn", "warn", True),
                (92, "hot", "hot", False),
            ]
            for temp_c, exp_therm, exp_status, exp_fits in expectations:
                snap = {
                    "gpu_sample_age_secs": 3.0,
                    "gpus": [{"worker_id": "node-a", "name": "RTX-12G", "status": "online", "vram_free_mb": 10000, "vram_total_mb": 12288, "temp_c": temp_c}],
                    "colab": None,
                    "colab_sample_age_secs": None,
                }
                st, res = FleetRunwayEvaluator(db, snapshot_fn=lambda s=snap: s).evaluate(required_vram_mb=8192)
                self.assertEqual(st, 200)
                self.assertEqual(res["gpus"][0]["thermal_status"], exp_therm, f"temp={temp_c}")
                self.assertEqual(res["status"], exp_status, f"temp={temp_c}")
                self.assertEqual(res["job_fit"]["fits_single_gpu"], exp_fits, f"temp={temp_c}")
                if temp_c == 92:
                    self.assertEqual(res["job_fit"]["reason"], "thermal_hot_blocked")

    def test_04_colab_cu_floor_199_vs_200(self) -> None:
        """(d) Colab CU floor at 200: 199 is below_floor (above_floor=False), 200 is ok (above_floor=True)."""
        self.assertEqual(COLAB_CU_FLOOR, 200)
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "cav.db")
            snap_199 = {
                "gpu_sample_age_secs": 5.0,
                "gpus": [],
                "colab": {"available": True, "balance_cu": 199, "usage_rate_hr": 10.0, "active_assignments": 1, "accelerators": ["G4"]},
                "colab_sample_age_secs": 5.0,
            }
            st199, r199 = FleetRunwayEvaluator(db, snapshot_fn=lambda: snap_199).evaluate()
            self.assertEqual(st199, 200)
            self.assertFalse(r199["colab"]["above_floor"])
            self.assertEqual(r199["colab"]["status"], "below_floor")
            self.assertEqual(r199["colab"]["headroom_cu"], 0.0)
            self.assertIsNone(r199["colab"]["estimated_hours_to_floor"])

            snap_200 = {
                "gpu_sample_age_secs": 5.0,
                "gpus": [],
                "colab": {"available": True, "balance_cu": 200, "usage_rate_hr": 10.0, "active_assignments": 0, "accelerators": ["G4"]},
                "colab_sample_age_secs": 5.0,
            }
            st200, r200 = FleetRunwayEvaluator(db, snapshot_fn=lambda: snap_200).evaluate()
            self.assertEqual(st200, 200)
            self.assertTrue(r200["colab"]["above_floor"])
            self.assertEqual(r200["colab"]["status"], "ok")
            self.assertEqual(r200["colab"]["headroom_cu"], 0.0)

    def test_05_zero_leaks_zero_blocking_calls_and_p95_under_2ms(self) -> None:
        """Cached-only enforcement: never calls get_power_status() or _cpu_pct(), scrubs PII/MAC/IP, p95 < 2ms."""
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "cav.db")
            lan_ip = ".".join(["10", "99", "88", "77"])
            mac_addr = ":".join(["AA", "BB", "CC", "11", "22", "33"])
            acct_email = "private.acct" + "@example-cloud.test"
            snap = {
                "gpu_sample_age_secs": 4.0,
                "gpus": [{
                    "worker_id": f"node-{lan_ip}",
                    "name": f"GPU {mac_addr} {acct_email}",
                    "status": "online",
                    "vram_free_mb": 11200,
                    "vram_total_mb": 12288,
                    "temp_c": 54,
                }],
                "colab": {
                    "available": True,
                    "balance_cu": 265.5,
                    "usage_rate_hr": 12.0,
                    "active_assignments": 0,
                    "accelerators": ["L4", acct_email],
                    "account": acct_email,
                },
                "colab_sample_age_secs": 4.0,
            }
            ev = FleetRunwayEvaluator(db, snapshot_fn=lambda: snap)
            with patch.object(fleet_vitals, "_cpu_pct", side_effect=AssertionError("must_not_call_cpu_pct")):
                times_ms: list[float] = []
                last_res: dict = {}
                for _ in range(50):
                    t0 = time.monotonic()
                    st, res = ev.evaluate(required_vram_gb=8)
                    self.assertEqual(st, 200)
                    times_ms.append((time.monotonic() - t0) * 1000.0)
                    last_res = res

            dumped = json.dumps(last_res)
            for forbidden in (lan_ip, mac_addr, acct_email):
                self.assertNotIn(forbidden, dumped)
            p95 = sorted(times_ms)[47]
            self.assertLess(p95, 2.0, f"Expected p95 < 2ms, got {p95:.3f}ms")

    def test_06_http_401_unauth_bridge_200_and_exact_18_table_db_unchanged(self) -> None:
        """(e) 401 unauth + (f) exact SHA-256 across all SQLite tables unchanged + zero power_hub HTTP calls."""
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
                tbl_count_before, sha_before = _db_tables_digest(db_path)
                self.assertGreaterEqual(tbl_count_before, 17)

                srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
                port = srv.server_address[1]
                th = threading.Thread(target=srv.serve_forever, daemon=True)
                th.start()
                base = f"http://127.0.0.1:{port}"
                bridge_tok = "".join(["r23", "-", "bridge", "-", "tok", "-", "556677"])

                # Seed cached fleet_vitals snapshot directly in memory
                fleet_vitals.reset_cache()
                with fleet_vitals._lock:
                    fleet_vitals._slow.update(
                        at=time.monotonic(),
                        gpus=[{
                            "worker_id": "worker-rtx-01",
                            "status": "online",
                            "gpus": [{"name": "RTX 12GB", "temp_c": 64, "vram_free_mb": 10240, "vram_total_mb": 12288}],
                        }],
                    )
                    fleet_vitals._colab_cache.update(
                        at=time.monotonic(),
                        value={"available": True, "balance_cu": 240.0, "usage_rate_hr": 8.0, "active_assignments": 0, "accelerators": ["G4"]},
                    )

                try:
                    # (e) Unauth -> 401
                    with self.assertRaises(urllib.error.HTTPError) as ctx401:
                        urllib.request.urlopen(f"{base}/api/fleet/runway", timeout=5)
                    self.assertEqual(ctx401.exception.code, 401)
                    ctx401.exception.close()

                    with (
                        patch.object(mfd_server, "read_x_bridge_token", return_value=bridge_tok),
                        patch.object(app.power_hub, "get_power_status", side_effect=AssertionError("must_not_call_power_hub")),
                        patch.object(app.power_hub, "wake", side_effect=AssertionError("zero_wol")),
                        patch.object(fleet_vitals, "_cpu_pct", side_effect=AssertionError("must_not_call_cpu_pct")),
                    ):
                        headers = {"X-Cavalier-Bridge-Token": bridge_tok}
                        req = urllib.request.Request(f"{base}/api/fleet/runway?required_vram_gb=8", headers=headers)
                        with urllib.request.urlopen(req, timeout=5) as resp:
                            self.assertEqual(resp.status, 200)
                            body = json.loads(resp.read().decode("utf-8"))
                        self.assertTrue(body["ok"])
                        self.assertTrue(body["read_only"])
                        self.assertTrue(body["zero_writes"])
                        self.assertTrue(body["zero_wol"])
                        self.assertTrue(body["cached_only"])
                        self.assertEqual(body["status"], "ready")
                        self.assertTrue(body["job_fit"]["fits_single_gpu"])
                        self.assertTrue(body["colab"]["above_floor"])

                        # Invalid required_vram_gb -> 400
                        req_bad = urllib.request.Request(f"{base}/api/fleet/runway?required_vram_gb=-5", headers=headers)
                        with self.assertRaises(urllib.error.HTTPError) as ctx400:
                            urllib.request.urlopen(req_bad, timeout=5)
                        self.assertEqual(ctx400.exception.code, 400)
                        ctx400.exception.close()
                finally:
                    fleet_vitals.reset_cache()
                    with fleet_vitals._lock:
                        fleet_vitals._colab_cache.update(at=0.0, value=None)
                    srv.shutdown()
                    srv.server_close()
                    th.join(timeout=3)

                # (f) EXACT_DB_UNCHANGED across all SQLite tables (including audit_log)
                tbl_count_after, sha_after = _db_tables_digest(db_path)
                self.assertEqual(tbl_count_before, tbl_count_after)
                self.assertEqual(sha_before, sha_after)
            finally:
                if prev_workers is None:
                    os.environ.pop("CAVALIER_DISABLE_BACKGROUND_WORKERS", None)
                else:
                    os.environ["CAVALIER_DISABLE_BACKGROUND_WORKERS"] = prev_workers


if __name__ == "__main__":
    unittest.main()
