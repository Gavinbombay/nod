"""Round 6 unit tests: R6-B Morning Brief ops section and R6-A Fleet Receipt artifact preview."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from cavalier.console import morning_brief, power_hub, server as mfd_server
from cavalier.console.db import CavalierDB


class _StubPowerHub:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def get_power_status(self) -> dict:
        return dict(self._payload)


class TestR6BMorningBriefOps(unittest.TestCase):
    def test_ops_section_stale_dossiers_quiet_skips_sleeping_and_thermal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = CavalierDB(root / "cav.db")
            now = datetime(2026, 12, 25, 18, 0, 0, tzinfo=timezone.utc)
            old_ts = (now - timedelta(hours=36)).strftime("%Y-%m-%dT%H:%M:%SZ")
            older_ts = (now - timedelta(hours=50)).strftime("%Y-%m-%dT%H:%M:%SZ")
            fresh_ts = (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")

            c_open_stale = db.create_case({
                "draft_text": "Open stale Bearer SecretBrief999 on 10.99.99.20 \u2014 /etc/secret/k",
                "target_kind": "github_pr",
                "target_url": "https://github.com/acme-owner/demo/pull/10",
                "verdict": "REPLY_WITH_RECEIPTS",
                "status": "OPEN",
            })
            c_staged_stale = db.create_case({
                "draft_text": "Staged approval waiting on digest",
                "target_kind": "github_issue",
                "target_url": "https://github.com/acme-owner/demo/issues/11",
                "verdict": "REPLY_WITH_RECEIPTS",
                "status": "STAGED",
            })
            c_open_fresh = db.create_case({
                "draft_text": "Fresh open dossier",
                "target_kind": "prompt",
                "status": "OPEN",
            })

            # Backdate updated_at directly in SQLite to simulate 36h/50h stale dossiers & pulses
            conn = sqlite3.connect(str(root / "cav.db"))
            conn.execute("UPDATE investigation_cases SET updated_at = ? WHERE id = ?", (old_ts, c_open_stale["id"]))
            conn.execute("UPDATE investigation_cases SET updated_at = ? WHERE id = ?", (older_ts, c_staged_stale["id"]))
            conn.execute("UPDATE investigation_cases SET updated_at = ? WHERE id = ?", (fresh_ts, c_open_fresh["id"]))
            conn.commit()

            p1, _ = db.record_pulse("gh-first-responder", "k-1", "NO_REPLY", "Already answered")
            p2, _ = db.record_pulse("gh-first-responder", "k-2", "NO_REPLY", "Closed issue")
            p3, _ = db.record_pulse("gh-first-responder", "k-3", "NO_REPLY", "Old skip")
            p4, _ = db.record_pulse("gh-first-responder", "k-4", "SURFACED", "Staged reply")
            conn.execute("UPDATE automation_pulses SET created_at = ? WHERE id = ?", (fresh_ts, p1["id"]))
            conn.execute("UPDATE automation_pulses SET created_at = ? WHERE id = ?", (fresh_ts, p2["id"]))
            conn.execute("UPDATE automation_pulses SET created_at = ? WHERE id = ?", (older_ts, p3["id"]))
            conn.execute("UPDATE automation_pulses SET created_at = ? WHERE id = ?", (fresh_ts, p4["id"]))
            conn.commit()
            conn.close()

            stub_power = _StubPowerHub({
                "ok": True,
                "online": True,
                "nodes": [
                    {"id": "echo", "state": "sleeping", "role": "gpu", "can_wake": True},
                    {"id": "warp", "state": "awake", "role": "gpu", "can_wake": False},
                ],
                "thermal_guard": {"status": "warn", "max_temp_c": 84.5, "warn_c": 80, "hot_c": 92},
            })

            brief = morning_brief.build_brief(db, slow_jobs={}, power_hub=stub_power, now_utc=now)
            self.assertTrue(brief["ok"])
            self.assertEqual(brief["llm_calls"], 0)
            ops = brief["ops"]
            self.assertEqual(ops["open_dossiers_count"], 2)
            self.assertEqual(ops["staged_approvals_count"], 1)
            self.assertEqual(ops["quiet_no_reply_skips"], 2)
            self.assertEqual(len(ops["stale_dossiers"]), 2)
            self.assertEqual(ops["stale_dossiers"][0]["case_id"], c_staged_stale["id"])
            self.assertEqual(ops["stale_dossiers"][0]["age_hours"], 50.0)
            self.assertEqual(ops["stale_dossiers"][1]["case_id"], c_open_stale["id"])
            self.assertEqual(ops["stale_dossiers"][1]["age_hours"], 36.0)
            self.assertEqual(len(ops["sleeping_nodes"]), 1)
            self.assertEqual(ops["sleeping_nodes"][0]["id"], "echo")
            self.assertEqual(ops["thermal_guard"], {"status": "warn", "max_temp_c": 84.5, "warn_c": 80, "hot_c": 92})
            self.assertTrue(any(l["target_tab"] == "automations" for l in ops["action_links"]))
            self.assertTrue(any(l["target_tab"] == "fleet" for l in ops["action_links"]))

            # Card remains 100% validate_hud_directive-compatible and includes ops actions
            clean_card = mfd_server.validate_hud_directive(brief["card"], root)
            badges = [it["badge"] for it in clean_card["items"]]
            self.assertIn("Approve", badges)
            self.assertIn("Stale", badges)

            blob = json.dumps(brief)
            for forbidden in ("SecretBrief999", "10.99.99.20", "/etc/secret/k", "\u2014", "\u2013"):
                self.assertNotIn(forbidden, blob)


class TestR6AReceiptArtifactPreview(unittest.TestCase):
    def test_db_additive_artifact_columns_reject_traversal_and_unsafe_exts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = CavalierDB(Path(td) / "cav.db")
            good_sha = "a" * 64
            r_good = db.create_fleet_receipt({
                "status": "accepted",
                "http_status": 200,
                "capability": "tool.image.render/v1",
                "artifact_name": "render_01.png",
                "artifact_sha256": good_sha,
                "artifact_mime": "image/png",
            })
            self.assertEqual(r_good["artifact_name"], "render_01.png")
            self.assertEqual(r_good["artifact_sha256"], good_sha)
            self.assertEqual(r_good["artifact_mime"], "image/png")
            self.assertEqual(r_good["artifact_url"], f"/api/fleet/receipts/{r_good['receipt_id']}/artifact")

            r_bad = db.create_fleet_receipt({
                "status": "accepted",
                "http_status": 200,
                "artifact_name": "../escape.png",
                "artifact_sha256": "not-a-sha",
                "artifact_mime": "text/html",
            })
            self.assertEqual(r_bad["artifact_name"], "")
            self.assertEqual(r_bad["artifact_sha256"], "")
            self.assertEqual(r_bad["artifact_mime"], "")
            self.assertEqual(r_bad["artifact_url"], "")

            r_svg = db.create_fleet_receipt({"status": "accepted", "artifact_name": "vector.svg"})
            self.assertEqual(r_svg["artifact_name"], "")

    def test_artifact_endpoint_png_mp4_range_digest_magic_symlink_and_size(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ui = root / "ui"
            ui.mkdir()
            media_dir = root / "media"
            media_dir.mkdir()

            png_bytes = b"\x89PNG\r\n\x1a\n" + (b"\x00" * 64)
            png_sha = hashlib.sha256(png_bytes).hexdigest()
            (media_dir / "shot.png").write_bytes(png_bytes)

            mp4_bytes = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + (b"\x11" * 128)
            mp4_sha = hashlib.sha256(mp4_bytes).hexdigest()
            (media_dir / "clip.mp4").write_bytes(mp4_bytes)

            (media_dir / "tampered.png").write_bytes(png_bytes + b"tamper")
            (media_dir / "fake.png").write_bytes(b"<html><script>alert(1)</script></html>")

            outside = root / "outside.png"
            outside.write_bytes(png_bytes)
            (media_dir / "link.png").symlink_to(outside)

            # Sparse >10 MiB PNG file for 413 test
            big_png = media_dir / "huge.png"
            with open(big_png, "wb") as fh:
                fh.write(b"\x89PNG\r\n\x1a\n")
                fh.truncate(10 * 1024 * 1024 + 128)

            env = {
                "CAVALIER_MFD_PIN": "246810",
                "CAVALIER_DISABLE_BACKGROUND_WORKERS": "1",
                "CAVALIER_MEDIA_DIR": str(media_dir),
            }
            with mock.patch.dict(os.environ, env, clear=False), \
                    mock.patch.object(mfd_server, "read_x_bridge_token", return_value="bridge-r6-secret"):
                app = mfd_server.CavalierApp(root / "mfd.db", root / "pin.json", root / "pin.txt", ui)
                app.media_dir = media_dir
                app.brief_slow_jobs = {}

                r_png = app.db.create_fleet_receipt({
                    "status": "accepted", "http_status": 200,
                    "artifact_name": "shot.png", "artifact_sha256": png_sha, "artifact_mime": "image/png",
                })
                r_mp4 = app.db.create_fleet_receipt({
                    "status": "accepted", "http_status": 200,
                    "artifact_name": "clip.mp4", "artifact_sha256": mp4_sha, "artifact_mime": "video/mp4",
                })
                r_tamper = app.db.create_fleet_receipt({
                    "status": "accepted", "http_status": 200,
                    "artifact_name": "tampered.png", "artifact_sha256": png_sha, "artifact_mime": "image/png",
                })
                r_fake = app.db.create_fleet_receipt({
                    "status": "accepted", "http_status": 200,
                    "artifact_name": "fake.png",
                })
                r_link = app.db.create_fleet_receipt({
                    "status": "accepted", "http_status": 200,
                    "artifact_name": "link.png",
                })
                r_huge = app.db.create_fleet_receipt({
                    "status": "accepted", "http_status": 200,
                    "artifact_name": "huge.png",
                })
                r_empty = app.db.create_fleet_receipt({"status": "accepted", "http_status": 200})

                srv = mfd_server.ThreadingHTTPServer(("127.0.0.1", 0), mfd_server.make_handler(app))
                port = srv.server_address[1]
                th = threading.Thread(target=srv.serve_forever, daemon=True)
                th.start()
                try:
                    def raw_req(method: str, path: str, body: dict | None = None, headers: dict | None = None):
                        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                        hdrs = dict(headers or {})
                        raw = json.dumps(body).encode("utf-8") if body is not None else None
                        if raw is not None:
                            hdrs["Content-Type"] = "application/json"
                        conn.request(method, path, body=raw, headers=hdrs)
                        resp = conn.getresponse()
                        data = resp.read()
                        resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
                        conn.close()
                        return resp.status, data, resp_hdrs

                    # 1. Unauthenticated -> 401
                    st, _, _ = raw_req("GET", f"/api/fleet/receipts/{r_png['receipt_id']}/artifact")
                    self.assertEqual(st, 401)

                    # 2. Bridge token -> 200 PNG with strict headers (ignores hostile query params)
                    br_hdr = {"X-Cavalier-Bridge-Token": "bridge-r6-secret"}
                    st, body, hdrs = raw_req(
                        "GET",
                        f"/api/fleet/receipts/{r_png['receipt_id']}/artifact?path=/etc/passwd&url=http://127.0.0.1",
                        headers=br_hdr,
                    )
                    self.assertEqual(st, 200)
                    self.assertEqual(body, png_bytes)
                    self.assertEqual(hdrs.get("content-type"), "image/png")
                    self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
                    self.assertEqual(hdrs.get("content-security-policy"), "default-src 'none'; sandbox")
                    self.assertEqual(hdrs.get("x-artifact-sha256"), png_sha)

                    # 3. Unlock Operator PIN -> MP4 Range 206
                    st, _, auth_hdrs = raw_req("POST", "/api/auth/unlock", {"pin": "246810"})
                    self.assertEqual(st, 200)
                    pin_hdr = {"Cookie": auth_hdrs["set-cookie"].split(";", 1)[0]}

                    st, chunk, hdrs = raw_req(
                        "GET",
                        f"/api/fleet/receipts/{r_mp4['receipt_id']}/artifact",
                        headers={**pin_hdr, "Range": "bytes=0-15"},
                    )
                    self.assertEqual(st, 206)
                    self.assertEqual(chunk, mp4_bytes[:16])
                    self.assertEqual(hdrs.get("content-type"), "video/mp4")
                    self.assertEqual(hdrs.get("content-range"), f"bytes 0-15/{len(mp4_bytes)}")
                    self.assertEqual(hdrs.get("content-security-policy"), "default-src 'none'; sandbox")
                    self.assertEqual(hdrs.get("x-artifact-sha256"), mp4_sha)

                    # 4. Tampered SHA-256 -> 409
                    st, err_b, _ = raw_req("GET", f"/api/fleet/receipts/{r_tamper['receipt_id']}/artifact", headers=pin_hdr)
                    self.assertEqual(st, 409)
                    self.assertEqual(json.loads(err_b)["error"], "artifact_digest_mismatch")

                    # 5. HTML disguised as .png -> 415
                    st, err_b, _ = raw_req("GET", f"/api/fleet/receipts/{r_fake['receipt_id']}/artifact", headers=pin_hdr)
                    self.assertEqual(st, 415)
                    self.assertEqual(json.loads(err_b)["error"], "unsupported_media_type")

                    # 6. Symlink escape -> 404
                    st, _, _ = raw_req("GET", f"/api/fleet/receipts/{r_link['receipt_id']}/artifact", headers=pin_hdr)
                    self.assertEqual(st, 404)

                    # 7. Oversized PNG (>10 MiB) -> 413
                    st, err_b, _ = raw_req("GET", f"/api/fleet/receipts/{r_huge['receipt_id']}/artifact", headers=pin_hdr)
                    self.assertEqual(st, 413)
                    self.assertEqual(json.loads(err_b)["error"], "artifact_too_large")

                    # 8. Receipt with no artifact -> 404
                    st, _, _ = raw_req("GET", f"/api/fleet/receipts/{r_empty['receipt_id']}/artifact", headers=pin_hdr)
                    self.assertEqual(st, 404)

                    # 9. GET /api/brief/morning returns ops section
                    st, brief_b, _ = raw_req("GET", "/api/brief/morning", headers=pin_hdr)
                    self.assertEqual(st, 200)
                    brief_obj = json.loads(brief_b)
                    self.assertIn("ops", brief_obj)
                    self.assertIn("thermal_guard", brief_obj["ops"])
                finally:
                    srv.shutdown()
                    srv.server_close()


if __name__ == "__main__":
    unittest.main()
