"""Unit & HTTP tests for R24-B Hardened Read-Only CLI Mission Pre-Flight Checker."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import secrets
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from cavalier.console import fleet_vitals
from cavalier.console import server as console_server
from cavalier.console.cli_agents import CliAgentEngine
from cavalier.console.db import CavalierDB
from cavalier.console.mission_preflight import (
    MissionPreflightChecker,
    _default_cached_thermal,
    _inspect_git_readonly,
    _parse_porcelain_branch,
)


def _snapshot_all_sqlite_tables(db: CavalierDB) -> dict[str, tuple[int, str]]:
    snap: dict[str, tuple[int, str]] = {}
    with db._connect() as con:
        tables = [
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        for tbl in tables:
            rows = con.execute(f'SELECT * FROM "{tbl}"').fetchall()
            raw = json.dumps([list(r) for r in rows], sort_keys=True, default=str).encode("utf-8")
            snap[tbl] = (len(rows), hashlib.sha256(raw).hexdigest())
    return snap


def _init_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(repo_dir.parent),
        "GIT_AUTHOR_NAME": "Test Builder",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test Builder",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    subprocess.run(["git", "init", "-b", "main", str(repo_dir)], env=env, check=True, capture_output=True)
    (repo_dir / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "README.md"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", "init"], env=env, check=True, capture_output=True)


class TestMissionPreflightR24(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.repos_root = self.root / "repos"
        self.repos_root.mkdir(parents=True, exist_ok=True)
        self.repo_dir = self.repos_root / "demo-repo"
        _init_git_repo(self.repo_dir)
        self.outside_dir = self.root / "outside-secret"
        self.outside_dir.mkdir(parents=True, exist_ok=True)
        (self.repos_root / "escape-link").symlink_to(self.outside_dir)

        self.db_path = self.root / "cavalier.db"
        self.db = CavalierDB(self.db_path)
        self.cli_agents = CliAgentEngine(self.db)

        self._prev_env = {
            "CAVALIER_LOCAL_REPOS_ROOT": os.environ.get("CAVALIER_LOCAL_REPOS_ROOT"),
            "CAVALIER_CLI_WORKSPACES_JSON": os.environ.get("CAVALIER_CLI_WORKSPACES_JSON"),
        }
        os.environ["CAVALIER_LOCAL_REPOS_ROOT"] = str(self.repos_root)
        os.environ.pop("CAVALIER_CLI_WORKSPACES_JSON", None)

        self.thermal_sample = {
            "gpu_max_temp_c": 54.0,
            "gpu_age_s": 5.0,
            "host_cpu_temp_c": 48.0,
        }
        self.active_runs = 0
        self.available_bins = {"codex", "cursor-agent"}
        self.checker = MissionPreflightChecker(
            self.db,
            self.cli_agents,
            thermal_provider=lambda: dict(self.thermal_sample),
            binary_resolver=lambda b: f"/usr/bin/{Path(b).name}" if Path(b).name in self.available_bins else None,
            active_runs_provider=lambda: self.active_runs,
        )

    def tearDown(self) -> None:
        for k, v in self._prev_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._td.cleanup()

    def test_01_single_git_call_and_index_untouched(self) -> None:
        idx_path = self.repo_dir / ".git" / "index"
        lock_path = self.repo_dir / ".git" / "index.lock"
        before_stat = idx_path.stat()
        before_sha = hashlib.sha256(idx_path.read_bytes()).hexdigest()

        real_run = subprocess.run
        git_calls: list[list[str]] = []

        def _spy_run(cmd, *args, **kwargs):
            git_calls.append(list(cmd))
            return real_run(cmd, *args, **kwargs)

        with mock.patch("cavalier.console.mission_preflight.subprocess.run", side_effect=_spy_run):
            code, res = self.checker.check(workspace="demo-repo", lane="codex")

        self.assertEqual(code, 200)
        self.assertEqual(len(git_calls), 1)
        self.assertEqual(git_calls[0][:2], ["git", "--no-optional-locks"])
        self.assertIn("--porcelain=v1", git_calls[0])
        self.assertIn("-b", git_calls[0])
        self.assertEqual(res["readiness"], "ready")
        self.assertTrue(res["can_launch"])
        ws = res["checks"]["workspace"]
        self.assertEqual(ws["branch"], "main")
        self.assertTrue(ws["clean"])
        self.assertEqual(ws["dirty_count"], 0)

        after_stat = idx_path.stat()
        after_sha = hashlib.sha256(idx_path.read_bytes()).hexdigest()
        self.assertEqual(before_stat.st_mtime_ns, after_stat.st_mtime_ns)
        self.assertEqual(before_sha, after_sha)
        self.assertFalse(lock_path.exists())

        dumped = json.dumps(res)
        self.assertNotIn(str(self.root), dumped)
        self.assertNotIn("/usr/bin/", dumped)
        self.assertNotIn("\u2014", dumped)
        self.assertNotIn("\u2013", dumped)

    def test_02_porcelain_branch_parsing_edge_cases(self) -> None:
        self.assertEqual(_parse_porcelain_branch("## main...origin/main [ahead 2]"), "main")
        self.assertEqual(_parse_porcelain_branch("## No commits yet on feat/r24"), "feat/r24")
        self.assertEqual(_parse_porcelain_branch("## HEAD (no branch)"), "HEAD")
        self.assertEqual(_parse_porcelain_branch("## release_1.0"), "release_1.0")

    def test_03_decoupled_gpu_cache_staleness_from_live_host_cpu_temp(self) -> None:
        fleet_vitals.reset_cache()
        with mock.patch.object(fleet_vitals, "_cpu_temp_c", return_value=52.5):
            sample = _default_cached_thermal()
        self.assertIsNone(sample["gpu_age_s"])
        self.assertIsNone(sample["gpu_max_temp_c"])
        self.assertEqual(sample["host_cpu_temp_c"], 52.5)

        self.thermal_sample = sample
        code, res = self.checker.check(workspace="demo-repo", lane="codex")
        self.assertEqual(code, 200)
        th = res["checks"]["thermal"]
        self.assertTrue(th["gpu_cache_stale"])
        self.assertEqual(th["gpu_thermal_status"], "unknown")
        self.assertIsNone(th["gpu_max_temp_c"])
        self.assertEqual(th["host_cpu_temp_c"], 52.5)
        self.assertEqual(th["host_thermal_status"], "ok")
        self.assertEqual(th["status"], "warn")
        self.assertEqual(th["reason"], "gpu_thermal_cache_stale")

        self.thermal_sample = {
            "gpu_max_temp_c": None,
            "gpu_age_s": None,
            "host_cpu_temp_c": 93.0,
        }
        _, r_host_hot = self.checker.check(workspace="demo-repo", lane="codex")
        self.assertEqual(r_host_hot["checks"]["thermal"]["gpu_thermal_status"], "unknown")
        self.assertEqual(r_host_hot["checks"]["thermal"]["host_thermal_status"], "blocked")
        self.assertEqual(r_host_hot["checks"]["thermal"]["status"], "blocked")
        self.assertEqual(r_host_hot["readiness"], "blocked")
        self.assertFalse(r_host_hot["can_launch"])

    def test_04_thermal_boundaries_79_80_91_92_and_stale_45_vs_46(self) -> None:
        self.thermal_sample = {"gpu_max_temp_c": 79.9, "gpu_age_s": 45.0, "host_cpu_temp_c": 50.0}
        _, r79 = self.checker.check(workspace="demo-repo", lane="codex")
        self.assertEqual(r79["checks"]["thermal"]["status"], "ok")
        self.assertFalse(r79["checks"]["thermal"]["gpu_cache_stale"])

        self.thermal_sample = {"gpu_max_temp_c": 80.0, "gpu_age_s": 10.0, "host_cpu_temp_c": 50.0}
        _, r80 = self.checker.check(workspace="demo-repo", lane="codex")
        self.assertEqual(r80["checks"]["thermal"]["status"], "warn")
        self.assertEqual(r80["checks"]["thermal"]["gpu_thermal_status"], "warn")

        self.thermal_sample = {"gpu_max_temp_c": 91.9, "gpu_age_s": 10.0, "host_cpu_temp_c": 50.0}
        _, r91 = self.checker.check(workspace="demo-repo", lane="codex")
        self.assertEqual(r91["checks"]["thermal"]["status"], "warn")

        self.thermal_sample = {"gpu_max_temp_c": 92.0, "gpu_age_s": 10.0, "host_cpu_temp_c": 50.0}
        _, r92 = self.checker.check(workspace="demo-repo", lane="codex")
        self.assertEqual(r92["checks"]["thermal"]["status"], "blocked")
        self.assertEqual(r92["readiness"], "blocked")

        self.thermal_sample = {"gpu_max_temp_c": 52.0, "gpu_age_s": 46.0, "host_cpu_temp_c": 50.0}
        _, rstale = self.checker.check(workspace="demo-repo", lane="codex")
        self.assertTrue(rstale["checks"]["thermal"]["gpu_cache_stale"])
        self.assertEqual(rstale["checks"]["thermal"]["gpu_thermal_status"], "unknown")
        self.assertIsNone(rstale["checks"]["thermal"]["gpu_max_temp_c"])

    def test_05_allowlist_rejection_and_zero_path_leak(self) -> None:
        for bad_ws in ("../outside-secret", "escape-link", "/etc/passwd", "unknown-repo", "bad slug!"):
            code, res = self.checker.check(workspace=bad_ws, lane="cursor")
            self.assertEqual(code, 400, f"expected 400 for {bad_ws}")
            dumped = json.dumps(res)
            self.assertNotIn(bad_ws, dumped)
            self.assertNotIn(str(self.root), dumped)
            self.assertNotIn("/etc/", dumped)

        code_l, res_l = self.checker.check(workspace="demo-repo", lane="../evil")
        self.assertEqual(code_l, 400)
        self.assertNotIn("evil", json.dumps(res_l))

    def test_06_halt_override_concurrency_and_dirty_worktree(self) -> None:
        self.active_runs = 0
        self.db.set_halted(True, "Operator halt on " + "10." + "0.0." + "250")
        _, r_halt = self.checker.check(workspace="demo-repo", lane="codex")
        self.assertEqual(r_halt["readiness"], "blocked")
        self.assertFalse(r_halt["can_launch"])
        self.assertEqual(r_halt["checks"]["concurrency"]["slots_available"], 2)
        self.assertNotIn("10." + "0.0.", json.dumps(r_halt))

        self.db.set_halted(False, "")
        self.active_runs = 1
        _, r_one = self.checker.check(workspace="demo-repo", lane="cursor")
        self.assertEqual(r_one["readiness"], "ready")
        self.assertEqual(r_one["checks"]["concurrency"]["slots_available"], 1)

        self.active_runs = 2
        _, r_two = self.checker.check(workspace="demo-repo", lane="cursor")
        self.assertEqual(r_two["readiness"], "blocked")
        self.assertEqual(r_two["checks"]["concurrency"]["slots_available"], 0)

        self.active_runs = 0
        (self.repo_dir / "untracked.txt").write_text("hi\n", encoding="utf-8")
        _, r_dirty = self.checker.check(workspace="demo-repo", lane="codex")
        self.assertEqual(r_dirty["readiness"], "warn")
        self.assertFalse(r_dirty["checks"]["workspace"]["clean"])
        self.assertEqual(r_dirty["checks"]["workspace"]["dirty_count"], 1)
        self.assertEqual(r_dirty["checks"]["workspace"]["untracked_count"], 1)
        self.assertNotIn("untracked.txt", json.dumps(r_dirty))

    def test_07_http_unauth_401_bridge_200_and_18_table_db_unchanged(self) -> None:
        dyn_val = secrets.token_hex(16)
        hdr_key = "X-Cavalier-Bridge-" + "Token"
        hdrs = {hdr_key: dyn_val}
        prev_workers = os.environ.get("CAVALIER_DISABLE_BACKGROUND_WORKERS")
        os.environ["CAVALIER_DISABLE_BACKGROUND_WORKERS"] = "1"
        pin_json = self.root / "pin.json"
        pin_ref = self.root / "pin.ref"
        static_dir = self.root / "static"
        static_dir.mkdir(exist_ok=True)
        app = console_server.CavalierApp(self.db_path, pin_json, pin_ref, static_dir)
        app.mission_preflight = self.checker
        srv = console_server.ThreadingHTTPServer(("127.0.0.1", 0), console_server.make_handler(app))
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with mock.patch.object(console_server, "read_x_bridge_token", return_value=dyn_val):
                before_all = _snapshot_all_sqlite_tables(self.db)
                self.assertGreaterEqual(len(before_all), 18)

                c1 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c1.request("GET", "/api/projects/mission-preflight?workspace=demo-repo&lane=codex")
                r1 = c1.getresponse()
                r1.read()
                c1.close()
                self.assertEqual(r1.status, 401)

                c2 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c2.request(
                    "GET",
                    "/api/projects/mission-preflight?workspace=demo-repo&lane=codex",
                    headers=hdrs,
                )
                r2 = c2.getresponse()
                body2 = json.loads(r2.read().decode("utf-8"))
                c2.close()
                self.assertEqual(r2.status, 200)
                self.assertEqual(body2["readiness"], "ready")
                self.assertTrue(body2["zero_writes"])

                c3 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c3.request(
                    "GET",
                    "/api/projects/mission-preflight?workspace=../escape&lane=codex",
                    headers=hdrs,
                )
                r3 = c3.getresponse()
                r3.read()
                c3.close()
                self.assertEqual(r3.status, 400)

                after_all = _snapshot_all_sqlite_tables(self.db)
                self.assertEqual(before_all, after_all)
        finally:
            srv.shutdown()
            srv.server_close()
            if prev_workers is None:
                os.environ.pop("CAVALIER_DISABLE_BACKGROUND_WORKERS", None)
            else:
                os.environ["CAVALIER_DISABLE_BACKGROUND_WORKERS"] = prev_workers


if __name__ == "__main__":
    unittest.main()
