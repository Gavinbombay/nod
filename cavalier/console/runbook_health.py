"""Read-only Automation Runbook Health & Fanout Diagnostics (zero writes, privacy-strict).

Security, privacy & correctness invariants:
- Strictly read-only: performs SELECT-only reads on system_state, automation_runbooks,
  and automation_pulses. Zero DB writes across all 18+ SQLite tables (including audit_log),
  zero mutating Nod/cron calls, zero outbound network calls.
- Privacy-strict pulse query: selects ONLY (id, runbook_id, outcome, created_at) with a
  hard SQL LIMIT. NEVER selects or echoes dedupe_key, source_url, reason, or meta_json.
- Clusters pulses within <= 2s per runbook to distinguish legitimate multi-item fanout
  (fanout_items: N, duplicate_executions: 0) from true duplicate scheduler executions
  (distinct bursts > 2s apart colliding inside one cadence/cron slot).
- Excludes ShakerScheduler.is_awake(slot_utc) quiet windows, disabled runbooks, and HALT
  from awake stall accrual; flags external_driver_stalled when awake_age_secs > 2 * cadence.
"""

from __future__ import annotations

import json
import statistics
import time
from datetime import datetime, time as dt_time, timedelta, timezone
from typing import Any

from ..core.shaker import ShakerScheduler
from .db import CavalierDB
from .schedule_preview import (
    MAX_PREVIEW_HOURS,
    MIN_PREVIEW_HOURS,
    _RUNBOOK_ID_RE,
    _parse_iso_utc,
    _scrub_label,
    _validate_runbook_schedule,
    _validate_tz,
)

FANOUT_CLUSTER_SECS = 2
MAX_PULSES_LIMIT = 1024
STALL_MULTIPLIER = 2


def cluster_pulse_bursts(
    pulses: list[dict[str, Any]],
    *,
    cluster_secs: int = FANOUT_CLUSTER_SECS,
) -> list[dict[str, Any]]:
    """Group pulses within <= cluster_secs of burst anchor into one execution burst."""
    if not pulses:
        return []
    ordered = sorted(pulses, key=lambda p: (int(p["epoch"]), str(p["id"])))
    clusters: list[dict[str, Any]] = []
    for p in ordered:
        ep = int(p["epoch"])
        if not clusters or (ep - clusters[-1]["anchor_epoch"]) > cluster_secs:
            clusters.append({
                "anchor_epoch": ep,
                "last_epoch": ep,
                "anchor_utc_iso": p["utc_iso"],
                "item_count": 1,
                "last_outcome": p["outcome"],
            })
        else:
            cur = clusters[-1]
            cur["last_epoch"] = ep
            cur["item_count"] += 1
            cur["last_outcome"] = p["outcome"]
    return clusters


def awake_seconds_between(
    start_utc: datetime,
    end_utc: datetime,
    scheduler: ShakerScheduler,
) -> int:
    """Compute exact awake seconds in [start_utc, end_utc] via UTC interval overlap.

    Excludes ShakerScheduler sleeping/quiet hours cleanly across DST transitions in O(days).
    """
    start_ep = int(start_utc.timestamp())
    end_ep = int(end_utc.timestamp())
    if end_ep <= start_ep:
        return 0

    start_date = scheduler.local_now(start_utc).date() - timedelta(days=1)
    end_date = scheduler.local_now(end_utc).date() + timedelta(days=1)
    total_awake = 0
    cur_date = start_date
    while cur_date <= end_date:
        day_dt = datetime.combine(cur_date, dt_time(12, 0), tzinfo=scheduler.tz)
        wake_local, sleep_local = scheduler.daily_window(day_dt)
        w_start = int(wake_local.astimezone(timezone.utc).timestamp())
        w_end = int(sleep_local.astimezone(timezone.utc).timestamp())
        lo = max(start_ep, w_start)
        hi = min(end_ep, w_end)
        if hi > lo:
            total_awake += (hi - lo)
        cur_date += timedelta(days=1)
    return total_awake


