"""Unit & HTTP tests for R20 Shootout Fork B Read-Only Social Preflight Diff Explainer."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from cavalier.console import server as console_server
from cavalier.console.db import CavalierDB
from cavalier.console.preflight_diff import SocialPreflightDiffer
from cavalier.console.queue_audit import PRIVACY_LEAK_CATEGORIES


def _write_fake_png(path: Path, width: int, height: int) -> None:
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_len = struct.pack(">I", 13)
    ihdr_body = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(sig + ihdr_len + b"IHDR" + ihdr_body + b"\x00\x00\x00\x00")


def _snapshot_all_sqlite_tables(db: CavalierDB) -> dict[str, tuple[int, str]]:
    """Snapshot row count + content digest of EVERY non-internal SQLite table."""
    snap: dict[str, tuple[int, str]] = {}
    with db._connect() as con:
        tables = [
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        for tbl in tables:
            rows = con.execute(f"SELECT * FROM \"{tbl}\"").fetchall()
            raw = json.dumps([list(r) for r in rows], sort_keys=True, default=str).encode("utf-8")
            snap[tbl] = (len(rows), hashlib.sha256(raw).hexdigest())
    return snap


class TestSocialPreflightDiff(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.db_path = self.root / "cavalier.db"
        self.media_dir = self.root / "media"
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self.db = CavalierDB(self.db_path)
        self.persona = {
            "handle": "@example_builder",
            "banned_terms": ["SecretProjectPhoenix99"],
            "receipts": [
                {"claim": "throughput", "value": "42 tok/s", "source": "bench-2026"},
            ],
            "brand_rules": {"max_images_per_x_post": 1, "bug_image_names": ["bug.png"]},
        }
        self.differ = SocialPreflightDiffer(
            self.db,
            media_dir=self.media_dir,
            persona=self.persona,
        )

    def tearDown(self) -> None:
        self._td.cleanup()

    def _insert_draft(
        self,
        *,
        item_id: str,
        user_reply: str = "",
        proofed_reply: str = "",
        final_text: str = "",
        status: str = "SAVED",
        kind: str = "studio",
        format_kind: str = "post",
        article_title: str = "",
        media_path: str = "",
        cover_path: str = "",
        platform: str = "x",
    ) -> None:
        now = "2026-12-25T23:00:00Z"
        with self.db._connect() as con:
            con.execute(
                """
                INSERT INTO social_items (
                    id, platform, kind, format_kind, article_title, cover_path,
                    user_reply, proofed_reply, final_text, media_path, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item_id,
                    platform,
                    kind,
                    format_kind,
                    article_title,
                    cover_path,
                    user_reply,
                    proofed_reply,
                    final_text,
                    media_path,
                    status,
                    now,
                    now,
                ),
            )
            con.commit()

    def test_01_snapshot_mode_no_proofed_snapshot_explicit(self) -> None:
        self._insert_draft(
            item_id="SOC-NOPROOF",
            user_reply="Clean draft hitting 42 tok/s.",
            proofed_reply="",
            final_text="Clean draft hitting 42 tok/s.",
        )
        code, res = self.differ.diff(draft_id="SOC-NOPROOF")
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        self.assertTrue(res["zero_writes"])
        self.assertTrue(res["zero_raw_text"])
        self.assertEqual(res["mode"], "snapshot")
        self.assertEqual(res["status"], "no_proofed_snapshot")
        self.assertIsNone(res["sha256_before"])
        self.assertEqual(len(res["sha256_after"]), 64)
        self.assertEqual(res["readiness_after"], "ready")

    def test_02_snapshot_mode_fixed_gates_and_zero_secret_resurrection(self) -> None:
        secret_tok = "sk-NeverResurrectThisToken445566"
        lan_ip = "10." + "0.0." + "248"
        mac_addr = "AA:BB:CC:DD:EE:FF"
        banned_phrase = "Built " + "with AI"
        self._insert_draft(
            item_id="SOC-FIXED1",
            proofed_reply=(
                f"{banned_phrase} \u2014 hit 12ms latency on 24GB VRAM using {secret_tok} "
                f"on {lan_ip} {mac_addr} SecretProjectPhoenix99."
            ),
            final_text="Local inference reached 42 tok/s with clean ASCII punctuation.",
        )
        code, res = self.differ.diff(draft_id="SOC-FIXED1")
        self.assertEqual(code, 200)
        self.assertEqual(res["status"], "compared")
        self.assertTrue(res["content_changed"])
        self.assertNotEqual(res["sha256_before"], res["sha256_after"])
        self.assertEqual(res["readiness_before"], "failed")
        self.assertEqual(res["readiness_after"], "ready")
        self.assertEqual(res["readiness_direction"], "improved")

        fixed_by_gate = {g["gate"]: g for g in res["fixed_gates"]}
        self.assertIn("no_typographic_dashes", fixed_by_gate)
        self.assertIn("privacy_leak_gate", fixed_by_gate)
        self.assertIn("banned_public_phrase", fixed_by_gate)
        self.assertIn("claims_receipt_sweep", fixed_by_gate)
        self.assertEqual(res["regressed_gates"], [])

        for cat in res["privacy_categories_before"]:
            self.assertIn(cat, PRIVACY_LEAK_CATEGORIES)
        self.assertEqual(res["privacy_categories_after"], [])
        self.assertIn("secret_token_shape", res["privacy_categories_fixed"])
        self.assertIn("private_ip", res["privacy_categories_fixed"])
        self.assertIn("mac_address", res["privacy_categories_fixed"])
        self.assertIn("persona_banned_term", res["privacy_categories_fixed"])

        dumped = json.dumps(res)
        for forbidden in (
            secret_tok,
            lan_ip,
            mac_addr,
            "SecretProjectPhoenix99",
            banned_phrase,
            "hit 12ms latency",
            "\u2014",
            "\u2013",
        ):
            self.assertNotIn(forbidden, dumped)

    def test_03_pair_mode_detects_regressions_and_numeric_deltas(self) -> None:
        img = self.media_dir / "hero.png"
        _write_fake_png(img, 1600, 900)
        self._insert_draft(
            item_id="SOC-A",
            final_text="Local inference reached 42 tok/s cleanly.",
            media_path="hero.png",
        )
        self._insert_draft(
            item_id="SOC-B",
            final_text="Local inference reached 42 tok/s with 12ms latency across 24GB VRAM \u2014 v9.9.9.",
            media_path="missing.png",
        )
        code, res = self.differ.diff(draft_a="SOC-A", draft_b="SOC-B")
        self.assertEqual(code, 200)
        self.assertEqual(res["mode"], "pair")
        self.assertEqual(res["status"], "compared")
        self.assertEqual(len(res["sha256_a"]), 64)
        self.assertEqual(len(res["sha256_b"]), 64)
        self.assertNotEqual(res["sha256_a"], res["sha256_b"])
        self.assertEqual(res["readiness_before"], "ready")
        self.assertEqual(res["readiness_after"], "failed")
        self.assertEqual(res["readiness_direction"], "regressed")
        self.assertGreater(res["char_delta"], 0)
        self.assertGreaterEqual(res["claim_delta"], 2)
        reg_gates = {g["gate"] for g in res["regressed_gates"]}
        self.assertIn("no_typographic_dashes", reg_gates)
        self.assertIn("claims_receipt_sweep", reg_gates)
        self.assertIn("media_missing", reg_gates)

    def test_04_validation_400_and_404_never_echo_malicious_input(self) -> None:
        bad_id = "../sk-SecretBadInput999"
        code1, res1 = self.differ.diff(draft_id=bad_id)
        self.assertEqual(code1, 400)
        self.assertNotIn(bad_id, json.dumps(res1))
        self.assertNotIn("sk-Secret", json.dumps(res1))

        code2, res2 = self.differ.diff(draft_id="SOC-DOES-NOT-EXIST")
        self.assertEqual(code2, 404)
        self.assertNotIn("SOC-DOES-NOT-EXIST", json.dumps(res2))

        code3, _ = self.differ.diff()
        self.assertEqual(code3, 400)

        code4, _ = self.differ.diff(draft_id="SOC-A", draft_a="SOC-A", draft_b="SOC-B")
        self.assertEqual(code4, 400)

        code5, _ = self.differ.diff(draft_a="SOC-A")
        self.assertEqual(code5, 400)

    def test_05_zero_writes_across_all_sqlite_tables_and_zero_network(self) -> None:
        self._insert_draft(
            item_id="SOC-W1",
            proofed_reply="Old \u2014 dash",
            final_text="Clean 42 tok/s.",
        )
        self._insert_draft(
            item_id="SOC-W2",
            final_text="Second clean 42 tok/s.",
        )
        before_all = _snapshot_all_sqlite_tables(self.db)
        self.assertGreaterEqual(len(before_all), 15)
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("outbound network forbidden")):
            self.assertEqual(self.differ.diff(draft_id="SOC-W1")[0], 200)
            self.assertEqual(self.differ.diff(draft_a="SOC-W1", draft_b="SOC-W2")[0], 200)
            self.assertEqual(self.differ.diff(draft_id="SOC-MISSING")[0], 404)
            self.assertEqual(self.differ.diff(draft_id="bad id!")[0], 400)
        after_all = _snapshot_all_sqlite_tables(self.db)
        self.assertEqual(before_all, after_all)

    def test_06_http_route_unauth_401_bridge_200_and_zero_db_writes(self) -> None:
        self._insert_draft(
            item_id="SOC-HTTP-A",
            proofed_reply="Draft \u2014 with dash.",
            final_text="Draft fixed cleanly at 42 tok/s.",
        )
        self._insert_draft(
            item_id="SOC-HTTP-B",
            final_text="Another clean draft at 42 tok/s.",
        )
        prev_workers = os.environ.get("CAVALIER_DISABLE_BACKGROUND_WORKERS")
        os.environ["CAVALIER_DISABLE_BACKGROUND_WORKERS"] = "1"
        pin_json = self.root / "pin.json"
        pin_ref = self.root / "pin.ref"
        static_dir = self.root / "static"
        static_dir.mkdir(exist_ok=True)
        app = console_server.CavalierApp(self.db_path, pin_json, pin_ref, static_dir)
        app.preflight_differ = self.differ
        srv = console_server.ThreadingHTTPServer(("127.0.0.1", 0), console_server.make_handler(app))
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with mock.patch.object(
                console_server,
                "read_x_bridge_token",
                return_value="bridge-test-token-r20-diff-0001",
            ):
                c1 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c1.request("GET", "/api/social/preflight-diff?draft_id=SOC-HTTP-A")
                r1 = c1.getresponse()
                r1.read()
                c1.close()
                self.assertEqual(r1.status, 401)

                before_all = _snapshot_all_sqlite_tables(self.db)
                c2 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c2.request(
                    "GET",
                    "/api/social/preflight-diff?draft_id=SOC-HTTP-A",
                    headers={"X-Cavalier-Bridge-Token": "bridge-test-token-r20-diff-0001"},
                )
                r2 = c2.getresponse()
                body2 = json.loads(r2.read().decode("utf-8"))
                c2.close()
                self.assertEqual(r2.status, 200)
                self.assertEqual(body2["status"], "compared")
                self.assertEqual(body2["readiness_direction"], "improved")

                c3 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c3.request(
                    "GET",
                    "/api/social/preflight-diff?draft_a=SOC-HTTP-A&draft_b=SOC-HTTP-B",
                    headers={"X-Cavalier-Bridge-Token": "bridge-test-token-r20-diff-0001"},
                )
                r3 = c3.getresponse()
                body3 = json.loads(r3.read().decode("utf-8"))
                c3.close()
                self.assertEqual(r3.status, 200)
                self.assertEqual(body3["mode"], "pair")
                self.assertEqual(before_all, _snapshot_all_sqlite_tables(self.db))
        finally:
            srv.shutdown()
            srv.server_close()
            if prev_workers is None:
                os.environ.pop("CAVALIER_DISABLE_BACKGROUND_WORKERS", None)
            else:
                os.environ["CAVALIER_DISABLE_BACKGROUND_WORKERS"] = prev_workers

    def test_07_latency_benchmark_50_calls(self) -> None:
        self._insert_draft(
            item_id="SOC-LAT",
            proofed_reply="Draft \u2014 hit 91% faster.",
            final_text="Draft hit 42 tok/s cleanly.",
        )
        t0 = time.monotonic()
        for _ in range(50):
            code, res = self.differ.diff(draft_id="SOC-LAT")
            self.assertEqual(code, 200)
            self.assertEqual(res["status"], "compared")
        avg_ms = ((time.monotonic() - t0) * 1000.0) / 50.0
        self.assertLess(avg_ms, 15.0)


if __name__ == "__main__":
    unittest.main()
