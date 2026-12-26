"""Read-only Unified Readiness Digest (in-process 4-inspector rollup, zero writes, closed enums).

Security, privacy & correctness invariants:
- Strictly read-only: composes FleetRunwayEvaluator, ScheduleAuditor, RunbookHealthEvaluator,
  and CliReceiptsAuditor in-process with ZERO subprocesses, ZERO WoL calls, ZERO live HTTP
  probes, and ZERO writes across all 18+ SQLite tables (including audit_log).
- Enforces strict severity precedence: blocked > degraded > warn > unknown > ok.
  - HALT active ALWAYS forces overall status="blocked".
  - Any "unknown" + "ok" yields "unknown" (never downgraded to "ok").
  - "unknown" + "blocked" yields "blocked".
- Emits ONLY closed static enum reason codes from ALLOWED_REASON_CODES and safe numeric
  counts; never echoes exception text, filesystem paths, IPs, tokens, or draft/prompt text.
"""

from __future__ import annotations

import time
from typing import Any

from .db import CavalierDB
from .fleet_runway import FleetRunwayEvaluator
from .receipts_audit import CliReceiptsAuditor
from .runbook_health import RunbookHealthEvaluator
from .schedule_audit import MAX_TOLERANCE_MINS, MIN_TOLERANCE_MINS, ScheduleAuditor
from .schedule_preview import (
    MAX_PREVIEW_HOURS,
    MIN_PREVIEW_HOURS,
    _parse_iso_utc,
    _validate_tz,
)

SEVERITY_PRECEDENCE: tuple[str, ...] = ("blocked", "degraded", "warn", "unknown", "ok")
SEVERITY_RANK: dict[str, int] = {
    "ok": 0,
    "unknown": 1,
    "warn": 2,
    "degraded": 3,
    "blocked": 4,
}

ALLOWED_REASON_CODES = frozenset({
    "ok",
    "halt_active",
    "thermal_hot",
    "thermal_warn",
    "gpu_sleeping",
    "colab_cu_below_floor",
    "telemetry_stale_or_missing",
    "schedule_missed_or_duplicate",
    "schedule_tz_or_config_unknown",
    "external_driver_stalled",
    "duplicate_executions_detected",
    "runbook_tz_or_config_unknown",
    "runbook_no_history",
    "receipt_security_or_slot_blocked",
    "receipt_integrity_errors",
    "receipt_integrity_warnings",
    "inspector_unavailable",
    "unknown_state",
})

MIN_RECEIPTS_LIMIT = 1
MAX_RECEIPTS_LIMIT = 100


def _safe_reason(code: str) -> str:
    return code if code in ALLOWED_REASON_CODES else "unknown_state"


def rollup_severity(statuses: list[str], *, halt_active: bool = False) -> str:
    """Apply strict precedence: blocked > degraded > warn > unknown > ok (HALT -> blocked)."""
    if halt_active:
        return "blocked"
    if not statuses:
        return "unknown"
    best_rank = -1
    best_status = "unknown"
    for raw in statuses:
        st = str(raw or "").strip().lower()
        if st not in SEVERITY_RANK:
            st = "unknown"
        rank = SEVERITY_RANK[st]
        if rank > best_rank:
            best_rank = rank
            best_status = st
    return best_status


def _normalize_fleet_runway(st_code: int, payload: dict[str, Any] | None) -> dict[str, Any]:
    if st_code != 200 or not isinstance(payload, dict) or not payload.get("ok"):
        return {
            "status": "unknown",
            "reason_code": _safe_reason("inspector_unavailable"),
            "counts": {},
        }
    raw_st = str(payload.get("status") or "unknown").strip().lower()
    colab = payload.get("colab") if isinstance(payload.get("colab"), dict) else {}
    colab_st = str(colab.get("status") or "unknown").strip().lower()
    tel = payload.get("telemetry") if isinstance(payload.get("telemetry"), dict) else {}

    if payload.get("halt_active") or raw_st == "blocked":
        sev, reason = "blocked", "halt_active"
    elif raw_st == "hot":
        sev, reason = "blocked", "thermal_hot"
    elif raw_st == "warn":
        sev, reason = "warn", "thermal_warn"
    elif raw_st == "sleeping":
        sev, reason = "warn", "gpu_sleeping"
    elif raw_st == "unknown" or tel.get("stale") is True:
        sev, reason = "unknown", "telemetry_stale_or_missing"
    elif raw_st == "ready":
        if colab_st == "below_floor":
            sev, reason = "warn", "colab_cu_below_floor"
        else:
            sev, reason = "ok", "ok"
    else:
        sev, reason = "unknown", "unknown_state"

    return {
        "status": sev,
        "reason_code": _safe_reason(reason),
        "counts": {
            "gpu_count": int(tel.get("gpu_count") or 0),
            "fresh_gpu_count": int(tel.get("fresh_gpu_count") or 0),
            "stale": bool(tel.get("stale", True)),
            "max_single_gpu_free_mb": tel.get("max_single_gpu_free_mb"),
            "max_temp_c": tel.get("max_temp_c"),
            "colab_above_floor": bool(colab.get("above_floor", False)),
        },
    }