class RunbookHealthEvaluator:
    """Deterministic, zero-write runbook health, fanout, and stall evaluator."""

    def __init__(self, db: CavalierDB) -> None:
        self.db = db

    def _fetch_runbooks_raw(self, runbook_id: str | None = None) -> list[dict[str, Any]]:
        """Read automation_runbooks via SELECT without masking cadence_mins=0 or bad JSON."""
        with self.db._lock:
            conn = self.db._connect()
            try:
                if runbook_id is not None:
                    rows = conn.execute(
                        "SELECT id, name, surface, enabled, cadence_mins, config_json "
                        "FROM automation_runbooks WHERE id = ?",
                        (runbook_id,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT id, name, surface, enabled, cadence_mins, config_json "
                        "FROM automation_runbooks ORDER BY id ASC"
                    ).fetchall()
            finally:
                conn.close()

        out: list[dict[str, Any]] = []
        for r in rows:
            raw_cfg = str(r["config_json"] or "").strip()
            cfg: dict[str, Any] = {}
            cfg_invalid = False
            if raw_cfg:
                try:
                    parsed = json.loads(raw_cfg)
                    if isinstance(parsed, dict):
                        cfg = parsed
                    else:
                        cfg_invalid = True
                except Exception:
                    cfg_invalid = True
            out.append({
                "id": str(r["id"]),
                "name": _scrub_label(r["name"], max_len=120, fallback=str(r["id"])),
                "surface": _scrub_label(r["surface"], max_len=32, fallback="github"),
                "enabled": bool(r["enabled"]),
                "cadence_mins": r["cadence_mins"],
                "config": cfg,
                "config_invalid": cfg_invalid,
            })
        return out

    def _fetch_pulses_safe(
        self,
        *,
        runbook_id: str | None,
        start_epoch: int,
        end_epoch: int,
    ) -> dict[str, list[dict[str, Any]]]:
        """Select ONLY (id, runbook_id, outcome, created_at) with hard LIMIT.

        NEVER selects dedupe_key, source_url, reason, or meta_json.
        """
        with self.db._lock:
            conn = self.db._connect()
            try:
                if runbook_id is not None:
                    rows = conn.execute(
                        "SELECT id, runbook_id, outcome, created_at "
                        "FROM automation_pulses WHERE runbook_id = ? "
                        "ORDER BY created_at DESC LIMIT ?",
                        (runbook_id, MAX_PULSES_LIMIT),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT id, runbook_id, outcome, created_at "
                        "FROM automation_pulses ORDER BY created_at DESC LIMIT ?",
                        (MAX_PULSES_LIMIT,),
                    ).fetchall()
            finally:
                conn.close()

        grouped: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            dt = _parse_iso_utc(str(r["created_at"] or "").strip())
            if dt is None:
                continue
            ep = int(dt.timestamp())
            if ep < start_epoch or ep > end_epoch:
                continue
            rb_id = str(r["runbook_id"] or "")
            grouped.setdefault(rb_id, []).append({
                "id": str(r["id"] or ""),
                "outcome": _scrub_label(r["outcome"], max_len=32, fallback="unknown"),
                "utc_iso": dt.isoformat(),
                "epoch": ep,
            })
        for rb_list in grouped.values():
            rb_list.sort(key=lambda p: (p["epoch"], p["id"]))
        return grouped

    def evaluate(
        self,
        *,
        hours: Any = 24,
        runbook_id: str | None = None,
        at: str | None = None,
        tz: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        t0 = time.monotonic()

        try:
            clean_hours = int(hours)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "invalid_hours"}
        if clean_hours < MIN_PREVIEW_HOURS or clean_hours > MAX_PREVIEW_HOURS:
            return 400, {"ok": False, "error": "invalid_hours"}

        clean_rb_id: str | None = None
        if runbook_id is not None:
            if not isinstance(runbook_id, str) or any(ch in runbook_id for ch in ("\r", "\n", "\x00")):
                return 400, {"ok": False, "error": "invalid_runbook_id"}
            clean_rb_id = runbook_id.strip()
            if not clean_rb_id or ".." in clean_rb_id or not _RUNBOOK_ID_RE.match(clean_rb_id):
                return 400, {"ok": False, "error": "invalid_runbook_id"}

        anchor_utc = _parse_iso_utc(at)
        if anchor_utc is None:
            return 400, {"ok": False, "error": "invalid_at"}
        window_start_utc = anchor_utc - timedelta(hours=clean_hours)

        tz_name, tz_obj = _validate_tz(tz)
        tz_valid = tz_obj is not None

        # Read-only DB queries ONLY
        halted, halt_reason, _ = self.db.is_halted()
        runbooks = self._fetch_runbooks_raw(clean_rb_id)
        if clean_rb_id is not None and not runbooks:
            return 404, {
                "ok": False,
                "error": "runbook_not_found",
                "read_only": True,
                "zero_writes": True,
            }

        start_epoch = int(window_start_utc.timestamp())
        end_epoch = int(anchor_utc.timestamp())
        pulses_by_rb = self._fetch_pulses_safe(
            runbook_id=clean_rb_id,
            start_epoch=start_epoch,
            end_epoch=end_epoch,
        )

        scheduler = ShakerScheduler(tz_name) if tz_valid else None
        reports: list[dict[str, Any]] = []

        n_healthy = 0
        n_stalled = 0
        n_degraded = 0
        n_disabled = 0
        n_halted = 0
        n_no_history = 0
        n_unknown = 0
        total_fanout_items = 0
        total_execution_bursts = 0
        total_duplicate_execs = 0

        for rb in runbooks:
            rb_id = rb["id"]
            rb_name = rb["name"]
            surface = rb["surface"]
            enabled = rb["enabled"]
            cfg = rb.get("config") if isinstance(rb.get("config"), dict) else {}
            ignore_quiet = bool(cfg.get("ignore_quiet_window") is True)
            valid_sched, sched_reason, cadence, parsed_cron = _validate_runbook_schedule(rb)
            rb_pulses = pulses_by_rb.get(rb_id, [])
            clusters = cluster_pulse_bursts(rb_pulses)
            fanout_items = sum(c["item_count"] for c in clusters)
            exec_bursts = len(clusters)
            max_fanout = max((c["item_count"] for c in clusters), default=0)
            last_cluster = clusters[-1] if clusters else None
            last_outcome = last_cluster["last_outcome"] if last_cluster else None
            last_pulse_age_secs = (
                max(0, end_epoch - int(last_cluster["anchor_epoch"]))
                if last_cluster
                else None
            )

            total_fanout_items += fanout_items
            total_execution_bursts += exec_bursts

            if not tz_valid or not valid_sched:
                n_unknown += 1
                reports.append({
                    "id": rb_id,
                    "name": rb_name,
                    "surface": surface,
                    "enabled": enabled,
                    "cadence_mins": cadence if valid_sched else None,
                    "status": "unknown",
                    "reason": "invalid_timezone" if not tz_valid else sched_reason,
                    "external_driver_stalled": False,
                    "execution_bursts": exec_bursts,
                    "fanout_items": fanout_items,
                    "max_fanout_per_burst": max_fanout,
                    "duplicate_executions": 0,
                    "last_outcome": last_outcome,
                    "last_pulse_utc": last_cluster["anchor_utc_iso"] if last_cluster else None,
                    "last_pulse_age_secs": last_pulse_age_secs,
                    "awake_age_secs": None,
                    "stall_threshold_secs": None,
                    "median_gap_secs": None,
                    "max_gap_secs": None,
                })
                continue

            if not enabled:
                n_disabled += 1
                reports.append({
                    "id": rb_id,
                    "name": rb_name,
                    "surface": surface,
                    "enabled": False,
                    "cadence_mins": cadence,
                    "status": "disabled",
                    "reason": "runbook_disabled",
                    "external_driver_stalled": False,
                    "execution_bursts": exec_bursts,
                    "fanout_items": fanout_items,
                    "max_fanout_per_burst": max_fanout,
                    "duplicate_executions": 0,
                    "last_outcome": last_outcome,
                    "last_pulse_utc": last_cluster["anchor_utc_iso"] if last_cluster else None,
                    "last_pulse_age_secs": last_pulse_age_secs,
                    "awake_age_secs": 0,
                    "stall_threshold_secs": (cadence * 60 * STALL_MULTIPLIER) if cadence else None,
                    "median_gap_secs": None,
                    "max_gap_secs": None,
                })
                continue

            assert scheduler is not None
            eff_cadence_mins = cadence if cadence is not None else 60
            cadence_secs = eff_cadence_mins * 60
            stall_threshold_secs = cadence_secs * STALL_MULTIPLIER
            dup_floor_secs = max(60, cadence_secs - min(300, max(60, cadence_secs // 6)))

            if not clusters:
                if halted:
                    n_halted += 1
                    st_lbl, rsn = "halted", "halt_active"
                else:
                    n_no_history += 1
                    st_lbl, rsn = "no_history", "no_recorded_pulses"
                reports.append({
                    "id": rb_id,
                    "name": rb_name,
                    "surface": surface,
                    "enabled": True,
                    "cadence_mins": cadence,
                    "schedule_kind": "cron" if parsed_cron is not None else "cadence",
                    "status": st_lbl,
                    "reason": rsn,
                    "external_driver_stalled": False,
                    "execution_bursts": 0,
                    "fanout_items": 0,
                    "max_fanout_per_burst": 0,
                    "duplicate_executions": 0,
                    "last_outcome": None,
                    "last_pulse_utc": None,
                    "last_pulse_age_secs": None,
                    "awake_age_secs": None,
                    "stall_threshold_secs": stall_threshold_secs,
                    "median_gap_secs": None,
                    "max_gap_secs": None,
                })
                continue

            # Compute inter-burst gaps (raw UTC and awake-only) and true duplicate executions
            raw_gaps: list[int] = []
            awake_gaps: list[int] = []
            dup_execs = 0
            for idx in range(1, len(clusters)):
                prev_ep = int(clusters[idx - 1]["anchor_epoch"])
                cur_ep = int(clusters[idx]["anchor_epoch"])
                gap = cur_ep - prev_ep
                raw_gaps.append(gap)
                if gap < dup_floor_secs:
                    dup_execs += 1
                prev_dt = datetime.fromtimestamp(prev_ep, tz=timezone.utc)
                cur_dt = datetime.fromtimestamp(cur_ep, tz=timezone.utc)
                aw_gap = gap if ignore_quiet else awake_seconds_between(prev_dt, cur_dt, scheduler)
                awake_gaps.append(aw_gap)

            total_duplicate_execs += dup_execs

            last_dt = datetime.fromtimestamp(int(last_cluster["anchor_epoch"]), tz=timezone.utc)
            awake_age_secs = (
                last_pulse_age_secs
                if ignore_quiet
                else awake_seconds_between(last_dt, anchor_utc, scheduler)
            )
            assert awake_age_secs is not None
            stalled = (not halted) and (awake_age_secs > stall_threshold_secs)

            med_gap = round(float(statistics.median(raw_gaps)), 1) if raw_gaps else None
            max_gap = int(max(raw_gaps)) if raw_gaps else None
            med_aw_gap = round(float(statistics.median(awake_gaps)), 1) if awake_gaps else None
            max_aw_gap = int(max(awake_gaps)) if awake_gaps else None

            if halted:
                n_halted += 1
                st_lbl, rsn = "halted", "halt_active"
            elif stalled:
                n_stalled += 1
                st_lbl, rsn = "stalled", "external_driver_stalled"
            elif dup_execs > 0:
                n_degraded += 1
                st_lbl, rsn = "degraded", "duplicate_executions_detected"
            else:
                n_healthy += 1
                st_lbl, rsn = "healthy", "ok"

            reports.append({
                "id": rb_id,
                "name": rb_name,
                "surface": surface,
                "enabled": True,
                "cadence_mins": cadence,
                "schedule_kind": "cron" if parsed_cron is not None else "cadence",
                "status": st_lbl,
                "reason": rsn,
                "external_driver_stalled": stalled,
                "execution_bursts": exec_bursts,
                "fanout_items": fanout_items,
                "max_fanout_per_burst": max_fanout,
                "duplicate_executions": dup_execs,
                "last_outcome": last_outcome,
                "last_pulse_utc": last_cluster["anchor_utc_iso"],
                "last_pulse_age_secs": last_pulse_age_secs,
                "awake_age_secs": awake_age_secs,
                "stall_threshold_secs": stall_threshold_secs,
                "median_gap_secs": med_gap,
                "max_gap_secs": max_gap,
                "median_awake_gap_secs": med_aw_gap,
                "max_awake_gap_secs": max_aw_gap,
            })

        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 3)
        if not tz_valid:
            overall_status = "unknown"
        elif halted:
            overall_status = "halted"
        elif n_stalled > 0:
            overall_status = "stalled"
        elif n_degraded > 0:
            overall_status = "degraded"
        else:
            overall_status = "healthy"

        payload: dict[str, Any] = {
            "ok": True,
            "read_only": True,
            "zero_writes": True,
            "window_start_utc": window_start_utc.isoformat(),
            "window_end_utc": anchor_utc.isoformat(),
            "hours": clean_hours,
            "tz_name": tz_name,
            "tz_valid": tz_valid,
            "fanout_cluster_secs": FANOUT_CLUSTER_SECS,
            "status": overall_status,
            "reason": "ok" if tz_valid else "invalid_timezone",
            "halt_active": halted,
            "halt_reason": _scrub_label(halt_reason, max_len=120, fallback="") if halted else "",
            "summary": {
                "runbooks_total": len(reports),
                "healthy": n_healthy,
                "stalled": n_stalled,
                "degraded": n_degraded,
                "disabled": n_disabled,
                "halted": n_halted,
                "no_history": n_no_history,
                "unknown": n_unknown,
                "execution_bursts": total_execution_bursts,
                "fanout_items": total_fanout_items,
                "duplicate_executions": total_duplicate_execs,
            },
            "runbooks": reports,
            "elapsed_ms": elapsed_ms,
        }
        if clean_rb_id is not None and reports:
            payload["runbook_id"] = clean_rb_id
            payload["runbook"] = reports[0]
        return 200, payload
