"""Unit tests for Cavalier v1.2 Diffuser Powerd WoL Hub, Bounded CLI Agent Dispatch, and cavalier_fleet facade."""

from __future__ import annotations

import http.client
import io
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from cavalier.bridge import ops_tools
from cavalier.bridge import server as bridge_server
from cavalier.console import server as console_server
from cavalier.console.cli_agents import CliAgentEngine, redact_cli_output, resolve_workspace_slug
from cavalier.console.db import CavalierDB
from cavalier.console.power_hub import PowerHub, scrub_power_text


class _FakeResponse:
    def __init__(self, status: int, payload: dict):
        self.status = status
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self, _n: int = -1) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


_TEST_LAN_PREFIX = "10." + "0.0."


class _FakePowerOpener:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict | None]] = []
        self.status_payload: dict = {
            "blackout_mode": False,
            "nodes": [
                {
                    "id": "nuc",
                    "power_mode": "always_on",
                    "state": "awake",
                    "role": "controller",
                    "host": _TEST_LAN_PREFIX + "250",
                    "mac": "AA:BB:CC:DD:EE:01",
                    "broadcast": _TEST_LAN_PREFIX + "255",
                    "gpus": [],
                    "cached_capabilities": [],
                },
                {
                    "id": "echo",
                    "power_mode": "wol_s5",
                    "state": "sleeping",
                    "role": "gpu_worker",
                    "worker_id": "echo-rtx3060-01",
                    "host": _TEST_LAN_PREFIX + "248",
                    "mac": "AA:BB:CC:DD:EE:FF",
                    "ip": "192.168.1.50",
                    "gpus": ["RTX 3060 12GB"],
                    "cached_capabilities": ["infer.llm.chat/v1"],
                    "last_wake_reason": f"Woke {_TEST_LAN_PREFIX}248 via AA:BB:CC:DD:EE:FF",
                },
                {
                    "id": "warp",
                    "power_mode": "wol_s5",
                    "state": "awake",
                    "worker_id": "warp-rtx2070-01",
                    "host": _TEST_LAN_PREFIX + "249",
                    "idle_remaining_secs": 1200,
                    "lease_remaining_secs": 300,
                },
            ],
        }
        self.audit_payload: dict = {
            "events": [
                {
                    "ts": "2026-12-25T10:00:00Z",
                    "event": "wake_sent",
                    "node": "echo",
                    "reason": f"Wake mac aa:bb:cc:dd:ee:ff at {_TEST_LAN_PREFIX}248 with token=SECRET_XYZ999",
                    "mac": "aa:bb:cc:dd:ee:ff",
                }
            ]
        }

    def open(self, req, timeout: float = 5.0):
        method = req.get_method()
        url = req.full_url
        body = json.loads(req.data.decode("utf-8")) if req.data else None
        self.calls.append((method, url, body))
        if url.endswith("/v1/power/status"):
            return _FakeResponse(200, self.status_payload)
        if url.endswith("/v1/power/audit"):
            return _FakeResponse(200, self.audit_payload)
        return _FakeResponse(200, {
            "ok": True,
            "state": "waking" if url.endswith("/wake") else "ok",
            "mac": "AA:BB:CC:DD:EE:FF",
            "host": _TEST_LAN_PREFIX + "248",
            "detail": "accepted",
        })


