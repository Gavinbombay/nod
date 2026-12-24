"""Regression tests for dynamic persona github_owner, hf_owner, handle, and HOME."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cavalier.bridge import github_tools, hf_tools, ops_tools
from cavalier.bridge import server as bridge_server
from cavalier.console import apps_deck, social_platforms
from cavalier.core.config import persona_github_owner, persona_handle, persona_hf_owner


class DynamicPersonaOwnersTest(unittest.TestCase):
    def setUp(self) -> None:
        apps_deck.reset_caches()
        social_platforms.reset_caches()
        hf_tools.reset_caches()

    def tearDown(self) -> None:
        apps_deck.reset_caches()
        social_platforms.reset_caches()
        hf_tools.reset_caches()

    def _write_persona(self, tmpdir: str, payload: dict[str, object]) -> Path:
        p = Path(tmpdir) / "persona.json"
        p.write_text(json.dumps(payload), encoding="utf-8")
        return p

    def test_owner_validators_reject_invalid_and_empty(self) -> None:
        self.assertEqual(persona_github_owner({}), "")
        self.assertEqual(persona_hf_owner({}), "")
        for bad in ("", " ", "../evil", "a/b", "-leading", "a..b", "x" * 45, "bad handle"):
            self.assertEqual(persona_github_owner({"github_owner": bad}), "", bad)
            self.assertEqual(persona_hf_owner({"hf_owner": bad}), "", bad)
        self.assertEqual(persona_github_owner({"github_owner": "Acme-Dev.01"}), "Acme-Dev.01")
        self.assertEqual(persona_hf_owner({"hf_owner": "acme_ml"}), "acme_ml")

    def test_github_tools_unconfigured_never_calls_gh(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = self._write_persona(td, {"handle": "@builder_one", "github_owner": ""})
            env = {"CAVALIER_PERSONA_FILE": str(p), "CAVALIER_GITHUB_OWNER": ""}
            with mock.patch.dict(os.environ, env, clear=False), \
                    mock.patch.object(github_tools, "_run_gh") as run_gh:
                res = github_tools.github_list_repos()
                self.assertFalse(res["ok"])
                self.assertEqual(res["error"], "github_owner_not_configured")
                self.assertEqual(res["repos"], [])
                run_gh.assert_not_called()

                code, post_res = github_tools.github_post_approved_comment(
                    "https://github.com/SomeoneElse/repo/issues/1", "hi"
                )
                self.assertEqual(code, 400)
                self.assertEqual(post_res["error"], "github_owner_not_configured")
                run_gh.assert_not_called()

    def test_github_tools_uses_persona_owner_and_dynamic_regex(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = self._write_persona(td, {"handle": "@builder_one", "github_owner": "builder-org"})
            env = {"CAVALIER_PERSONA_FILE": str(p), "CAVALIER_GITHUB_OWNER": ""}
            fake_repos = json.dumps([{"name": "demo-repo", "visibility": "PUBLIC", "url": "https://github.com/builder-org/demo-repo"}])
            with mock.patch.dict(os.environ, env, clear=False), \
                    mock.patch.object(github_tools, "_run_gh", return_value=(True, fake_repos, "")) as run_gh:
                res = github_tools.github_list_repos()
                self.assertTrue(res["ok"])
                self.assertEqual(res["owner"], "builder-org")
                self.assertEqual(run_gh.call_args.args[0][:3], ["repo", "list", "builder-org"])

                code, bad = github_tools.github_post_approved_comment(
                    "https://github.com/stranger/demo-repo/issues/1", "hello"
                )
                self.assertEqual(code, 400)
                self.assertEqual(bad["error"], "invalid_github_target")
                self.assertIn("builder-org", bad["reason"])

    def test_github_tools_run_gh_uses_real_home(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_gh = Path(td) / "gh"
            fake_gh.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_proc = mock.Mock(returncode=0, stdout="[]", stderr="")
            env_without_home = {k: v for k, v in os.environ.items() if k != "HOME"}
            with mock.patch.dict(os.environ, env_without_home, clear=True), \
                    mock.patch.object(github_tools, "GH_BIN", str(fake_gh)), \
                    mock.patch("cavalier.bridge.github_tools.subprocess.run", return_value=fake_proc) as srun:
                ok, _, _ = github_tools._run_gh(["--version"])
                self.assertTrue(ok)
                passed_home = srun.call_args.kwargs["env"]["HOME"]
                self.assertEqual(passed_home, str(Path.home()))
                self.assertNotIn("<operator" + "-home>", passed_home)

    def test_apps_deck_unconfigured_and_cache_invalidates_on_owner_change(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p_empty = self._write_persona(td, {"github_owner": ""})
            with mock.patch.dict(os.environ, {"CAVALIER_PERSONA_FILE": str(p_empty), "CAVALIER_GITHUB_OWNER": ""}, clear=False), \
                    mock.patch.object(apps_deck, "call_x_bridge") as call_b:
                res = apps_deck.get_github_repos()
                self.assertFalse(res["online"])
                self.assertEqual(res["error"], "github_owner_not_configured")
                call_b.assert_not_called()

            p_a = self._write_persona(td, {"github_owner": "owner-alpha"})
            p_b = Path(td) / "persona_b.json"
            p_b.write_text(json.dumps({"github_owner": "owner-beta"}), encoding="utf-8")

            def fake_bridge(_method, _path, body=None, timeout=20.0):
                cur = apps_deck.get_github_owner()
                payload = {"ok": True, "owner": cur, "repos": [{"name": f"{cur}-repo", "visibility": "PUBLIC"}]}
                return 200, {"result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}

            with mock.patch.object(apps_deck, "call_x_bridge", side_effect=fake_bridge) as call_b:
                with mock.patch.dict(os.environ, {"CAVALIER_PERSONA_FILE": str(p_a), "CAVALIER_GITHUB_OWNER": ""}, clear=False):
                    r1 = apps_deck.get_github_repos()
                    r1_cached = apps_deck.get_github_repos()
                    self.assertEqual(r1["owner"], "owner-alpha")
                    self.assertEqual(r1["repos"][0]["url"], "https://github.com/owner-alpha/owner-alpha-repo")
                    self.assertTrue(r1_cached["cached"])
                    self.assertEqual(call_b.call_count, 1)

                with mock.patch.dict(os.environ, {"CAVALIER_PERSONA_FILE": str(p_b), "CAVALIER_GITHUB_OWNER": ""}, clear=False):
                    r2 = apps_deck.get_github_repos()
                    self.assertFalse(r2["cached"])
                    self.assertEqual(r2["owner"], "owner-beta")
                    self.assertEqual(r2["repos"][0]["url"], "https://github.com/owner-beta/owner-beta-repo")
                    self.assertEqual(call_b.call_count, 2)

    def test_hf_tools_unconfigured_and_dynamic(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = self._write_persona(td, {"hf_owner": ""})
            with mock.patch.dict(os.environ, {"CAVALIER_PERSONA_FILE": str(p), "HF_OWNER": ""}, clear=False), \
                    mock.patch.object(hf_tools, "_hub_get") as hget:
                res = hf_tools.hf_account_overview()
                self.assertFalse(res["ok"])
                self.assertEqual(res["error"], "hf_owner_not_configured")
                hget.assert_not_called()

            p2 = self._write_persona(td, {"hf_owner": "hf-builder"})
            with mock.patch.dict(os.environ, {"CAVALIER_PERSONA_FILE": str(p2), "HF_OWNER": ""}, clear=False), \
                    mock.patch.object(hf_tools, "_hub_get", return_value=[]) as hget:
                res2 = hf_tools.hf_account_overview()
                self.assertTrue(res2["ok"])
                self.assertEqual(res2["owner"], "hf-builder")
                self.assertIn("author=hf-builder", hget.call_args_list[0].args[0])

    def test_ops_tools_and_filter_x_items_dynamic(self) -> None:
        fake_proc = mock.Mock(returncode=0, stdout="ok", stderr="")
        with mock.patch.dict(os.environ, {"CAVALIER_LOCAL_BIN_DIRS": ""}, clear=False), \
                mock.patch("cavalier.bridge.ops_tools.subprocess.run", return_value=fake_proc) as srun:
            rc, _ = ops_tools._run_cmd(["echo", "hi"])
            self.assertEqual(rc, 0)
            path_env = srun.call_args.kwargs["env"]["PATH"]
            self.assertTrue(path_env.startswith(f"{Path.home()}/.local/bin:/opt/node24/bin:"))
            self.assertNotIn("<operator" + "-home>", path_env)

        with tempfile.TemporaryDirectory() as td:
            p = self._write_persona(td, {"handle": "@BuilderOne"})
            self.assertEqual(persona_handle({"handle": "BuilderOne"}), "@BuilderOne")
            with mock.patch.dict(os.environ, {"CAVALIER_PERSONA_FILE": str(p)}, clear=False):
                items = [
                    {"author_handle": "@builderone", "source_text": "My own post should be dropped when scouting cold."},
                    {"author_handle": "@peer", "source_text": "Interesting benchmark comparing local models on Linux."},
                ]
                kept = bridge_server._filter_x_items(items, drop_self=True)
                self.assertEqual(len(kept), 1)
                self.assertEqual(kept[0]["author_handle"], "@peer")


if __name__ == "__main__":
    unittest.main()