def _normalize_schedule_audit(st_code: int, payload: dict[str, Any] | None) -> dict[str, Any]:
    if st_code != 200 or not isinstance(payload, dict) or not payload.get("ok"):
        return {
            "status": "unknown",
            "reason_code": _safe_reason("inspector_unavailable"),
            "counts": {},
        }
    raw_st = str(payload.get("status") or "unknown").strip().lower()
    summ = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    n_missed = int(summ.get("missed") or 0)
    n_dups = int(summ.get("duplicate_runs") or 0)
    n_unknown = int(summ.get("unknown_runbooks") or 0)

    if raw_st == "unknown" or payload.get("tz_valid") is False:
        sev, reason = "unknown", "schedule_tz_or_config_unknown"
    elif raw_st == "degraded" or n_missed > 0 or n_dups > 0:
        sev, reason = "degraded", "schedule_missed_or_duplicate"
    elif n_unknown > 0:
        sev, reason = "unknown", "schedule_tz_or_config_unknown"
    elif raw_st == "ok":
        sev, reason = "ok", "ok"
    else:
        sev, reason = "unknown", "unknown_state"

    return {
        "status": sev,
        "reason_code": _safe_reason(reason),
        "counts": {
            "audited_runbooks": int(summ.get("audited_runbooks") or 0),
            "matched": int(summ.get("matched") or 0),
            "missed": n_missed,
            "duplicate_runs": n_dups,
            "quiet_suppressed": int(summ.get("quiet_suppressed") or 0),
            "unknown_runbooks": n_unknown,
        },
    }


def _normalize_runbook_health(st_code: int, payload: dict[str, Any] | None) -> dict[str, Any]:
    if st_code != 200 or not isinstance(payload, dict) or not payload.get("ok"):
        return {
            "status": "unknown",
            "reason_code": _safe_reason("inspector_unavailable"),
            "counts": {},
        }
    raw_st = str(payload.get("status") or "unknown").strip().lower()
    summ = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    n_stalled = int(summ.get("stalled") or 0)
    n_degraded = int(summ.get("degraded") or 0)
    n_unknown = int(summ.get("unknown") or 0)
    n_dups = int(summ.get("duplicate_executions") or 0)

    if raw_st in ("halted", "blocked") or payload.get("halt_active") is True:
        sev, reason = "blocked", "halt_active"
    elif raw_st == "stalled" or n_stalled > 0:
        sev, reason = "degraded", "external_driver_stalled"
    elif raw_st == "degraded" or n_degraded > 0 or n_dups > 0:
        sev, reason = "degraded", "duplicate_executions_detected"
    elif raw_st == "unknown" or payload.get("tz_valid") is False or n_unknown > 0:
        sev, reason = "unknown", "runbook_tz_or_config_unknown"
    elif raw_st in ("healthy", "ok"):
        sev, reason = "ok", "ok"
    else:
        sev, reason = "unknown", "unknown_state"

    return {
        "status": sev,
        "reason_code": _safe_reason(reason),
        "counts": {
            "runbooks_total": int(summ.get("runbooks_total") or 0),
            "healthy": int(summ.get("healthy") or 0),
            "stalled": n_stalled,
            "degraded": n_degraded,
            "unknown": n_unknown,
            "no_history": int(summ.get("no_history") or 0),
            "execution_bursts": int(summ.get("execution_bursts") or 0),
            "fanout_items": int(summ.get("fanout_items") or 0),
            "duplicate_executions": n_dups,
        },
    }


def _normalize_receipts_audit(st_code: int, payload: dict[str, Any] | None) -> dict[str, Any]:
    if st_code != 200 or not isinstance(payload, dict) or not payload.get("ok"):
        return {
            "status": "unknown",
            "reason_code": _safe_reason("inspector_unavailable"),
            "counts": {},
        }
    raw_st = str(payload.get("status") or "unknown").strip().lower()
    summ = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    slots = payload.get("active_slots") if isinstance(payload.get("active_slots"), dict) else {}
    ic = summ.get("issue_counts") if isinstance(summ.get("issue_counts"), dict) else {}
    n_err = int(ic.get("error") or 0)
    n_warn = int(ic.get("warn") or 0)
    n_sym = int(summ.get("artifacts_symlink_escapes") or 0)
    n_hash = int(summ.get("artifacts_hash_mismatch") or 0)
    slot_overflow = bool(slots.get("slot_overflow"))

    if raw_st == "blocked" or slot_overflow or n_sym > 0 or n_hash > 0:
        sev, reason = "blocked", "receipt_security_or_slot_blocked"
    elif raw_st == "issues_found" or n_err > 0:
        sev, reason = "degraded", "receipt_integrity_errors"
    elif raw_st in ("degraded", "warn") or n_warn > 0:
        sev, reason = "warn", "receipt_integrity_warnings"
    elif raw_st == "ok":
        sev, reason = "ok", "ok"
    else:
        sev, reason = "unknown", "unknown_state"

    return {
        "status": sev,
        "reason_code": _safe_reason(reason),
        "counts": {
            "runs_audited": int(summ.get("runs_audited") or 0),
            "receipts_audited": int(summ.get("receipts_audited") or 0),
            "zombie_runs": int(summ.get("zombie_runs") or 0),
            "orphan_run_refs": int(summ.get("orphan_run_refs") or 0),
            "error_count": n_err,
            "warn_count": n_warn,
            "active_count": int(slots.get("active_count") or 0),
            "max_concurrent": int(slots.get("max_concurrent") or 0),
        },
    }