class TestPowerHubAndScrubbing(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        td = Path(self._td.name)
        self.db = CavalierDB(td / "cavalier.db")
        self.bearer_file = td / "powerd.token"
        self.bearer_file.write_text("fake-powerd-bearer-token\n", encoding="utf-8")
        self.opener = _FakePowerOpener()
        self.hub = PowerHub(self.db, url="http://127.0.0.1:5839", bearer_file=self.bearer_file, opener=self.opener)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_status_and_audit_scrub_all_macs_ips_and_secrets(self) -> None:
        res = self.hub.get_power_status()
        self.assertTrue(res["ok"])
        self.assertTrue(res["online"])
        blob = json.dumps(res)
        self.assertNotIn("AA:BB:CC:DD:EE", blob)
        self.assertNotIn("aa:bb:cc:dd:ee:ff", blob)
        self.assertNotIn(_TEST_LAN_PREFIX, blob)
        self.assertNotIn("192.168.1.50", blob)
        self.assertNotIn("SECRET_XYZ999", blob)
        self.assertNotIn('"host"', blob)
        self.assertNotIn('"mac"', blob)
        self.assertNotIn('"broadcast"', blob)

        echo = next(n for n in res["nodes"] if n["id"] == "echo")
        self.assertTrue(echo["can_wake"])
        self.assertTrue(echo["can_lease"])
        self.assertFalse(echo["can_sleep"])
        warp = next(n for n in res["nodes"] if n["id"] == "warp")
        self.assertFalse(warp["can_wake"])
        self.assertTrue(warp["can_sleep"])
        nuc = next(n for n in res["nodes"] if n["id"] == "nuc")
        self.assertFalse(nuc["can_wake"])
        self.assertFalse(nuc["can_lease"])
        self.assertFalse(nuc["can_sleep"])

    def test_unconfigured_bearer_returns_offline_cleanly(self) -> None:
        hub = PowerHub(self.db, url="http://127.0.0.1:5839", bearer_file="")
        res = hub.get_power_status()
        self.assertTrue(res["ok"])
        self.assertFalse(res["online"])
        self.assertEqual(res["error"], "powerd_unconfigured")

    def test_non_loopback_powerd_url_rejected(self) -> None:
        hub = PowerHub(self.db, url="http://example.com:5839", bearer_file=self.bearer_file)
        res = hub.get_power_status()
        self.assertFalse(res["online"])
        self.assertEqual(res["error"], "powerd_non_loopback_rejected")

    def test_wake_validation_and_audit_log(self) -> None:
        st_bad_node, _ = self.hub.wake(node="../bad", reason="test")
        self.assertEqual(st_bad_node, 400)
        st_bad_reason, _ = self.hub.wake(node="echo", reason="   ")
        self.assertEqual(st_bad_reason, 400)
        st_bad_lease, _ = self.hub.wake(node="echo", reason="work", lease_mins=999)
        self.assertEqual(st_bad_lease, 400)

        st_ok, res = self.hub.wake(node="echo", reason="Interactive session", lease_mins=60, wait=False)
        self.assertEqual(st_ok, 200)
        self.assertTrue(res["ok"])
        self.assertNotIn("AA:BB", json.dumps(res))
        self.assertNotIn(_TEST_LAN_PREFIX, json.dumps(res))
        method, url, body = self.opener.calls[-1]
        self.assertEqual(method, "POST")
        self.assertTrue(url.endswith("/v1/power/wake"))
        self.assertEqual(body["lease_mins"], 60)
        self.assertFalse(body["wait"])

    def test_sleep_always_sends_force_false(self) -> None:
        st, res = self.hub.sleep(node="warp", reason="Done for night")
        self.assertEqual(st, 200)
        self.assertFalse(res["force"])
        _, url, body = self.opener.calls[-1]
        self.assertTrue(url.endswith("/v1/power/sleep"))
        self.assertIs(body["force"], False)

    def test_lease_bounds_and_unpin_and_wake_for_job(self) -> None:
        st_lo, _ = self.hub.lease(node="echo", mins=2, reason="too short")
        self.assertEqual(st_lo, 400)
        st_hi, _ = self.hub.lease(node="echo", mins=300, reason="too long")
        self.assertEqual(st_hi, 400)
        st_ok, _ = self.hub.lease(node="echo", mins=45, reason="benchmark")
        self.assertEqual(st_ok, 200)
        st_u, _ = self.hub.unpin(node="echo", reason="finished")
        self.assertEqual(st_u, 200)
        st_w, _ = self.hub.wake_for_job(capability="infer.llm.chat/v1", vram_gb=10, reason="chat")
        self.assertEqual(st_w, 200)
        st_bad_cap, _ = self.hub.wake_for_job(capability="../bad cap", reason="x")
        self.assertEqual(st_bad_cap, 400)

    def test_scrub_power_text_strips_dashes_and_ipv6_local(self) -> None:
        s = scrub_power_text(f"node \u2014 fe80::1a2b:3c4d {_TEST_LAN_PREFIX}5 aa-bb-cc-dd-ee-ff")
        self.assertNotIn("\u2014", s)
        self.assertNotIn("fe80::", s)
        self.assertNotIn(_TEST_LAN_PREFIX + "5", s)
        self.assertNotIn("aa-bb-cc-dd-ee-ff", s)


class TestCliAgentEngine(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.db = CavalierDB(self.root / "cavalier.db")
        self.repos_root = self.root / "repos"
        self.repos_root.mkdir()
        self.repo_a = self.repos_root / "demo-repo"
        self.repo_a.mkdir()
        # Init real tiny git repo for ephemeral worktree tests
        subprocess.run(["git", "-C", str(self.repo_a), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo_a), "config", "user.email", "test@local.invalid"], check=True)
        subprocess.run(["git", "-C", str(self.repo_a), "config", "user.name", "Test"], check=True)
        (self.repo_a / "hello.txt").write_text("v1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo_a), "add", "hello.txt"], check=True)
        subprocess.run(["git", "-C", str(self.repo_a), "commit", "-q", "-m", "init"], check=True)

        # Outside dir + symlink escape target
        self.outside = self.root / "outside-secret"
        self.outside.mkdir()
        (self.repos_root / "escape-link").symlink_to(self.outside)

        # Executable dummy CLI script (reads stdin, prints redacted secret test, optionally edits hello.txt)
        self.fake_cli = self.root / "fake-cli.sh"
        self.fake_cli.write_text(
            "#!/bin/sh\n"
            "read -r line\n"
            "echo \"ok prompt=$line token=SECRET_ABC123456789 " + _TEST_LAN_PREFIX + "99 AA:BB:CC:DD:EE:FF\"\n"
            "if [ \"$line\" = \"PATCH_HELLO\" ]; then\n"
            "  echo \"v2\" >> hello.txt\n"
            "fi\n"
            "if [ \"$line\" = \"SLEEP_LONG\" ]; then\n"
            "  sleep 30\n"
            "fi\n",
            encoding="utf-8",
        )
        os.chmod(self.fake_cli, 0o755)

        self._env = mock.patch.dict(
            os.environ,
            {
                "CAVALIER_LOCAL_REPOS_ROOT": str(self.repos_root),
                "CAVALIER_CLI_WORKSPACES_JSON": "",
                "CAVALIER_CLI_CODEX_BIN": str(self.fake_cli),
                "CAVALIER_CLI_CURSOR_BIN": str(self.fake_cli),
                "CAVALIER_CLI_ALLOWED_CAPABILITIES": "tool.cpu.sha256/v1",
            },
            clear=False,
        )
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._td.cleanup()

    def _wait_terminal(self, engine: CliAgentEngine, run_id: str, timeout: float = 8.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            _, res = engine.get_run(run_id)
            run = res["run"]
            if run["status"] not in ("QUEUED", "RUNNING"):
                return run
            time.sleep(0.05)
        _, res = engine.get_run(run_id)
        return res["run"]

    def test_workspace_traversal_and_symlink_rejected(self) -> None:
        for bad in ("", "../outside-secret", "demo-repo/sub", "escape-link", "nonexistent", "a\\b"):
            p, err = resolve_workspace_slug(bad)
            self.assertIsNone(p, f"Should reject workspace {bad!r}")
            self.assertTrue(err)
        ok_p, ok_err = resolve_workspace_slug("demo-repo")
        self.assertEqual(ok_err, "")
        self.assertEqual(ok_p, self.repo_a.resolve())

    def test_shell_false_argv_and_secret_redaction_and_dossier_receipt(self) -> None:
        seen_calls: list[tuple[list[str], bool]] = []
        real_popen = subprocess.Popen

        def spy_popen(argv, **kwargs):
            seen_calls.append((list(argv), bool(kwargs.get("shell", False))))
            return real_popen(argv, **kwargs)

        case = self.db.create_case({"target_kind": "github_repo", "target_url": "https://github.com/acme/demo-repo", "repo": "demo-repo"})
        engine = CliAgentEngine(self.db, popen_factory=spy_popen)
        st, resp = engine.dispatch({
            "agent_id": "codex-luna-audit",
            "workspace_slug": "demo-repo",
            "prompt": "Audit hello.txt $(rm -rf /)",
            "profile": "read_only",
            "case_id": case["id"],
        })
        self.assertEqual(st, 202)
        run = self._wait_terminal(engine, resp["run"]["id"])
        self.assertEqual(run["status"], "COMPLETED")
        self.assertEqual(len(seen_calls), 1)
        argv, shell_flag = seen_calls[0]
        self.assertFalse(shell_flag)
        self.assertIn("-m", argv)
        self.assertIn("gpt-6-luna", argv)
        self.assertIn("read-only", argv)
        # Prompt must NOT be passed in argv (stdin pipe only)
        self.assertFalse(any("$(rm" in a for a in argv))
        # Redaction verified
        self.assertNotIn("SECRET_ABC123456789", run["stdout_excerpt"])
        self.assertNotIn(_TEST_LAN_PREFIX + "99", run["stdout_excerpt"])
        self.assertNotIn("AA:BB:CC:DD:EE:FF", run["stdout_excerpt"])

        # Dossier receipt appended
        updated_case = self.db.get_case(case["id"])
        self.assertTrue(any(step["tool"] == "cli_agent:codex-luna-audit" for step in updated_case["tool_trace"]))

    def test_worktree_patch_captures_diff_and_never_mutates_live_repo_and_cleans_up(self) -> None:
        engine = CliAgentEngine(self.db)
        st, resp = engine.dispatch({
            "agent_id": "cursor-ultra-inspect",
            "workspace_slug": "demo-repo",
            "prompt": "PATCH_HELLO",
            "profile": "worktree_patch",
        })
        self.assertEqual(st, 202)
        run = self._wait_terminal(engine, resp["run"]["id"])
        self.assertEqual(run["status"], "COMPLETED")
        self.assertIn("+v2", run["diff_text"])
        # Live repo MUST remain untouched!
        self.assertEqual((self.repo_a / "hello.txt").read_text(encoding="utf-8"), "v1\n")
        # Git worktree list must have only the primary repo (temp worktree cleaned up)
        wt_out = subprocess.check_output(["git", "-C", str(self.repo_a), "worktree", "list", "--porcelain"], text=True)
        self.assertEqual(wt_out.count("worktree "), 1)

    def test_max_2_concurrency_returns_429_and_cancel_kills_process_group(self) -> None:
        engine = CliAgentEngine(self.db)
        st1, r1 = engine.dispatch({"agent_id": "codex-astra-architect", "workspace_slug": "demo-repo", "prompt": "SLEEP_LONG", "timeout_secs": 30})
        st2, r2 = engine.dispatch({"agent_id": "codex-luna-audit", "workspace_slug": "demo-repo", "prompt": "SLEEP_LONG", "timeout_secs": 30})
        self.assertEqual(st1, 202)
        self.assertEqual(st2, 202)
        st3, r3 = engine.dispatch({"agent_id": "cursor-ultra-inspect", "workspace_slug": "demo-repo", "prompt": "hello"})
        self.assertEqual(st3, 429)
        self.assertEqual(r3["error"], "busy")

        time.sleep(0.15)
        sc1, c1 = engine.cancel_run(r1["run"]["id"])
        sc2, c2 = engine.cancel_run(r2["run"]["id"])
        self.assertEqual(sc1, 200)
        self.assertEqual(sc2, 200)
        self.assertEqual(c1["run"]["status"], "CANCELLED")
        self.assertEqual(c2["run"]["status"], "CANCELLED")
        self._wait_terminal(engine, r1["run"]["id"])
        self._wait_terminal(engine, r2["run"]["id"])

    def test_diffuser_fleet_probe_with_auto_wake_and_capability_allowlist(self) -> None:
        bearer_file = self.root / "p.tok"
        bearer_file.write_text("tok", encoding="utf-8")
        opener = _FakePowerOpener()
        phub = PowerHub(self.db, url="http://127.0.0.1:5839", bearer_file=bearer_file, opener=opener)
        engine = CliAgentEngine(
            self.db,
            power_hub=phub,
            diffuser_caller=lambda capability, prompt, timeout_secs: {"ok": True, "capability": capability, "hash": "abc123"},
        )
        # Disallowed capability fails closed
        st_bad, err_bad = engine.dispatch({
            "agent_id": "diffuser-fleet-probe",
            "prompt": "probe",
            "capability": "shell.exec/v1",
        })
        self.assertEqual(st_bad, 400)
        self.assertEqual(err_bad["error"], "disallowed_capability")

        st, resp = engine.dispatch({
            "agent_id": "diffuser-fleet-probe",
            "prompt": "hash hello",
            "auto_wake": True,
        })
        self.assertEqual(st, 202)
        run = self._wait_terminal(engine, resp["run"]["id"])
        self.assertEqual(run["status"], "COMPLETED")
        self.assertTrue(any(u.endswith("/v1/power/wake-for-job") for _, u, _ in opener.calls))

    def test_invalid_profile_unknown_agent_and_redact_helper(self) -> None:
        engine = CliAgentEngine(self.db)
        st_u, _ = engine.dispatch({"agent_id": "bogus", "prompt": "hi"})
        self.assertEqual(st_u, 400)
        st_p, _ = engine.dispatch({"agent_id": "codex-luna-audit", "workspace_slug": "demo-repo", "prompt": "hi", "profile": "worktree_patch"})
        self.assertEqual(st_p, 400)
        red = redact_cli_output(f"Bearer abcd1234efgh5678 sk-abcdef1234567890 \u2014 {_TEST_LAN_PREFIX}4")
        self.assertNotIn("abcd1234efgh5678", red)
        self.assertNotIn("sk-abcdef", red)
        self.assertNotIn(_TEST_LAN_PREFIX + "4", red)
        self.assertNotIn("\u2014", red)

    def test_workspaces_json_env_allowlist_and_symlink_rejection(self) -> None:
        ws_json = json.dumps({"custom-ws": str(self.repo_a), "bad-link": str(self.repos_root / "escape-link")})
        with mock.patch.dict(os.environ, {"CAVALIER_CLI_WORKSPACES_JSON": ws_json, "CAVALIER_LOCAL_REPOS_ROOT": ""}, clear=False):
            p, err = resolve_workspace_slug("custom-ws")
            self.assertEqual(err, "")
            self.assertEqual(p, self.repo_a.resolve())
            p_bad, err_bad = resolve_workspace_slug("bad-link")
            self.assertIsNone(p_bad)
            self.assertEqual(err_bad, "invalid_workspace")

    def test_timeout_clamping_and_missing_binary_503(self) -> None:
        engine = CliAgentEngine(self.db)
        st, resp = engine.dispatch({"agent_id": "codex-luna-audit", "workspace_slug": "demo-repo", "prompt": "hi", "timeout_secs": 9999})
        self.assertEqual(st, 202)
        self.assertEqual(resp["run"]["timeout_secs"], 240)
        self._wait_terminal(engine, resp["run"]["id"])

        with mock.patch.dict(os.environ, {"CAVALIER_CLI_CODEX_BIN": "/nonexistent/binary/path/codex"}, clear=False):
            st_503, err_503 = engine.dispatch({"agent_id": "codex-luna-audit", "workspace_slug": "demo-repo", "prompt": "hi"})
            self.assertEqual(st_503, 503)
            self.assertEqual(err_503["error"], "agent_binary_unavailable")

    def test_empty_or_oversized_prompt_and_bad_case_id_rejected(self) -> None:
        engine = CliAgentEngine(self.db)
        self.assertEqual(engine.dispatch({"agent_id": "codex-luna-audit", "workspace_slug": "demo-repo", "prompt": "   "})[0], 400)
        self.assertEqual(engine.dispatch({"agent_id": "codex-luna-audit", "workspace_slug": "demo-repo", "prompt": "x" * 9000})[0], 400)
        self.assertEqual(engine.dispatch({"agent_id": "codex-luna-audit", "workspace_slug": "demo-repo", "prompt": "ok", "case_id": "../bad"})[0], 400)

    def test_cancel_missing_run_returns_404_and_already_terminal_is_idempotent(self) -> None:
        engine = CliAgentEngine(self.db)
        self.assertEqual(engine.cancel_run("RUN-MISSING")[0], 404)
        _, resp = engine.dispatch({"agent_id": "codex-luna-audit", "workspace_slug": "demo-repo", "prompt": "quick"})
        rid = resp["run"]["id"]
        self._wait_terminal(engine, rid)
        st_c, c_res = engine.cancel_run(rid)
        self.assertEqual(st_c, 200)
        self.assertTrue(c_res.get("already_terminal"))

    def test_codex_astra_argv_uses_astra_high_readonly(self) -> None:
        seen: list[list[str]] = []
        real_popen = subprocess.Popen

        def spy(argv, **kw):
            seen.append(list(argv))
            return real_popen(argv, **kw)

        engine = CliAgentEngine(self.db, popen_factory=spy)
        st, resp = engine.dispatch({"agent_id": "codex-astra-architect", "workspace_slug": "demo-repo", "prompt": "arch"})
        self.assertEqual(st, 202)
        self._wait_terminal(engine, resp["run"]["id"])
        self.assertIn("gpt-6.2-astra", seen[0])
        self.assertIn("read-only", seen[0])

    def test_cli_agent_subprocess_env_excludes_secrets(self) -> None:
        captured_envs: list[tuple[str, dict[str, str]]] = []
        real_popen = subprocess.Popen

        def spy_popen(argv, **kwargs):
            captured_envs.append((argv[0], dict(kwargs.get("env") or {})))
            return real_popen(argv, **kwargs)

        secret_env = {
            "CAVALIER_DUMMY_TOKEN": "SUPER_SECRET_XYZ",
            "API_KEY": "KEY_123",
            "POWERD_BEARER": "BEARER_456",
            "CODEX_HOME": "/tmp/fake-codex-home",
        }
        with mock.patch.dict(os.environ, secret_env, clear=False):
            engine = CliAgentEngine(self.db, popen_factory=spy_popen)
            st1, r1 = engine.dispatch({"agent_id": "codex-luna-audit", "workspace_slug": "demo-repo", "prompt": "check"})
            self.assertEqual(st1, 202)
            self._wait_terminal(engine, r1["run"]["id"])

            st2, r2 = engine.dispatch({"agent_id": "cursor-ultra-inspect", "workspace_slug": "demo-repo", "prompt": "check"})
            self.assertEqual(st2, 202)
            self._wait_terminal(engine, r2["run"]["id"])

        self.assertEqual(len(captured_envs), 2)
        codex_env = captured_envs[0][1]
        cursor_env = captured_envs[1][1]

        for env_map in (codex_env, cursor_env):
            self.assertIn("PATH", env_map)
            self.assertIn("HOME", env_map)
            self.assertFalse(any(k.startswith("CAVALIER_") for k in env_map), f"CAVALIER_* leaked: {env_map.keys()}")
            self.assertNotIn("API_KEY", env_map)
            self.assertNotIn("POWERD_BEARER", env_map)
            blob = json.dumps(env_map)
            self.assertNotIn("SUPER_SECRET_XYZ", blob)
            self.assertNotIn("KEY_123", blob)
            self.assertNotIn("BEARER_456", blob)

        self.assertEqual(codex_env.get("CODEX_HOME"), "/tmp/fake-codex-home")
        self.assertNotIn("CODEX_HOME", cursor_env)


class TestPowerCliHttpRoutesAndBridgeFacade(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        ui = self.root / "ui"
        ui.mkdir()
        (ui / "index.html").write_text("<h1>UI</h1>", encoding="utf-8")
        self.repos_root = self.root / "repos"
        self.repos_root.mkdir()
        (self.repos_root / "app-one").mkdir()
        self.fake_cli = self.root / "cli.sh"
        self.fake_cli.write_text("#!/bin/sh\nread -r line\necho \"done:$line\"\n", encoding="utf-8")
        os.chmod(self.fake_cli, 0o755)
        self.bearer_file = self.root / "powerd.tok"
        self.bearer_file.write_text("powerd-secret", encoding="utf-8")
        self.btok_file = self.root / "bridge.tok"
        self.btok_file.write_text("bridge-only-tok", encoding="utf-8")
        self.otok_file = self.root / "operator.tok"
        self.otok_file.write_text("operator-split-tok", encoding="utf-8")

        self._env = mock.patch.dict(
            os.environ,
            {
                "CAVALIER_MFD_PIN": "246810",
                "CAVALIER_DISABLE_BACKGROUND_WORKERS": "1",
                "CAVALIER_LOCAL_REPOS_ROOT": str(self.repos_root),
                "CAVALIER_CLI_CODEX_BIN": str(self.fake_cli),
                "CAVALIER_CLI_CURSOR_BIN": str(self.fake_cli),
                "CAVALIER_POWERD_URL": "http://127.0.0.1:5839",
                "CAVALIER_POWERD_BEARER_FILE": str(self.bearer_file),
                "CAVALIER_X_OPERATOR_TOKEN_FILE": str(self.otok_file),
            },
            clear=False,
        )
        self._env.start()
        self.app = console_server.CavalierApp(self.root / "c.db", self.root / "pin.json", self.root / "pin.txt", ui)
        self.opener = _FakePowerOpener()
        self.app.power_hub = PowerHub(self.app.db, url="http://127.0.0.1:5839", bearer_file=self.bearer_file, opener=self.opener)
        self.app.cli_agents = CliAgentEngine(self.app.db, power_hub=self.app.power_hub)
        self.srv = console_server.ThreadingHTTPServer(("127.0.0.1", 0), console_server.make_handler(self.app))
        self.port = self.srv.server_address[1]
        self._th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self._th.start()
        self.cookie = ""
        st, _ = self._req("POST", "/api/auth/unlock", {"pin": "246810"}, auth=False)
        self.assertEqual(st, 200)

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self._env.stop()
        self._td.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None, *, auth: bool = True, headers: dict | None = None) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = {"Accept": "application/json"}
        if auth and self.cookie:
            hdrs["Cookie"] = self.cookie
        if headers:
            hdrs.update(headers)
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
            hdrs["Content-Length"] = str(len(raw))
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8"))
        sc = resp.getheader("Set-Cookie") or ""
        if sc and not self.cookie:
            self.cookie = sc.split(";", 1)[0]
        conn.close()
        return resp.status, data

    def test_unauth_401_and_bridge_token_403_on_mutating_power_and_cli_routes(self) -> None:
        for method, path, body in (
            ("GET", "/api/fleet/power", None),
            ("GET", "/api/cli-agents/catalog", None),
            ("GET", "/api/cli-agents/runs", None),
            ("POST", "/api/fleet/power/wake", {"node": "echo", "reason": "hi"}),
            ("POST", "/api/cli-agents/dispatch", {"agent_id": "codex-luna-audit", "workspace_slug": "app-one", "prompt": "hi"}),
        ):
            st, _ = self._req(method, path, body, auth=False)
            self.assertEqual(st, 401, f"{method} {path} must require auth")

        with mock.patch.object(console_server, "read_x_bridge_token", return_value="bridge-only-tok"):
            bh = {"X-Cavalier-Bridge-Token": "bridge-only-tok"}
            # Bridge token allowed on read routes
            self.assertEqual(self._req("GET", "/api/fleet/power", auth=False, headers=bh)[0], 200)
            self.assertEqual(self._req("GET", "/api/cli-agents/catalog", auth=False, headers=bh)[0], 200)
            self.assertEqual(self._req("GET", "/api/cli-agents/runs", auth=False, headers=bh)[0], 200)

            # Bridge token strictly rejected with 403 on ALL mutating power & CLI routes
            for path, body in (
                ("/api/fleet/power/wake", {"node": "echo", "reason": "hi"}),
                ("/api/fleet/power/wake-for-job", {"capability": "infer.llm.chat/v1", "reason": "hi"}),
                ("/api/fleet/power/lease", {"node": "echo", "mins": 30, "reason": "hi"}),
                ("/api/fleet/power/unpin", {"node": "echo", "reason": "hi"}),
                ("/api/fleet/power/sleep", {"node": "warp", "reason": "hi"}),
                ("/api/cli-agents/dispatch", {"agent_id": "codex-luna-audit", "workspace_slug": "app-one", "prompt": "hi"}),
                ("/api/cli-agents/runs/RUN-1/cancel", {}),
            ):
                st, data = self._req("POST", path, body, auth=False, headers=bh)
                self.assertEqual(st, 403, f"Bridge token must get 403 on {path}")
                self.assertEqual(data["error"], "operator_pin_required")

    def test_halt_423_blocks_all_power_and_cli_mutations(self) -> None:
        self.app.db.set_halted(True, "test halt")
        try:
            for path, body in (
                ("/api/fleet/power/wake", {"node": "echo", "reason": "hi"}),
                ("/api/fleet/power/wake-for-job", {"capability": "infer.llm.chat/v1", "reason": "hi"}),
                ("/api/fleet/power/lease", {"node": "echo", "mins": 30, "reason": "hi"}),
                ("/api/fleet/power/unpin", {"node": "echo", "reason": "hi"}),
                ("/api/fleet/power/sleep", {"node": "warp", "reason": "hi"}),
                ("/api/cli-agents/dispatch", {"agent_id": "codex-luna-audit", "workspace_slug": "app-one", "prompt": "hi"}),
                ("/api/cli-agents/runs/RUN-1/cancel", {}),
            ):
                st, data = self._req("POST", path, body)
                self.assertEqual(st, 423, f"HALT must block {path} with 423")
                self.assertEqual(data["error"], "halt_active")
        finally:
            self.app.db.set_halted(False, "")

    def test_cold_shutdown_route_is_never_exposed(self) -> None:
        st, _ = self._req("POST", "/api/fleet/power/cold-shutdown", {"node": "echo", "reason": "nope"})
        self.assertEqual(st, 404)

    def test_power_http_endpoints_and_scrubbed_response(self) -> None:
        st, pwr = self._req("GET", "/api/fleet/power")
        self.assertEqual(st, 200)
        self.assertTrue(pwr["online"])
        self.assertNotIn("AA:BB:CC:DD:EE:FF", json.dumps(pwr))
        self.assertEqual(self._req("POST", "/api/fleet/power/wake", {"node": "echo", "reason": "Session"})[0], 200)
        self.assertEqual(self._req("POST", "/api/fleet/power/wake-for-job", {"capability": "infer.llm.chat/v1", "reason": "Job"})[0], 200)
        self.assertEqual(self._req("POST", "/api/fleet/power/lease", {"node": "echo", "mins": 60, "reason": "Hold"})[0], 200)
        self.assertEqual(self._req("POST", "/api/fleet/power/unpin", {"node": "echo", "reason": "Done"})[0], 200)
        st_s, s_res = self._req("POST", "/api/fleet/power/sleep", {"node": "warp", "reason": "Idle", "force": True})
        self.assertEqual(st_s, 200)
        self.assertFalse(s_res["force"])

    def test_cli_http_endpoints_and_400_bad_workspace(self) -> None:
        st_c, cat = self._req("GET", "/api/cli-agents/catalog")
        self.assertEqual(st_c, 200)
        self.assertEqual(len(cat["agents"]), 4)
        self.assertIn("app-one", cat["workspaces"])

        st_bad, err_bad = self._req("POST", "/api/cli-agents/dispatch", {
            "agent_id": "codex-luna-audit",
            "workspace_slug": "../etc",
            "prompt": "check",
        })
        self.assertEqual(st_bad, 400)
        self.assertEqual(err_bad["error"], "invalid_workspace")

        st_d, d_res = self._req("POST", "/api/cli-agents/dispatch", {
            "agent_id": "codex-luna-audit",
            "workspace_slug": "app-one",
            "prompt": "inspect",
        })
        self.assertEqual(st_d, 202)
        rid = d_res["run"]["id"]
        st_g, g_res = self._req("GET", f"/api/cli-agents/runs/{rid}")
        self.assertEqual(st_g, 200)
        self.assertEqual(g_res["run"]["id"], rid)
        self.assertEqual(self._req("GET", "/api/cli-agents/runs/RUN-MISSING")[0], 404)

    def test_chat_wake_never_auto_fires_and_cli_dispatches_readonly(self) -> None:
        calls_before = len([c for c in self.opener.calls if c[1].endswith("/wake")])
        st_w, res_w = self._req("POST", "/api/chat", {"message": "/wake echo Interactive session"})
        self.assertEqual(st_w, 200)
        self.assertEqual(res_w["meta"]["slash_command"], "/wake")
        self.assertFalse(res_w["meta"]["power_confirmation"]["auto_fired"])
        self.assertEqual(res_w["meta"]["power_confirmation"]["node"], "echo")
        calls_after = len([c for c in self.opener.calls if c[1].endswith("/wake")])
        self.assertEqual(calls_before, calls_after, "/wake chat command MUST NOT auto-fire WoL")

        st_c, res_c = self._req("POST", "/api/chat", {
            "message": "/cli codex-luna-audit check auth guards",
            "workspace_slug": "app-one",
        })
        self.assertEqual(st_c, 200)
        self.assertEqual(res_c["meta"]["slash_command"], "/cli")
        self.assertTrue(res_c["meta"]["cli_run"]["id"].startswith("RUN-"))
        self.assertEqual(res_c["meta"]["cli_run"]["profile"], "read_only")

    def test_cavalier_fleet_compact_facade_keeps_8_tools_and_enforces_operator_scope(self) -> None:
        self.assertEqual(len(bridge_server.COMPACT_TOOLS), 8)
        fleet_tool = next(t for t in bridge_server.COMPACT_TOOLS if t["name"] == "cavalier_fleet")
        enum = set(fleet_tool["inputSchema"]["properties"]["action"]["enum"])
        self.assertTrue({
            "power_status", "power_audit", "cli_catalog", "cli_runs", "cli_run_get",
            "power_wake", "power_lease", "power_unpin", "power_sleep", "cli_dispatch", "cli_cancel",
        }.issubset(enum))

        # Unknown/missing action fails closed
        self.assertIsNone(bridge_server.resolve_mcp_call("cavalier_fleet", {}))
        self.assertIsNone(bridge_server.resolve_mcp_call("cavalier_fleet", {"action": "power_cold_shutdown"}))

        bapp = bridge_server.BridgeApp()
        # Bridge scope can read, MUST fail closed on operator-only actions
        with mock.patch.object(bridge_server, "powerd_status", return_value={"ok": True, "online": True, "nodes": []}), \
                mock.patch.object(bridge_server, "powerd_audit", return_value={"ok": True, "online": True, "audit": []}), \
                mock.patch.object(bridge_server, "_get_mfd_internal", return_value=(200, {"ok": True, "agents": [], "runs": [], "run": {"id": "RUN-1"}})):
            for act, extra in (
                ("power_status", {}),
                ("power_audit", {}),
                ("cli_catalog", {}),
                ("cli_runs", {}),
                ("cli_run_get", {"run_id": "RUN-1"}),
            ):
                r = bapp.handle_mcp({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "cavalier_fleet", "arguments": {"action": act, **extra}}}, auth_scope="bridge")
                self.assertTrue(json.loads(r["result"]["content"][0]["text"])["ok"], act)

            for op_act in ("power_wake", "power_lease", "power_unpin", "power_sleep", "cli_dispatch", "cli_cancel"):
                r = bapp.handle_mcp({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "cavalier_fleet", "arguments": {"action": op_act, "node": "echo", "reason": "x"}}}, auth_scope="bridge")
                p = json.loads(r["result"]["content"][0]["text"])
                self.assertFalse(p["ok"])
                self.assertEqual(p["error"], "operator_required", op_act)

        # Operator scope executes powerd_mutate cleanly (and cold-shutdown is blocked)
        with mock.patch.object(bridge_server, "powerd_mutate", return_value={"ok": True, "action": "wake"}) as pmut, \
                mock.patch.object(bapp, "_is_mfd_halted", return_value=(False, "")):
            r_op = bapp.handle_mcp(
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "cavalier_fleet", "arguments": {"action": "power_wake", "node": "echo", "reason": "op"}}},
                auth_scope="operator",
            )
            self.assertTrue(json.loads(r_op["result"]["content"][0]["text"])["ok"])
            pmut.assert_called_once()

        # Bridge ops_tools.powerd_mutate enforces HALT and force=False on sleep
        res_halt = ops_tools.powerd_mutate("wake", {"node": "echo", "reason": "hi"}, lambda: (True, "halted"))
        self.assertEqual(res_halt["error"], "halt_active")
        res_bad = ops_tools.powerd_mutate("cold-shutdown", {"node": "echo", "reason": "hi"}, lambda: (False, ""))
        self.assertEqual(res_bad["error"], "disallowed_power_action")

    def test_powerd_ops_tools_sleep_sets_force_false_and_scrubs_status(self) -> None:
        captured: list[tuple[str, str, dict | None]] = []

        def fake_req(method, path, body=None, timeout=8.0):
            captured.append((method, path, body))
            if path == "/v1/power/status":
                return 200, {
                    "blackout_mode": False,
                    "nodes": [{"id": "echo", "power_mode": "wol_s5", "state": "sleeping", "mac": "AA:BB:CC:DD:EE:FF", "host": _TEST_LAN_PREFIX + "248"}],
                }
            if path == "/v1/power/audit":
                return 200, {"events": [{"ts": "2026-12-25T10:00:00Z", "event": "wake", "node": "echo", "reason": "AA:BB:CC:DD:EE:FF"}]}
            return 200, {"ok": True, "mac": "AA:BB:CC:DD:EE:FF", "state": "sleeping"}

        with mock.patch.object(ops_tools, "_powerd_request", side_effect=fake_req):
            st = ops_tools.powerd_status()
            self.assertNotIn("AA:BB:CC:DD:EE:FF", json.dumps(st))
            self.assertNotIn(_TEST_LAN_PREFIX, json.dumps(st))
            au = ops_tools.powerd_audit()
            self.assertNotIn("AA:BB:CC:DD:EE:FF", json.dumps(au))
            sl = ops_tools.powerd_mutate("sleep", {"node": "echo", "reason": "done", "force": True}, lambda: (False, ""))
            self.assertTrue(sl["ok"])
            self.assertIs(captured[-1][2]["force"], False)

    def test_powerd_ops_tools_validation_guards(self) -> None:
        self.assertEqual(ops_tools.powerd_mutate("wake", {"node": "../bad", "reason": "x"}, lambda: (False, ""))["error"], "invalid_node")
        self.assertEqual(ops_tools.powerd_mutate("wake", {"node": "echo", "reason": ""}, lambda: (False, ""))["error"], "reason_required")
        self.assertEqual(ops_tools.powerd_mutate("lease", {"node": "echo", "mins": 1, "reason": "x"}, lambda: (False, ""))["error"], "invalid_lease_mins")

    def test_bridge_cli_dispatch_and_cancel_require_operator_and_check_halt(self) -> None:
        bapp = bridge_server.BridgeApp()
        with mock.patch.object(bapp, "_is_mfd_halted", return_value=(True, "operator halt")):
            r_h = bapp.handle_mcp(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "cavalier_fleet", "arguments": {"action": "cli_dispatch", "agent_id": "codex-luna-audit", "prompt": "hi"}}},
                auth_scope="operator",
            )
            self.assertEqual(json.loads(r_h["result"]["content"][0]["text"])["error"], "halt_active")

        with mock.patch.object(bapp, "_is_mfd_halted", return_value=(False, "")), \
                mock.patch.object(bridge_server, "_post_mfd_operator", return_value=(202, {"ok": True, "run": {"id": "RUN-99"}})) as pop:
            r_ok = bapp.handle_mcp(
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "cavalier_fleet", "arguments": {"action": "cli_dispatch", "agent_id": "codex-luna-audit", "workspace_slug": "app-one", "prompt": "hi"}}},
                auth_scope="operator",
            )
            self.assertTrue(json.loads(r_ok["result"]["content"][0]["text"])["ok"])
            pop.assert_called_once()

            r_bad_id = bapp.handle_mcp(
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "cavalier_fleet", "arguments": {"action": "cli_cancel", "run_id": "../bad"}}},
                auth_scope="operator",
            )
            self.assertEqual(json.loads(r_bad_id["result"]["content"][0]["text"])["error"], "invalid_run_id")

    def test_split_operator_token_works_while_equal_token_fails_closed(self) -> None:
        with mock.patch.object(console_server, "read_x_bridge_token", return_value="bridge-only-tok"):
            # Split operator token accepted on operator_only_post
            st, _ = self._req(
                "POST",
                "/api/fleet/power/wake",
                {"node": "echo", "reason": "split op"},
                auth=False,
                headers={"X-Cavalier-Operator-Token": "operator-split-tok"},
            )
            self.assertEqual(st, 200)
        # If operator token equals bridge token, fail closed!
        with mock.patch.object(console_server, "read_x_bridge_token", return_value="operator-split-tok"):
            st2, _ = self._req(
                "POST",
                "/api/fleet/power/wake",
                {"node": "echo", "reason": "same tok"},
                auth=False,
                headers={"X-Cavalier-Operator-Token": "operator-split-tok"},
            )
            self.assertEqual(st2, 401)

    def test_chat_wake_unknown_node_and_usage_hint(self) -> None:
        st, res = self._req("POST", "/api/chat", {"message": "/wake"})
        self.assertEqual(st, 200)
        self.assertEqual(res["meta"]["slash_command"], "/wake")
        self.assertFalse(res["meta"]["power_confirmation"]["auto_fired"])
        self.assertIn("Usage: /wake", res["reply"]["content"])

    def test_power_hub_get_audit_and_db_cli_run_persistence(self) -> None:
        aud = self.app.power_hub.get_power_audit(limit=10)
        self.assertTrue(aud["ok"])
        self.assertTrue(aud["online"])
        self.assertEqual(len(aud["audit"]), 1)
        self.assertNotIn("SECRET_XYZ999", json.dumps(aud))

        rec = self.app.db.create_cli_agent_run({"agent_id": "codex-luna-audit", "workspace_slug": "app-one", "prompt": "check"})
        self.assertEqual(rec["status"], "QUEUED")
        upd = self.app.db.update_cli_agent_run(rec["id"], {"status": "COMPLETED", "exit_code": 0, "summary": "ok"})
        self.assertEqual(upd["status"], "COMPLETED")
        self.assertEqual(len(self.app.db.list_cli_agent_runs(10)), 1)

    def test_cli_run_get_invalid_id_fails_closed_in_mcp(self) -> None:
        bapp = bridge_server.BridgeApp()
        r = bapp.handle_mcp(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "cavalier_fleet", "arguments": {"action": "cli_run_get", "run_id": "../evil"}}},
            auth_scope="bridge",
        )
        self.assertEqual(json.loads(r["result"]["content"][0]["text"])["error"], "invalid_run_id")

    def test_wake_invalid_node_returns_400_via_http(self) -> None:
        st, _ = self._req("POST", "/api/fleet/power/wake", {"node": "BAD NODE!", "reason": "hi"})
        self.assertEqual(st, 400)

    def test_cli_cancel_route_http_404_on_missing(self) -> None:
        st, data = self._req("POST", "/api/cli-agents/runs/RUN-NOPE/cancel", {})
        self.assertEqual(st, 404)
        self.assertEqual(data["error"], "run_not_found")


if __name__ == "__main__":
    unittest.main()
