"""Read-only Fleet Compute Runway Evaluator (cached telemetry only, zero writes, <2ms p95).

Security, privacy & correctness invariants:
- Strictly read-only: reads cached fleet_vitals in-memory snapshots and SQLite system_state
  (SELECT only). Zero DB writes across all 18 SQLite tables (including audit_log), zero
  WoL packets, zero subprocesses, zero live HTTP probes.
- NEVER calls power_hub.get_power_status() (5s HTTP timeout) or fleet_vitals._cpu_pct()
  (50ms cold-start sleep).
- Per-GPU VRAM fit is evaluated strictly per individual GPU (NEVER sums free_mb across
  separate GPUs).
- Enforces THERMAL_WARN_C = 80, THERMAL_HOT_C = 92, STALE_SAMPLE_SECS = 45 (>45s ->
  "unknown", never fabricated numbers), and COLAB_CU_FLOOR = 200.
- Scrubs any MAC address, private/IPv4/IPv6 address, email/account identifier, filesystem
  path, token shape, or typographic dash before returning JSON.
"""

from __future__ import annotations

import math
import re
import time
from typing import Any, Callable

from . import fleet_vitals
from .db import CavalierDB

THERMAL_WARN_C = 80
THERMAL_HOT_C = 92
STALE_SAMPLE_SECS = 45.0
COLAB_CU_FLOOR = 200
MAX_REQUIRED_VRAM_MB = 262144

DEFAULT_PROFILE_MB: tuple[tuple[str, int], ...] = (
    ("4gb", 4096),
    ("8gb", 8192),
    ("12gb", 12288),
    ("14gb", 14336),
    ("24gb", 24576),
)

_MAC_RE = re.compile(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b")
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_IPV6_LOCAL_RE = re.compile(r"\b(?:fe80|fc[0-9a-f]{2}|fd[0-9a-f]{2}):[0-9a-fA-F:]+\b", re.IGNORECASE)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PATH_RE = re.compile(r"/(?:srv|home|etc|var/lib|root)/[^\s\"']+")
_SECRET_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._\-]{8,}|"
    r"(?:api[_-]?key|token|secret|password|authorization)\s*[:=]\s*[\"']?[A-Za-z0-9._\-/+=]{6,}[\"']?|"
    r"sk-[A-Za-z0-9_\-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|hf_[A-Za-z0-9]{12,})"
)


def _scrub_label(raw: Any, max_len: int = 64, fallback: str = "unknown") -> str:
    txt = str(raw or "").replace("\u2014", " - ").replace("\u2013", "-")
    txt = txt.replace("\r", " ").replace("\n", " ").strip()
    if not txt:
        return fallback
    txt = _SECRET_RE.sub("[REDACTED]", txt)
    txt = _EMAIL_RE.sub("[REDACTED]", txt)
    txt = _MAC_RE.sub("[REDACTED]", txt)
    txt = _IPV4_RE.sub("[REDACTED]", txt)
    txt = _IPV6_LOCAL_RE.sub("[REDACTED]", txt)
    txt = _PATH_RE.sub("[REDACTED]", txt)
    txt = " ".join(txt.split())[:max_len].strip()
    return txt or fallback


