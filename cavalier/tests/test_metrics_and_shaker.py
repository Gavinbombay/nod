"""Offline unit tests for Quiet Daily Metrics Logger and Shaker scheduler."""

from __future__ import annotations

import os
import random
import stat
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cavalier.core.metrics import MetricsLogger
from cavalier.core.shaker import (
    ANTI_PERIODIC_BAND_SECS,
    BurstGovernor,
    MCP_OVERRIDE_MAX_MINUTES,
    POST_DELTA_MAX_SECS,
    POST_DELTA_MIN_SECS,
    ShakerScheduler,
    next_post_delta_secs,
)


class TestQuietDailyMetricsLogger(unittest.TestCase):
    def _make_logger(self, td: str, fetchers=None) -> MetricsLogger:
        persona = {
            "metrics_milestones": {
                "x_followers": [100, 250, 500],
                "github_stars": [10, 50],
                "spike_pct": 25,
            }
        }
        return MetricsLogger(
            Path(td) / "metrics.db",
            persona=persona,
            markdown_log_path=Path(td) / "metrics.md",
            fetchers=fetchers or {},
        )

    def test_baseline_snapshot_is_quiet_and_records_unavailable_honestly(self) -> None:
        def failing_fetcher():
            raise RuntimeError("rate limited")

        with tempfile.TemporaryDirectory() as td:
            ml = self._make_logger(td, fetchers={
                "x": lambda: {"followers": 95, "posts": 12},
                "github": failing_fetcher,
                "hf": lambda: {"downloads": None},
            })
            snap = ml.take_snapshot(tz_label="UTC")
            self.assertTrue(snap["ok"])
            self.assertTrue(snap["quiet"])
            self.assertEqual(snap["milestone_alerts"], [])
            by_s = {s["surface"]: s for s in snap["snapshots"]}
            self.assertEqual(by_s["x"]["metrics"]["followers"], 95)
            self.assertEqual(by_s["github"]["metrics"]["status"], "unavailable")
            self.assertEqual(by_s["hf"]["metrics"]["downloads"], "unavailable")
            md = ml.export_markdown()
            self.assertIn("unavailable", md)

    def test_minor_change_stays_quiet_and_computes_delta(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ml = self._make_logger(td)
            ml.take_snapshot(surfaces=["x"], override_data={"x": {"followers": 90}})
            snap2 = ml.take_snapshot(surfaces=["x"], override_data={"x": {"followers": 94}})
            self.assertTrue(snap2["quiet"])
            self.assertEqual(snap2["snapshots"][0]["deltas"]["followers"], 4)

    def test_milestone_crossing_emits_alert(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ml = self._make_logger(td)
            ml.take_snapshot(surfaces=["x"], override_data={"x": {"followers": 98}})
            snap2 = ml.take_snapshot(surfaces=["x"], override_data={"x": {"followers": 102}})
            self.assertFalse(snap2["quiet"])
            kinds = [a["kind"] for a in snap2["milestone_alerts"]]
            self.assertIn("milestone", kinds)
            self.assertEqual(snap2["milestone_alerts"][0]["threshold"], 100)

    def test_spike_emits_alert(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ml = self._make_logger(td)
            ml.take_snapshot(surfaces=["github"], override_data={"github": {"stars": 20}})
            snap2 = ml.take_snapshot(surfaces=["github"], override_data={"github": {"stars": 30}})
            self.assertFalse(snap2["quiet"])
            self.assertTrue(any(a["kind"] == "spike" for a in snap2["milestone_alerts"]))

    def test_summary_and_markdown_export(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ml = self._make_logger(td)
            ml.take_snapshot(surfaces=["x"], override_data={"x": {"followers": 50}})
            summ = ml.summary(limit=10)
            self.assertTrue(summ["ok"])
            self.assertEqual(summ["count"], 1)
            self.assertEqual(summ["latest"]["x"]["metrics"]["followers"], 50)
            self.assertTrue((Path(td) / "metrics.md").is_file())


class TestShakerScheduler(unittest.TestCase):
    def test_delta_bounds_and_anti_periodic(self) -> None:
        rng = random.Random(12345)
        prev = None
        for _ in range(30):
            d = next_post_delta_secs(previous_delta=prev, rng=rng)
            self.assertGreaterEqual(d, POST_DELTA_MIN_SECS)
            self.assertLessEqual(d, POST_DELTA_MAX_SECS)
            if prev is not None:
                self.assertGreaterEqual(abs(d - prev), ANTI_PERIODIC_BAND_SECS - 45)
            prev = d

    def test_daily_window_jitter_is_deterministic_per_day(self) -> None:
        sched = ShakerScheduler("America/St_Johns")
        day = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
        w1 = sched.daily_window(sched.local_now(day))
        w2 = sched.daily_window(sched.local_now(day))
        self.assertEqual(w1, w2)
        w_next = sched.daily_window(sched.local_now(day + timedelta(days=1)))
        self.assertNotEqual(w1[0].minute, -1)
        self.assertIsNotNone(w_next)

    def test_schedule_batch_creates_increasing_timestamps(self) -> None:
        sched = ShakerScheduler("UTC")
        start = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
        plan = sched.schedule_batch(4, start_utc=start, rng=random.Random(7))
        self.assertEqual(len(plan), 4)
        for i in range(1, len(plan)):
            self.assertGreater(plan[i]["scheduled_at_utc"], plan[i - 1]["scheduled_at_utc"])

    def test_override_audit_log_is_0600_and_capped_at_120m_for_mcp(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            audit_fp = Path(td) / "audit.jsonl"
            gov = BurstGovernor(audit_log_path=audit_fp, halt_checker=lambda: False)
            ok, out = gov.apply_window_override(
                enabled=True,
                minutes=500,
                reason="operator requested late check",
                source="mcp_agent",
            )
            self.assertTrue(ok)
            self.assertTrue(out["active"])
            self.assertEqual(out["minutes"], MCP_OVERRIDE_MAX_MINUTES)
            mode = stat.S_IMODE(os.stat(audit_fp).st_mode)
            self.assertEqual(mode, 0o600)
            content = audit_fp.read_text(encoding="utf-8")
            self.assertIn("operator requested late check", content)

    def test_override_refused_when_halted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            audit_fp = Path(td) / "audit.jsonl"
            gov = BurstGovernor(audit_log_path=audit_fp, halt_checker=lambda: True)
            ok, out = gov.apply_window_override(enabled=True, minutes=30, reason="test", source="mcp_agent")
            self.assertFalse(ok)
            self.assertEqual(out["error"], "system_halted")
            self.assertFalse(audit_fp.exists())

    def test_override_refused_when_audit_write_fails(self) -> None:
        gov = BurstGovernor(audit_log_path=None, halt_checker=lambda: False)
        ok, out = gov.apply_window_override(enabled=True, minutes=30, reason="test", source="mcp_agent")
        self.assertFalse(ok)
        self.assertEqual(out["error"], "audit_write_failed")

    def test_burst_governor_respects_cooldown_and_caps(self) -> None:
        sched = ShakerScheduler("UTC")
        midday = datetime(2026, 6, 15, 13, 0, tzinfo=timezone.utc)
        gov = BurstGovernor(scheduler=sched, daily_fetch_cap=1)
        ok1, _ = gov.can_start_fetch(now_utc=midday)
        self.assertTrue(ok1)
        gov.mark_burst_end("fetch", now_utc=midday)
        ok2, why2 = gov.can_start_fetch(now_utc=midday + timedelta(seconds=10))
        self.assertFalse(ok2)
        self.assertIn("cap", why2.lower())

    def test_sleeping_hours_blocks_fetch_and_publish(self) -> None:
        sched = ShakerScheduler("UTC")
        night = datetime(2026, 6, 15, 3, 0, tzinfo=timezone.utc)
        gov = BurstGovernor(scheduler=sched)
        ok_f, why_f = gov.can_start_fetch(now_utc=night)
        ok_p, why_p = gov.can_start_publish(now_utc=night)
        self.assertFalse(ok_f)
        self.assertFalse(ok_p)
        self.assertIn("Sleeping hours", why_f)
        self.assertIn("Sleeping hours", why_p)
        ok_ov, _ = gov.can_start_publish(now_utc=night, override_window=True)
        self.assertTrue(ok_ov)


if __name__ == "__main__":
    unittest.main()
