"""Round 8 unit tests: R8-B deterministic PR review checklist and R8-A read-only palette index."""

from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from cavalier.bridge import github_tools
from cavalier.console import automations_hub, evidence_composer, server as mfd_server
from cavalier.console.db import CavalierDB


class _StubPowerHub:
    def get_power_status(self, *, audit_limit: int = 1) -> dict:
        return {
            "ok": True,
            "online": True,
            "nodes": [
                {"id": "echo", "state": "sleeping", "role": "gpu"},
                {"id": "warp", "state": "awake", "role": "gpu"},
            ],
        }


class TestR8BPRReviewChecklist(unittest.TestCase):
    def test_pr_checklist_cites_files_warns_on_truncation_and_avoids_false_coverage_claim(self) -> None:
        raw_diff = (
            "diff --git a/cavalier/console/server.py b/cavalier/console/server.py\n"
            "+++ b/cavalier/console/server.py\n"
            "+# Bearer SecretPR888 on 10.99.99.33 \u2014 /etc/secret/pr\n"
            "+subprocess.run(['git', 'status'], shell=False)\n"
            "diff --git a/cavalier/console/db.py b/cavalier/console/db.py\n"
            "+++ b/cavalier/console/db.py\n"
            "+ALTER TABLE investigation_cases ADD COLUMN pr_checklist_json TEXT\n"
            "diff --git a/README.md b/README.md\n"
            "+++ b/README.md\n"
            "+Updated docs.\n"
        )
        files = [
            {"path": "cavalier/console/server.py", "additions": 10, "deletions": 1},
            {"path": "cavalier/console/db.py", "additions": 4, "deletions": 0},
            {"path": "README.md", "additions": 2, "deletions": 0},
            {"path": "cavalier/console/extra_tail.py", "additions": 30, "deletions": 0},
        ]
        chk = github_tools.build_pr_review_checklist(
            files,
            raw_diff,
            head_sha="deadbeef1234567890",
            head_ref="feat/r8-checklist",
            base_ref="main",
            diff_truncated=True,
            diff_omissions=["diff_truncated_at_24kib", "truncated_file_omitted: cavalier/console/extra_tail.py"],
        )
        self.assertEqual(chk["head_sha"], "deadbeef1234567890")
        self.assertTrue(chk["diff_truncated"])
        self.assertEqual(chk["truncated_warning"], "Truncated diff (>24 KiB): inspect remaining files manually.")
        self.assertEqual(chk["files_reviewed_count"], 4)

        by_cat = {it["category"]: it for it in chk["items"]}
        self.assertIn("truncation", by_cat)
        self.assertIn("cavalier/console/extra_tail.py", by_cat["truncation"]["files"])
        self.assertIn("tests", by_cat)
        # Must NEVER falsely claim missing coverage; phrased as manual check!
        self.assertNotIn("missing coverage", by_cat["tests"]["title"].lower())
        self.assertIn("manually", by_cat["tests"]["verify"].lower())
        self.assertIn("security", by_cat)
        self.assertIn("cavalier/console/server.py", by_cat["security"]["files"])
        self.assertIn("rollback", by_cat)
        self.assertIn("cavalier/console/db.py", by_cat["rollback"]["files"])
        self.assertIn("config_docs", by_cat)
        self.assertIn("README.md", by_cat["config_docs"]["files"])

        for it in chk["items"]:
            self.assertTrue(len(it["files"]) >= 1, f"Checklist item {it['id']} must cite exact file paths")

        blob = json.dumps(chk)
        for forbidden in ("SecretPR888", "10.99.99.33", "\u2014"):
            self.assertNotIn(forbidden, blob)

    def test_investigate_pr_persists_pr_checklist_on_case_and_exposes_via_http(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ui = root / "ui"
            ui.mkdir()

            def fake_gh_probe(repo: str, number=None, kind: str = "issue", query: str = "") -> dict:
                chk = github_tools.build_pr_review_checklist(
                    [{"path": "cavalier/console/server.py"}, {"path": "cavalier/tests/test_server.py"}],
                    "diff --git a/cavalier/console/server.py b/cavalier/console/server.py\n+verify_pin()\n",
                    head_sha="abcdef123456",
                    head_ref="feat/auth",
                    base_ref="main",
                    diff_truncated=False,
                )
                return {
                    "ok": True,
                    "repo": repo,
                    "kind": kind,
                    "number": number,
                    "target": {
                        "number": number,
                        "kind": kind,
                        "title": "Harden PIN checks",
                        "state": "OPEN",
                        "body": "Adds boundary check and unit tests for PIN handler.",
                        "updatedAt": "2026-12-25T18:50:00Z",
                        "comment_count": 0,
                        "owner_replied": False,
                        "pr_checklist": chk,
                    },
                    "pr_checklist": chk,
                    "recent_commits": [{"sha": "abcdef123456", "message": "harden pin"}],
                    "duplicate_hits": [],
                    "local_repo": {"found": False},
                }

            env = {"CAVALIER_MFD_PIN": "246810", "CAVALIER_DISABLE_BACKGROUND_WORKERS": "1"}
            with mock.patch.dict(os.environ, env, clear=False), \
                    mock.patch.object(mfd_server, "read_x_bridge_token", return_value="bridge-r8-secret"):
                app = mfd_server.CavalierApp(root / "mfd.db", root / "pin.json", root / "pin.txt", ui)
                app.automations._default_github_probe = fake_gh_probe

                st, inv = app.automations.investigate({
                    "target_url": "https://github.com/acme-owner/demo/pull/88",
                    "prompt": "Review PR 88",
                })
                self.assertEqual(st, 200)
                case = inv["case"]
                self.assertEqual(case["pr_checklist"]["head_sha"], "abcdef123456")
                self.assertFalse(case["pr_checklist"]["diff_truncated"])
                cats = {it["category"] for it in case["pr_checklist"]["items"]}
                self.assertIn("tests", cats)
                self.assertIn("security", cats)

                # Confirm GET /api/automations/cases/<id> exposes pr_checklist cleanly
                srv = mfd_server.ThreadingHTTPServer(("127.0.0.1", 0), mfd_server.make_handler(app))
                port = srv.server_address[1]
                th = threading.Thread(target=srv.serve_forever, daemon=True)
                th.start()
                try:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request(
                        "GET",
                        f"/api/automations/cases/{case['id']}",
                        headers={"X-Cavalier-Bridge-Token": "bridge-r8-secret"},
                    )
                    resp = conn.getresponse()
                    data = json.loads(resp.read().decode("utf-8"))
                    conn.close()
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(data["case"]["pr_checklist"]["head_sha"], "abcdef123456")
                finally:
                    srv.shutdown()
                    srv.server_close()


class TestR8APaletteIndex(unittest.TestCase):
    def test_palette_index_bounded_navigation_only_scrubbed_and_auth_gated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ui = root / "ui"
            ui.mkdir()
            skills_dir = root / "skills"
            (skills_dir / "demo-skill").mkdir(parents=True)
            (skills_dir / "demo-skill" / "SKILL.md").write_text(
                "---\nname: Demo Skill\ndescription: Read-only audit helper.\n---\n",
                encoding="utf-8",
            )
            outside = root / "secret_skill"
            outside.mkdir()
            (outside / "SKILL.md").write_text("---\nname: Escaped\n---\n", encoding="utf-8")
            (skills_dir / "escape-link").symlink_to(outside)

            env = {
                "CAVALIER_MFD_PIN": "246810",
                "CAVALIER_DISABLE_BACKGROUND_WORKERS": "1",
                "CAVALIER_SKILLS_DIR": str(skills_dir),
            }
            with mock.patch.dict(os.environ, env, clear=False), \
                    mock.patch.object(mfd_server, "read_x_bridge_token", return_value="bridge-r8-pal"):
                app = mfd_server.CavalierApp(root / "mfd.db", root / "pin.json", root / "pin.txt", ui)
                app.power_hub = _StubPowerHub()
                app.db.create_case({"draft_text": "Dossier Bearer SecretPal999 on 10.99.99.12 \u2014 /etc/secret/p"})
                app.db.create_cli_council({"workspace_slug": "demo", "prompt": "Council audit"})
                app.db.create_fleet_receipt({"status": "accepted", "http_status": 200, "capability": "tool.cpu.sha256/v1"})

                srv = mfd_server.ThreadingHTTPServer(("127.0.0.1", 0), mfd_server.make_handler(app))
                port = srv.server_address[1]
                th = threading.Thread(target=srv.serve_forever, daemon=True)
                th.start()
                try:
                    def get(path: str, headers: dict | None = None):
                        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                        conn.request("GET", path, headers=headers or {})
                        resp = conn.getresponse()
                        data = json.loads(resp.read().decode("utf-8"))
                        conn.close()
                        return resp.status, data

                    # Unauth -> 401
                    st_u, _ = get("/api/palette/index")
                    self.assertEqual(st_u, 401)

                    # Bridge token -> 200 bounded <= 60, all 6 types present, symlink skill excluded, zero leaks
                    st_b, idx = get("/api/palette/index", headers={"X-Cavalier-Bridge-Token": "bridge-r8-pal"})
                    self.assertEqual(st_b, 200)
                    self.assertTrue(idx["ok"])
                    self.assertLessEqual(idx["count"], 60)
                    types_seen = {it["type"] for it in idx["items"]}
                    self.assertEqual(types_seen, {"CASE", "COUNCIL", "RCPT", "RUNBOOK", "NODE", "SKILL"})
                    for it in idx["items"]:
                        self.assertTrue(it["nav_only"])
                    skill_ids = [it["id"] for it in idx["items"] if it["type"] == "SKILL"]
                    self.assertEqual(skill_ids, ["demo-skill"])

                    blob = json.dumps(idx)
                    for forbidden in ("SecretPal999", "10.99.99.12", "/etc/secret/p", "\u2014", "Escaped"):
                        self.assertNotIn(forbidden, blob)
                finally:
                    srv.shutdown()
                    srv.server_close()


if __name__ == "__main__":
    unittest.main()
