"""Round 7 tests: R7-B side-by-side compare endpoint + Astra Fork A run_pulse(dry_run=True) zero-write fix."""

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

from cavalier.console import automations_hub, evidence_composer, server as mfd_server
from cavalier.console.db import CavalierDB


class TestR7BCompareAndDryRunZeroWrite(unittest.TestCase):
    def test_run_pulse_dry_run_true_has_zero_sqlite_writes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "cav.db"
            db = CavalierDB(db_path)
            hub = automations_hub.AutomationsHub(db)

            def _counts() -> tuple[int, int, int]:
                conn = sqlite3.connect(str(db_path))
                try:
                    return (
                        conn.execute("SELECT COUNT(*) FROM automation_pulses").fetchone()[0],
                        conn.execute("SELECT COUNT(*) FROM investigation_cases").fetchone()[0],
                        conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0],
                    )
                finally:
                    conn.close()

            before = _counts()
            st, res = hub.run_pulse(runbook_id="gh-first-responder", dry_run=True)
            after = _counts()
            self.assertEqual(st, 200)
            self.assertTrue(res["ok"])
            self.assertTrue(res["zero_writes"])
            self.assertEqual(before, after)

    def test_compare_councils_rubric_comparable_and_scrubbed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "cav.db")
            c1 = db.create_cli_council({"workspace_slug": "demo", "prompt": "Audit Bearer SecretCmp111 10.99.99.11 \u2014 /etc/secret/a"})
            db.update_cli_council(c1["id"], {
                "status": "COMPLETED",
                "wave": 2,
                "digest_sha256": "1" * 64,
                "arbiter": {"winner_slot": "A", "winner_label": "Proposal A"},
                "minority_dissent": {"present": True, "summary": "Keep HALT 423"},
                "proposals": [{
                    "slot": "A", "label": "Proposal A", "citations": ["server.py:10"],
                    "rubric": {"evidence_citations": 5, "specificity": 4, "risk_awareness": 4, "completeness": 5, "total": 18},
                }],
            })
            c2 = db.create_cli_council({"workspace_slug": "demo", "prompt": "Re-audit auth boundaries"})
            db.update_cli_council(c2["id"], {
                "status": "COMPLETED",
                "wave": 2,
                "digest_sha256": "2" * 64,
                "arbiter": {"winner_slot": "B", "winner_label": "Proposal B"},
                "minority_dissent": {"present": False, "summary": ""},
                "proposals": [{
                    "slot": "B", "label": "Proposal B", "citations": ["server.py:10", "db.py:50"],
                    "rubric": {"evidence_citations": 4, "specificity": 4, "risk_awareness": 3, "completeness": 5, "total": 16},
                }],
            })

            comp = evidence_composer.EvidenceComposer(db)
            st, res = comp.compare_records(c1["id"], c2["id"])
            self.assertEqual(st, 200)
            self.assertTrue(res["ok"])
            self.assertTrue(res["outcome_changed"])
            self.assertTrue(res["digest_changed"])
            self.assertTrue(res["rubric_comparable"])
            by_ax = {r["axis"]: r for r in res["rubric_diff"]}
            self.assertEqual(by_ax["total"], {"axis": "total", "left": 18, "right": 16, "delta": -2})
            self.assertEqual(by_ax["evidence_citations"]["delta"], -1)

            blob = json.dumps(res)
            for forbidden in ("SecretCmp111", "10.99.99.11", "/etc/secret/a", "\u2014"):
                self.assertNotIn(forbidden, blob)

    def test_compare_case_vs_receipt_not_recorded_checks_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "cav.db")
            case = db.create_case({
                "target_kind": "github_pr",
                "target_url": "https://github.com/acme-owner/demo/pull/42",
                "verdict": "REPLY_WITH_RECEIPTS",
                "approval_digest": "a" * 64,
                "preflight": {"ok": True},
            })
            rcpt = db.create_fleet_receipt({
                "status": "accepted",
                "http_status": 200,
                "capability": "tool.cpu.sha256/v1",
                "idempotency_key": "cav-test-1",
                "artifact_name": "shot.png",
                "artifact_sha256": "b" * 64,
                "artifact_mime": "image/png",
            })

            comp = evidence_composer.EvidenceComposer(db)
            st, res = comp.compare_records(case["id"], rcpt["receipt_id"])
            self.assertEqual(st, 200)
            self.assertFalse(res["rubric_comparable"])
            self.assertEqual(res["rubric_diff"], [])
            by_chk = {c["check"]: c for c in res["checks_diff"]}
            self.assertEqual(by_chk["preflight"]["left_status"], "pass")
            self.assertEqual(by_chk["preflight"]["right_status"], "not recorded")
            self.assertTrue(by_chk["preflight"]["changed"])
            self.assertEqual(by_chk["fleet_status"]["left_status"], "not recorded")
            self.assertEqual(by_chk["fleet_status"]["right_status"], "accepted")

            # Validation errors
            self.assertEqual(comp.compare_records(case["id"], case["id"])[0], 400)
            self.assertEqual(comp.compare_records("../evil", case["id"])[0], 400)
            self.assertEqual(comp.compare_records("CASE-MISSING", rcpt["receipt_id"])[0], 404)

    def test_compare_http_route_pin_and_bridge_read(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ui = root / "ui"
            ui.mkdir()
            env = {"CAVALIER_MFD_PIN": "246810", "CAVALIER_DISABLE_BACKGROUND_WORKERS": "1"}
            with mock.patch.dict(os.environ, env, clear=False), \
                    mock.patch.object(mfd_server, "read_x_bridge_token", return_value="bridge-r7-cmp"):
                app = mfd_server.CavalierApp(root / "mfd.db", root / "pin.json", root / "pin.txt", ui)
                c1 = app.db.create_case({"verdict": "REPLY_WITH_RECEIPTS", "approval_digest": "c" * 64})
                c2 = app.db.create_case({"verdict": "NO_REPLY_STAY_SILENT", "approval_digest": "d" * 64})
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
                    st, _, _ = req("GET", f"/api/automations/compare?left={c1['id']}&right={c2['id']}")
                    self.assertEqual(st, 401)

                    # Bridge token -> 200
                    st, res, _ = req(
                        "GET",
                        f"/api/automations/compare?left={c1['id']}&right={c2['id']}",
                        headers={"X-Cavalier-Bridge-Token": "bridge-r7-cmp"},
                    )
                    self.assertEqual(st, 200)
                    self.assertTrue(res["outcome_changed"])
                    self.assertTrue(res["digest_changed"])

                    # PIN session -> 200
                    st, _, set_cookie = req("POST", "/api/auth/unlock", {"pin": "246810"})
                    self.assertEqual(st, 200)
                    pin_hdr = {"Cookie": set_cookie.split(";", 1)[0]}
                    st2, res2, _ = req("GET", f"/api/automations/compare?left={c1['id']}&right={c2['id']}", headers=pin_hdr)
                    self.assertEqual(st2, 200)
                    self.assertEqual(res2["left"]["id"], c1["id"])
                    self.assertEqual(res2["right"]["id"], c2["id"])
                finally:
                    srv.shutdown()
                    srv.server_close()


if __name__ == "__main__":
    unittest.main()
