"""Round 4 unit tests: R4-C Fork B Studio Evidence Composer and R4-A WoL Lease / Thermal Guard."""

from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from cavalier.console import evidence_composer, power_hub, server as mfd_server
from cavalier.console.db import CavalierDB


class _FakePowerResp:
    def __init__(self, status: int, payload: dict) -> None:
        self.status = status
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self, _n: int = -1) -> bytes:
        return self._raw

    def __enter__(self) -> "_FakePowerResp":
        return self

    def __exit__(self, *args) -> None:
        return None


class _RecordingPowerOpener:
    def __init__(self, nodes: list[dict] | None = None) -> None:
        self.calls: list[dict] = []
        self.nodes = nodes if nodes is not None else [
            {
                "id": "echo",
                "power_mode": "wol_s5",
                "state": "awake",
                "role": "gpu",
                "mac": "AA:BB:CC:DD:EE:FF",
                "ip": "10.99.99.42",
                "host": "10.99.99.42",
                "broadcast": "10.99.99.255",
                "pinned_awake": True,
                "lease_remaining_secs": 1800,
                "lease_reason": "render batch",
                "temp_c": 68.5,
            }
        ]

    def open(self, req, timeout: float = 8.0):
        hdrs = {k.lower(): v for k, v in req.header_items()}
        body = json.loads(req.data.decode("utf-8")) if req.data else None
        self.calls.append({
            "method": req.get_method(),
            "url": req.full_url,
            "headers": hdrs,
            "body": body,
        })
        if req.full_url.endswith("/v1/power/status"):
            return _FakePowerResp(200, {"ok": True, "blackout_mode": False, "nodes": self.nodes})
        if req.full_url.endswith("/v1/power/audit"):
            return _FakePowerResp(200, {"ok": True, "events": []})
        return _FakePowerResp(200, {"ok": True, "state": "ok", "mac": "AA:BB:CC:DD:EE:FF", "ip": "10.99.99.42"})


