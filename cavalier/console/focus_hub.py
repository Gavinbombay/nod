"""v46 Focus Keeper: daily goals, Streamline project lanes, and the 6-rule health check.

Streamline is read-only. Missing or unreadable databases degrade to an empty project list.
Nothing here writes outside the Cavalier MFD database, and nothing here restarts a service.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

NST = ZoneInfo("America/St_Johns")
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
STAGES = ("D", "I", "T", "A", "L")
LANES = ("active", "blocked", "next", "watching", "shipped")
PRIORITIES = ("P0", "P1", "P2")
OWNERS = ("agy", "cavalier", "shared")
GOAL_STATUSES = ("open", "done", "dropped")
WIP_CAP = 2

FOCUS_RULES = (
    "Cap active WIP at 1 primary bet plus at most 1 secondary track.",
    "Subtract before adding.",
    "Keep 70 to 80 percent of time on finished output.",
    "Polish Tier 1 public craft. 80 percent is enough on Tier 2 internal glue.",
    "Spend 15 minutes each week pruning anything quiet for 14 days.",
    "Judge by finished output or simplification.",
)

_LANE_RANK = {name: i for i, name in enumerate(LANES)}
_PRI_RANK = {name: i for i, name in enumerate(PRIORITIES)}


def nst_today() -> str:
    return datetime.now(NST).strftime("%Y-%m-%d")


def streamline_db_path() -> Path:
    return Path(os.environ.get("CAVALIER_STREAMLINE_DB", "/var/lib/streamline/streamline.sqlite3"))


def _clean_text(value: Any, limit: int) -> str:
    text = str(value or "")
    text = text.replace("\u2014", " - ").replace("\u2013", " - ")
    text = " ".join(text.split())
    return text[:limit]


def _open_ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
    conn.row_factory = sqlite3.Row
    return conn


def read_streamline_projects(path: Path | None = None) -> tuple[list[dict[str, Any]], bool]:
    """Return (projects, online). online is False when the database cannot be read."""
    db_path = path or streamline_db_path()
    if not db_path.is_file():
        return [], False
    try:
        conn = _open_ro(db_path)
    except sqlite3.Error:
        return [], False
    try:
        projects = [dict(r) for r in conn.execute(
            "SELECT project_id, title, state, risk, difficulty, plan_locked_rev, created_at "
            "FROM trio_projects ORDER BY project_id"
        )]
        counts: dict[str, dict[str, int]] = {}
        for row in conn.execute(
            "SELECT project_id, stage, COUNT(*) AS c FROM requirement_rows GROUP BY project_id, stage"
        ):
            pid = str(row["project_id"])
            stage = str(row["stage"] or "")
            bucket = counts.setdefault(pid, {s: 0 for s in STAGES})
            if stage in bucket:
                bucket[stage] += int(row["c"])
    except sqlite3.Error:
        return [], False
    finally:
        conn.close()
    out: list[dict[str, Any]] = []
    for raw in projects:
        pid = str(raw.get("project_id") or "")
        if not SLUG_RE.fullmatch(pid):
            continue
        stages = counts.get(pid) or {s: 0 for s in STAGES}
        out.append({
            "project_id": pid,
            "title": _clean_text(raw.get("title") or pid, 180),
            "state": _clean_text(raw.get("state") or "", 40),
            "stages": stages,
            "stage_total": int(sum(stages.values())),
        })
    return out, True


def default_lane(project: dict[str, Any]) -> dict[str, str]:
    pid = str(project.get("project_id") or "")
    state = str(project.get("state") or "")
    if pid == "thaladex-rerank-nano-colab":
        return {"lane": "active", "priority": "P0", "owner_lane": "agy", "blocker": "", "notes": ""}
    if pid == "cavalier-nod-mfd":
        return {"lane": "active", "priority": "P1", "owner_lane": "shared", "blocker": "", "notes": ""}
    if state == "DOC_PENDING_OWNER":
        return {"lane": "blocked", "priority": "P1", "owner_lane": "agy", "blocker": "Waiting on sign-off.", "notes": ""}
    if state == "DONE":
        return {"lane": "shipped", "priority": "P2", "owner_lane": "shared", "blocker": "", "notes": ""}
    return {"lane": "watching", "priority": "P2", "owner_lane": "agy", "blocker": "", "notes": ""}


def merge_projects(projects: list[dict[str, Any]], overrides: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for project in projects:
        base = default_lane(project)
        ov = overrides.get(project["project_id"])
        overridden = bool(ov)
        if ov:
            base = {
                "lane": ov.get("lane") or base["lane"],
                "priority": ov.get("priority") or base["priority"],
                "owner_lane": ov.get("owner_lane") or base["owner_lane"],
                "blocker": ov.get("blocker") if ov.get("blocker") is not None else base["blocker"],
                "notes": ov.get("notes") or "",
            }
        row = dict(project)
        row.update(base)
        row["overridden"] = overridden
        merged.append(row)
    merged.sort(key=lambda r: (_LANE_RANK.get(r["lane"], 9), _PRI_RANK.get(r["priority"], 9), r["project_id"]))
    return merged


def _lemonade_blocked(hunts: list[dict[str, Any]]) -> bool:
    for row in hunts:
        if not isinstance(row, dict):
            continue
        if str(row.get("status") or "") != "needs_account":
            continue
        slug = str(row.get("slug") or "")
        title = str(row.get("title") or "").lower()
        if slug == "amd-lemonade-challenge" or "lemonade" in title:
            return True
    return False


def focus_health(projects: list[dict[str, Any]], hunts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """6-rule health from episode:13. active_count is lane == active. Cap is 2."""
    active = [p for p in projects if p.get("lane") == "active"]
    pending = [p for p in projects if str(p.get("state") or "") == "DOC_PENDING_OWNER"]
    active_count = len(active)
    over = active_count > WIP_CAP
    nudges: list[str] = []
    if over:
        nudges.append(
            f"Active WIP is {active_count} of {WIP_CAP}. Cap is one primary bet plus one secondary track."
        )
    if pending:
        noun = "project is" if len(pending) == 1 else "projects are"
        nudges.append(f"{len(pending)} {noun} waiting on your sign-off.")
    if _lemonade_blocked(hunts or []):
        nudges.append("AMD Lemonade is blocked on an account. Hardware Hunts marked needs_account are holding track 1.")
    return {
        "active_count": active_count,
        "wip_cap": WIP_CAP,
        "wip_over_cap": over,
        "nudges": nudges[:2],
        "rules": list(FOCUS_RULES),
    }


def build_snapshot(db: Any, path: Path | None = None) -> dict[str, Any]:
    projects_raw, online = read_streamline_projects(path)
    overrides = db.list_project_priorities()
    projects = merge_projects(projects_raw, overrides)
    try:
        hunts = db.list_opportunities()
    except Exception:
        hunts = []
    return {
        "ok": True,
        "date_nst": nst_today(),
        "streamline_online": online,
        "goals": db.list_daily_goals(nst_today()),
        "projects": projects,
        "focus_health": focus_health(projects, hunts),
    }


def create_goal(db: Any, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    title = _clean_text((body or {}).get("title"), 180)
    if not title:
        return 400, {"ok": False, "error": "invalid_goal", "message": "A goal title is required."}
    project_id = _clean_text((body or {}).get("project_id"), 80)
    if project_id and not SLUG_RE.fullmatch(project_id):
        return 400, {"ok": False, "error": "invalid_project", "message": "project_id must be a lowercase slug."}
    row = db.create_daily_goal(title, project_id, nst_today())
    db.log_audit("FOCUS_GOAL_CREATE", str(row["id"]), title[:160])
    return 200, {"ok": True, "goal": row}


def update_goal(db: Any, goal_id: int, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    status = _clean_text((body or {}).get("status"), 20)
    if status not in GOAL_STATUSES:
        return 400, {"ok": False, "error": "invalid_status", "message": "Status must be open, done, or dropped."}
    row = db.update_daily_goal_status(goal_id, status)
    if row is None:
        return 404, {"ok": False, "error": "not_found", "message": "Daily goal not found."}
    db.log_audit("FOCUS_GOAL_UPDATE", str(goal_id), status)
    return 200, {"ok": True, "goal": row}


def update_project(db: Any, project_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if not SLUG_RE.fullmatch(project_id or ""):
        return 400, {"ok": False, "error": "invalid_project", "message": "project_id must be a lowercase slug."}
    known, online = read_streamline_projects()
    if online and not any(p["project_id"] == project_id for p in known):
        return 404, {"ok": False, "error": "not_found", "message": "That project is not in Streamline."}
    body = body or {}
    lane = _clean_text(body.get("lane") or "watching", 20)
    priority = _clean_text(body.get("priority") or "P2", 4)
    owner = _clean_text(body.get("owner_lane") or "agy", 20)
    if lane not in LANES:
        return 400, {"ok": False, "error": "invalid_lane", "message": "Lane must be active, blocked, next, watching, or shipped."}
    if priority not in PRIORITIES:
        return 400, {"ok": False, "error": "invalid_priority", "message": "Priority must be P0, P1, or P2."}
    if owner not in OWNERS:
        return 400, {"ok": False, "error": "invalid_owner", "message": "Owner lane must be agy, cavalier, or shared."}
    blocker = _clean_text(body.get("blocker"), 500)
    notes = _clean_text(body.get("notes"), 500)
    row = db.upsert_project_priority(project_id, lane, priority, owner, blocker, notes)
    db.log_audit("FOCUS_PROJECT", project_id, f"lane={lane} priority={priority} owner={owner}")
    return 200, {"ok": True, "project": row}


HANDOFF_DIR = Path(os.environ.get("CAVALIER_HANDOFF_DIR", os.environ.get("CAVALIER_HANDOFF_DIR", "data/handoff")))
_PRIVATE_IP_RE = re.compile(
    r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}|127\.0\.0\.1(?::\d+)?)\b"
)
_SECRET_RE = re.compile(
    r"(?:Bearer\s+[A-Za-z0-9._-]{12,}|(?:sk|ghp|gho|xoxb|xoxp|AIza)[A-Za-z0-9_-]{12,}|\b[a-f0-9]{32,64}\b|(?:api_?key|token|secret|password)\s*[:=]\s*\S+)",
    re.IGNORECASE,
)
_DATE_IN_NAME_RE = re.compile(r"(20\d{2})(\d{2})(\d{2})")
_SKIP_HANDOFF_PREFIXES = ("lan-static-ip", "vps-audit", "vps-cleanup", "grokbot")


def _sanitize_report_text(text: Any, limit: int = 320) -> str:
    s = str(text or "")
    s = s.replace("\u2014", ", ").replace("\u2013", "-")
    s = _SECRET_RE.sub("[redacted]", s)
    s = _PRIVATE_IP_RE.sub("[lan]", s)
    s = re.sub(r"\b" + "j" + "arvis" + r"\b", "assistant", s, flags=re.IGNORECASE)
    s = re.sub(r"[#`*]+", " ", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = " ".join(s.split())
    return s[:limit]


def read_agy_progress_reports(handoff_dir: Path | None = None, limit: int = 12) -> list[dict[str, Any]]:
    """Read recent sanitized AGY / coding-lane progress reports from <handoff-dir>"""
    root = Path(handoff_dir) if handoff_dir is not None else HANDOFF_DIR
    if not root.is_dir():
        return []
    candidates: list[tuple[float, Path]] = []
    try:
        for entry in root.iterdir():
            if not entry.is_file():
                continue
            low = entry.name.lower()
            if not (low.endswith(".md") or low.endswith(".json")):
                continue
            if any(low.startswith(pfx) for pfx in _SKIP_HANDOFF_PREFIXES):
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            if st.st_size <= 0 or st.st_size > 512 * 1024:
                continue
            candidates.append((st.st_mtime, entry))
    except OSError:
        return []

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    out: list[dict[str, Any]] = []
    for mtime, p in candidates[: max(1, min(30, int(limit or 12)))]:
        kind = "json" if p.suffix.lower() == ".json" else "markdown"
        title = p.stem.replace("-", " ").replace("_", " ").strip()
        summary = ""
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")[:16384]
            if kind == "markdown":
                lines = [ln.strip() for ln in raw.splitlines()]
                for ln in lines:
                    if ln.startswith("# "):
                        title = ln[2:].strip()
                        break
                body_lines = [
                    ln for ln in lines
                    if ln and not ln.startswith("#") and not ln.startswith("```") and not ln.startswith("---") and not ln.startswith("|")
                ]
                summary = " ".join(body_lines[:3])
            else:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    if obj.get("title"):
                        title = str(obj["title"])
                    if obj.get("summary"):
                        summary = str(obj["summary"])
                    else:
                        keys = [str(k) for k in list(obj.keys())[:6]]
                        summary = f"Structured report with fields: {', '.join(keys)}"
                elif isinstance(obj, list):
                    summary = f"Structured report with {len(obj)} entries."
        except Exception:
            summary = "Progress report available."

        m_date = _DATE_IN_NAME_RE.search(p.name)
        updated_iso = datetime.fromtimestamp(mtime, tz=NST).strftime("%Y-%m-%dT%H:%M:%S%z")
        date_str = f"{m_date.group(1)}-{m_date.group(2)}-{m_date.group(3)}" if m_date else updated_iso[:10]
        safe_stem = _sanitize_report_text(p.stem, 80)
        out.append({
            "id": safe_stem.lower()[:80],
            "filename": _sanitize_report_text(p.name, 120),
            "title": _sanitize_report_text(title, 140) or safe_stem,
            "date": date_str,
            "updated_at": updated_iso,
            "summary": _sanitize_report_text(summary, 320),
            "kind": kind,
        })
    return out


def build_projects_board(
    db: Any,
    path: Path | None = None,
    handoff_dir: Path | None = None,
    report_limit: int = 12,
) -> dict[str, Any]:
    """Merged Streamline Trio+ projects board + sanitized AGY progress reports."""
    snap = build_snapshot(db, path=path)
    reports = read_agy_progress_reports(handoff_dir=handoff_dir, limit=report_limit)
    projects = snap.get("projects") or []
    snap["agy_reports"] = reports
    snap["summary"] = {
        "active_projects": sum(1 for p in projects if p.get("lane") == "active"),
        "total_projects": len(projects),
        "reports_count": len(reports),
    }
    return snap
