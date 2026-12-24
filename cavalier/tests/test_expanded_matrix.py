"""Extra parameterized coverage tests ensuring comprehensive offline gate depth."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from cavalier.bridge.chrome_driver import validate_x_status_url
from cavalier.bridge.github_tools import _validate_repo, build_gh_comment_command
from cavalier.core.preflight import run_preflight
from cavalier.core.router import HttpRouter


class TestExpandedMatrix(unittest.TestCase):
    def test_url_validator_matrix(self) -> None:
        valid = [
            "https://x.com/alice/status/1",
            "https://www.x.com/bob_1/status/999999999999",
            "https://twitter.com/carol/status/42",
            "https://www.twitter.com/d/status/123456",
        ]
        invalid = [
            "",
            "http://x.com/a/status/1",
            "https://x.com/a/status/abc",
            "https://x.com/a",
            "https://x.com@evil.example/a/status/1",
            "https://x.com:8443/a/status/1",
            "javascript:alert(1)",
            "https://sub.x.com/a/status/1",
        ]
        for u in valid:
            with self.subTest(url=u):
                self.assertTrue(validate_x_status_url(u)[0])
        for u in invalid:
            with self.subTest(url=u):
                self.assertFalse(validate_x_status_url(u)[0])

    def test_repo_name_validator_matrix(self) -> None:
        for ok_name in ("nod", "cavalier-nod", "my.repo_1"):
            with self.subTest(repo=ok_name):
                self.assertTrue(_validate_repo(ok_name)[0])
        for bad_name in ("", "../etc", "a/b", "-flag", "has space"):
            with self.subTest(repo=bad_name):
                self.assertFalse(_validate_repo(bad_name)[0])

    def test_gh_comment_flag_matrix(self) -> None:
        for body in ("-h", "--help", "--body=override", "-R owner/other", "Normal reply text"):
            with self.subTest(body=body):
                ok, argv = build_gh_comment_command("https://github.com/org/repo/issues/5", body)
                self.assertTrue(ok)
                self.assertEqual(argv[3], f"--body={body}")
                self.assertEqual(argv[4], "--")

    def test_preflight_always_returns_10_checks_across_platforms(self) -> None:
        for plat in ("x", "x_long", "article", "github", "youtube"):
            for kind in ("post", "reply", "article", "thread"):
                with self.subTest(plat=plat, kind=kind):
                    res = run_preflight("Plain concise technical note.", platform=plat, item_kind=kind)
                    self.assertEqual(res["total_checks"], 10)
                    self.assertEqual(len(res["checks"]), 10)

    def test_console_route_inventory_has_expected_endpoints(self) -> None:
        from cavalier.console.server import ConsoleApp
        from cavalier.core.config import CavalierConfig

        with tempfile.TemporaryDirectory() as td:
            cfg = CavalierConfig(data_dir=Path(td), db_path=Path(td) / "db.sqlite")
            app = ConsoleApp(cfg)
            patterns = {(s.method, s.pattern) for s in app.router.routes}
            expected = {
                ("GET", r"/api/health"),
                ("GET", r"/api/auth/status"),
                ("POST", r"/api/auth/unlock"),
                ("POST", r"/api/auth/lock"),
                ("GET", r"/api/status"),
                ("POST", r"/api/halt"),
                ("POST", r"/api/preflight"),
                ("GET", r"/api/social/metrics"),
                ("POST", r"/api/social/metrics/snapshot"),
                ("GET", r"/api/social/metrics/export"),
                ("GET", r"/api/social/playbook"),
                ("GET", r"/api/nod/workspace"),
                ("GET", r"/api/nod/approvals"),
            }
            self.assertTrue(expected.issubset(patterns))
            # Confirm every non-auth, non-halt mutation route is halt_guarded=True
            for spec in app.router.routes:
                if spec.method in ("POST", "PUT", "PATCH", "DELETE"):
                    if spec.pattern in (r"/api/auth/unlock", r"/api/auth/lock", r"/api/halt", r"/api/preflight", r"/api/social/check-duplicate"):
                        continue
                    self.assertTrue(spec.halt_guarded, f"Mutation route not halt_guarded: {spec.method} {spec.pattern}")


if __name__ == "__main__":
    unittest.main()