def _finite_float(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if not isinstance(v, (int, float)):
        try:
            v = float(str(v).strip())
        except (TypeError, ValueError):
            return None
    f = float(v)
    return f if math.isfinite(f) else None


def _nonneg_int(v: Any) -> int | None:
    f = _finite_float(v)
    if f is None or f < 0:
        return None
    return int(round(f))


def is_sample_stale(sample_age_secs: Any, *, stale_after_secs: float = STALE_SAMPLE_SECS) -> bool:
    """True if telemetry age is missing, negative, non-finite, or strictly > 45.0s."""
    age = _finite_float(sample_age_secs)
    if age is None or age < 0.0:
        return True
    return age > float(stale_after_secs)


def classify_thermal_status(temp_c: Any) -> str:
    """Classify single GPU temperature against 80C warn and 92C hot thresholds."""
    t = _finite_float(temp_c)
    if t is None or t <= 0.0 or t >= 150.0:
        return "unknown"
    if t >= float(THERMAL_HOT_C):
        return "hot"
    if t >= float(THERMAL_WARN_C):
        return "warn"
    return "ok"


def _read_cached_fleet_snapshot() -> dict[str, Any]:
    """Read ONLY cached fleet_vitals in-memory state (zero HTTP, zero subprocess, zero sleep)."""
    now = time.monotonic()
    with fleet_vitals._lock:
        slow_at = float(fleet_vitals._slow.get("at") or 0.0)
        slow_gpus_raw = fleet_vitals._slow.get("gpus")
        slow_age = round(max(0.0, now - slow_at), 2) if slow_at > 0.0 else None

        colab_at = float(fleet_vitals._colab_cache.get("at") or 0.0)
        colab_val = fleet_vitals._colab_cache.get("value")
        colab_age = round(max(0.0, now - colab_at), 2) if colab_at > 0.0 else None

        columbus_at = float(fleet_vitals._columbus.get("at") or 0.0)
        columbus_val = fleet_vitals._columbus.get("value")
        columbus_age = round(max(0.0, now - columbus_at), 2) if columbus_at > 0.0 else None

    flat_gpus = fleet_vitals._flat_gpus_from(slow_gpus_raw or []) if isinstance(slow_gpus_raw, list) else []
    return {
        "gpus": flat_gpus,
        "gpu_sample_age_secs": slow_age,
        "colab": dict(colab_val) if isinstance(colab_val, dict) else None,
        "colab_sample_age_secs": colab_age,
        "columbus": dict(columbus_val) if isinstance(columbus_val, dict) else None,
        "columbus_sample_age_secs": columbus_age,
    }


def _evaluate_colab_runway(colab: dict[str, Any] | None, sample_age_secs: Any) -> dict[str, Any]:
    age_f = _finite_float(sample_age_secs)
    age_clean = round(age_f, 2) if (age_f is not None and age_f >= 0.0) else None
    stale = is_sample_stale(age_clean)
    if stale or not isinstance(colab, dict):
        return {
            "status": "unknown",
            "available": False,
            "floor_cu": COLAB_CU_FLOOR,
            "balance_cu": None,
            "headroom_cu": None,
            "above_floor": False,
            "usage_rate_hr": None,
            "estimated_hours_to_floor": None,
            "active_assignments": None,
            "accelerators": [],
            "sample_age_secs": age_clean,
            "stale": True,
        }

    balance = _finite_float(colab.get("balance_cu"))
    rate = _finite_float(colab.get("usage_rate_hr"))
    active_n = _nonneg_int(colab.get("active_assignments"))
    raw_accels = colab.get("accelerators") if isinstance(colab.get("accelerators"), list) else []
    accels = [_scrub_label(a, max_len=24, fallback="") for a in raw_accels if str(a or "").strip()]
    accels = [a for a in accels if a][:8]

    if balance is None or balance < 0.0:
        return {
            "status": "unknown",
            "available": False,
            "floor_cu": COLAB_CU_FLOOR,
            "balance_cu": None,
            "headroom_cu": None,
            "above_floor": False,
            "usage_rate_hr": round(rate, 2) if (rate is not None and rate >= 0.0) else None,
            "estimated_hours_to_floor": None,
            "active_assignments": active_n,
            "accelerators": accels,
            "sample_age_secs": age_clean,
            "stale": False,
        }

    bal_clean = round(balance, 2)
    above_floor = bal_clean >= float(COLAB_CU_FLOOR)
    headroom = round(max(0.0, bal_clean - float(COLAB_CU_FLOOR)), 2)
    est_hrs: float | None = None
    rate_clean = round(rate, 2) if (rate is not None and rate >= 0.0) else None
    if above_floor and rate_clean is not None and rate_clean > 0.0:
        est_hrs = round(headroom / rate_clean, 2)

    return {
        "status": "ok" if above_floor else "below_floor",
        "available": True,
        "floor_cu": COLAB_CU_FLOOR,
        "balance_cu": bal_clean,
        "headroom_cu": headroom,
        "above_floor": above_floor,
        "usage_rate_hr": rate_clean,
        "estimated_hours_to_floor": est_hrs,
        "active_assignments": active_n if active_n is not None else 0,
        "accelerators": accels,
        "sample_age_secs": age_clean,
        "stale": False,
    }


def _evaluate_single_gpu_fit(
    gpu_rows: list[dict[str, Any]],
    required_mb: int,
    *,
    halt_active: bool,
    overall_stale: bool,
) -> dict[str, Any]:
    """Check whether ANY single individual fresh, online, non-hot GPU has >= required_mb free.

    NEVER sums free_mb across separate GPUs.
    """
    if halt_active:
        return {
            "required_vram_mb": required_mb,
            "fits_single_gpu": False,
            "eligible_gpu_ids": [],
            "reason": "halt_active",
            "summed_vram_disallowed": True,
        }
    if overall_stale or not gpu_rows:
        return {
            "required_vram_mb": required_mb,
            "fits_single_gpu": False,
            "eligible_gpu_ids": [],
            "reason": "stale_or_missing_telemetry",
            "summed_vram_disallowed": True,
        }

    eligible: list[str] = []
    hot_blocked = False
    fresh_seen = False
    for g in gpu_rows:
        if g["stale"]:
            continue
        fresh_seen = True
        free_mb = g["vram_free_mb"]
        if free_mb is None or free_mb < required_mb:
            continue
        if g["readiness"] == "hot" or g["thermal_status"] == "hot":
            hot_blocked = True
            continue
        if g["readiness"] not in ("ready", "warn"):
            continue
        eligible.append(g["id"])

    if not fresh_seen:
        reason = "stale_or_missing_telemetry"
    elif eligible:
        reason = "ok"
    elif hot_blocked:
        reason = "thermal_hot_blocked"
    else:
        reason = "no_single_gpu_has_sufficient_free_vram"

    return {
        "required_vram_mb": required_mb,
        "fits_single_gpu": bool(eligible),
        "eligible_gpu_ids": eligible,
        "reason": reason,
        "summed_vram_disallowed": True,
    }


def parse_required_vram_mb(
    raw_mb: Any = None,
    raw_gb: Any = None,
) -> tuple[bool, int | None, str]:
    """Validate optional required_vram_mb or required_vram_gb query params."""
    has_mb = raw_mb is not None and str(raw_mb).strip() != ""
    has_gb = raw_gb is not None and str(raw_gb).strip() != ""
    if has_mb and has_gb:
        return False, None, "specify_only_one_vram_unit"
    if not has_mb and not has_gb:
        return True, None, "ok"
    if has_mb:
        val = _finite_float(raw_mb)
        if val is None or val < 0 or val > float(MAX_REQUIRED_VRAM_MB):
            return False, None, "invalid_required_vram_mb"
        return True, int(round(val)), "ok"
    val_gb = _finite_float(raw_gb)
    if val_gb is None or val_gb < 0 or val_gb * 1024.0 > float(MAX_REQUIRED_VRAM_MB):
        return False, None, "invalid_required_vram_gb"
    return True, int(round(val_gb * 1024.0)), "ok"


class FleetRunwayEvaluator:
    """Zero-write, sub-millisecond read-only fleet runway evaluator over cached vitals."""

    def __init__(
        self,
        db: CavalierDB,
        *,
        snapshot_fn: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.db = db
        self._snapshot_fn = snapshot_fn or _read_cached_fleet_snapshot

    def evaluate(
        self,
        *,
        required_vram_mb: Any = None,
        required_vram_gb: Any = None,
    ) -> tuple[int, dict[str, Any]]:
        t0 = time.monotonic()

        ok_req, req_mb, req_err = parse_required_vram_mb(required_vram_mb, required_vram_gb)
        if not ok_req:
            return 400, {
                "ok": False,
                "error": req_err,
                "read_only": True,
                "zero_writes": True,
                "zero_wol": True,
            }

        # Read-only DB query (SELECT on system_state only)
        halted, halt_reason, _ = self.db.is_halted()

        # Read-only cached fleet_vitals snapshot (zero network, zero subprocess, zero sleep)
        snap = self._snapshot_fn() or {}
        raw_gpus = snap.get("gpus") if isinstance(snap.get("gpus"), list) else []
        top_gpu_age = _finite_float(snap.get("gpu_sample_age_secs"))
        top_gpu_age_clean = round(top_gpu_age, 2) if (top_gpu_age is not None and top_gpu_age >= 0.0) else None
        top_stale = is_sample_stale(top_gpu_age_clean)

        gpu_rows: list[dict[str, Any]] = []
        max_single_free_mb: int | None = None
        max_temp_c: float | None = None

        for idx, raw in enumerate(raw_gpus):
            if not isinstance(raw, dict):
                continue
            wid = _scrub_label(raw.get("worker_id"), max_len=64, fallback=f"worker-{idx}")
            gname = _scrub_label(raw.get("name"), max_len=64, fallback="gpu")
            gid = f"{wid}:gpu{idx}"
            obs = _scrub_label(raw.get("status") or "unknown", max_len=24, fallback="unknown").lower()

            g_age_raw = raw.get("sample_age_secs", top_gpu_age_clean)
            g_age_f = _finite_float(g_age_raw)
            g_age = round(g_age_f, 2) if (g_age_f is not None and g_age_f >= 0.0) else None
            g_stale = is_sample_stale(g_age) or (raw.get("stale") is True)

            temp_f = _finite_float(raw.get("temp_c"))
            temp_clean = round(temp_f, 1) if (temp_f is not None and 0.0 < temp_f < 150.0) else None
            free_mb = _nonneg_int(raw.get("vram_free_mb"))
            total_mb = _nonneg_int(raw.get("vram_total_mb"))

            if g_stale:
                thermal_status = "unknown"
                readiness = "unknown"
                free_reported: int | None = None
                temp_reported: float | None = None
            else:
                thermal_status = classify_thermal_status(temp_clean)
                temp_reported = temp_clean
                free_reported = free_mb
                if obs in ("sleeping", "asleep", "off", "s5", "offline", "suspended"):
                    readiness = "sleeping"
                elif obs not in ("active", "online", "awake", "idle"):
                    readiness = "unknown"
                elif thermal_status == "hot":
                    readiness = "hot"
                elif thermal_status == "warn":
                    readiness = "warn"
                else:
                    readiness = "ready"

                if temp_clean is not None and (max_temp_c is None or temp_clean > max_temp_c):
                    max_temp_c = temp_clean
                if free_mb is not None and readiness in ("ready", "warn"):
                    if max_single_free_mb is None or free_mb > max_single_free_mb:
                        max_single_free_mb = free_mb

            gpu_rows.append({
                "id": gid,
                "worker_id": wid,
                "name": gname,
                "observed_state": obs,
                "vram_free_mb": free_reported,
                "vram_total_mb": total_mb,
                "temp_c": temp_reported,
                "thermal_status": thermal_status,
                "sample_age_secs": g_age,
                "stale": g_stale,
                "readiness": readiness,
            })

        # Determine honest overall runway status (never fabricates "ready" on stale/empty telemetry)
        fresh_rows = [g for g in gpu_rows if not g["stale"]]
        if halted:
            overall_status = "blocked"
        elif top_stale or not fresh_rows:
            overall_status = "unknown"
        elif any(g["thermal_status"] == "hot" for g in fresh_rows):
            overall_status = "hot"
        elif any(g["thermal_status"] == "warn" for g in fresh_rows):
            overall_status = "warn"
        elif any(g["readiness"] == "ready" for g in fresh_rows):
            overall_status = "ready"
        elif all(g["readiness"] == "sleeping" for g in fresh_rows):
            overall_status = "sleeping"
        else:
            overall_status = "unknown"

        profiles: dict[str, dict[str, Any]] = {}
        for label, mb in DEFAULT_PROFILE_MB:
            profiles[label] = _evaluate_single_gpu_fit(
                gpu_rows,
                mb,
                halt_active=halted,
                overall_stale=top_stale or not fresh_rows,
            )

        job_fit = (
            _evaluate_single_gpu_fit(
                gpu_rows,
                req_mb,
                halt_active=halted,
                overall_stale=top_stale or not fresh_rows,
            )
            if req_mb is not None
            else None
        )

        colab_runway = _evaluate_colab_runway(
            snap.get("colab"),
            snap.get("colab_sample_age_secs"),
        )

        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 3)
        return 200, {
            "ok": True,
            "read_only": True,
            "zero_writes": True,
            "zero_wol": True,
            "cached_only": True,
            "status": overall_status,
            "halt_active": halted,
            "halt_reason": _scrub_label(halt_reason, max_len=120, fallback="") if halted else "",
            "thresholds": {
                "thermal_warn_c": THERMAL_WARN_C,
                "thermal_hot_c": THERMAL_HOT_C,
                "stale_sample_secs": int(STALE_SAMPLE_SECS),
                "colab_cu_floor": COLAB_CU_FLOOR,
            },
            "telemetry": {
                "gpu_sample_age_secs": top_gpu_age_clean,
                "stale": top_stale or not fresh_rows,
                "gpu_count": len(gpu_rows),
                "fresh_gpu_count": len(fresh_rows),
                "max_temp_c": max_temp_c,
                "max_single_gpu_free_mb": max_single_free_mb,
                "summed_vram_disallowed": True,
            },
            "gpus": gpu_rows,
            "profiles": profiles,
            "job_fit": job_fit,
            "colab": colab_runway,
            "elapsed_ms": elapsed_ms,
        }
