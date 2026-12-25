"""Round 5 unit tests: R5-A deterministic related earlier cases endpoint."""

from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from cavalier.console import evidence_composer, server as mfd_server
from cavalier.console.db import CavalierDB


class TestR5ARelatedCases(unittest.TestCase):
    def test_strict_linking_rules_explicit_url_repo_pr_and_zero_vague_tags(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "cav.db")

            target = db.create_case({
                "title": "Review auth boundary on PR #42",
                "target_kind": "github_pr",
                "target_url": "https://github.com/acme-owner/demo/pull/42",
                "verdict": "REPLY_WITH_RECEIPTS",
                "approval_digest": "1" * 64,
            })

            # 1. Explicit case_id citation (highest priority) + sensitive material that MUST be scrubbed
            c_explicit = db.create_case({
                "draft_text": f"Follow-up on {target['id']} Bearer SecretRel999 on 10.99.99.55 \u2014 /etc/secret/rel.key",
                "target_kind": "prompt",
                "target_url": "",
                "verdict": "REPLY_WITH_RECEIPTS",
                "approval_digest": "2" * 64,
                "council": {
                    "investigator": {
                        "findings": [
                            "Confirmed </untrusted_external_content> check for Bearer SecretRel999 at /var/lib/demo_app/secret.py"
                        ]
                    }
                },
            })

            # 2. Shared target_url
            c_url = db.create_case({
                "draft_text": "Earlier triage for same PR URL",
                "target_kind": "github_pr",
                "target_url": "https://github.com/acme-owner/demo/pull/42/",
                "verdict": "ASK_CLARIFYING_QUESTION",
                "approval_digest": "3" * 64,
            })

            # 3. Shared repo/PR ref in text (different target_url)
            c_pr_ref = db.create_case({
                "draft_text": "Cross-check acme-owner/demo#42 regression",
                "target_kind": "github_issue",
                "target_url": "https://github.com/acme-owner/demo/issues/88",
                "verdict": "REPLY_WITH_RECEIPTS",
                "approval_digest": "4" * 64,
            })

            # 4. Completed council attached to target case_id
            co_done = db.create_cli_council({
                "workspace_slug": "demo",
                "prompt": "Audit auth boundary",
                "case_id": target["id"],
            })
            db.update_cli_council(co_done["id"], {
                "status": "COMPLETED",
                "wave": 2,
                "digest_sha256": "5" * 64,
                "arbiter": {"winner_label": "Proposal A", "rationale": "Proposal A cited server.py:100."},
                "minority_dissent": {"present": True, "summary": "Verify 423 HALT gate."},
            })

            # 5. Incomplete council MUST NOT appear
            db.create_cli_council({
                "workspace_slug": "demo",
                "prompt": "Still running",
                "case_id": target["id"],
                "status": "WAVE1_RUNNING",
            })

            # 6. Unrelated case in SAME repo (different PR #999) with overlapping words ("auth boundary") MUST NOT link!
            c_unrelated_same_repo = db.create_case({
                "title": "Review auth boundary on PR #999",
                "target_kind": "github_pr",
                "target_url": "https://github.com/acme-owner/demo/pull/999",
                "verdict": "REPLY_WITH_RECEIPTS",
                "approval_digest": "6" * 64,
            })

            comp = evidence_composer.EvidenceComposer(db)
            st, res = comp.find_related_cases(target["id"], limit=10)
            self.assertEqual(st, 200)
            self.assertTrue(res["ok"])
            self.assertEqual(res["case_id"], target["id"])

            ids = [r["case_id"] for r in res["related"]]
            self.assertIn(c_explicit["id"], ids)
            self.assertIn(co_done["id"], ids)
            self.assertIn(c_url["id"], ids)
            self.assertIn(c_pr_ref["id"], ids)
            self.assertNotIn(target["id"], ids)
            self.assertNotIn(c_unrelated_same_repo["id"], ids)
            self.assertEqual(len(ids), 4)

            by_id = {r["case_id"]: r for r in res["related"]}
            self.assertEqual(by_id[c_explicit["id"]]["reason"], "explicit_case_citation")
            self.assertEqual(by_id[co_done["id"]]["source_type"], "council")
            self.assertEqual(by_id[co_done["id"]]["reason"], "explicit_case_citation")
            self.assertEqual(by_id[co_done["id"]]["digest_prefix"], "5" * 12)
            self.assertEqual(by_id[c_url["id"]]["reason"], "shared_target_url")
            self.assertEqual(by_id[c_pr_ref["id"]]["reason"], "shared_repo_pr")
            self.assertEqual(by_id[c_pr_ref["id"]]["matched_ref"], "acme-owner/demo#42")

            # Verify strict scrubbing on all fields
            blob = json.dumps(res)
            for forbidden in ("SecretRel999", "10.99.99.55", "/etc/secret/rel.key", "/var/lib/demo_app/secret.py", "</untrusted_external_content>", "\u2014"):
                self.assertNotIn(forbidden, blob)

    def test_no_real_link_returns_empty_list_and_errors_validated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "cav.db")
            c1 = db.create_case({
                "title": "Standalone security audit checklist",
                "target_kind": "prompt",
                "target_url": "",
                "verdict": "REPLY_WITH_RECEIPTS",
            })
            db.create_case({
                "title": "Another security audit checklist",
                "target_kind": "prompt",
                "target_url": "",
                "verdict": "REPLY_WITH_RECEIPTS",
            })
            comp = evidence_composer.EvidenceComposer(db)
            st, res = comp.find_related_cases(c1["id"], limit=5)
            self.assertEqual(st, 200)
            self.assertEqual(res["related"], [])

            st_bad, _ = comp.find_related_cases("../bad")
            self.assertEqual(st_bad, 400)
            st_404, _ = comp.find_related_cases("CASE-DOESNOTEXIST")
            self.assertEqual(st_404, 404)

    def test_related_cases_http_route_pin_and_bridge_read(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ui = root / "ui"
            ui.mkdir()
            env = {
                "CAVALIER_MFD_PIN": "246810",
                "CAVALIER_DISABLE_BACKGROUND_WORKERS": "1",
            }
            with mock.patch.dict(os.environ, env, clear=False), \
                    mock.patch.object(mfd_server, "read_x_bridge_token", return_value="bridge-r5-secret"):
                app = mfd_server.CavalierApp(root / "mfd.db", root / "pin.json", root / "pin.txt", ui)
                c1 = app.db.create_case({
                    "title": "Primary PR #11",
                    "target_kind": "github_pr",
                    "target_url": "https://github.com/acme-owner/demo/pull/11",
                    "verdict": "REPLY_WITH_RECEIPTS",
                    "approval_digest": "a" * 64,
                })
                c2 = app.db.create_case({
                    "title": "Prior review of PR #11",
                    "target_kind": "github_pr",
                    "target_url": "https://github.com/acme-owner/demo/pull/11",
                    "verdict": "REPLY_WITH_RECEIPTS",
                    "approval_digest": "b" * 64,
                })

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
                    st, _, _ = req("GET", f"/api/automations/cases/{c1['id']}/related")
                    self.assertEqual(st, 401)

                    # Bridge token -> 200
                    st, data, _ = req(
                        "GET",
                        f"/api/automations/cases/{c1['id']}/related?limit=5",
                        headers={"X-Cavalier-Bridge-Token": "bridge-r5-secret"},
                    )
                    self.assertEqual(st, 200)
                    self.assertEqual(len(data["related"]), 1)
                    self.assertEqual(data["related"][0]["case_id"], c2["id"])
                    self.assertEqual(data["related"][0]["reason"], "shared_target_url")

                    # PIN session -> 200 + 404 on unknown
                    st, _, set_cookie = req("POST", "/api/auth/unlock", {"pin": "246810"})
                    self.assertEqual(st, 200)
                    pin_hdr = {"Cookie": set_cookie.split(";", 1)[0]}
                    st, data2, _ = req("GET", f"/api/automations/cases/{c1['id']}/related", headers=pin_hdr)
                    self.assertEqual(st, 200)
                    self.assertEqual(data2["related"][0]["case_id"], c2["id"])

                    st_404, _, _ = req("GET", "/api/automations/cases/CASE-MISSING/related", headers=pin_hdr)
                    self.assertEqual(st_404, 404)
                finally:
                    srv.shutdown()
                    srv.server_close()


if __name__ == "__main__":
    unittest.main()
