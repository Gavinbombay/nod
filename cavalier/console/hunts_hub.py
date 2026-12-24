"""Hardware hunt schedule bridge and Lemonade checklist (v45 REQ-35).

Research and tracking only. This module never submits a form, enters a giveaway,
or marks a prospect entered or won.
"""

from __future__ import annotations

import os
import re
import uuid
import urllib.parse
from pathlib import Path
from typing import Any

from .db import OPP_STATUSES, redact_private, strip_dashes

HUNT_TITLE = "Daily Morning Hardware Hunt"
DEFAULT_CRON = "30 8 * * *"
DEFAULT_ZONE = "America/St_Johns"
LEMONADE_PATH = Path(os.environ.get("CAVALIER_LEMONADE_SPEC", os.environ.get("CAVALIER_LEMONADE_BENCH_FILE", "data/lemonade-bench.md")))

HUNT_PROMPT = (
    "Daily morning hardware hunt for one person in Newfoundland, Canada. Research and tracking only.\n\n"
    "Read the hardware-hunt skill first. Look for official hardware giveaways, vendor developer challenges, "
    "and grants an individual in Canada can enter. Skip company-only, student-only, and wallet-gated programs.\n\n"
    "Call hunts_list_opportunities first and reuse the existing slug when a prospect is already tracked. "
    "File each real prospect with hunts_upsert_opportunity. Include title, slug when you know it, category "
    "(challenge, giveaway, grant, or watch), prize, deadline_nst in America/St_Johns, eligibility, official_url, "
    "rules_url, rules_verified, identity_track (personal or public_persona), blocker, next_step, niche_fit, and "
    "source_query. Status may only be new or watching.\n\n"
    "Never submit a form. Never enter a giveaway. Never follow an account. Never post. Never mark a prospect "
    "entered or won. Read official rules before you recommend entry. Keep public social actions separate until "
    "the operator approves them. Use identity_track personal for sweepstakes and vendor challenges. Use "
    "identity_track public_persona only for public hackathons, which stay paused unless the operator restarts them."
)

_CRON_RE = re.compile(r"^[0-9*,/\-]+(?:\s+[0-9*,/\-]+){4}$")
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_ZONE_RE = re.compile(r"^[A-Za-z0-9_+\-/]{1,64}$")
_spec_cache: dict[str, Any] = {"sig": None, "value": None}

_FALLBACK_SPEC: dict[str, Any] = {
    "title": "Lemonade Benchmark Checklist",
    "steps": [
        {"title": "Membership", "detail": "Confirm AMD AI Developer Program membership and the challenge form before any submission."},
        {"title": "Backend", "detail": "Point embeddings and reranking at Lemonade's OpenAI-compatible server on the AMD box."},
        {"title": "Stage 1 Baseline", "detail": "Report LoCoMo and LongMemEval R@10, MRR, and NDCG@10 for bge-small embeddings with no reranker."},
        {"title": "Reranker Shootout", "detail": "Compare bge-reranker-v2-m3, ms-marco-MiniLM-L6-v2, and the custom reranker. Record p50 and p95 latency and the R@10 gain."},
        {"title": "Placement", "detail": "Run each model on the AMD NPU, the iGPU, and the CPU."},
        {"title": "Zero VRAM", "detail": "Keep discrete GPU memory at 0 bytes on the memory path."},
        {"title": "Receipts", "detail": "Keep the summary JSON, per-question traces, SHA-256 manifest, and a short screen recording. Do not draft an entry until the custom reranker is done and the operator approves the angle."},
    ],
    "checks": [
        "Official challenge page read",
        "Lemonade rerank route confirmed, or the gap is part of the entry",
        "CPU, NPU, RAM, OS, and Lemonade version recorded",
        "Custom reranker finished before any draft entry",
        "No submission until the operator approves the angle",
    ],
}


