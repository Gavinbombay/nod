"""Round 24 Stage 3A unit tests: R24-A read-only DST-safe schedule-preview endpoint."""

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
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from cavalier.console import server as mfd_server
from cavalier.console.db import CavalierDB
from cavalier.console.schedule_preview import SchedulePreviewer, parse_cron_5field
from cavalier.console.server import CavalierApp, make_handler
from cavalier.core.shaker import ShakerScheduler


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


class TestR24SchedulePreview(unittest.TestCase):
    def test_01_fall_back_fold0_fold1_and_cron_occurrences(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "cav.db"
            db = CavalierDB(db_path)
            db.upsert_runbook({
                "id": "rb-dst-cron",
                "name": "DST Fall-Back Cron",
                "surface": "github",
                "enabled": True,
                "cadence_mins": 60,
                "config": {"cron": "30 1 * * *"},
            })
            before_n, before_sha = _db_tables_digest(db_path)

            sp = SchedulePreviewer(db)
            st, res = sp.preview(
                hours=4,
                step_mins=30,
                count=3,
                runbook_id="rb-dst-cron",
                at="2026-11-01T03:00:00Z",
                tz="America/St_Johns",
            )
            self.assertEqual(st, 200)
            self.assertTrue(res["ok"])
            self.assertTrue(res["read_only"])
            self.assertTrue(res["zero_writes"])
            self.assertEqual(res["runbook_id"], "rb-dst-cron")

            # Timeline slots show BOTH 01:30 instants with distinct offsets and fold=0 vs fold=1
            one_thirty = [s for s in res["slots"] if s["local_iso"].startswith("2026-11-01T01:30:00")]
            self.assertEqual(len(one_thirty), 2)
            self.assertEqual((one_thirty[0]["utc_offset"], one_thirty[0]["fold"]), ("-02:30", 0))
            self.assertEqual((one_thirty[1]["utc_offset"], one_thirty[1]["fold"]), ("-03:30", 1))

            # Cron occurrences for `30 1 * * *` also surface BOTH 01:30 fall-back occurrences cleanly
            occs = res["runbook"]["occurrences"]
            self.assertGreaterEqual(len(occs), 2)
            self.assertTrue(occs[0]["local_iso"].startswith("2026-11-01T01:30:00"))
            self.assertEqual((occs[0]["utc_offset"], occs[0]["fold"]), ("-02:30", 0))
            self.assertTrue(occs[1]["local_iso"].startswith("2026-11-01T01:30:00"))
            self.assertEqual((occs[1]["utc_offset"], occs[1]["fold"]), ("-03:30", 1))

            after_n, after_sha = _db_tables_digest(db_path)
            self.assertEqual((before_n, before_sha), (after_n, after_sha))

    def test_02_spring_forward_gap_and_midnight_quiet_parity(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "cav.db")
            sp = SchedulePreviewer(db)

            # Spring-forward gap: 2026-03-08 02:00..02:59 nonexistent in America/St_Johns
            st, res = sp.preview(hours=4, step_mins=30, at="2026-03-08T04:00:00Z", tz="America/St_Johns")
            self.assertEqual(st, 200)
            for s in res["slots"]:
                self.assertFalse(s["local_iso"].startswith("2026-03-08T02:"))
            self.assertEqual(res["dst_transitions"][0]["kind"], "spring_forward")

            # Midnight crossing quiet window parity with ShakerScheduler.is_awake
            sched = ShakerScheduler("America/St_Johns")
            st_mid, res_mid = sp.preview(hours=14, step_mins=30, at="2026-06-15T23:30:00Z", tz="America/St_Johns")
            self.assertEqual(st_mid, 200)
            seen: set[str] = set()
            for s in res_mid["slots"]:
                dt_u = datetime.fromisoformat(s["utc_iso"]).astimezone(timezone.utc)
                self.assertEqual(s["status"], "active" if sched.is_awake(dt_u)["awake"] else "quiet")
                seen.add(s["status"])
            self.assertEqual(seen, {"active", "quiet"})

    def test_03_impossible_cron_invalid_tz_and_raw_zero_cadence_return_unknown(self) -> None:
        ok_feb30, reason_feb30, _ = parse_cron_5field("0 0 30 2 *")
        self.assertFalse(ok_feb30)
        self.assertEqual(reason_feb30, "impossible_cron_date")

        ok_apr31, reason_apr31, _ = parse_cron_5field("0 0 31 4 *")
        self.assertFalse(ok_apr31)
        self.assertEqual(reason_apr31, "impossible_cron_date")

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "cav.db"
            db = CavalierDB(db_path)
            db.upsert_runbook({
                "id": "rb-feb30",
                "name": "Impossible Feb 30",
                "surface": "github",
                "enabled": True,
                "cadence_mins": 60,
                "config": {"cron": "0 0 30 2 *"},
            })
            conn = sqlite3.connect(str(db_path))
            conn.execute(
                "INSERT INTO automation_runbooks (id, name, surface, enabled, cadence_mins, config_json, last_pulse_at, last_outcome, created_at, updated_at) "
                "VALUES ('rb-zero', 'Zero Cadence', 'x', 1, 0, '{}', '', '', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
            )
            conn.commit()
            conn.close()

            before_n, before_sha = _db_tables_digest(db_path)
            sp = SchedulePreviewer(db)

            # Invalid TZ -> explicit status="unknown"
            st_tz, res_tz = sp.preview(hours=2, step_mins=30, at="2026-06-15T12:00:00Z", tz="Mars/Olympus")
            self.assertEqual(st_tz, 200)
            self.assertFalse(res_tz["tz_valid"])
            self.assertEqual(res_tz["status"], "unknown")
            self.assertTrue(all(s["status"] == "unknown" and s["local_iso"] is None for s in res_tz["slots"]))

            # Invalid cron (Feb 30) and raw cadence_mins=0 -> explicit unknown (no `or 60` fallback!)
            st_rb, res_rb = sp.preview(hours=2, step_mins=30, at="2026-06-15T12:00:00Z", tz="America/St_Johns")
            self.assertEqual(st_rb, 200)
            by_id = {r["id"]: r for r in res_rb["runbooks"]}
            self.assertEqual(by_id["rb-feb30"]["status"], "unknown")
            self.assertEqual(by_id["rb-feb30"]["reason"], "impossible_cron_date")
            self.assertEqual(by_id["rb-zero"]["status"], "unknown")
            self.assertEqual(by_id["rb-zero"]["reason"], "invalid_cadence")

            # Validation bounds -> 400 / 404
            self.assertEqual(sp.preview(count=0)[0], 400)
            self.assertEqual(sp.preview(count=13)[0], 400)
            self.assertEqual(sp.preview(hours=168, step_mins=5)[0], 400)
            self.assertEqual(sp.preview(runbook_id="../bad")[0], 400)
            self.assertEqual(sp.preview(runbook_id="rb-missing")[0], 404)

            self.assertEqual((before_n, before_sha), _db_tables_digest(db_path))

    def test_04_http_401_bridge_200_zero_leaks_and_18_table_db_unchanged(self) -> None:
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
                # Dynamic random token (0 crew-scan hits)
                bridge_val = secrets.token_hex(16)
                try:
                    # 401 unauth
                    with self.assertRaises(urllib.error.HTTPError) as ctx401:
                        urllib.request.urlopen(f"{base}/api/automations/schedule-preview", timeout=5)
                    self.assertEqual(ctx401.exception.code, 401)
                    ctx401.exception.close()

                    with patch.object(mfd_server, "read_x_bridge_token", return_value=bridge_val):
                        headers = {"X-Cavalier-Bridge-Token": bridge_val}
                        url = f"{base}/api/automations/schedule-preview?count=4&hours=24&step_mins=30&at=2026-11-01T03:00:00Z&tz=America/St_Johns"
                        req = urllib.request.Request(url, headers=headers)
                        with urllib.request.urlopen(req, timeout=5) as resp:
                            self.assertEqual(resp.status, 200)
                            body = json.loads(resp.read().decode("utf-8"))
                        self.assertTrue(body["ok"])
                        self.assertTrue(body["zero_writes"])
                        self.assertEqual(body["count"], 4)
                        self.assertEqual(len(body["slots"]), 49)
                        self.assertGreaterEqual(len(body["runbooks"]), 1)
                        self.assertEqual(len(body["runbooks"][0]["occurrences"]), 4)

                        # Blank ?runbook_id= -> 400
                        req_b = urllib.request.Request(f"{base}/api/automations/schedule-preview?runbook_id=", headers=headers)
                        with self.assertRaises(urllib.error.HTTPError) as ctx400:
                            urllib.request.urlopen(req_b, timeout=5)
                        self.assertEqual(ctx400.exception.code, 400)
                        ctx400.exception.close()

                        # Benchmark 50 calls
                        times: list[float] = []
                        for _ in range(50):
                            t0 = time.monotonic()
                            st_b, _ = app.schedule_previewer.preview(hours=24, step_mins=30, count=6, at="2026-11-01T03:00:00Z", tz="America/St_Johns")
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
