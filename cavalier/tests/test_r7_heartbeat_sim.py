"""R7-C Fork A tests: Zero-Write Heartbeat Dry-Run Simulator & Approval Digest Diff."""

from __future__ import annotations

import http.client
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from cavalier.console import automations_hub, server as mfd_server
from cavalier.console.db import CavalierDB


def _db_table_snapshot(db_path: Path) -> dict:
    conn = sqlite3.connect(str(db_path))
    try:
        pulses = conn.execute("SELECT COUNT(*) FROM automation_pulses").fetchone()[0]
        cases = conn.execute("SELECT COUNT(*) FROM investigation_cases").fetchone()[0]
        audit = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        rb_ts = conn.execute("SELECT id, last_pulse_at, last_outcome FROM automation_runbooks ORDER BY id").fetchall()
        return {"pulses": pulses, "cases": cases, "audit": audit, "runbooks": rb_ts}
    finally:
        conn.close()


class TestR7CForkAHeartbeatSimulator(unittest.TestCase):
    def test_zero_sqlite_writes_on_quiet_would_stage_and_interrupted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "cav.db"
            db = CavalierDB(db_path)
            hub = automations_hub.AutomationsHub(db)

            # 1. Idle quiet_no_reply simulation -> ZERO SQLite writes!
            snap0 = _db_table_snapshot(db_path)
            st_q, res_q = hub.simulate_runbook("gh-first-responder", {"max_items": 5})
            snap1 = _db_table_snapshot(db_path)
            self.assertEqual(st_q, 200)
            self.assertTrue(res_q["ok"])
            self.assertTrue(res_q["simulated"])
            self.assertTrue(res_q["zero_writes"])
            self.assertEqual(res_q["outcome"], "quiet_no_reply")
            self.assertEqual(res_q["changed_fields"], [])
            self.assertEqual(res_q["digest_before"], res_q["digest_after"])
            self.assertEqual(snap0, snap1)

            # 2. HALT active -> outcome == "interrupted" and still ZERO SQLite writes!
            db.set_halted(True, reason="maintenance window")
            snap_h0 = _db_table_snapshot(db_path)
            st_h, res_h = hub.simulate_runbook("gh-first-responder", {})
            snap_h1 = _db_table_snapshot(db_path)
            self.assertEqual(st_h, 200)
            self.assertEqual(res_h["outcome"], "interrupted")
            self.assertTrue(res_h["zero_writes"])
            self.assertEqual(res_h["trace"][0]["rule"], "halt_gate")
            self.assertEqual(snap_h0, snap_h1)
            db.set_halted(False, reason="resumed")

            # 3. Actionable candidate -> outcome == "would_stage" with digest diff and ZERO SQLite writes!
            case = db.create_case({
                "target_kind": "github_pr",
                "target_url": "https://github.com/acme-owner/demo/pull/42",
                "status": "OPEN",
                "verdict": "ASK_CLARIFYING_QUESTION",
                "draft_text": "Old draft text before update.",
                "approval_digest": "a" * 64,
            })
            snap_s0 = _db_table_snapshot(db_path)
            st_s, res_s = hub.simulate_runbook("gh-first-responder", {
                "case_id": case["id"],
                "candidate_draft": "New verified reply referencing commit abc1234 Bearer SecretSim999 10.99.99.88 \u2014 /etc/secret/k",
            })
            snap_s1 = _db_table_snapshot(db_path)
            self.assertEqual(st_s, 200)
            self.assertEqual(res_s["outcome"], "would_stage")
            self.assertTrue(res_s["zero_writes"])
            self.assertEqual(res_s["digest_before"], "a" * 64)
            self.assertEqual(len(res_s["digest_after"]), 64)
            self.assertNotEqual(res_s["digest_before"], res_s["digest_after"])
            self.assertIn("draft_text", res_s["changed_fields"])
            self.assertIn("status", res_s["changed_fields"])
            self.assertEqual(snap_s0, snap_s1)

            blob = json.dumps(res_s)
            for forbidden in ("SecretSim999", "10.99.99.88", "/etc/secret/k", "\u2014"):
                self.assertNotIn(forbidden, blob)

    def test_active_rule_filter_ssrf_reject_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "cav.db"
            db = CavalierDB(db_path)
            hub = automations_hub.AutomationsHub(db)

            # Disallowed URL -> quiet_no_reply (ssrf_allowlist) with zero writes
            snap0 = _db_table_snapshot(db_path)
            st, res = hub.simulate_runbook("gh-first-responder", {
                "candidate_url": "http://127.0.0.1:9999/internal",
                "candidate_text": "local ssrf probe",
            })
            self.assertEqual(st, 200)
            self.assertEqual(res["outcome"], "quiet_no_reply")
            self.assertEqual(res["trace"][0]["rule"], "ssrf_allowlist")
            self.assertEqual(snap0, _db_table_snapshot(db_path))

            # Active NO_REPLY rule suppresses matching candidate cleanly
            rule = db.create_rule({
                "title": "Skip spam",
                "scope": "github",
                "trigger_pattern": "crypto giveaway",
                "action_bias": "NO_REPLY_STAY_SILENT",
                "rule_text": "Stay silent on spam.",
            })
            db.update_rule(rule["id"], {"status": "ACTIVE"})
            snap1 = _db_table_snapshot(db_path)
            st2, res2 = hub.simulate_runbook("gh-first-responder", {
                "candidate_url": "https://github.com/acme-owner/demo/issues/55",
                "candidate_text": "Free crypto giveaway click here",
            })
            self.assertEqual(st2, 200)
            self.assertEqual(res2["outcome"], "quiet_no_reply")
            self.assertEqual(res2["trace"][0]["rule"], rule["id"])
            self.assertEqual(snap1, _db_table_snapshot(db_path))

            # Validation errors
            self.assertEqual(hub.simulate_runbook("../bad")[0], 400)
            self.assertEqual(hub.simulate_runbook("missing-rb")[0], 404)

    def test_simulate_http_route_pin_bridge_and_zero_writes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ui = root / "ui"
            ui.mkdir()
            db_path = root / "mfd.db"
            env = {
                "CAVALIER_MFD_PIN": "246810",
                "CAVALIER_DISABLE_BACKGROUND_WORKERS": "1",
            }
            with mock.patch.dict(os.environ, env, clear=False), \
                    mock.patch.object(mfd_server, "read_x_bridge_token", return_value="bridge-r7-secret"):
                app = mfd_server.CavalierApp(db_path, root / "pin.json", root / "pin.txt", ui)
                srv = mfd_server.ThreadingHTTPServer(("127.0.0.1", 0), mfd_server.make_handler(app))
                port = srv.server_address[1]
                th = threading.Thread(target=srv.serve_forever, daemon=True)
                th.start()
                try:
                    def req(method: str, path: str, body: dict | None = None, headers: dict | None = None):
                        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                        hdrs = dict(headers or {})
                        raw = json.dumps(body).encode("utf-8") if body is not None else None
                        if raw is not None:
                            hdrs["Content-Type"] = "application/json"
                        conn.request(method, path, body=raw, headers=hdrs)
                        resp = conn.getresponse()
                        data = json.loads(resp.read().decode("utf-8"))
                        cookie = resp.getheader("Set-Cookie") or ""
                        conn.close()
                        return resp.status, data, cookie

                    # Unauth -> 401
                    st, _, _ = req("POST", "/api/automations/runbooks/gh-first-responder/simulate", {})
                    self.assertEqual(st, 401)

                    # Bridge token -> 200 with zero SQLite writes!
                    snap0 = _db_table_snapshot(db_path)
                    st, res, _ = req(
                        "POST",
                        "/api/automations/runbooks/gh-first-responder/simulate",
                        {"candidate_url": "https://github.com/acme-owner/demo/pull/77", "candidate_text": "Auth check"},
                        headers={"X-Cavalier-Bridge-Token": "bridge-r7-secret"},
                    )
                    self.assertEqual(st, 200)
                    self.assertEqual(res["outcome"], "would_stage")
                    self.assertTrue(res["zero_writes"])
                    self.assertEqual(snap0, _db_table_snapshot(db_path))

                    # Operator PIN -> 200 with zero SQLite writes!
                    st, _, set_cookie = req("POST", "/api/auth/unlock", {"pin": "246810"})
                    self.assertEqual(st, 200)
                    pin_hdr = {"Cookie": set_cookie.split(";", 1)[0]}
                    snap_after_unlock = _db_table_snapshot(db_path)
                    st2, res2, _ = req(
                        "POST",
                        "/api/automations/runbooks/gh-first-responder/simulate",
                        {},
                        headers=pin_hdr,
                    )
                    self.assertEqual(st2, 200)
                    self.assertEqual(res2["outcome"], "quiet_no_reply")
                    self.assertEqual(snap_after_unlock, _db_table_snapshot(db_path))
                finally:
                    srv.shutdown()
                    srv.server_close()


if __name__ == "__main__":
    unittest.main()