def opportunity_counts(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def n(pred) -> int:
        return sum(1 for row in rows if pred(str(row.get("status") or "")))

    by_status = {name: n(lambda status, name=name: status == name) for name in OPP_STATUSES}
    return {
        "all": len(rows),
        "active": n(lambda status: status != "passed"),
        "needs_action": n(lambda status: status in ("new", "needs_account", "ready")),
        "watching": by_status["watching"],
        "entered": by_status["entered"] + by_status["won"],
        "passed": by_status["passed"],
        "by_status": by_status,
    }


def _md_inline(text: str) -> str:
    cleaned = redact_private(strip_dashes(text))
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = cleaned.replace("**", "").replace("`", "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _parse_lemonade(raw: str) -> dict[str, Any] | None:
    lines = redact_private(strip_dashes(raw)).splitlines()
    sections: list[dict[str, str]] = []
    title = ""
    buf: list[str] = []

    def flush() -> None:
        nonlocal title, buf
        if title:
            detail = _md_inline(" ".join(buf))
            heading = _md_inline(title)
            if heading and heading.lower() != "lemonade benchmark spec" and detail:
                sections.append({"title": heading[:120], "detail": detail[:480]})
        title = ""
        buf = []

    for line in lines:
        if line.startswith("#"):
            flush()
            title = line.lstrip("#").strip()
        else:
            buf.append(line)
    flush()
    if len(sections) < 3:
        return None
    checks: list[str] = []
    for section in sections:
        sentence = section["detail"].split(". ")[0].strip().rstrip(".")
        if len(sentence) > 12:
            checks.append(sentence[:180])
    return {"title": "Lemonade Benchmark Checklist", "steps": sections[:12], "checks": checks[:12]}


def lemonade_spec() -> dict[str, Any]:
    """Structured checklist from LEMONADE-BENCH.md, or a calm fallback if it is missing."""
    path = Path(os.environ.get("CAVALIER_LEMONADE_SPEC", str(LEMONADE_PATH)))
    try:
        st = path.stat()
        sig = (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        sig = ("missing", str(path))
        spec = dict(_FALLBACK_SPEC)
        spec["steps"] = [dict(step) for step in _FALLBACK_SPEC["steps"]]
        spec["checks"] = list(_FALLBACK_SPEC["checks"])
        _spec_cache["sig"] = sig
        _spec_cache["value"] = spec
        return spec
    if _spec_cache.get("sig") == sig and isinstance(_spec_cache.get("value"), dict):
        return _spec_cache["value"]
    try:
        parsed = _parse_lemonade(path.read_text(encoding="utf-8"))
    except OSError:
        parsed = None
    spec = parsed or {
        "title": _FALLBACK_SPEC["title"],
        "steps": [dict(step) for step in _FALLBACK_SPEC["steps"]],
        "checks": list(_FALLBACK_SPEC["checks"]),
    }
    _spec_cache["sig"] = sig
    _spec_cache["value"] = spec
    return spec


def _cron_ok(cron: str) -> bool:
    return bool(_CRON_RE.fullmatch(cron.strip()))


def _zone_ok(zone: str) -> bool:
    return bool(zone and _ZONE_RE.fullmatch(zone) and "/" in zone)


def _schedule_id(raw: Any) -> str:
    text = str(raw or "").strip()
    return text if _UUID_RE.fullmatch(text) else ""


def _nod():
    from .nod_bridge import nod_api
    return nod_api


def _rows_from_list(data: Any) -> list[dict[str, Any]] | None:
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if isinstance(data, dict):
        for key in ("schedules", "items"):
            rows = data.get(key)
            if isinstance(rows, list):
                return [row for row in rows if isinstance(row, dict)]
    return None


def _public_schedule(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    sid = _schedule_id(row.get("id"))
    if not sid:
        return None
    revision = row.get("revision")
    try:
        revision_n = int(revision) if revision is not None else 0
    except (TypeError, ValueError):
        revision_n = 0
    next_run = row.get("nextRun")
    return {
        "id": sid,
        "title": redact_private(str(row.get("title") or HUNT_TITLE))[:160],
        "enabled": bool(row.get("enabled")),
        "cron": redact_private(str(row.get("cron") or ""))[:80],
        "timeZone": redact_private(str(row.get("timeZone") or DEFAULT_ZONE))[:64],
        "nextRun": redact_private(str(next_run))[:40] if isinstance(next_run, str) and next_run else None,
        "revision": revision_n,
    }


def _public_run(row: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in ("id", "status", "createdAt", "scheduledFor", "title"):
        if key not in row or row.get(key) is None:
            continue
        value = row.get(key)
        out[key] = redact_private(str(value))[:180] if isinstance(value, str) else value
    return out


def _find_hunt(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    for row in rows:
        if str(row.get("title") or "").strip() == HUNT_TITLE:
            return row
    return None


def _recent_runs(schedule_id: str) -> list[dict[str, Any]]:
    if not schedule_id:
        return []
    try:
        query = urllib.parse.urlencode({"limit": "5", "scheduleId": schedule_id})
        status, data = _nod()("GET", f"/api/schedule-runs?{query}", timeout=6.0)
    except Exception:
        return []
    if status != 200:
        return []
    runs: list[Any]
    if isinstance(data, dict) and isinstance(data.get("runs"), list):
        runs = data["runs"]
    elif isinstance(data, list):
        runs = data
    else:
        runs = []
    return [_public_run(row) for row in runs if isinstance(row, dict)][:5]


def _offline(error: str = "nod_offline", message: str = "Nod is offline.") -> dict[str, Any]:
    return {"connected": False, "schedule": None, "recent_runs": [], "ok": False, "error": error, "message": message}


def get_hunt_schedule() -> dict[str, Any]:
    """Return the morning hunt schedule. Never raises when Nod is offline."""
    try:
        status, data = _nod()("GET", "/api/schedules", timeout=6.0)
    except Exception:
        return {"connected": False, "schedule": None, "recent_runs": []}
    rows = _rows_from_list(data) if status == 200 else None
    if rows is None:
        return {"connected": False, "schedule": None, "recent_runs": []}
    found = _find_hunt(rows)
    public = _public_schedule(found) if found else None
    recent = _recent_runs(public["id"]) if public else []
    return {"connected": True, "schedule": public, "recent_runs": recent}


def ensure_or_toggle_hunt_schedule(
    enabled: bool = True,
    cron: str = DEFAULT_CRON,
    time_zone: str = DEFAULT_ZONE,
) -> dict[str, Any]:
    """Create the morning hunt if missing, or pause and resume it with {enabled}."""
    if not isinstance(enabled, bool):
        return {**_offline("invalid_enabled", "enabled must be true or false"), "connected": False}
    cron = (cron or DEFAULT_CRON).strip()
    if not _cron_ok(cron):
        return {**_offline("invalid_cron", "Cron must be five fields, for example 30 8 * * *."), "connected": False}
    zone = (time_zone or DEFAULT_ZONE).strip()
    if not _zone_ok(zone):
        zone = DEFAULT_ZONE
    try:
        status, data = _nod()("GET", "/api/schedules", timeout=8.0)
    except Exception:
        return _offline()
    rows = _rows_from_list(data) if status == 200 else None
    if rows is None:
        message = "Nod schedules are unavailable."
        if isinstance(data, dict) and data.get("message"):
            message = redact_private(str(data.get("message")))[:240]
        return _offline("nod_unavailable", message)

    found = _find_hunt(rows)
    if found is None:
        body = {
            "kind": "recurring",
            "cron": cron,
            "timeZone": zone,
            "title": HUNT_TITLE,
            "prompt": strip_dashes(HUNT_PROMPT),
        }
        try:
            created_status, created = _nod()("POST", "/api/schedules", body=body, timeout=15.0)
        except Exception:
            return _offline()
        if created_status not in (200, 201) or not isinstance(created, dict) or not _schedule_id(created.get("id")):
            message = "Could not create the morning hunt schedule."
            if isinstance(created, dict) and created.get("message"):
                message = redact_private(str(created.get("message")))[:300]
            return {"ok": False, "connected": True, "schedule": None, "recent_runs": [], "error": "schedule_create_failed", "message": message}
        found = created
        if enabled is False:
            patched = _patch_enabled(str(found.get("id")), False)
            if not patched.get("ok"):
                return patched
            found = patched["raw"]
    else:
        if bool(found.get("enabled")) != enabled:
            patched = _patch_enabled(str(found.get("id")), enabled)
            if not patched.get("ok"):
                public = _public_schedule(found)
                return {
                    "ok": False,
                    "connected": True,
                    "schedule": public,
                    "recent_runs": [],
                    "error": patched.get("error") or "schedule_update_failed",
                    "message": patched.get("message") or "Could not update the morning hunt schedule.",
                }
            found = patched["raw"]
    public = _public_schedule(found)
    if not public:
        return {"ok": False, "connected": True, "schedule": None, "recent_runs": [], "error": "schedule_missing", "message": "Nod did not return a hunt schedule id."}
    return {"ok": True, "connected": True, "schedule": public, "recent_runs": _recent_runs(public["id"])}


def _patch_enabled(schedule_id: str, enabled: bool) -> dict[str, Any]:
    sid = _schedule_id(schedule_id)
    if not sid:
        return {"ok": False, "error": "schedule_missing", "message": "Hunt schedule id is not valid.", "raw": None}
    try:
        status, data = _nod()("PATCH", f"/api/schedules/{sid}", body={"enabled": enabled}, timeout=12.0)
    except Exception:
        return {"ok": False, "error": "nod_offline", "message": "Nod is offline.", "raw": None}
    if status != 200 or not isinstance(data, dict):
        message = "Could not update the morning hunt schedule."
        if isinstance(data, dict) and data.get("message"):
            message = redact_private(str(data.get("message")))[:300]
        return {"ok": False, "error": "schedule_update_failed", "message": message, "raw": data if isinstance(data, dict) else None}
    return {"ok": True, "raw": data}


def run_hunt_schedule_now() -> dict[str, Any]:
    """Ensure the morning hunt exists, then start one Nod run. Does not enter any giveaway."""
    ensured = ensure_or_toggle_hunt_schedule(enabled=True)
    schedule = ensured.get("schedule") if isinstance(ensured.get("schedule"), dict) else None
    schedule_id = schedule.get("id") if schedule else None
    if not ensured.get("ok") or not schedule_id:
        return {
            "ok": False,
            "schedule_id": schedule_id,
            "run": {},
            "error": ensured.get("error") or "schedule_missing",
            "message": ensured.get("message") or "Morning hunt schedule is unavailable.",
        }
    try:
        revision = int(schedule.get("revision"))
    except (TypeError, ValueError):
        revision = 0
    body = {"requestId": str(uuid.uuid4()), "expectedRevision": revision}
    try:
        status, data = _nod()("POST", f"/api/schedules/{schedule_id}/run", body=body, timeout=20.0)
    except Exception:
        return {"ok": False, "schedule_id": schedule_id, "run": {}, "error": "nod_offline", "message": "Nod is offline."}
    if status not in (200, 201) or not isinstance(data, dict):
        message = "Could not start the morning hunt."
        if isinstance(data, dict) and data.get("message"):
            message = redact_private(str(data.get("message")))[:300]
        return {"ok": False, "schedule_id": schedule_id, "run": {}, "error": "run_failed", "message": message, "http_status": status}
    active = data.get("activeRun") if isinstance(data.get("activeRun"), dict) else {}
    run = {
        "id": data.get("id"),
        "turnId": data.get("turnId") or active.get("turnId"),
        "status": data.get("status") or active.get("status"),
    }
    if active:
        run["activeRun"] = {"turnId": active.get("turnId"), "status": active.get("status")}
    return {"ok": True, "schedule_id": schedule_id, "run": run}
