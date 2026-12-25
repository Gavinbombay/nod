"""v47 Unified Morning Command Brief: one fast, zero-LLM read of the whole deck.

Four live sections, all read-only:
  1. Focus & WIP        active WIP vs the cap of 2, P0/P1 project names, open daily goals, nudges
  2. Hardware Hunts     top ready / needs_account prospects, soonest NST deadline, hunt schedule
  3. Updates & Hygiene  stale CLI and n8n drift, NUC disk %, any watched service that is not active
  4. Social Queue       pending Studio drafts, Inbox mentions, Comms approvals waiting on the operator

Slow sources (Nod schedule, the CLI staleness scan, the LAYA 140T gate) run in parallel under a
short deadline. A source that misses the deadline or is offline becomes a calm "unavailable" note;
the brief itself never fails and never calls an LLM. The `card` payload is HudDirector compatible
(`show_card`, kind "brief") and is sanitized again by validate_hud_directive before projection.
"""

from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import date, datetime, timezone
from typing import Any, Callable

from . import focus_hub
from .evidence_composer import _case_display_title, scrub_evidence_text

BRIEF_TITLE = "Morning Command Brief"
SLOW_DEADLINE_SECS = 2.5
DISK_WARN_PCT = 80.0
STALE_DOSSIER_HOURS = 24.0
MAX_ITEMS = 5
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_DATE_RE = re.compile(r"\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?,?\s+(\d{4})\b", re.IGNORECASE)
_DASHES = re.compile("[\\u2010\\u2011\\u2012\\u2013\\u2014\\u2015\\u2212]")

# The pool is shared and small. Workers that outlive the deadline finish in the background and
# warm their own caches (the updates scan caches for 10 minutes), so the next brief is instant.
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="cav-brief")
_pool_lock = threading.Lock()


def _clean(text: Any, limit: int) -> str:
    s = _DASHES.sub("-", str(text or ""))
    s = " ".join(s.split())
    return s if len(s) <= limit else s[: limit - 3].rstrip() + "..."


def parse_deadline(text: Any) -> date | None:
    """First 'D Mon YYYY' date inside a free-text NST deadline, else None."""
    m = _DATE_RE.search(str(text or ""))
    if not m:
        return None
    try:
        return date(int(m.group(3)), _MONTHS[m.group(2)[:3].lower()], int(m.group(1)))
    except (KeyError, ValueError):
        return None


def _gather_slow(jobs: dict[str, Callable[[], Any]], deadline: float) -> dict[str, Any]:
    """Run slow readers in parallel. Missing the deadline or raising gives None for that key."""
    with _pool_lock:
        futures = {name: _pool.submit(fn) for name, fn in jobs.items()}
    out: dict[str, Any] = {}
    end = time.monotonic() + deadline
    for name, fut in futures.items():
        try:
            out[name] = fut.result(timeout=max(0.0, end - time.monotonic()))
        except FutureTimeout:
            out[name] = None
        except Exception:
            out[name] = None
    return out