class ReadinessDigestBuilder:
    """In-process 4-inspector read-only readiness digest builder (0 subprocesses, 0 writes)."""

    def __init__(
        self,
        db: CavalierDB,
        *,
        fleet_runway: FleetRunwayEvaluator,
        schedule_auditor: ScheduleAuditor,
        runbook_health: RunbookHealthEvaluator,
        receipts_auditor: CliReceiptsAuditor,
    ) -> None:
        self.db = db
        self.fleet_runway = fleet_runway
        self.schedule_auditor = schedule_auditor
        self.runbook_health = runbook_health
        self.receipts_auditor = receipts_auditor

    def build(
        self,
        *,
        hours: Any = 24,
        tolerance_mins: Any = 5,
        receipts_limit: Any = 50,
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

        try:
            clean_lim = int(receipts_limit)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "invalid_receipts_limit"}
        if clean_lim < MIN_RECEIPTS_LIMIT or clean_lim > MAX_RECEIPTS_LIMIT:
            return 400, {"ok": False, "error": "invalid_receipts_limit"}

        anchor_utc = _parse_iso_utc(at)
        if anchor_utc is None:
            return 400, {"ok": False, "error": "invalid_at"}
        anchor_iso = anchor_utc.isoformat()

        tz_name, tz_obj = _validate_tz(tz)
        tz_valid = tz_obj is not None

        # Read-only HALT check (SELECT on system_state only)
        halted, _, _ = self.db.is_halted()

        # Run all 4 read-only inspectors strictly in-process (fail closed to "unknown" on error)
        try:
            fr_st, fr_res = self.fleet_runway.evaluate()
        except Exception:
            fr_st, fr_res = 500, None
        insp_fleet = _normalize_fleet_runway(fr_st, fr_res)

        try:
            sa_st, sa_res = self.schedule_auditor.audit(
                hours=clean_hours,
                tolerance_mins=clean_tol,
                at=anchor_iso,
                tz=tz_name,
            )
        except Exception:
            sa_st, sa_res = 500, None
        insp_sched = _normalize_schedule_audit(sa_st, sa_res)

        try:
            rh_st, rh_res = self.runbook_health.evaluate(
                hours=clean_hours,
                at=anchor_iso,
                tz=tz_name,
            )
        except Exception:
            rh_st, rh_res = 500, None
        insp_health = _normalize_runbook_health(rh_st, rh_res)

        try:
            ra_st, ra_res = self.receipts_auditor.audit(
                limit=clean_lim,
                now_utc=anchor_utc,
            )
        except Exception:
            ra_st, ra_res = 500, None
        insp_receipts = _normalize_receipts_audit(ra_st, ra_res)

        inspectors = {
            "fleet_runway": insp_fleet,
            "schedule_audit": insp_sched,
            "runbook_health": insp_health,
            "receipts_audit": insp_receipts,
        }

        child_statuses = [v["status"] for v in inspectors.values()]
        overall_status = rollup_severity(child_statuses, halt_active=halted)

        reason_codes_set: set[str] = set()
        if halted:
            reason_codes_set.add("halt_active")
        for v in inspectors.values():
            rc = _safe_reason(str(v.get("reason_code") or "unknown_state"))
            if rc != "ok":
                reason_codes_set.add(rc)
        reason_codes = sorted(reason_codes_set) if reason_codes_set else ["ok"]

        status_counts = {lvl: sum(1 for s in child_statuses if s == lvl) for lvl in SEVERITY_PRECEDENCE}
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 3)

        return 200, {
            "ok": True,
            "read_only": True,
            "zero_writes": True,
            "zero_subprocesses": True,
            "zero_wol": True,
            "status": overall_status,
            "severity_precedence": list(SEVERITY_PRECEDENCE),
            "halt_active": halted,
            "reason_codes": reason_codes,
            "evaluated_at_utc": anchor_iso,
            "tz_name": tz_name,
            "tz_valid": tz_valid,
            "hours": clean_hours,
            "tolerance_mins": clean_tol,
            "receipts_limit": clean_lim,
            "summary": {
                "inspectors_total": len(inspectors),
                "by_status": status_counts,
            },
            "inspectors": inspectors,
            "elapsed_ms": elapsed_ms,
        }
