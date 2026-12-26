"""Read-only Automation & Shaker Schedule Preview (DST-safe, zero writes, zero network).

Security & correctness invariants:
- Strictly read-only: performs SELECT-only reads on automation_runbooks and system_state;
  zero SQLite writes across all 18 tables (including audit_log), zero mutating Nod/cron
  calls, zero outbound HTTP calls.
- Steps strictly in UTC and projects every instant into ZoneInfo(tz) via .astimezone(tz)
  so naive local wall-clock bugs cannot occur across spring-forward gaps or fall-back
  repeated hours (fold=0 vs fold=1).
- Reads automation_runbooks raw without `or 60` fallback masking: invalid timezone names,
  malformed config_json, invalid 5-field cron (including impossible calendar dates such as
  `0 0 30 2 *`), or cadence_mins <= 0 return explicit status="unknown" instead of guessing.
- Bounds timeline slots and cron scans strictly at <= 512 iterations.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..core.shaker import DEFAULT_TIMEZONE, ShakerScheduler, utc_now_dt
from .db import CavalierDB

MIN_PREVIEW_HOURS = 1
MAX_PREVIEW_HOURS = 168
MIN_STEP_MINS = 5
MAX_STEP_MINS = 120
MIN_OCCURRENCE_COUNT = 1
MAX_OCCURRENCE_COUNT = 12
MAX_PREVIEW_SLOTS = 512
MAX_CRON_SCAN_SLOTS = 512

_TZ_NAME_RE = re.compile(r"^[A-Za-z0-9_/+.-]{1,64}$")
_RUNBOOK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_CRON_FIELD_RE = re.compile(r"^[0-9*,/\-]+$")
_MONTH_MAX_DAY: dict[int, int] = {
    1: 31, 2: 29, 3: 31, 4: 30, 5: 31, 6: 30,
    7: 31, 8: 31, 9: 30, 10: 31, 11: 30, 12: 31,
}

_SCRUB_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._\-]{8,}|"
    r"(?:api[_-]?key|token|secret|password|authorization)\s*[:=]\s*[\"']?[A-Za-z0-9._\-/+=]{6,}[\"']?|"
    r"sk-[A-Za-z0-9_\-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|hf_[A-Za-z0-9]{12,}|"
    r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b|"
    r"\b(?:\d{1,3}\.){3}\d{1,3}\b|"
    r"/(?:srv|home|etc|var/lib|root)/[^\s\"']+)"
)


def _scrub_label(raw: Any, max_len: int = 120, fallback: str = "") -> str:
    txt = str(raw or "").replace("\u2014", " - ").replace("\u2013", "-")
    txt = txt.replace("\r", " ").replace("\n", " ").strip()
    if not txt:
        return fallback
    txt = _SCRUB_RE.sub("[REDACTED]", txt)
    txt = " ".join(txt.split())[:max_len].strip()
    return txt or fallback


def _format_utc_offset(dt_local: datetime) -> str:
    off = dt_local.utcoffset()
    if off is None:
        return "unknown"
    total_mins = int(off.total_seconds() // 60)
    sign = "+" if total_mins >= 0 else "-"
    hh, mm = divmod(abs(total_mins), 60)
    return f"{sign}{hh:02d}:{mm:02d}"


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if raw is None:
        return utc_now_dt().replace(microsecond=0)
    text = str(raw).strip()
    if not text:
        return utc_now_dt().replace(microsecond=0)
    if len(text) > 64 or any(ch in text for ch in ("\r", "\n", "\x00")):
        return None
    normalized = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc).replace(microsecond=0)


def _validate_tz(raw_tz: str | None) -> tuple[str, ZoneInfo | None]:
    text = str(raw_tz if raw_tz is not None else DEFAULT_TIMEZONE).strip()
    if not text:
        text = DEFAULT_TIMEZONE
    if any(ch in text for ch in ("\r", "\n", "\x00")) or ".." in text or not _TZ_NAME_RE.match(text):
        safe_label = re.sub(r"[^A-Za-z0-9_/+.-]", "", text)[:64] or "invalid"
        return safe_label, None
    try:
        return text, ZoneInfo(text)
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        return text, None


def _parse_cron_field(part: str, lo: int, hi: int, *, map_sunday: bool = False) -> set[int] | None:
    if not part or not _CRON_FIELD_RE.match(part):
        return None
    values: set[int] = set()
    for seg in part.split(","):
        if not seg:
            return None
        step = 1
        if "/" in seg:
            base, step_s = seg.split("/", 1)
            if not step_s.isdigit() or int(step_s) < 1:
                return None
            step = int(step_s)
        else:
            base = seg
        if base == "*":
            start, end = lo, hi
        elif "-" in base:
            a_s, b_s = base.split("-", 1)
            if not (a_s.isdigit() and b_s.isdigit()):
                return None
            start, end = int(a_s), int(b_s)
            if start < lo or end > hi or start > end:
                return None
        else:
            if not base.isdigit():
                return None
            val = int(base)
            if val < lo or val > hi:
                return None
            start, end = val, (hi if "/" in seg else val)
        for v in range(start, end + 1, step):
            values.add(0 if (map_sunday and v == 7) else v)
    return values if values else None


def parse_cron_5field(expr: str) -> tuple[bool, str, dict[str, Any] | None]:
    """Parse 5-field cron expression and reject impossible calendar dates (e.g. Feb 30)."""
    parts = str(expr or "").strip().split()
    if len(parts) != 5:
        return False, "invalid_cron", None
    minutes = _parse_cron_field(parts[0], 0, 59)
    hours = _parse_cron_field(parts[1], 0, 23)
    doms = _parse_cron_field(parts[2], 1, 31)
    months = _parse_cron_field(parts[3], 1, 12)
    dows = _parse_cron_field(parts[4], 0, 7, map_sunday=True)
    if not (minutes and hours and doms and months and dows):
        return False, "invalid_cron", None
    # Reject impossible calendar combinations like `0 0 30 2 *` (Feb 30) or `0 0 31 4 *` (Apr 31)
    if not any(d <= _MONTH_MAX_DAY[m] for m in months for d in doms):
        return False, "impossible_cron_date", None
    return True, "ok", {
        "minutes": minutes,
        "hours": hours,
        "doms": doms,
        "months": months,
        "dows": dows,
        "dom_wild": parts[2] == "*",
        "dow_wild": parts[4] == "*",
    }


def _cron_matches_local(parsed: dict[str, Any], dt_local: datetime) -> bool:
    if dt_local.minute not in parsed["minutes"]:
        return False
    if dt_local.hour not in parsed["hours"]:
        return False
    if dt_local.month not in parsed["months"]:
        return False
    cron_dow = (dt_local.weekday() + 1) % 7
    dom_ok = dt_local.day in parsed["doms"]
    dow_ok = cron_dow in parsed["dows"]
    if parsed["dom_wild"] and parsed["dow_wild"]:
        return True
    if parsed["dom_wild"]:
        return dow_ok
    if parsed["dow_wild"]:
        return dom_ok
    return dom_ok or dow_ok


def _build_occurrence_entry(
    slot_utc: datetime,
    scheduler: ShakerScheduler,
    tz_name: str,
) -> dict[str, Any]:
    slot_local = scheduler.local_now(slot_utc)
    win = scheduler.is_awake(slot_utc)
    wake_local, _ = scheduler.daily_window(slot_local)
    if win["awake"]:
        status = "active"
        window_label = f"active ({win['wake_local']} to {win['sleep_local']})"
    else:
        status = "quiet"
        window_label = (
            f"quiet (until {win['wake_local']})"
            if slot_local < wake_local
            else f"quiet (after {win['sleep_local']})"
        )
    return {
        "utc_iso": slot_utc.isoformat(),
        "local_iso": slot_local.isoformat(),
        "tz_name": tz_name,
        "tz_abbr": slot_local.tzname() or "unknown",
        "utc_offset": _format_utc_offset(slot_local),
        "fold": int(slot_local.fold),
        "status": status,
        "window_label": window_label,
    }


def _scan_cron_occurrences_utc(
    parsed: dict[str, Any],
    anchor_utc: datetime,
    scheduler: ShakerScheduler,
    tz_name: str,
    count: int,
) -> tuple[list[dict[str, Any]], int]:
    """Scan upcoming cron matches strictly in UTC (bounded <= MAX_CRON_SCAN_SLOTS steps).

    Advances at most 30 minutes per step so 1-hour DST fall-back folds (fold=0 and fold=1)
    are never skipped while scanning efficiently over multi-day horizons.
    """
    cur_utc = anchor_utc.replace(second=0, microsecond=0)
    if cur_utc < anchor_utc:
        cur_utc += timedelta(minutes=1)
    sorted_mins = sorted(parsed["minutes"])
    out: list[dict[str, Any]] = []
    scanned = 0
    while len(out) < count and scanned < MAX_CRON_SCAN_SLOTS:
        scanned += 1
        dt_local = scheduler.local_now(cur_utc)
        if _cron_matches_local(parsed, dt_local):
            out.append(_build_occurrence_entry(cur_utc, scheduler, tz_name))
            cur_utc += timedelta(minutes=1)
            continue

        # Compute next minute step <= 30m so half-hour offsets and 1h DST folds are never jumped over
        cur_m = dt_local.minute
        next_same_hr = next((m for m in sorted_mins if m > cur_m), None)
        if next_same_hr is not None:
            delta_m = next_same_hr - cur_m
        else:
            delta_m = (60 - cur_m) + sorted_mins[0]
        step_m = max(1, min(30, delta_m))
        cur_utc += timedelta(minutes=step_m)
    return out, scanned


def _validate_runbook_schedule(rb: dict[str, Any]) -> tuple[bool, str, int | None, dict[str, Any] | None]:
    if rb.get("config_invalid"):
        return False, "invalid_config_json", None, None

    cfg = rb.get("config")
    parsed_cron: dict[str, Any] | None = None
    if isinstance(cfg, dict):
        cron_val = cfg.get("cron")
        if cron_val is not None and str(cron_val).strip():
            ok_c, reason_c, parsed_c = parse_cron_5field(str(cron_val))
            if not ok_c:
                return False, reason_c, None, None
            parsed_cron = parsed_c

    raw_cadence = rb.get("cadence_mins")
    if parsed_cron is not None and (raw_cadence is None or raw_cadence == ""):
        return True, "ok", None, parsed_cron

    if raw_cadence is None or isinstance(raw_cadence, bool):
        return False, "invalid_cadence", None, None
    try:
        cadence = int(raw_cadence)
    except (TypeError, ValueError):
        return False, "invalid_cadence", None, None
    if cadence < 1 or cadence > 10080:
        return False, "invalid_cadence", None, None
    return True, "ok", cadence, parsed_cron


class SchedulePreviewer:
    """Deterministic, zero-write DST and quiet-window schedule previewer."""

    def __init__(self, db: CavalierDB) -> None:
        self.db = db

    def _fetch_runbooks_raw(self, runbook_id: str | None = None) -> list[dict[str, Any]]:
        """Read automation_runbooks strictly via SELECT without masking invalid cadence=0 or bad JSON."""
        with self.db._lock:
            conn = self.db._connect()
            try:
                if runbook_id is not None:
                    rows = conn.execute(
                        "SELECT id, name, surface, enabled, cadence_mins, config_json, last_pulse_at "
                        "FROM automation_runbooks WHERE id = ?",
                        (runbook_id,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT id, name, surface, enabled, cadence_mins, config_json, last_pulse_at "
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
                "last_pulse_at": str(r["last_pulse_at"] or ""),
            })
        return out

    def preview(
        self,
        *,
        hours: Any = 24,
        step_mins: Any = 30,
        count: Any = 6,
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

        try:
            clean_step = int(step_mins)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "invalid_step_mins"}
        if clean_step < MIN_STEP_MINS or clean_step > MAX_STEP_MINS:
            return 400, {"ok": False, "error": "invalid_step_mins"}

        try:
            clean_count = int(count)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "invalid_count"}
        if clean_count < MIN_OCCURRENCE_COUNT or clean_count > MAX_OCCURRENCE_COUNT:
            return 400, {"ok": False, "error": "invalid_count"}

        total_steps = (clean_hours * 60) // clean_step
        if total_steps + 1 > MAX_PREVIEW_SLOTS:
            return 400, {"ok": False, "error": "too_many_slots"}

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

        tz_name, tz_obj = _validate_tz(tz)
        tz_valid = tz_obj is not None

        # Read-only DB queries ONLY (SELECT on system_state + automation_runbooks)
        halted, halt_reason, _ = self.db.is_halted()
        runbooks = self._fetch_runbooks_raw(clean_rb_id)
        if clean_rb_id is not None and not runbooks:
            return 404, {
                "ok": False,
                "error": "runbook_not_found",
                "read_only": True,
                "zero_writes": True,
            }

        slots: list[dict[str, Any]] = []
        dst_transitions: list[dict[str, Any]] = []
        active_slots = 0
        quiet_slots = 0
        unknown_slots = 0
        scheduler = ShakerScheduler(tz_name) if tz_valid else None

        if not tz_valid:
            for idx in range(total_steps + 1):
                slot_utc = anchor_utc + timedelta(minutes=idx * clean_step)
                slots.append({
                    "utc_iso": slot_utc.isoformat(),
                    "local_iso": None,
                    "tz_name": tz_name,
                    "tz_abbr": "unknown",
                    "utc_offset": "unknown",
                    "fold": None,
                    "status": "unknown",
                    "window_label": "unknown",
                })
                unknown_slots += 1
        else:
            assert scheduler is not None
            prev_offset: str | None = None
            prev_offset_secs: int | None = None
            for idx in range(total_steps + 1):
                slot_utc = anchor_utc + timedelta(minutes=idx * clean_step)
                entry = _build_occurrence_entry(slot_utc, scheduler, tz_name)
                slot_local = scheduler.local_now(slot_utc)
                off_td = slot_local.utcoffset()
                off_secs = int(off_td.total_seconds()) if off_td is not None else 0
                if prev_offset is not None and entry["utc_offset"] != prev_offset and prev_offset_secs is not None:
                    dst_transitions.append({
                        "at_utc_iso": entry["utc_iso"],
                        "at_local_iso": entry["local_iso"],
                        "from_offset": prev_offset,
                        "to_offset": entry["utc_offset"],
                        "kind": "spring_forward" if off_secs > prev_offset_secs else "fall_back",
                    })
                prev_offset = entry["utc_offset"]
                prev_offset_secs = off_secs
                if entry["status"] == "active":
                    active_slots += 1
                else:
                    quiet_slots += 1
                slots.append(entry)

        runbook_previews: list[dict[str, Any]] = []
        enabled_runbooks = 0
        unknown_runbooks = 0

        for rb in runbooks:
            rb_id = rb["id"]
            rb_name = rb["name"]
            surface = rb["surface"]
            enabled = rb["enabled"]
            valid_sched, sched_reason, cadence, parsed_cron = _validate_runbook_schedule(rb)

            if not tz_valid:
                unknown_runbooks += 1
                runbook_previews.append({
                    "id": rb_id,
                    "name": rb_name,
                    "surface": surface,
                    "enabled": enabled,
                    "cadence_mins": cadence,
                    "status": "unknown",
                    "reason": "invalid_timezone",
                    "occurrences": [],
                    "next_utc_iso": None,
                    "next_local_iso": None,
                })
                continue

            if not valid_sched:
                unknown_runbooks += 1
                runbook_previews.append({
                    "id": rb_id,
                    "name": rb_name,
                    "surface": surface,
                    "enabled": enabled,
                    "cadence_mins": None,
                    "status": "unknown",
                    "reason": sched_reason,
                    "occurrences": [],
                    "next_utc_iso": None,
                    "next_local_iso": None,
                })
                continue

            if not enabled:
                runbook_previews.append({
                    "id": rb_id,
                    "name": rb_name,
                    "surface": surface,
                    "enabled": False,
                    "cadence_mins": cadence,
                    "status": "disabled",
                    "reason": "runbook_disabled",
                    "occurrences": [],
                    "next_utc_iso": None,
                    "next_local_iso": None,
                })
                continue

            enabled_runbooks += 1
            assert scheduler is not None
            occurrences: list[dict[str, Any]] = []
            if parsed_cron is not None:
                occurrences, _ = _scan_cron_occurrences_utc(
                    parsed_cron, anchor_utc, scheduler, tz_name, clean_count
                )
                if not occurrences:
                    unknown_runbooks += 1
                    runbook_previews.append({
                        "id": rb_id,
                        "name": rb_name,
                        "surface": surface,
                        "enabled": True,
                        "cadence_mins": cadence,
                        "status": "unknown",
                        "reason": "no_occurrence_in_scan_window",
                        "occurrences": [],
                        "next_utc_iso": None,
                        "next_local_iso": None,
                    })
                    continue
            else:
                assert cadence is not None
                raw_last = str(rb.get("last_pulse_at") or "").strip()
                last_dt = _parse_iso_utc(raw_last) if raw_last else None
                if last_dt is not None:
                    first_utc = last_dt + timedelta(minutes=cadence)
                    if first_utc < anchor_utc:
                        first_utc = anchor_utc
                else:
                    first_utc = anchor_utc + timedelta(minutes=cadence)
                for k in range(clean_count):
                    occ_utc = first_utc + timedelta(minutes=k * cadence)
                    occurrences.append(_build_occurrence_entry(occ_utc, scheduler, tz_name))

            first_occ = occurrences[0]
            rb_status = first_occ["status"]
            runbook_previews.append({
                "id": rb_id,
                "name": rb_name,
                "surface": surface,
                "enabled": True,
                "cadence_mins": cadence,
                "schedule_kind": "cron" if parsed_cron is not None else "cadence",
                "status": rb_status,
                "reason": "halt_active" if halted else ("in_active_window" if rb_status == "active" else "in_quiet_window"),
                "next_utc_iso": first_occ["utc_iso"],
                "next_local_iso": first_occ["local_iso"],
                "next_utc_offset": first_occ["utc_offset"],
                "next_fold": first_occ["fold"],
                "occurrences": occurrences,
            })

        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 3)
        payload: dict[str, Any] = {
            "ok": True,
            "read_only": True,
            "zero_writes": True,
            "anchor_utc": anchor_utc.isoformat(),
            "tz_name": tz_name,
            "tz_valid": tz_valid,
            "status": "ok" if tz_valid else "unknown",
            "reason": "ok" if tz_valid else "invalid_timezone",
            "hours": clean_hours,
            "step_mins": clean_step,
            "count": clean_count,
            "halt_active": halted,
            "halt_reason": _scrub_label(halt_reason, max_len=120, fallback="") if halted else "",
            "summary": {
                "total_slots": len(slots),
                "active_slots": active_slots,
                "quiet_slots": quiet_slots,
                "unknown_slots": unknown_slots,
                "dst_transition_count": len(dst_transitions),
                "enabled_runbooks": enabled_runbooks,
                "unknown_runbooks": unknown_runbooks,
            },
            "dst_transitions": dst_transitions,
            "slots": slots,
            "runbooks": runbook_previews,
            "elapsed_ms": elapsed_ms,
        }
        if clean_rb_id is not None and runbook_previews:
            payload["runbook_id"] = clean_rb_id
            payload["runbook"] = runbook_previews[0]
        return 200, payload