# ---------------------------------------------------------------------------
# Section builders (pure functions over already-fetched data; easy to unit test)
# ---------------------------------------------------------------------------
def focus_section(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    snap = snapshot if isinstance(snapshot, dict) else {}
    projects = [p for p in (snap.get("projects") or []) if isinstance(p, dict)]
    health = snap.get("focus_health") if isinstance(snap.get("focus_health"), dict) else {}
    active = [p for p in projects if p.get("lane") == "active"]
    top = [p for p in active if p.get("priority") in ("P0", "P1")]
    top.sort(key=lambda p: (str(p.get("priority")), str(p.get("project_id"))))
    goals = [g for g in (snap.get("goals") or []) if isinstance(g, dict)]
    open_goals = [g for g in goals if str(g.get("status") or "open") == "open"]
    cap = int(health.get("wip_cap") or focus_hub.WIP_CAP)
    count = int(health.get("active_count") if health.get("active_count") is not None else len(active))
    return {
        "available": bool(snap),
        "wip_active": count,
        "wip_cap": cap,
        "wip_over_cap": count > cap,
        "priority_projects": [
            {"project_id": str(p.get("project_id") or ""), "title": _clean(p.get("title") or p.get("project_id"), 60),
             "short": _clean(str(p.get("title") or p.get("project_id") or "").split(":")[0], 32),
             "priority": str(p.get("priority") or "")}
            for p in top[:4]
        ],
        "goals_open": len(open_goals),
        "goals_total": len(goals),
        "nudges": [_clean(n, 160) for n in (health.get("nudges") or [])][:2],
        "streamline_online": bool(snap.get("streamline_online")),
    }


def hunts_section(rows: list[dict[str, Any]] | None, schedule: dict[str, Any] | None, today: date | None = None) -> dict[str, Any]:
    today = today or datetime.now(focus_hub.NST).date()
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    actionable = [r for r in rows if r.get("status") in ("ready", "needs_account")]
    actionable.sort(key=lambda r: (0 if r.get("status") == "ready" else 1, int(r.get("rank") or 99), str(r.get("slug") or "")))
    soonest: dict[str, Any] | None = None
    for r in rows:
        if r.get("status") in ("passed", "entered", "won"):
            continue
        d = parse_deadline(r.get("deadline_nst"))
        if d is None or d < today:
            continue
        if soonest is None or d < soonest["date"]:
            soonest = {"date": d, "title": _clean(r.get("title"), 60), "slug": str(r.get("slug") or "")}
    sched_raw = schedule if isinstance(schedule, dict) else None
    sched = sched_raw.get("schedule") if sched_raw and isinstance(sched_raw.get("schedule"), dict) else None
    return {
        "available": True,
        "ready": sum(1 for r in rows if r.get("status") == "ready"),
        "needs_account": sum(1 for r in rows if r.get("status") == "needs_account"),
        "top": [
            {"slug": str(r.get("slug") or ""), "title": _clean(r.get("title"), 60), "status": str(r.get("status") or ""),
             "deadline_nst": _clean(r.get("deadline_nst"), 60)}
            for r in actionable[:3]
        ],
        "soonest_deadline": (
            {"title": soonest["title"], "slug": soonest["slug"], "date": soonest["date"].isoformat(),
             "days_left": (soonest["date"] - today).days}
            if soonest else None
        ),
        "schedule": {
            "connected": bool(sched_raw and sched_raw.get("connected")),
            "enabled": bool(sched and sched.get("enabled")),
            "next_run": sched.get("nextRun") if sched else None,
        },
    }


def updates_section(scan: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(scan, dict) or not scan.get("tier1") and not scan.get("tier2"):
        return {"available": False, "stale": [], "stale_count": 0, "disk_pct": None, "disk_warn": False,
                "services_down": [], "cached": False}
    stale: list[str] = []
    for row in scan.get("tier1") or []:
        if isinstance(row, dict) and row.get("drift") is True:
            stale.append(_clean(row.get("label") or row.get("id"), 32))
    tier2 = scan.get("tier2") if isinstance(scan.get("tier2"), dict) else {}
    n8n = tier2.get("n8n") if isinstance(tier2.get("n8n"), dict) else {}
    if n8n.get("drift") is True:
        stale.append("n8n")
    down: list[dict[str, str]] = []
    for svc in tier2.get("services") or []:
        if isinstance(svc, dict) and str(svc.get("state") or "") != "active":
            down.append({"label": _clean(svc.get("label") or svc.get("id"), 32), "state": _clean(svc.get("state") or "unknown", 16)})
    nod = tier2.get("cavalier_nod") if isinstance(tier2.get("cavalier_nod"), dict) else {}
    if nod.get("state") and nod.get("state") != "active":
        down.append({"label": "Cavalier Nod", "state": _clean(nod.get("state"), 16)})
    hyg = scan.get("hygiene") if isinstance(scan.get("hygiene"), dict) else {}
    disk = hyg.get("disk") if isinstance(hyg.get("disk"), dict) else {}
    pct = disk.get("pct")
    try:
        pct = round(float(pct), 1) if pct is not None else None
    except (TypeError, ValueError):
        pct = None
    return {
        "available": True,
        "stale": stale,
        "stale_count": len(stale),
        "n8n": {"installed": n8n.get("installed"), "latest": n8n.get("latest"), "drift": n8n.get("drift")},
        "disk_pct": pct,
        "disk_warn": bool(pct is not None and pct >= DISK_WARN_PCT),
        "services_down": down,
        "cached": bool(scan.get("cached")),
    }


def social_section(badges: dict[str, Any] | None, pending_comms: int | None) -> dict[str, Any]:
    b = badges if isinstance(badges, dict) else {}
    studio = int(b.get("studio") or 0)
    inbox = int(b.get("inbox") or 0)
    comms = int(pending_comms or 0)
    return {
        "available": bool(b) or pending_comms is not None,
        "studio_drafts": studio,
        "inbox_mentions": inbox,
        "comms_pending": comms,
        "scout_waiting": int(b.get("scout") or 0),
        "queued": int(b.get("queued") or 0),
        "waiting_total": studio + inbox + comms,
    }


def _parse_utc_ts(raw: Any) -> datetime | None:
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def ops_section(
    cases: list[dict[str, Any]] | None,
    pulses: list[dict[str, Any]] | None,
    power_status: dict[str, Any] | None,
    *,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Read-only Operations & Attention section: dossiers, quiet skips, sleeping rigs, thermal guard."""
    now = now_utc or datetime.now(timezone.utc)
    case_rows = [c for c in (cases or []) if isinstance(c, dict)]
    pulse_rows = [p for p in (pulses or []) if isinstance(p, dict)]
    pwr = power_status if isinstance(power_status, dict) else {}

    open_count = 0
    staged_count = 0
    stale_dossiers: list[dict[str, Any]] = []
    for c in case_rows:
        st = str(c.get("status") or "").upper()
        if st == "OPEN":
            open_count += 1
        elif st in ("STAGED", "APPROVED_STAGED"):
            staged_count += 1
        if st in ("OPEN", "STAGED"):
            ts = _parse_utc_ts(c.get("updated_at") or c.get("created_at"))
            if ts is not None:
                age_h = (now - ts).total_seconds() / 3600.0
                if age_h >= STALE_DOSSIER_HOURS:
                    stale_dossiers.append({
                        "case_id": scrub_evidence_text(c.get("id") or "", 64),
                        "title": _case_display_title(c, 100),
                        "status": st,
                        "age_hours": round(age_h, 1),
                        "verdict": scrub_evidence_text(c.get("verdict") or "", 40),
                        "target_tab": "automations",
                    })
    stale_dossiers.sort(key=lambda x: (-float(x["age_hours"]), str(x["case_id"])))
    stale_dossiers = stale_dossiers[:10]

    quiet_skips = 0
    for p in pulse_rows:
        if str(p.get("outcome") or "").upper() != "NO_REPLY":
            continue
        ts = _parse_utc_ts(p.get("created_at") or p.get("ts"))
        if ts is not None and (now - ts).total_seconds() <= 86400.0:
            quiet_skips += 1

    sleeping_states = {"sleeping", "asleep", "off", "s5", "offline", "suspended"}
    sleeping_nodes: list[dict[str, Any]] = []
    for node in (pwr.get("nodes") or []):
        if not isinstance(node, dict):
            continue
        st = str(node.get("state") or "").strip().lower()
        nid = scrub_evidence_text(node.get("id") or "", 32).lower()
        if nid and st in sleeping_states:
            sleeping_nodes.append({
                "id": nid,
                "state": st,
                "role": scrub_evidence_text(node.get("role") or "", 32).lower(),
                "can_wake": bool(node.get("can_wake", False)),
                "target_tab": "fleet",
            })
    sleeping_nodes = sleeping_nodes[:12]

    tg_raw = pwr.get("thermal_guard") if isinstance(pwr.get("thermal_guard"), dict) else {}
    tg_status = str(tg_raw.get("status") or "ok").strip().lower()
    if tg_status not in ("ok", "warn", "hot"):
        tg_status = "ok"
    max_temp = tg_raw.get("max_temp_c")
    if isinstance(max_temp, bool) or not isinstance(max_temp, (int, float)):
        max_temp = None
    else:
        max_temp = round(float(max_temp), 1)
    thermal_guard = {
        "status": tg_status,
        "max_temp_c": max_temp,
        "warn_c": int(tg_raw.get("warn_c") or 80),
        "hot_c": int(tg_raw.get("hot_c") or 92),
    }

    action_links: list[dict[str, Any]] = []
    if thermal_guard["status"] in ("warn", "hot"):
        temp_s = f"{thermal_guard['max_temp_c']}C" if thermal_guard["max_temp_c"] is not None else "elevated"
        action_links.append({
            "kind": "thermal",
            "label": f"Thermal {thermal_guard['status'].upper()} ({temp_s})",
            "detail": "Inspect Fleet thermal guard and pause heavy local renders if needed.",
            "target_tab": "fleet",
            "case_id": "",
            "node_id": "",
        })
    if staged_count > 0:
        action_links.append({
            "kind": "approvals",
            "label": f"Review {_plural(staged_count, 'staged dossier')}",
            "detail": "SHA-256 approvals waiting in Automations before anything posts.",
            "target_tab": "automations",
            "case_id": stale_dossiers[0]["case_id"] if stale_dossiers else "",
            "node_id": "",
        })
    if stale_dossiers:
        top_stale = stale_dossiers[0]
        action_links.append({
            "kind": "dossier",
            "label": _clean(f"Stale dossier {top_stale['case_id']} ({top_stale['age_hours']}h)", 48),
            "detail": _clean(top_stale["title"], 140),
            "target_tab": "automations",
            "case_id": top_stale["case_id"],
            "node_id": "",
        })
    if sleeping_nodes:
        names = ", ".join(n["id"] for n in sleeping_nodes[:3])
        action_links.append({
            "kind": "fleet",
            "label": f"{_plural(len(sleeping_nodes), 'sleeping node')}: {names}",
            "detail": "Wake on demand from the Fleet tab when a GPU job needs them.",
            "target_tab": "fleet",
            "case_id": "",
            "node_id": sleeping_nodes[0]["id"],
        })

    return {
        "available": True,
        "open_dossiers_count": open_count,
        "staged_approvals_count": staged_count,
        "stale_dossiers": stale_dossiers,
        "quiet_no_reply_skips": quiet_skips,
        "sleeping_nodes": sleeping_nodes,
        "thermal_guard": thermal_guard,
        "action_links": action_links[:6],
    }


# ---------------------------------------------------------------------------
# Card composition
# ---------------------------------------------------------------------------
def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def build_actions(brief: dict[str, Any]) -> list[dict[str, str]]:
    """Prioritized, presentational action bullets (label <= 48, detail <= 160, badge <= 18)."""
    acts: list[tuple[int, dict[str, str]]] = []
    focus, hunts, upd, social = brief["focus"], brief["hunts"], brief["updates"], brief["social"]
    ops = brief.get("ops") if isinstance(brief.get("ops"), dict) else {}
    if brief.get("halted"):
        acts.append((0, {"label": "HALT is engaged", "detail": "Outbound actions stay blocked until you release HALT.", "badge": "Safety"}))
    tg = ops.get("thermal_guard") if isinstance(ops.get("thermal_guard"), dict) else {}
    if tg.get("status") == "hot":
        t_s = f" at {tg['max_temp_c']}C" if tg.get("max_temp_c") is not None else ""
        acts.append((1, {"label": _clean(f"Thermal guard HOT{t_s}", 48),
                         "detail": "Open Fleet telemetry and let rigs cool before launching heavy jobs.", "badge": "Thermal"}))
    elif tg.get("status") == "warn":
        t_s = f" at {tg['max_temp_c']}C" if tg.get("max_temp_c") is not None else ""
        acts.append((4, {"label": _clean(f"Thermal guard WARN{t_s}", 48),
                         "detail": "Check Fleet temperatures before queuing another local GPU batch.", "badge": "Thermal"}))
    if focus.get("wip_over_cap"):
        acts.append((1, {"label": "Trim active WIP",
                         "detail": f"{focus['wip_active']} active against a cap of {focus['wip_cap']}. Subtract before adding.",
                         "badge": "Focus"}))
    if ops.get("staged_approvals_count"):
        acts.append((2, {"label": f"Approve {_plural(int(ops['staged_approvals_count']), 'staged dossier')}",
                         "detail": "Open Automations to verify SHA-256 digests before anything ships.", "badge": "Approve"}))
    stale_list = ops.get("stale_dossiers") or []
    if stale_list:
        top_st = stale_list[0]
        acts.append((3, {"label": _clean(f"Stale dossier: {top_st['case_id']}", 48),
                         "detail": _clean(f"{top_st['title']} ({top_st['age_hours']}h old). Open Automations to triage.", 160),
                         "badge": "Stale"}))
    if social.get("comms_pending"):
        acts.append((2, {"label": f"Review {_plural(social['comms_pending'], 'Comms approval')}",
                         "detail": "Staged and waiting on your Approve. Nothing posts without it.", "badge": "Approve"}))
    for d in upd.get("services_down") or []:
        acts.append((2, {"label": f"{d['label']} is {d['state']}", "detail": "Check the unit from a shell. The MFD never restarts services.", "badge": "Service"}))
    soon = hunts.get("soonest_deadline")
    if soon and soon.get("days_left") is not None and soon["days_left"] <= 7:
        when = "today" if soon["days_left"] == 0 else f"in {_plural(soon['days_left'], 'day')}"
        acts.append((3, {"label": _clean(soon["title"], 48), "detail": f"Deadline {when} ({soon['date']} NST). Read the official rules first.", "badge": "Deadline"}))
    top = hunts.get("top") or []
    if top:
        h = top[0]
        detail = "Ready once you confirm the official rules." if h["status"] == "ready" else "Blocked on an account. Clear it to move it forward."
        acts.append((4, {"label": _clean(h["title"], 48), "detail": detail, "badge": "Ready" if h["status"] == "ready" else "Account"}))
    if social.get("studio_drafts") or social.get("inbox_mentions"):
        parts = [_plural(social[k], noun) for k, noun in (("studio_drafts", "Studio draft"), ("inbox_mentions", "Inbox mention")) if social.get(k)]
        acts.append((5, {"label": "Clear the social queue", "detail": " and ".join(parts) + " waiting.", "badge": "Social"}))
    if upd.get("stale_count"):
        acts.append((6, {"label": f"{_plural(upd['stale_count'], 'stale tool')}: {', '.join(upd['stale'][:3])}",
                         "detail": "Upgrade from a shell after reading the release notes.", "badge": "Drift"}))
    if upd.get("disk_warn"):
        acts.append((6, {"label": f"NUC disk at {upd['disk_pct']}%", "detail": "Prune staging folders and old exports before the next build.", "badge": "Disk"}))
    for nudge in focus.get("nudges") or []:
        if "sign-off" in nudge:
            label = re.sub(r"\b(?:is|are) waiting on your\b", "waiting on", nudge.rstrip("."))
            acts.append((5, {"label": _clean(label, 48), "detail": "Review them before adding new work.", "badge": "Sign-off"}))
    if focus.get("goals_open"):
        acts.append((7, {"label": f"{_plural(focus['goals_open'], 'daily goal')} open",
                         "detail": "Finish or drop them. Judge the day by finished output.", "badge": "Goals"}))
    if not acts:
        acts.append((9, {"label": "Deck is calm", "detail": "Nothing is waiting on you. Pick the P0 lane and ship.", "badge": "Clear"}))
    acts.sort(key=lambda a: a[0])
    return [a[1] for a in acts[:MAX_ITEMS]]


def build_card(brief: dict[str, Any]) -> dict[str, Any]:
    focus, hunts, upd, social = brief["focus"], brief["hunts"], brief["updates"], brief["social"]
    wip_tone = "rose" if focus["wip_over_cap"] else ("emerald" if focus["wip_active"] else "cyan")
    hunt_n = int(hunts.get("ready") or 0) + int(hunts.get("needs_account") or 0)
    metrics = [
        {"label": "Active WIP", "value": f"{focus['wip_active']} of {focus['wip_cap']}", "unit": "", "tone": wip_tone},
        {"label": "Hunts Actionable", "value": str(hunt_n), "unit": "", "tone": "amber" if hunts.get("ready") else "cyan"},
        {"label": "Stale Tools", "value": str(upd["stale_count"]) if upd["available"] else "--", "unit": "",
         "tone": "amber" if upd["stale_count"] else "emerald"},
        {"label": "Waiting on You", "value": str(social["waiting_total"]), "unit": "",
         "tone": "amber" if social["comms_pending"] else ("cyan" if social["waiting_total"] else "emerald")},
    ]
    lines: list[str] = []
    pri = focus.get("priority_projects") or []
    if pri:
        lines.append("Lanes: " + ", ".join(f"{p['priority']} {p['short']}" for p in pri[:2]) + ".")
    tail: list[str] = []
    if upd.get("disk_pct") is not None:
        tail.append(f"Disk {upd['disk_pct']}%")
    sched = hunts.get("schedule") or {}
    if sched.get("connected"):
        tail.append("Hunt schedule on" if sched.get("enabled") else "Hunt schedule paused")
    laya = brief.get("laya") or {}
    if laya.get("online"):
        tail.append("Laya gate live")
    if tail:
        lines.append(" · ".join(tail) + ".")
    return {
        "action": "show_card",
        "kind": "brief",
        "title": BRIEF_TITLE,
        "reason": "Morning Command Brief",
        "summary": "\n".join(lines) or "Live deck read. Zero model calls.",
        "metrics": metrics,
        "items": build_actions(brief),
        "action_hint": "Live read of the deck · presentational only",
    }


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def _default_slow_jobs() -> dict[str, Callable[[], Any]]:
    from . import hunts_hub
    from . import laya_gate
    from . import updates_hub
    return {
        "schedule": hunts_hub.get_hunt_schedule,
        "updates": lambda: updates_hub.scan_updates(force=False),
        "laya": lambda: laya_gate.status(probe=True),
    }


def build_brief(
    db: Any,
    slow_jobs: dict[str, Callable[[], Any]] | None = None,
    deadline: float = SLOW_DEADLINE_SECS,
    today: date | None = None,
    power_hub: Any | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Aggregate the five sections plus the HUD card. Never raises for a missing source."""
    t0 = time.monotonic()
    jobs = dict(slow_jobs) if slow_jobs is not None else _default_slow_jobs()
    if power_hub is not None and "power" not in jobs:
        jobs["power"] = power_hub.get_power_status
    slow = _gather_slow(jobs, deadline) if jobs else {}

    try:
        snap = focus_hub.build_snapshot(db)
    except Exception:
        snap = None
    try:
        rows = db.list_opportunities()
    except Exception:
        rows = []
    try:
        badges = db.count_social_badges()
    except Exception:
        badges = None
    try:
        pending = int(db.count_pending_comms())
    except Exception:
        pending = None
    try:
        halted = bool(db.is_halted()[0])
    except Exception:
        halted = False
    try:
        cases = db.list_cases(limit=200) if hasattr(db, "list_cases") else []
    except Exception:
        cases = []
    try:
        pulses = db.list_pulses(limit=200) if hasattr(db, "list_pulses") else []
    except Exception:
        pulses = []

    laya_raw = slow.get("laya") if isinstance(slow.get("laya"), dict) else {}
    power_raw = slow.get("power") if isinstance(slow.get("power"), dict) else None
    brief: dict[str, Any] = {
        "ok": True,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "date_nst": (today or datetime.now(focus_hub.NST).date()).isoformat(),
        "halted": halted,
        "focus": focus_section(snap),
        "agy_reports": focus_hub.read_agy_progress_reports(limit=5),
        "hunts": hunts_section(rows, slow.get("schedule"), today=today),
        "updates": updates_section(slow.get("updates")),
        "social": social_section(badges, pending),
        "ops": ops_section(cases, pulses, power_raw, now_utc=now_utc),
        "laya": {
            "online": laya_raw.get("online"),
            "avg_ms": laya_raw.get("avg_ms"),
            "device": laya_raw.get("device"),
            "enabled": laya_raw.get("enabled", False),
        },
        "llm_calls": 0,
    }
    brief["sources_pending"] = sorted(k for k, v in slow.items() if v is None)
    brief["card"] = build_card(brief)
    brief["elapsed_ms"] = int(round((time.monotonic() - t0) * 1000))
    return brief
