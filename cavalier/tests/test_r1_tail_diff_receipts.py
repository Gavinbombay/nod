"""Unit tests for Round 1 R1-D (Live CLI tail, untracked worktree diff, Diffuser probe fix) and R1-E (Fleet Job Receipts)."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from cavalier.console import cli_agents
from cavalier.console import server as console_server
from cavalier.console.cli_agents import CliAgentEngine, parse_unified_diff_stats
from cavalier.console.db import CavalierDB


class _FakeHttpResp:
    def __init__(self, status: int, payload: dict):
        self.status = status
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self, _n: int = -1) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


class _RecordingDiffuserOpener:
    def __init__(self, mode: str = "ok") -> None:
        self.mode = mode
        self.calls: list[tuple[str, str, dict[str, str], dict | None]] = []

    def open(self, req, timeout: float = 10.0):
        method = req.get_method()
        url = req.full_url
        hdrs = {k.lower(): v for k, v in req.header_items()}
        body = json.loads(req.data.decode("utf-8")) if req.data else None
        self.calls.append((method, url, hdrs, body))

        if self.mode == "redirect":
            raise urllib.error.HTTPError(url, 302, "redirect_blocked", {}, None)
        if self.mode == "http_422":
            import io
            err_body = json.dumps({"error": {"code": "invalid_request", "message": "bad payload token=LEAK_999"}}).encode("utf-8")
            raise urllib.error.HTTPError(url, 422, "Unprocessable", {}, io.BytesIO(err_body))
        if self.mode == "network_error":
            raise urllib.error.URLError("connection refused")
        if method == "GET" and "/v1/fleet/jobs/" in url:
            if self.mode == "check_404":
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            return _FakeHttpResp(200, {"job_id": "fjob_123", "status": "completed", "output": {"sha256": "deadbeef"}})
        return _FakeHttpResp(200, {"job_id": "fjob_123", "status": "completed", "output": {"sha256": "deadbeef"}})


class TestR1LiveTailUntrackedDiffAndReceipts(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.db = CavalierDB(self.root / "cavalier.db")
        self.repos_root = self.root / "repos"
        self.repos_root.mkdir()
        self.repo = self.repos_root / "sample-repo"
        self.repo.mkdir()
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "test@local.invalid"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "Test"], check=True)
        (self.repo / "main.py").write_text("print('v1')\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "main.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

        # CLI script exercising EOF stdin read, live incremental flush, split-secret redaction, and untracked files
        self.cli_bin = self.root / "r1-cli.sh"
        self.cli_bin.write_text(
            "#!/bin/sh\n"
            "prompt=$(cat)\n"
            "if [ \"$prompt\" = \"LIVE_SPLIT_SECRET\" ]; then\n"
            "  printf 'step0 ready\\n'\n"
            "  printf 'step1 sk-split'\n"
            "  sleep 0.25\n"
            "  printf '1234567890abcdef done\\n'\n"
            "  sleep 0.25\n"
            "  printf 'step2 finished\\n'\n"
            "elif [ \"$prompt\" = \"SLOW_SPLIT_SECRET\" ]; then\n"
            "  printf 'line0 ok\\n'\n"
            "  printf 'leak token=abcdef'\n"
            "  sleep 0.95\n"
            "  printf 'ghijklmnopqrstuvwxyz\\n'\n"
            "  printf 'done slow\\n'\n"
            "elif [ \"$prompt\" = \"CREATE_UNTRACKED\" ]; then\n"
            "  printf 'def added():\\n    return 42\\n' > new_module.py\n"
            "  printf 'a\\000b\\000c' > binary_blob.bin\n"
            "  printf 'print(\"v2\")\\n' > main.py\n"
            "  echo 'created untracked and modified tracked'\n"
            "elif [ \"$prompt\" = \"WAIT_FOREVER\" ]; then\n"
            "  echo 'started'\n"
            "  sleep 20\n"
            "else\n"
            "  echo \"echo:$prompt\"\n"
            "fi\n",
            encoding="utf-8",
        )
        os.chmod(self.cli_bin, 0o755)
        self._env = mock.patch.dict(
            os.environ,
            {
                "CAVALIER_LOCAL_REPOS_ROOT": str(self.repos_root),
                "CAVALIER_CLI_WORKSPACES_JSON": "",
                "CAVALIER_CLI_CODEX_BIN": str(self.cli_bin),
                "CAVALIER_CLI_CURSOR_BIN": str(self.cli_bin),
                "CAVALIER_DIFFUSER_URL": "http://127.0.0.1:5820",
                "CAVALIER_CLI_ALLOWED_CAPABILITIES": "tool.cpu.sha256/v1",
            },
            clear=False,
        )
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._td.cleanup()

    def _wait_done(self, engine: CliAgentEngine, run_id: str, timeout: float = 8.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            _, res = engine.get_run(run_id)
            if res["run"]["status"] not in ("QUEUED", "RUNNING"):
                return res["run"]
            time.sleep(0.05)
        _, res = engine.get_run(run_id)
        return res["run"]

    def test_diffuser_probe_sends_idempotency_key_and_persists_accepted_receipt(self) -> None:
        opener = _RecordingDiffuserOpener(mode="ok")
        engine = CliAgentEngine(self.db, diffuser_opener=opener)
        st, resp = engine.dispatch({"agent_id": "diffuser-fleet-probe", "prompt": "hello hash"})
        self.assertEqual(st, 202)
        run = self._wait_done(engine, resp["run"]["id"])
        self.assertEqual(run["status"], "COMPLETED")
        self.assertTrue(run["receipt_id"].startswith("RCPT-"))
        self.assertEqual(len(opener.calls), 1)
        method, url, hdrs, body = opener.calls[0]
        self.assertEqual(method, "POST")
        self.assertTrue(url.endswith("/v1/fleet/jobs"))
        self.assertEqual(hdrs.get("idempotency-key"), f"cav-cli-{run['id']}")
        self.assertEqual(body["capability"], "tool.cpu.sha256/v1")
        self.assertEqual(body["input"], {"text": "hello hash"})

        rcpt = self.db.get_fleet_receipt(run["receipt_id"])
        self.assertEqual(rcpt["status"], "accepted")
        self.assertEqual(rcpt["http_status"], 200)
        self.assertEqual(rcpt["job_id"], "fjob_123")
        self.assertEqual(rcpt["idempotency_key"], f"cav-cli-{run['id']}")

    def test_diffuser_probe_422_rejected_and_scrubs_secret_reason(self) -> None:
        opener = _RecordingDiffuserOpener(mode="http_422")
        engine = CliAgentEngine(self.db, diffuser_opener=opener)
        _, resp = engine.dispatch({"agent_id": "diffuser-fleet-probe", "prompt": "bad"})
        run = self._wait_done(engine, resp["run"]["id"])
        self.assertEqual(run["status"], "FAILED")
        rcpt = self.db.get_fleet_receipt(run["receipt_id"])
        self.assertEqual(rcpt["status"], "rejected")
        self.assertEqual(rcpt["http_status"], 422)
        self.assertIn("diffuser_http_422", rcpt["reason_scrubbed"])
        self.assertNotIn("LEAK_999", rcpt["reason_scrubbed"])

    def test_diffuser_probe_network_error_persists_outcome_unknown_and_blocks_redirects_and_non_loopback(self) -> None:
        opener_net = _RecordingDiffuserOpener(mode="network_error")
        engine_net = CliAgentEngine(self.db, diffuser_opener=opener_net)
        _, r1 = engine_net.dispatch({"agent_id": "diffuser-fleet-probe", "prompt": "net"})
        run1 = self._wait_done(engine_net, r1["run"]["id"])
        rcpt1 = self.db.get_fleet_receipt(run1["receipt_id"])
        self.assertEqual(rcpt1["status"], "outcome_unknown")
        self.assertEqual(rcpt1["http_status"], 0)
        self.assertEqual(rcpt1["idempotency_key"], f"cav-cli-{run1['id']}")

        opener_redir = _RecordingDiffuserOpener(mode="redirect")
        engine_redir = CliAgentEngine(self.db, diffuser_opener=opener_redir)
        _, r2 = engine_redir.dispatch({"agent_id": "diffuser-fleet-probe", "prompt": "redir"})
        run2 = self._wait_done(engine_redir, r2["run"]["id"])
        rcpt2 = self.db.get_fleet_receipt(run2["receipt_id"])
        self.assertEqual(rcpt2["status"], "rejected")
        self.assertEqual(rcpt2["http_status"], 302)

        with mock.patch.dict(os.environ, {"CAVALIER_DIFFUSER_URL": "http://example.com:5820"}, clear=False):
            _, r3 = engine_net.dispatch({"agent_id": "diffuser-fleet-probe", "prompt": "ssrf"})
            run3 = self._wait_done(engine_net, r3["run"]["id"])
            rcpt3 = self.db.get_fleet_receipt(run3["receipt_id"])
            self.assertEqual(rcpt3["status"], "rejected")
            self.assertEqual(rcpt3["reason_scrubbed"], "diffuser_non_loopback_rejected")

    def test_live_tail_closes_stdin_and_redacts_split_secrets_across_chunks(self) -> None:
        engine = CliAgentEngine(self.db)
        with mock.patch.object(cli_agents, "LIVE_FLUSH_INTERVAL_SECS", 0.05):
            st, resp = engine.dispatch({
                "agent_id": "codex-luna-audit",
                "workspace_slug": "sample-repo",
                "prompt": "LIVE_SPLIT_SECRET",
            })
            self.assertEqual(st, 202)
            rid = resp["run"]["id"]
            # Poll while running to verify live flush updates stdout_excerpt before completion
            saw_live = False
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                _, cur = engine.get_run(rid)
                run = cur["run"]
                if run["status"] == "RUNNING" and run["stdout_excerpt"]:
                    saw_live = True
                    self.assertNotIn("1234567890abcdef", run["stdout_excerpt"])
                if run["status"] not in ("QUEUED", "RUNNING"):
                    break
                time.sleep(0.05)

            _, fin = engine.get_run(rid)
            run = fin["run"]
            self.assertEqual(run["status"], "COMPLETED")
            self.assertIn("[REDACTED]", run["stdout_excerpt"])
            self.assertNotIn("sk-split" + "1234567890abcdef", run["stdout_excerpt"])
            self.assertIn("step2 finished", run["stdout_excerpt"])
            self.assertTrue(saw_live)

    def test_live_flush_holds_back_incomplete_line_split_secret_across_flush_window(self) -> None:
        engine = CliAgentEngine(self.db)
        st, resp = engine.dispatch({
            "agent_id": "codex-luna-audit",
            "workspace_slug": "sample-repo",
            "prompt": "SLOW_SPLIT_SECRET",
        })
        self.assertEqual(st, 202)
        rid = resp["run"]["id"]
        saw_live_complete = False
        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline:
            _, cur = engine.get_run(rid)
            run = cur["run"]
            out = run["stdout_excerpt"]
            # Incomplete split secret prefix MUST NEVER enter SQLite mid-run
            self.assertNotIn("token=abcdef", out)
            self.assertNotIn("abcdef", out)
            self.assertNotIn("ghijklmnopqrstuvwxyz", out)
            if run["status"] == "RUNNING" and "line0 ok" in out:
                saw_live_complete = True
            if run["status"] not in ("QUEUED", "RUNNING"):
                break
            time.sleep(0.05)

        _, fin = engine.get_run(rid)
        run = fin["run"]
        self.assertEqual(run["status"], "COMPLETED")
        self.assertTrue(saw_live_complete)
        self.assertIn("line0 ok", run["stdout_excerpt"])
        self.assertIn("[REDACTED]", run["stdout_excerpt"])
        self.assertNotIn("abcdef", run["stdout_excerpt"])
        self.assertNotIn("ghijklmnopqrstuvwxyz", run["stdout_excerpt"])
        self.assertIn("done slow", run["stdout_excerpt"])

    def test_worktree_patch_captures_untracked_text_excludes_binary_and_computes_sha256_and_stats(self) -> None:
        engine = CliAgentEngine(self.db)
        st, resp = engine.dispatch({
            "agent_id": "cursor-ultra-inspect",
            "workspace_slug": "sample-repo",
            "prompt": "CREATE_UNTRACKED",
            "profile": "worktree_patch",
        })
        self.assertEqual(st, 202)
        run = self._wait_done(engine, resp["run"]["id"])
        self.assertEqual(run["status"], "COMPLETED")
        self.assertIn("new_module.py", run["diff_text"])
        self.assertIn("def added():", run["diff_text"])
        self.assertNotIn("binary_blob.bin", run["diff_text"])
        expected_sha = hashlib.sha256(run["diff_text"].encode("utf-8")).hexdigest()
        self.assertEqual(run["diff_sha256"], expected_sha)

        by_path = {f["path"]: f for f in run["diff_files"]}
        self.assertIn("new_module.py", by_path)
        self.assertTrue(by_path["new_module.py"]["is_new"])
        self.assertEqual(by_path["new_module.py"]["additions"], 2)
        self.assertIn("main.py", by_path)
        self.assertEqual(by_path["main.py"]["additions"], 1)
        self.assertEqual(by_path["main.py"]["deletions"], 1)

        # Live repo MUST remain clean!
        self.assertFalse((self.repo / "new_module.py").exists())
        self.assertFalse((self.repo / "binary_blob.bin").exists())
        self.assertEqual((self.repo / "main.py").read_text(encoding="utf-8"), "print('v1')\n")

    def test_cancel_joins_reader_threads_cleanly(self) -> None:
        engine = CliAgentEngine(self.db)
        _, resp = engine.dispatch({
            "agent_id": "codex-luna-audit",
            "workspace_slug": "sample-repo",
            "prompt": "WAIT_FOREVER",
            "timeout_secs": 30,
        })
        rid = resp["run"]["id"]
        time.sleep(0.2)
        st_c, res_c = engine.cancel_run(rid)
        self.assertEqual(st_c, 200)
        self.assertEqual(res_c["run"]["status"], "CANCELLED")
        final = self._wait_done(engine, rid)
        self.assertEqual(final["status"], "CANCELLED")

    def test_receipt_check_uses_get_only_never_reposts_and_http_routes_work(self) -> None:
        ui = self.root / "ui"
        ui.mkdir()
        (ui / "index.html").write_text("<h1>UI</h1>", encoding="utf-8")
        with mock.patch.dict(os.environ, {"CAVALIER_MFD_PIN": "246810", "CAVALIER_DISABLE_BACKGROUND_WORKERS": "1"}, clear=False):
            app = console_server.CavalierApp(self.root / "http.db", self.root / "pin.json", self.root / "pin.txt", ui)
            opener = _RecordingDiffuserOpener(mode="ok")
            app.cli_agents = CliAgentEngine(app.db, diffuser_opener=opener)

            # Seed an outcome_unknown receipt WITH job_id and one WITHOUT job_id
            r_with_job = app.db.create_fleet_receipt({
                "status": "outcome_unknown",
                "http_status": 0,
                "job_id": "fjob_123",
                "idempotency_key": "cav-cli-RUN-1",
                "capability": "tool.cpu.sha256/v1",
                "reason_scrubbed": "timeout",
            })
            r_no_job = app.db.create_fleet_receipt({
                "status": "outcome_unknown",
                "http_status": 0,
                "job_id": "",
                "idempotency_key": "cav-cli-RUN-2",
                "capability": "tool.cpu.sha256/v1",
                "reason_scrubbed": "connection refused",
            })

            srv = console_server.ThreadingHTTPServer(("127.0.0.1", 0), console_server.make_handler(app))
            port = srv.server_address[1]
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                def req(method, path, body=None, cookie=""):
                    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                    h = {"Accept": "application/json"}
                    if cookie:
                        h["Cookie"] = cookie
                    raw = None
                    if body is not None:
                        raw = json.dumps(body).encode("utf-8")
                        h["Content-Type"] = "application/json"
                        h["Content-Length"] = str(len(raw))
                    c.request(method, path, body=raw, headers=h)
                    resp = c.getresponse()
                    sc = resp.getheader("Set-Cookie") or ""
                    data = json.loads(resp.read().decode("utf-8"))
                    c.close()
                    return resp.status, data, sc.split(";", 1)[0] if sc else ""

                # Unauth GET /api/fleet/receipts -> 401
                st0, _, _ = req("GET", "/api/fleet/receipts")
                self.assertEqual(st0, 401)

                # Unlock
                st_u, _, cookie = req("POST", "/api/auth/unlock", {"pin": "246810"})
                self.assertEqual(st_u, 200)

                # List receipts
                st_l, lst, _ = req("GET", "/api/fleet/receipts", cookie=cookie)
                self.assertEqual(st_l, 200)
                self.assertEqual(len(lst["receipts"]), 2)

                # Check receipt WITH job_id -> strictly GET /v1/fleet/jobs/fjob_123, transitions to accepted
                st_c1, chk1, _ = req("POST", f"/api/fleet/receipts/{r_with_job['receipt_id']}/check", {}, cookie=cookie)
                self.assertEqual(st_c1, 200)
                self.assertTrue(chk1["checked"])
                self.assertEqual(chk1["receipt"]["status"], "accepted")
                self.assertEqual(len(opener.calls), 1)
                self.assertEqual(opener.calls[0][0], "GET")
                self.assertTrue(opener.calls[0][1].endswith("/v1/fleet/jobs/fjob_123"))

                # Check receipt WITHOUT job_id -> NEVER re-POSTs!
                st_c2, chk2, _ = req("POST", f"/api/fleet/receipts/{r_no_job['receipt_id']}/check", {}, cookie=cookie)
                self.assertEqual(st_c2, 200)
                self.assertFalse(chk2["checked"])
                self.assertEqual(len(opener.calls), 1)

                # Missing receipt -> 404
                st_404, _, _ = req("POST", "/api/fleet/receipts/RCPT-NOPE/check", {}, cookie=cookie)
                self.assertEqual(st_404, 404)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_parse_unified_diff_stats_helper(self) -> None:
        sample = (
            "diff --git a/foo.py b/foo.py\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/foo.py\n"
            "@@ -0,0 +1,2 @@\n"
            "+a = 1\n"
            "+b = 2\n"
        )
        stats = parse_unified_diff_stats(sample)
        self.assertEqual(stats, [{"path": "foo.py", "additions": 2, "deletions": 0, "is_new": True}])


if __name__ == "__main__":
    unittest.main()
