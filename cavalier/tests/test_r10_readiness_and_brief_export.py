"""Round 10 unit tests: R10-B Honest Fleet Readiness and R10-C Checksummed Evidence Brief Export."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from cavalier.bridge import github_tools
from cavalier.console import evidence_composer, fleet_vitals, power_hub, server as mfd_server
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


class _StubPowerOpener:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def open(self, req, timeout: float = 8.0):
        if req.full_url.endswith("/v1/power/status"):
            return _FakePowerResp(200, self.payload)
        return _FakePowerResp(200, {"ok": True, "events": []})


class TestR10BHonestFleetReadiness(unittest.TestCase):
    def test_exact_thermal_80c_92c_and_stale_45s_boundaries(self) -> None:
        # Exact temperature boundaries
        self.assertEqual(fleet_vitals.classify_readiness(observed_state="awake", temp_c=79.9, sample_age_secs=10.0), "ready")
        self.assertEqual(fleet_vitals.classify_readiness(observed_state="awake", temp_c=80.0, sample_age_secs=10.0), "caution")
        self.assertEqual(fleet_vitals.classify_readiness(observed_state="awake", temp_c=91.9, sample_age_secs=10.0), "caution")
        self.assertEqual(fleet_vitals.classify_readiness(observed_state="awake", temp_c=92.0, sample_age_secs=10.0), "hot")

        # Exact staleness boundaries: 45.0s fresh, 45.1s and None stale -> ALWAYS "unknown"
        self.assertEqual(fleet_vitals.classify_readiness(observed_state="awake", temp_c=50.0, sample_age_secs=45.0), "ready")
        self.assertEqual(fleet_vitals.classify_readiness(observed_state="awake", temp_c=50.0, sample_age_secs=45.1), "unknown")
        self.assertEqual(fleet_vitals.classify_readiness(observed_state="awake", temp_c=50.0, sample_age_secs=None), "unknown")

        # Stale wake-capable wol_s5 node CANNOT earn "ready" (must be "unknown")
        rd_stale = fleet_vitals.compute_fleet_readiness(
            nodes=[{
                "id": "echo",
                "observed_state": "awake",
                "power_mode": "wol_s5",
                "temp_c": 45.0,
                "sample_age_secs": 46.0,
            }],
            sample_age_secs=46.0,
        )
        self.assertEqual(rd_stale["status"], "unknown")
        self.assertTrue(rd_stale["stale"])
        self.assertEqual(rd_stale["nodes"][0]["readiness"], "unknown")

        # Fresh sleeping wol_s5 node separates observed_state="sleeping" from power_mode="wol_s5"
        rd_sleep = fleet_vitals.compute_fleet_readiness(
            nodes=[{
                "id": "echo",
                "observed_state": "sleeping",
                "power_mode": "wol_s5",
                "temp_c": None,
                "sample_age_secs": 2.0,
            }],
            sample_age_secs=2.0,
        )
        self.assertEqual(rd_sleep["status"], "sleeping")
        self.assertEqual(rd_sleep["nodes"][0]["observed_state"], "sleeping")
        self.assertEqual(rd_sleep["nodes"][0]["power_mode"], "wol_s5")
        self.assertEqual(rd_sleep["nodes"][0]["readiness"], "sleeping")

    def test_two_fresh_6gib_gpus_fail_single_gpu_10gib_fit_check_never_summed(self) -> None:
        two_six_gib = [
            {"worker_id": "w1", "name": "GPU-A", "status": "online", "vram_free_mb": 6144, "vram_total_mb": 8192, "temp_c": 52, "sample_age_secs": 3.0},
            {"worker_id": "w2", "name": "GPU-B", "status": "online", "vram_free_mb": 6144, "vram_total_mb": 8192, "temp_c": 54, "sample_age_secs": 3.0},
        ]
        # 6 + 6 = 12 GiB summed, but single-GPU 10 GiB (10240 MB) MUST FAIL!
        self.assertFalse(fleet_vitals.single_gpu_fits_vram(two_six_gib, 10240, sample_age_secs=3.0))
        self.assertTrue(fleet_vitals.single_gpu_fits_vram(two_six_gib, 6144, sample_age_secs=3.0))

        rd = fleet_vitals.compute_fleet_readiness(gpus=two_six_gib, sample_age_secs=3.0)
        self.assertEqual(rd["status"], "ready")
        # max_single_gpu_free_mb MUST be 6144, NEVER 12288!
        self.assertEqual(rd["max_single_gpu_free_mb"], 6144)

        # Single fresh 11 GiB GPU fits 10 GiB, but stale >45s fails!
        one_eleven_gib = [
            {"worker_id": "w3", "name": "GPU-C", "status": "online", "vram_free_mb": 11264, "vram_total_mb": 12288, "temp_c": 55},
        ]
        self.assertTrue(fleet_vitals.single_gpu_fits_vram(one_eleven_gib, 10240, sample_age_secs=10.0))
        self.assertFalse(fleet_vitals.single_gpu_fits_vram(one_eleven_gib, 10240, sample_age_secs=45.5))

    def test_power_hub_exposes_honest_readiness_without_mac_or_ip_leaks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = CavalierDB(root / "cav.db")
            tok = root / "powerd.tok"
            tok.write_text("secret-tok", encoding="utf-8")

            opener = _StubPowerOpener({
                "ok": True,
                "sample_age_secs": 4.0,
                "nodes": [
                    {
                        "id": "echo",
                        "state": "sleeping",
                        "power_mode": "wol_s5",
                        "role": "gpu",
                        "mac": "AA:BB:CC:DD:EE:FF",
                        "ip": "10.99.99.44",
                    },
                    {
                        "id": "warp",
                        "state": "awake",
                        "power_mode": "wol_s5",
                        "role": "gpu",
                        "temp_c": 80.0,
                    },
                ],
            })
            hub = power_hub.PowerHub(db, url="http://127.0.0.1:5839", bearer_file=tok, opener=opener, temp_reader=lambda: 50.0)
            st = hub.get_power_status()
            self.assertEqual(st["readiness"]["status"], "caution")
            self.assertEqual(st["readiness"]["sample_age_secs"], 4.0)
            by_id = {n["id"]: n for n in st["nodes"]}
            self.assertEqual(by_id["echo"]["observed_state"], "sleeping")
            self.assertEqual(by_id["echo"]["power_mode"], "wol_s5")
            self.assertEqual(by_id["echo"]["readiness"], "sleeping")
            self.assertEqual(by_id["warp"]["readiness"], "caution")

            blob = json.dumps(st)
            self.assertNotIn("AA:BB:CC:DD:EE:FF", blob)
            self.assertNotIn("10.99.99.44", blob)


class TestR10CChecksummedBriefExport(unittest.TestCase):
    def test_case_and_council_brief_md_and_companion_sha256_match_exact_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ui = root / "ui"
            ui.mkdir()
            env = {"CAVALIER_MFD_PIN": "246810", "CAVALIER_DISABLE_BACKGROUND_WORKERS": "1"}
            with mock.patch.dict(os.environ, env, clear=False), \
                    mock.patch.object(mfd_server, "read_x_bridge_token", return_value="bridge-r10-brief"):
                app = mfd_server.CavalierApp(root / "mfd.db", root / "pin.json", root / "pin.txt", ui)

                chk = github_tools.build_pr_review_checklist(
                    [{"path": "cavalier/console/server.py"}],
                    "diff --git a/cavalier/console/server.py b/cavalier/console/server.py\n+verify_pin()\n",
                    head_sha="cafebabe1234",
                    head_ref="feat/r10",
                    base_ref="main",
                    diff_truncated=True,
                )
                c1 = app.db.create_case({
                    "target_kind": "github_pr",
                    "target_url": "https://github.com/acme-owner/demo/pull/101",
                    "verdict": "REPLY_WITH_RECEIPTS",
                    "approval_digest": "a" * 64,
                    "draft_text": "Checked Bearer SecretBrief10 on 10.99.99.10 \u2014 /etc/secret/x",
                    "council": {
                        "investigator": {
                            "findings": ["Verified 423 HALT gate; redacted Bearer SecretBrief10 at /var/lib/demo/x"]
                        }
                    },
                    "pr_checklist": chk,
                })
                c_rel = app.db.create_case({
                    "target_kind": "github_pr",
                    "target_url": "https://github.com/acme-owner/demo/pull/101",
                    "verdict": "ASK_CLARIFYING_QUESTION",
                    "approval_digest": "b" * 64,
                    "draft_text": "Earlier PR #101 note",
                })
                co = app.db.create_cli_council({"workspace_slug": "demo", "prompt": "Audit R10 export", "case_id": c1["id"]})
                app.db.update_cli_council(co["id"], {
                    "status": "COMPLETED",
                    "wave": 2,
                    "digest_sha256": "c" * 64,
                    "arbiter": {"winner_label": "Proposal A", "rationale": "Stronger file citations."},
                    "minority_dissent": {"present": True, "summary": "Keep stale threshold at 45s.", "evidence_citations": ["fleet_vitals.py:29"]},
                    "proposals": [{"slot": "A", "label": "Proposal A", "summary": "Checked bounds.", "citations": ["server.py:10"], "rubric": {"total": 18}}],
                })
                co_inc = app.db.create_cli_council({"workspace_slug": "demo", "prompt": "Pending", "status": "WAVE1_RUNNING"})

                srv = mfd_server.ThreadingHTTPServer(("127.0.0.1", 0), mfd_server.make_handler(app))
                port = srv.server_address[1]
                th = threading.Thread(target=srv.serve_forever, daemon=True)
                th.start()
                try:
                    def raw_get(path: str, headers: dict | None = None):
                        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                        conn.request("GET", path, headers=headers or {})
                        resp = conn.getresponse()
                        body = resp.read()
                        hdrs = {k.lower(): v for k, v in resp.getheaders()}
                        conn.close()
                        return resp.status, body, hdrs

                    br_hdr = {"X-Cavalier-Bridge-Token": "bridge-r10-brief"}

                    # Unauth -> 401
                    st_u, _, _ = raw_get(f"/api/automations/cases/{c1['id']}/brief.md")
                    self.assertEqual(st_u, 401)

                    # Case brief.md -> 200 attachment, LF only, scrubbed, no footer hash, exact X-Content-SHA256
                    st_md, md_bytes, md_hdrs = raw_get(f"/api/automations/cases/{c1['id']}/brief.md", headers=br_hdr)
                    self.assertEqual(st_md, 200)
                    self.assertEqual(md_hdrs.get("content-type"), "text/markdown; charset=utf-8")
                    self.assertEqual(md_hdrs.get("x-content-type-options"), "nosniff")
                    self.assertEqual(md_hdrs.get("content-disposition"), f'attachment; filename="{c1["id"]}-brief.md"')
                    expected_sha = hashlib.sha256(md_bytes).hexdigest()
                    self.assertEqual(md_hdrs.get("x-content-sha256"), expected_sha)
                    self.assertNotIn(b"\r", md_bytes)

                    md_txt = md_bytes.decode("utf-8")
                    self.assertIn("cafebabe1234", md_txt)
                    self.assertIn("Truncated diff (>24 KiB): inspect remaining files manually.", md_txt)
                    self.assertIn(c_rel["id"], md_txt)
                    self.assertNotIn(expected_sha, md_txt)  # NO self-referential footer hash!
                    for forbidden in ("SecretBrief10", "10.99.99.10", "/etc/secret/x", "/var/lib/demo/x", "\u2014", "\u2013"):
                        self.assertNotIn(forbidden, md_txt)

                    # Companion ?format=sha256 matches EXACT .md bytes!
                    st_s, sha_bytes, sha_hdrs = raw_get(f"/api/automations/cases/{c1['id']}/brief.md?format=sha256", headers=br_hdr)
                    self.assertEqual(st_s, 200)
                    self.assertEqual(sha_hdrs.get("content-type"), "text/plain; charset=utf-8")
                    self.assertEqual(sha_hdrs.get("content-disposition"), f'attachment; filename="{c1["id"]}-brief.md.sha256"')
                    self.assertEqual(sha_bytes.decode("utf-8"), f"{expected_sha}  {c1['id']}-brief.md\n")

                    # Completed council export works via both /cases/ and /councils/ routes
                    st_co, co_bytes, co_hdrs = raw_get(f"/api/cli-agents/councils/{co['id']}/brief.md", headers=br_hdr)
                    self.assertEqual(st_co, 200)
                    self.assertEqual(co_hdrs.get("x-content-sha256"), hashlib.sha256(co_bytes).hexdigest())
                    self.assertIn("Minority Dissent", co_bytes.decode("utf-8"))

                    # Incomplete council -> 409, unknown -> 404
                    st_409, _, _ = raw_get(f"/api/cli-agents/councils/{co_inc['id']}/brief.md", headers=br_hdr)
                    self.assertEqual(st_409, 409)
                    st_404, _, _ = raw_get("/api/automations/cases/CASE-MISSING/brief.md", headers=br_hdr)
                    self.assertEqual(st_404, 404)
                finally:
                    srv.shutdown()
                    srv.server_close()


if __name__ == "__main__":
    unittest.main()
