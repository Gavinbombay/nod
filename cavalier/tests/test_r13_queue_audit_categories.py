"""Round 13 unit tests: R13-B safe privacy_leak_gate category allowlist with zero substring echo."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from cavalier.console.db import CavalierDB
from cavalier.console.queue_audit import (
    PRIVACY_LEAK_CATEGORIES,
    SocialQueueAuditor,
    classify_privacy_leak_categories,
)


class TestR13BQueueAuditPrivacyCategories(unittest.TestCase):
    def _seed_draft(self, db: CavalierDB, text: str, status: str = "SAVED") -> str:
        res = db.ingest_social_items([{
            "platform": "x",
            "kind": "studio",
            "format_kind": "post",
            "status": status,
            "user_reply": text,
        }], allow_privileged=True)
        return res["ids"][0]

    def test_all_allowlisted_categories_and_zero_raw_substring_echo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "cav.db"
            db = CavalierDB(db_path)
            media = root / "media"
            media.mkdir()

            tok_sample = "".join(["sk", "-", "ZeroEchoTestValue999888777"])
            lan_ip = ".".join(["10", "99", "88", "77"])
            local_path = "/etc/shadow_demo/config.json"
            mac_addr = "AA:BB:CC:11:22:33"
            email_addr = "private.builder@internal-box.test"
            internal_bin = "uai" + "-diffuser"
            banned_term = "UltraPrivateCodenameXYZ"

            persona = {
                "handle": "@example_builder",
                "banned_terms": [banned_term],
                "receipts": [],
            }

            id_ip = self._seed_draft(db, f"Checking node at {lan_ip} right now.")
            id_path = self._seed_draft(db, f"Config loaded from {local_path} cleanly.")
            id_tok = self._seed_draft(db, f"Using key {tok_sample} for local run.")
            id_mac = self._seed_draft(db, f"Wake packet sent to {mac_addr} on LAN.")
            id_email = self._seed_draft(db, f"Reach me at {email_addr} for logs.")
            id_bin = self._seed_draft(db, f"Restarted {internal_bin} daemon.")
            id_ban = self._seed_draft(db, f"Shipping {banned_term} this week.")
            id_multi = self._seed_draft(db, f"Node {lan_ip} loaded {local_path} with {banned_term}.")

            # Snapshot SQLite before audit to verify 0 DB writes
            conn = sqlite3.connect(str(db_path))
            before_counts = (
                conn.execute("SELECT COUNT(*) FROM social_items").fetchone()[0],
                conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0],
            )
            conn.close()

            auditor = SocialQueueAuditor(db, media_dir=media, persona=persona)
            st, res = auditor.audit_queue(bucket="all", limit=40)

            conn = sqlite3.connect(str(db_path))
            after_counts = (
                conn.execute("SELECT COUNT(*) FROM social_items").fetchone()[0],
                conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0],
            )
            conn.close()
            self.assertEqual(before_counts, after_counts)
            self.assertEqual(st, 200)
            self.assertTrue(res["zero_writes"])

            by_id = {d["id"]: d for d in res["drafts"]}

            def _priv_cats(did: str) -> list[str]:
                pfs = [f for f in by_id[did]["findings"] if f["gate"] == "privacy_leak_gate"]
                self.assertEqual(len(pfs), 1, f"Expected 1 privacy_leak_gate finding on {did}")
                cats = pfs[0]["categories"]
                for c in cats:
                    self.assertIn(c, PRIVACY_LEAK_CATEGORIES)
                return cats

            self.assertEqual(_priv_cats(id_ip), ["private_ip"])
            self.assertEqual(_priv_cats(id_path), ["local_path"])
            self.assertEqual(_priv_cats(id_tok), ["secret_token_shape"])
            self.assertEqual(_priv_cats(id_mac), ["mac_address"])
            self.assertEqual(_priv_cats(id_email), ["email_addr"])
            self.assertEqual(_priv_cats(id_bin), ["internal_binary_name"])
            self.assertEqual(_priv_cats(id_ban), ["persona_banned_term"])
            self.assertEqual(_priv_cats(id_multi), ["local_path", "persona_banned_term", "private_ip"])

            pc = res["summary"]["privacy_categories"]
            self.assertEqual(pc["private_ip"], 2)
            self.assertEqual(pc["local_path"], 2)
            self.assertEqual(pc["persona_banned_term"], 2)
            self.assertEqual(pc["secret_token_shape"], 1)
            self.assertEqual(pc["mac_address"], 1)
            self.assertEqual(pc["email_addr"], 1)
            self.assertEqual(pc["internal_binary_name"], 1)

            # HARD ZERO-LEAK PROOF: none of the matched sensitive values may appear ANYWHERE in JSON!
            dumped = json.dumps(res)
            for forbidden in (tok_sample, lan_ip, local_path, mac_addr, email_addr, internal_bin, banned_term, "banned_term:"):
                self.assertNotIn(forbidden, dumped)

    def test_unknown_fallback_and_detail_never_echoed(self) -> None:
        cats = classify_privacy_leak_categories("clean text", "Blocked leak signal(s): novel_custom_signal:SECRET_ABC.", {})
        self.assertEqual(cats, ["unknown"])
        cats_banned = classify_privacy_leak_categories("clean text", "Blocked leak signal(s): banned_term:MyPrivateName.", {})
        self.assertEqual(cats_banned, ["persona_banned_term"])


if __name__ == "__main__":
    unittest.main()
