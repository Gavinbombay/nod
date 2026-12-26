"""Read-only Automation Schedule Audit (UTC-epoch DST matching, zero writes, privacy-strict).

Security, privacy & correctness invariants:
- Strictly read-only: performs SELECT-only reads on system_state, automation_runbooks,
  and automation_pulses. Zero DB writes across all SQLite tables (including audit_log),
  zero mutating Nod/cron calls, zero outbound network calls.
- Privacy-strict pulse query: selects ONLY (id, runbook_id, outcome, created_at) with a
  hard SQL LIMIT. NEVER reads or echoes source_url, reason, or meta_json from
  automation_pulses.
- Matches expected runs against recorded pulses strictly in UTC epoch seconds (1-to-1
  within tolerance_mins) so fall-back repeated local hours (2026-11-01 01:30 NDT -02:30
  fold=0 at 04:00Z vs NST -03:30 fold=1 at 05:00Z) are 2 distinct expected runs, never
  naive local-wall duplicates, and a pulse at fold=0 never satisfies fold=1.
- Honors ShakerScheduler.is_awake(slot_utc): quiet-window slots are classified as
  "quiet_suppressed" (never false-positive "missed"), disabled/halted runbooks are marked
  suppressed/halted, and cadence runbooks with zero recorded pulses report "no_history"
  (never fabricated misses).
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from ..core.shaker import ShakerScheduler
from .db import CavalierDB
from .schedule_preview import (
    MAX_CRON_SCAN_SLOTS,
    MAX_PREVIEW_HOURS,
    MIN_PREVIEW_HOURS,
    _RUNBOOK_ID_RE,
    _build_occurrence_entry,
    _cron_matches_local,
    _parse_iso_utc,
    _scrub_label,
    _validate_runbook_schedule,
    _validate_tz,
)

MIN_TOLERANCE_MINS = 1
MAX_TOLERANCE_MINS = 30
MAX_AUDIT_SLOTS = 512
MAX_PULSES_LIMIT = 1024


def _scan_cron_window_utc(
    parsed: dict[str, Any],
    start_utc: datetime,
    end_utc: datetime,
    scheduler: ShakerScheduler,
    tz_name: str,
) -> tuple[list[dict[str, Any]], bool]:
    """Scan all cron occurrences in [start_utc, end_utc] strictly in UTC (<= MAX_CRON_SCAN_SLOTS)."""
    cur_utc = start_utc.replace(second=0, microsecond=0)
    if cur_utc < start_utc:
        cur_utc += timedelta(minutes=1)
    sorted_mins = sorted(parsed["minutes"])
    slots: list[dict[str, Any]] = []
    scanned = 0
    truncated = False

    while cur_utc <= end_utc and scanned < MAX_CRON_SCAN_SLOTS and len(slots) < MAX_AUDIT_SLOTS:
        scanned += 1
        dt_local = scheduler.local_now(cur_utc)
        if _cron_matches_local(parsed, dt_local):
            entry = _build_occurrence_entry(cur_utc, scheduler, tz_name)
            entry["_epoch"] = int(cur_utc.timestamp())
            slots.append(entry)
            cur_utc += timedelta(minutes=1)
            continue

        cur_m = dt_local.minute
        next_same_hr = next((m for m in sorted_mins if m > cur_m), None)
        if next_same_hr is not None:
            delta_m = next_same_hr - cur_m
        else:
            delta_m = (60 - cur_m) + sorted_mins[0]
        step_m = max(1, min(30, delta_m))
        cur_utc += timedelta(minutes=step_m)

    if cur_utc <= end_utc and (scanned >= MAX_CRON_SCAN_SLOTS or len(slots) >= MAX_AUDIT_SLOTS):
        truncated = True
    return slots, truncated


class ScheduleAuditor:
    """Deterministic, zero-write UTC schedule-vs-pulse auditor."""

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
        """Select ONLY (id, runbook_id, outcome, created_at) with hard LIMIT (zero PII/URLs/reasons)."""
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
            epoch = int(dt.timestamp())
            if epoch < start_epoch or epoch > end_epoch:
                continue
            rb_id = str(r["runbook_id"] or "")
            grouped.setdefault(rb_id, []).append({
                "id": str(r["id"] or ""),
                "outcome": _scrub_label(r["outcome"], max_len=32, fallback="unknown"),
                "utc_iso": dt.isoformat(),
                "epoch": epoch,
            })
        for rb_list in grouped.values():
            rb_list.sort(key=lambda p: (p["epoch"], p["id"]))
        return grouped

    def audit(
        self,
        *,
        hours: Any = 24,
        runbook_id: str | None = None,
        tolerance_mins: Any = 5,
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

        try:
            clean_tol = int(tolerance_mins)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "invalid_tolerance_mins"}
        if clean_tol < MIN_TOLERANCE_MINS or clean_tol > MAX_TOLERANCE_MINS:
            return 400, {"ok": False, "error": "invalid_tolerance_mins"}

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
        tol_secs = clean_tol * 60

        # Read-only DB queries ONLY (SELECT on system_state, automation_runbooks, automation_pulses)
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
            start_epoch=start_epoch - tol_secs,
            end_epoch=end_epoch + tol_secs,
        )

        scheduler = ShakerScheduler(tz_name) if tz_valid else None
        runbook_reports: list[dict[str, Any]] = []

        total_matched = 0
        total_missed = 0
        total_quiet_suppressed = 0
        total_halted_suppressed = 0
        total_duplicates = 0
        total_unknown = 0
        total_no_history = 0

        for rb in runbooks:
            rb_id = rb["id"]
            rb_name = rb["name"]
            surface = rb["surface"]
            enabled = rb["enabled"]
            cfg = rb.get("config") if isinstance(rb.get("config"), dict) else {}
            ignore_quiet = bool(cfg.get("ignore_quiet_window") is True)
            valid_sched, sched_reason, cadence, parsed_cron = _validate_runbook_schedule(rb)
            rb_pulses = pulses_by_rb.get(rb_id, [])

            if not tz_valid:
                total_unknown += 1
                runbook_reports.append({
                    "id": rb_id,
                    "name": rb_name,
                    "surface": surface,
                    "enabled": enabled,
                    "schedule_kind": "unknown",
                    "status": "unknown",
                    "reason": "invalid_timezone",
                    "counts": {
                        "expected_slots": 0,
                        "recorded_pulses": len(rb_pulses),
                        "matched": 0,
                        "missed": 0,
                        "quiet_suppressed": 0,
                        "halted_suppressed": 0,
                        "duplicate_runs": 0,
                        "unexpected_runs": 0,
                    },
                    "slots": [],
                })
                continue

            if not valid_sched:
                total_unknown += 1
                runbook_reports.append({
                    "id": rb_id,
                    "name": rb_name,
                    "surface": surface,
                    "enabled": enabled,
                    "schedule_kind": "unknown",
                    "status": "unknown",
                    "reason": sched_reason,
                    "counts": {
                        "expected_slots": 0,
                        "recorded_pulses": len(rb_pulses),
                        "matched": 0,
                        "missed": 0,
                        "quiet_suppressed": 0,
                        "halted_suppressed": 0,
                        "duplicate_runs": 0,
                        "unexpected_runs": 0,
                    },
                    "slots": [],
                })
                continue

            if not enabled:
                runbook_reports.append({
                    "id": rb_id,
                    "name": rb_name,
                    "surface": surface,
                    "enabled": False,
                    "schedule_kind": "cron" if parsed_cron is not None else "cadence",
                    "status": "suppressed",
                    "reason": "runbook_disabled",
                    "counts": {
                        "expected_slots": 0,
                        "recorded_pulses": len(rb_pulses),
                        "matched": 0,
                        "missed": 0,
                        "quiet_suppressed": 0,
                        "halted_suppressed": 0,
                        "duplicate_runs": 0,
                        "unexpected_runs": 0,
                    },
                    "slots": [],
                })
                continue

            assert scheduler is not None

            if parsed_cron is not None:
                raw_slots, truncated = _scan_cron_window_utc(
                    parsed_cron, window_start_utc, anchor_utc, scheduler, tz_name
                )
                # Strict 1-to-1 greedy nearest-UTC matching within tolerance_mins
                used_pulse_idx: set[int] = set()
                matched_slot_epochs: list[int] = []
                slots_out: list[dict[str, Any]] = []
                n_matched = n_missed = n_quiet = n_halted = 0

                for s in raw_slots:
                    s_epoch = int(s["_epoch"])
                    best_idx: int | None = None
                    best_delta: int | None = None
                    for pi, p in enumerate(rb_pulses):
                        if pi in used_pulse_idx:
                            continue
                        delta = abs(p["epoch"] - s_epoch)
                        if delta <= tol_secs and (best_delta is None or delta < best_delta):
                            best_delta = delta
                            best_idx = pi

                    is_quiet = (s["status"] == "quiet")
                    matched_pulse_id: str | None = None
                    matched_pulse_utc: str | None = None
                    drift_secs: int | None = None

                    if best_idx is not None:
                        used_pulse_idx.add(best_idx)
                        p = rb_pulses[best_idx]
                        matched_pulse_id = p["id"]
                        matched_pulse_utc = p["utc_iso"]
                        drift_secs = p["epoch"] - s_epoch
                        slot_audit_status = "matched"
                        n_matched += 1
                        matched_slot_epochs.append(s_epoch)
                    elif is_quiet and not ignore_quiet:
                        slot_audit_status = "quiet_suppressed"
                        n_quiet += 1
                    elif halted:
                        slot_audit_status = "halted_suppressed"
                        n_halted += 1
                    else:
                        slot_audit_status = "missed"
                        n_missed += 1

                    slots_out.append({
                        "utc_iso": s["utc_iso"],
                        "local_iso": s["local_iso"],
                        "tz_name": s["tz_name"],
                        "tz_abbr": s["tz_abbr"],
                        "utc_offset": s["utc_offset"],
                        "fold": s["fold"],
                        "window_status": s["status"],
                        "audit_status": slot_audit_status,
                        "matched_pulse_id": matched_pulse_id,
                        "matched_pulse_utc": matched_pulse_utc,
                        "drift_secs": drift_secs,
                    })

                n_dups = 0
                n_unexpected = 0
                for pi, p in enumerate(rb_pulses):
                    if pi in used_pulse_idx:
                        continue
                    if p["epoch"] < start_epoch or p["epoch"] > end_epoch:
                        continue
                    if any(abs(p["epoch"] - se) <= tol_secs for se in matched_slot_epochs):
                        n_dups += 1
                    else:
                        n_unexpected += 1

                if n_missed > 0 or n_dups > 0:
                    rb_status = "degraded"
                    rb_reason = "missed_or_duplicate_runs"
                elif halted and n_halted > 0:
                    rb_status = "halted"
                    rb_reason = "halt_active"
                elif n_matched == 0 and n_quiet > 0:
                    rb_status = "quiet_suppressed"
                    rb_reason = "in_quiet_window"
                else:
                    rb_status = "ok"
                    rb_reason = "ok"

                total_matched += n_matched
                total_missed += n_missed
                total_quiet_suppressed += n_quiet
                total_halted_suppressed += n_halted
                total_duplicates += n_dups

                runbook_reports.append({
                    "id": rb_id,
                    "name": rb_name,
                    "surface": surface,
                    "enabled": True,
                    "schedule_kind": "cron",
                    "status": rb_status,
                    "reason": rb_reason,
                    "scan_truncated": truncated,
                    "counts": {
                        "expected_slots": len(slots_out),
                        "recorded_pulses": len([p for p in rb_pulses if start_epoch <= p["epoch"] <= end_epoch]),
                        "matched": n_matched,
                        "missed": n_missed,
                        "quiet_suppressed": n_quiet,
                        "halted_suppressed": n_halted,
                        "duplicate_runs": n_dups,
                        "unexpected_runs": n_unexpected,
                    },
                    "slots": slots_out,
                })
                continue

            # Cadence-based runbook: evaluate actual inter-pulse gaps (0 pulses -> honest no_history)
            assert cadence is not None
            in_win = [p for p in rb_pulses if start_epoch <= p["epoch"] <= end_epoch]
            if not in_win:
                total_no_history += 1
                runbook_reports.append({
                    "id": rb_id,
                    "name": rb_name,
                    "surface": surface,
                    "enabled": True,
                    "schedule_kind": "cadence",
                    "cadence_mins": cadence,
                    "status": "no_history",
                    "reason": "no_recorded_pulses",
                    "counts": {
                        "expected_slots": 0,
                        "recorded_pulses": 0,
                        "matched": 0,
                        "missed": 0,
                        "quiet_suppressed": 0,
                        "halted_suppressed": 0,
                        "duplicate_runs": 0,
                        "unexpected_runs": 0,
                    },
                    "slots": [],
                })
                continue

            cadence_secs = cadence * 60
            dup_floor_secs = max(60, cadence_secs - tol_secs)
            n_matched = 1  # first pulse anchors the cadence chain
            n_missed = 0
            n_quiet = 0
            n_halted = 0
            n_dups = 0
            slots_out = []

            first_dt = datetime.fromtimestamp(in_win[0]["epoch"], tz=timezone.utc)
            first_occ = _build_occurrence_entry(first_dt, scheduler, tz_name)
            slots_out.append({
                "utc_iso": first_occ["utc_iso"],
                "local_iso": first_occ["local_iso"],
                "tz_name": first_occ["tz_name"],
                "tz_abbr": first_occ["tz_abbr"],
                "utc_offset": first_occ["utc_offset"],
                "fold": first_occ["fold"],
                "window_status": first_occ["status"],
                "audit_status": "matched",
                "matched_pulse_id": in_win[0]["id"],
                "matched_pulse_utc": in_win[0]["utc_iso"],
                "drift_secs": 0,
            })

            prev_epoch = in_win[0]["epoch"]
            for p in in_win[1:]:
                gap = p["epoch"] - prev_epoch
                if gap < dup_floor_secs:
                    n_dups += 1
                    continue
                if gap > cadence_secs + tol_secs:
                    step_epoch = prev_epoch + cadence_secs
                    steps = 0
                    while step_epoch < p["epoch"] - tol_secs and steps < MAX_AUDIT_SLOTS and len(slots_out) < MAX_AUDIT_SLOTS:
                        steps += 1
                        s_dt = datetime.fromtimestamp(step_epoch, tz=timezone.utc)
                        occ = _build_occurrence_entry(s_dt, scheduler, tz_name)
                        if occ["status"] == "quiet" and not ignore_quiet:
                            st_lbl = "quiet_suppressed"
                            n_quiet += 1
                        elif halted:
                            st_lbl = "halted_suppressed"
                            n_halted += 1
                        else:
                            st_lbl = "missed"
                            n_missed += 1
                        slots_out.append({
                            "utc_iso": occ["utc_iso"],
                            "local_iso": occ["local_iso"],
                            "tz_name": occ["tz_name"],
                            "tz_abbr": occ["tz_abbr"],
                            "utc_offset": occ["utc_offset"],
                            "fold": occ["fold"],
                            "window_status": occ["status"],
                            "audit_status": st_lbl,
                            "matched_pulse_id": None,
                            "matched_pulse_utc": None,
                            "drift_secs": None,
                        })
                        step_epoch += cadence_secs

                n_matched += 1
                p_dt = datetime.fromtimestamp(p["epoch"], tz=timezone.utc)
                p_occ = _build_occurrence_entry(p_dt, scheduler, tz_name)
                if len(slots_out) < MAX_AUDIT_SLOTS:
                    slots_out.append({
                        "utc_iso": p_occ["utc_iso"],
                        "local_iso": p_occ["local_iso"],
                        "tz_name": p_occ["tz_name"],
                        "tz_abbr": p_occ["tz_abbr"],
                        "utc_offset": p_occ["utc_offset"],
                        "fold": p_occ["fold"],
                        "window_status": p_occ["status"],
                        "audit_status": "matched",
                        "matched_pulse_id": p["id"],
                        "matched_pulse_utc": p["utc_iso"],
                        "drift_secs": gap - cadence_secs if gap <= cadence_secs + tol_secs else 0,
                    })
                prev_epoch = p["epoch"]

            # Trailing gap after last recorded pulse up to anchor_utc
            step_epoch = prev_epoch + cadence_secs
            steps = 0
            while step_epoch <= end_epoch - tol_secs and steps < MAX_AUDIT_SLOTS and len(slots_out) < MAX_AUDIT_SLOTS:
                steps += 1
                s_dt = datetime.fromtimestamp(step_epoch, tz=timezone.utc)
                occ = _build_occurrence_entry(s_dt, scheduler, tz_name)
                if occ["status"] == "quiet" and not ignore_quiet:
                    st_lbl = "quiet_suppressed"
                    n_quiet += 1
                elif halted:
                    st_lbl = "halted_suppressed"
                    n_halted += 1
                else:
                    st_lbl = "missed"
                    n_missed += 1
                slots_out.append({
                    "utc_iso": occ["utc_iso"],
                    "local_iso": occ["local_iso"],
                    "tz_name": occ["tz_name"],
                    "tz_abbr": occ["tz_abbr"],
                    "utc_offset": occ["utc_offset"],
                    "fold": occ["fold"],
                    "window_status": occ["status"],
                    "audit_status": st_lbl,
                    "matched_pulse_id": None,
                    "matched_pulse_utc": None,
                    "drift_secs": None,
                })
                step_epoch += cadence_secs

            rb_status = "degraded" if (n_missed > 0 or n_dups > 0) else ("halted" if (halted and n_halted > 0) else "ok")
            rb_reason = "missed_or_duplicate_runs" if rb_status == "degraded" else ("halt_active" if rb_status == "halted" else "ok")
            total_matched += n_matched
            total_missed += n_missed
            total_quiet_suppressed += n_quiet
            total_halted_suppressed += n_halted
            total_duplicates += n_dups

            runbook_reports.append({
                "id": rb_id,
                "name": rb_name,
                "surface": surface,
                "enabled": True,
                "schedule_kind": "cadence",
                "cadence_mins": cadence,
                "status": rb_status,
                "reason": rb_reason,
                "counts": {
                    "expected_slots": len(slots_out),
                    "recorded_pulses": len(in_win),
                    "matched": n_matched,
                    "missed": n_missed,
                    "quiet_suppressed": n_quiet,
                    "halted_suppressed": n_halted,
                    "duplicate_runs": n_dups,
                    "unexpected_runs": 0,
                },
                "slots": slots_out,
            })

        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 3)
        overall_status = (
            "unknown"
            if not tz_valid
            else ("degraded" if (total_missed > 0 or total_duplicates > 0) else "ok")
        )
        payload: dict[str, Any] = {
            "ok": True,
            "read_only": True,
            "zero_writes": True,
            "window_start_utc": window_start_utc.isoformat(),
            "window_end_utc": anchor_utc.isoformat(),
            "hours": clean_hours,
            "tolerance_mins": clean_tol,
            "tz_name": tz_name,
            "tz_valid": tz_valid,
            "status": overall_status,
            "reason": "ok" if tz_valid else "invalid_timezone",
            "halt_active": halted,
            "halt_reason": _scrub_label(halt_reason, max_len=120, fallback="") if halted else "",
            "summary": {
                "audited_runbooks": len(runbook_reports),
                "matched": total_matched,
                "missed": total_missed,
                "quiet_suppressed": total_quiet_suppressed,
                "halted_suppressed": total_halted_suppressed,
                "duplicate_runs": total_duplicates,
                "no_history_runbooks": total_no_history,
                "unknown_runbooks": total_unknown,
            },
            "runbooks": runbook_reports,
            "elapsed_ms": elapsed_ms,
        }
        if clean_rb_id is not None and runbook_reports:
            payload["runbook_id"] = clean_rb_id
            payload["runbook"] = runbook_reports[0]
        return 200, payload