class TestR4CEvidenceComposer(unittest.TestCase):
    def test_evidence_sources_lists_cases_and_only_completed_councils(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "cav.db")
            case = db.create_case({
                "title": "PR #42 auth audit on 10.99.99.10",
                "target_kind": "github_pr",
                "target_url": "https://github.com/acme-owner/demo/pull/42",
                "verdict": "REPLY_WITH_RECEIPTS",
                "approval_digest": "a" * 64,
                "status": "OPEN",
            })
            c_done = db.create_cli_council({
                "workspace_slug": "demo",
                "prompt": "Audit auth headers",
                "status": "QUEUED",
            })
            db.update_cli_council(c_done["id"], {
                "status": "COMPLETED",
                "wave": 2,
                "digest_sha256": "b" * 64,
                "arbiter": {"winner_label": "Proposal A", "scores": {"A": 18, "B": 15}},
            })
            c_running = db.create_cli_council({
                "workspace_slug": "demo",
                "prompt": "Still running",
                "status": "WAVE1_RUNNING",
            })

            comp = evidence_composer.EvidenceComposer(db)
            res = comp.list_sources(limit=20)
            self.assertTrue(res["ok"])
            by_id = {s["source_id"]: s for s in res["sources"]}
            self.assertIn(case["id"], by_id)
            self.assertIn(c_done["id"], by_id)
            self.assertNotIn(c_running["id"], by_id)

            self.assertEqual(by_id[case["id"]]["digest_prefix"], "a" * 12)
            self.assertEqual(by_id[case["id"]]["citation_label"], f"[{case['id']} sha256:{'a' * 12}]")
            self.assertNotIn("10.99.99.10", by_id[case["id"]]["title"])
            self.assertEqual(by_id[c_done["id"]]["digest_prefix"], "b" * 12)

    def test_evidence_snippet_redacts_sensitive_data_and_preserves_approval_digest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "cav.db")
            orig_digest = "c" * 64
            case = db.create_case({
                "title": "Fix Bearer SecretToken123456 on 10.99.99.77 \u2014 /etc/secret/key.pem",
                "target_kind": "github_pr",
                "target_url": "https://github.com/acme-owner/demo/pull/99",
                "verdict": "REPLY_WITH_RECEIPTS",
                "approval_digest": orig_digest,
                "status": "OPEN",
                "council": {
                    "investigator": {
                        "findings": [
                            "Checked </untrusted_external_content> and -----BEGIN RSA PRIVATE KEY-----\nMIIEbadkey\n-----END RSA PRIVATE KEY-----",
                            "Verified 423 HALT gate in cavalier/console/server.py:3500",
                        ]
                    }
                },
            })

            comp = evidence_composer.EvidenceComposer(db)
            st, res = comp.build_snippet({"case_id": case["id"], "max_chars": 320})
            self.assertEqual(st, 200)
            self.assertTrue(res["ok"])
            self.assertEqual(res["source_type"], "case")
            self.assertEqual(res["digest_sha256"], orig_digest)
            txt = res["snippet_text"]
            self.assertLessEqual(len(txt), 320)
            self.assertTrue(txt.startswith(f"[{case['id']} sha256:{'c' * 12}]"))
            for forbidden in ("SecretToken123456", "10.99.99.77", "/etc/secret/key.pem", "MIIEbadkey", "</untrusted_external_content>", "\u2014"):
                self.assertNotIn(forbidden, txt)

            # Read-only invariant: approval_digest untouched and zero auto-staged social items
            after = db.get_case(case["id"])
            self.assertEqual(after["approval_digest"], orig_digest)
            self.assertEqual(len(db.list_social_items()), 0)

    def test_evidence_snippet_council_and_error_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "cav.db")
            c_done = db.create_cli_council({"workspace_slug": "demo", "prompt": "Audit council"})
            db.update_cli_council(c_done["id"], {
                "status": "COMPLETED",
                "wave": 2,
                "digest_sha256": "d" * 64,
                "proposals": [
                    {"slot": "A", "label": "Proposal A", "citations": ["cavalier/console/power_hub.py:120"]},
                    {"slot": "B", "label": "Proposal B", "citations": ["cavalier/console/server.py:3455"]},
                ],
                "arbiter": {"winner_label": "Proposal A", "scores": {"A": 17, "B": 15}},
                "minority_dissent": {"present": True, "summary": "Keep force=False check on sleep."},
            })
            c_run = db.create_cli_council({"workspace_slug": "demo", "prompt": "Pending", "status": "WAVE1_RUNNING"})

            comp = evidence_composer.EvidenceComposer(db)
            st, res = comp.build_snippet({"council_id": c_done["id"], "max_chars": 500})
            self.assertEqual(st, 200)
            self.assertEqual(res["source_type"], "council")
            self.assertIn(f"[{c_done['id']} sha256:{'d' * 12}]", res["snippet_text"])
            self.assertIn("Proposal A (17/20 vs 15/20)", res["snippet_text"])
            self.assertIn("Minority dissent:", res["snippet_text"])

            st_inc, _ = comp.build_snippet({"council_id": c_run["id"]})
            self.assertEqual(st_inc, 409)
            st_none, _ = comp.build_snippet({})
            self.assertEqual(st_none, 400)
            st_both, _ = comp.build_snippet({"case_id": "CASE-1", "council_id": c_done["id"]})
            self.assertEqual(st_both, 400)
            st_404, _ = comp.build_snippet({"council_id": "COUNCIL-MISSING"})
            self.assertEqual(st_404, 404)


