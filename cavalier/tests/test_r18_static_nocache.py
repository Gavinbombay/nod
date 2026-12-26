"""Round 18 unit tests: R18-M1 strict no-store cache headers on shell and SW paths."""

from __future__ import annotations

import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from cavalier.console.server import CavalierApp, NO_CACHE_STATIC_PATHS, make_handler


class TestR18StaticNoCacheHeaders(unittest.TestCase):
    def test_no_store_on_shell_sw_manifest_and_normal_assets_unaffected(self) -> None:
        self.assertEqual(
            NO_CACHE_STATIC_PATHS,
            frozenset({"/", "/index.html", "/sw.js", "/manifest.json"}),
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "cav.db"
            pin_state = root / "pin_state.json"
            pin_ref = root / "pin_hash.json"
            static_dir = root / "ui"
            (static_dir / "js").mkdir(parents=True)
            (static_dir / "index.html").write_text("<!doctype html><html></html>", encoding="utf-8")
            (static_dir / "sw.js").write_text("self.addEventListener('fetch', () => {});", encoding="utf-8")
            (static_dir / "manifest.json").write_text('{"name":"Cavalier"}', encoding="utf-8")
            (static_dir / "styles.css").write_text("body { margin: 0; }", encoding="utf-8")
            (static_dir / "js" / "app.js").write_text("console.log('ok');", encoding="utf-8")

            prev_workers = os.environ.get("CAVALIER_DISABLE_BACKGROUND_WORKERS")
            os.environ["CAVALIER_DISABLE_BACKGROUND_WORKERS"] = "1"
            try:
                app = CavalierApp(db_path, pin_state, pin_ref, static_dir)
                srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
                port = srv.server_address[1]
                th = threading.Thread(target=srv.serve_forever, daemon=True)
                th.start()
                base = f"http://127.0.0.1:{port}"
                try:
                    # Shell, service worker, manifest, and canonicalized aliases must emit no-store + Pragma: no-cache
                    for path in ("/", "/index.html", "/sw.js", "/manifest.json", "/./sw.js", "//manifest.json"):
                        with urllib.request.urlopen(f"{base}{path}", timeout=5) as resp:
                            self.assertEqual(resp.status, 200, f"GET {path}")
                            self.assertEqual(
                                resp.headers.get("Cache-Control"),
                                "no-cache, no-store, must-revalidate",
                                f"Cache-Control mismatch on {path}",
                            )
                            self.assertEqual(
                                resp.headers.get("Pragma"),
                                "no-cache",
                                f"Pragma mismatch on {path}",
                            )
                            self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                            self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")

                    # HEAD /sw.js preserves exact headers
                    req_head = urllib.request.Request(f"{base}/sw.js", method="HEAD")
                    with urllib.request.urlopen(req_head, timeout=5) as resp_h:
                        self.assertEqual(resp_h.status, 200)
                        self.assertEqual(resp_h.headers.get("Cache-Control"), "no-cache, no-store, must-revalidate")
                        self.assertEqual(resp_h.headers.get("Pragma"), "no-cache")

                    # Normal versioned assets retain existing Cache-Control: no-cache (no no-store, no Pragma)
                    for asset in ("/styles.css", "/js/app.js"):
                        with urllib.request.urlopen(f"{base}{asset}", timeout=5) as resp_a:
                            self.assertEqual(resp_a.status, 200, f"GET {asset}")
                            self.assertEqual(resp_a.headers.get("Cache-Control"), "no-cache")
                            self.assertIsNone(resp_a.headers.get("Pragma"))
                            self.assertEqual(resp_a.headers.get("X-Content-Type-Options"), "nosniff")

                    # Auth gate remains unchanged on protected API routes
                    with self.assertRaises(urllib.error.HTTPError) as ctx401:
                        urllib.request.urlopen(f"{base}/api/social", timeout=5)
                    self.assertEqual(ctx401.exception.code, 401)
                    ctx401.exception.close()
                finally:
                    srv.shutdown()
                    srv.server_close()
                    th.join(timeout=3)
            finally:
                if prev_workers is None:
                    os.environ.pop("CAVALIER_DISABLE_BACKGROUND_WORKERS", None)
                else:
                    os.environ["CAVALIER_DISABLE_BACKGROUND_WORKERS"] = prev_workers


if __name__ == "__main__":
    unittest.main()