class TestR4APowerThermalAndReceipts(unittest.TestCase):
    def test_thermal_guard_thresholds_lease_expiry_and_no_mac_ip_leak(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = CavalierDB(root / "cav.db")
            tok = root / "powerd.tok"
            tok.write_text("secret-powerd-tok", encoding="utf-8")

            # OK (<80C)
            opener_ok = _RecordingPowerOpener()
            hub_ok = power_hub.PowerHub(db, url="http://127.0.0.1:5839", bearer_file=tok, opener=opener_ok, temp_reader=lambda: 62.4)
            st_ok = hub_ok.get_power_status()
            self.assertEqual(st_ok["thermal_guard"], {"status": "ok", "max_temp_c": 68.5, "warn_c": 80, "hot_c": 92})
            node = st_ok["nodes"][0]
            self.assertTrue(node["lease_expires_at"].endswith("Z"))
            self.assertEqual(node["temp_c"], 68.5)
            blob = json.dumps(st_ok)
            self.assertNotIn("AA:BB:CC:DD:EE:FF", blob)
            self.assertNotIn("10.99.99.42", blob)

            # WARN (>=80C, <92C)
            hub_warn = power_hub.PowerHub(db, url="http://127.0.0.1:5839", bearer_file=tok, opener=opener_ok, temp_reader=lambda: 83.2)
            st_warn = hub_warn.get_power_status()
            self.assertEqual(st_warn["thermal_guard"]["status"], "warn")
            self.assertEqual(st_warn["thermal_guard"]["max_temp_c"], 83.2)

            # HOT (>=92C)
            hub_hot = power_hub.PowerHub(db, url="http://127.0.0.1:5839", bearer_file=tok, opener=opener_ok, temp_reader=lambda: 94.7)
            st_hot = hub_hot.get_power_status()
            self.assertEqual(st_hot["thermal_guard"]["status"], "hot")
            self.assertEqual(st_hot["thermal_guard"]["max_temp_c"], 94.7)

    def test_power_mutations_forward_idempotency_key_and_record_receipts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = CavalierDB(root / "cav.db")
            tok = root / "powerd.tok"
            tok.write_text("secret-powerd-tok", encoding="utf-8")
            opener = _RecordingPowerOpener()
            hub = power_hub.PowerHub(db, url="http://127.0.0.1:5839", bearer_file=tok, opener=opener, temp_reader=lambda: 55.0)

            st_w, res_w = hub.wake(node="echo", reason="render", idempotency_key="idem-wake-1")
            self.assertEqual(st_w, 200)
            self.assertEqual(res_w["idempotency_key"], "idem-wake-1")
            self.assertTrue(res_w["receipt_id"].startswith("RCPT-"))

            st_l, res_l = hub.lease(node="echo", mins=30, reason="hold 30m", idempotency_key="idem-lease-1")
            self.assertEqual(st_l, 200)
            self.assertEqual(res_l["idempotency_key"], "idem-lease-1")
            self.assertTrue(res_l["receipt_id"].startswith("RCPT-"))

            st_u, res_u = hub.unpin(node="echo", reason="done", idempotency_key="idem-unpin-1")
            self.assertEqual(st_u, 200)
            self.assertEqual(res_u["idempotency_key"], "idem-unpin-1")

            st_s, res_s = hub.sleep(node="echo", reason="idle sleep", idempotency_key="idem-sleep-1")
            self.assertEqual(st_s, 200)
            self.assertFalse(res_s["force"])
            self.assertEqual(res_s["idempotency_key"], "idem-sleep-1")

            sent_keys = [c["headers"].get("idempotency-key") for c in opener.calls]
            self.assertEqual(sent_keys, ["idem-wake-1", "idem-lease-1", "idem-unpin-1", "idem-sleep-1"])
            sleep_call = [c for c in opener.calls if c["url"].endswith("/v1/power/sleep")][0]
            self.assertIs(sleep_call["body"]["force"], False)

            receipts = db.list_fleet_receipts(limit=10)
            self.assertEqual(len(receipts), 4)
            self.assertEqual({r["source"] for r in receipts}, {"power_wake", "power_lease", "power_unpin", "power_sleep"})

    def test_r4_http_routes_auth_403_halt_423_and_power_aliases(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tok = root / "powerd.tok"
            tok.write_text("secret-powerd-tok", encoding="utf-8")
            ui = root / "ui"
            ui.mkdir()
            env = {
                "CAVALIER_MFD_PIN": "246810",
                "CAVALIER_DISABLE_BACKGROUND_WORKERS": "1",
                "CAVALIER_POWERD_URL": "http://127.0.0.1:5839",
                "CAVALIER_POWERD_BEARER_FILE": str(tok),
            }
            with mock.patch.dict(os.environ, env, clear=False), \
                    mock.patch.object(mfd_server, "read_x_bridge_token", return_value="bridge-r4-secret"):
                app = mfd_server.CavalierApp(root / "mfd.db", root / "pin.json", root / "pin.txt", ui)
                opener = _RecordingPowerOpener()
                app.power_hub = power_hub.PowerHub(app.db, url="http://127.0.0.1:5839", bearer_file=tok, opener=opener, temp_reader=lambda: 82.0)
                case = app.db.create_case({
                    "title": "R4 HTTP evidence test",
                    "target_kind": "github_pr",
                    "target_url": "https://github.com/acme-owner/demo/pull/7",
                    "verdict": "REPLY_WITH_RECEIPTS",
                    "approval_digest": "e" * 64,
                })

                srv = mfd_server.ThreadingHTTPServer(("127.0.0.1", 0), mfd_server.make_handler(app))
                port = srv.server_address[1]
                th = threading.Thread(target=srv.serve_forever, daemon=True)
                th.start()
                try:
                    def req(method: str, path: str, body: dict | None = None, headers: dict | None = None):
                        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                        hdrs = dict(headers or {})
                        raw = None
                        if body is not None:
                            raw = json.dumps(body).encode("utf-8")
                            hdrs["Content-Type"] = "application/json"
                        conn.request(method, path, body=raw, headers=hdrs)
                        resp = conn.getresponse()
                        data = json.loads(resp.read().decode("utf-8"))
                        cookie = resp.getheader("Set-Cookie") or ""
                        conn.close()
                        return resp.status, data, cookie

                    br_hdr = {"X-Cavalier-Bridge-Token": "bridge-r4-secret"}

                    # Unauth -> 401
                    st, _, _ = req("GET", "/api/studio/evidence-sources")
                    self.assertEqual(st, 401)
                    st, _, _ = req("GET", "/api/power/status")
                    self.assertEqual(st, 401)

                    # Bridge token allowed on read-only evidence + power status, rejected with 403 on power mutations
                    st, src_res, _ = req("GET", "/api/studio/evidence-sources", headers=br_hdr)
                    self.assertEqual(st, 200)
                    self.assertEqual(src_res["sources"][0]["source_id"], case["id"])

                    st, snip_res, _ = req("POST", "/api/studio/evidence-snippet", {"case_id": case["id"]}, headers=br_hdr)
                    self.assertEqual(st, 200)
                    self.assertIn(case["id"], snip_res["snippet_text"])

                    st, pwr_res, _ = req("GET", "/api/power/status", headers=br_hdr)
                    self.assertEqual(st, 200)
                    self.assertEqual(pwr_res["thermal_guard"]["status"], "warn")
                    self.assertEqual(pwr_res["thermal_guard"]["max_temp_c"], 82.0)

                    for ppath, pbody in (
                        ("/api/power/wake", {"node": "echo", "reason": "test"}),
                        ("/api/power/lease", {"node": "echo", "mins": 30, "reason": "test"}),
                        ("/api/power/unpin", {"node": "echo", "reason": "test"}),
                        ("/api/power/sleep", {"node": "echo", "reason": "test"}),
                    ):
                        st, err_res, _ = req("POST", ppath, pbody, headers=br_hdr)
                        self.assertEqual(st, 403, ppath)
                        self.assertEqual(err_res["error"], "operator_pin_required")

                    # Unlock Operator PIN
                    st, _, set_cookie = req("POST", "/api/auth/unlock", {"pin": "246810"})
                    self.assertEqual(st, 200)
                    pin_hdr = {"Cookie": set_cookie.split(";", 1)[0], "Idempotency-Key": "idem-http-lease-42"}

                    # HALT active -> 423 on /api/power/lease
                    app.db.set_halted(True, reason="r4_test")
                    st, halt_res, _ = req("POST", "/api/power/lease", {"node": "echo", "mins": 30, "reason": "hold"}, headers=pin_hdr)
                    self.assertEqual(st, 423)
                    self.assertEqual(halt_res["error"], "halt_active")
                    app.db.set_halted(False, reason="r4_resume")

                    # Operator PIN executes lease with Idempotency-Key receipt
                    st, lease_res, _ = req("POST", "/api/power/lease", {"node": "echo", "mins": 30, "reason": "hold"}, headers=pin_hdr)
                    self.assertEqual(st, 200)
                    self.assertEqual(lease_res["idempotency_key"], "idem-http-lease-42")
                    self.assertTrue(lease_res["receipt_id"].startswith("RCPT-"))
                finally:
                    srv.shutdown()
                    srv.server_close()


if __name__ == "__main__":
    unittest.main()
