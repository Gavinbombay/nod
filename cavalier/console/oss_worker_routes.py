#!/usr/bin/env python3
"""Cavalier MFD route module for the weekend OSS worker (stdlib only, fail closed).

Staged patch: drop this file next to the MFD server.py and dispatch to handle() from the
authenticated GET and POST handlers. Nothing here talks to GitHub, pushes, or posts.

Routes (PIN session required for all of them):

  GET  /api/social/github/priority-replies          waiting maintainer replies + 09:00 NST notify state
  POST /api/social/github/priority-replies/approve  operator text -> pr_queue/pending/000_reply_*.json
  POST /api/social/github/priority-replies/dismiss  mark a staged reply DISMISSED
  GET  /api/social/github/monday-brief              latest Monday brief card JSON + Markdown
  GET  /api/social/github/refresh-queue             needs_refresh/ + stale/ summary

Fail-closed rules:
  * authenticated must be exactly True, or the route returns 401 "locked" (same shape as the MFD).
  * The loopback bridge token may read the two GET summaries only when bridge_ok is True.
    Approve and dismiss are PIN session only.
  * POST bodies are strict: unknown keys, wrong types, em/en dashes, and AI attribution tags
    are rejected before any file is written.
  * If crew-scan is not installed, approve refuses (503) unless an explicit scan callable is
    injected (tests) or CAVALIER_OSS_ALLOW_NO_SCAN=1 is set for a dry run.
  * If the worker modules cannot be imported from the configured directory, every route
    returns 503 "worker_unavailable".

Environment:
  CAVALIER_OSS_WORKER_DIR   worker checkout (default: parent of this file's directory)
  CAVALIER_BENCH_ROOT       bench root holding pr_queue/ (read by the worker's common.py)
  CAVALIER_WORKER_ROOT      worker state root (pending_replies/, notifications/, briefs/)
"""
from __future__ import annotations

import importlib
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping

PREFIX = "/api/social/github"
P_REPLIES = PREFIX + "/priority-replies"
P_APPROVE = P_REPLIES + "/approve"
P_DISMISS = P_REPLIES + "/dismiss"
P_BRIEF = PREFIX + "/monday-brief"
P_REFRESH = PREFIX + "/refresh-queue"

GET_ROUTES = (P_REPLIES, P_BRIEF, P_REFRESH)
POST_ROUTES = (P_APPROVE, P_DISMISS)
ROUTES = GET_ROUTES + POST_ROUTES
BRIDGE_READ_ROUTES = (P_REPLIES, P_BRIEF, P_REFRESH)

ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,160}$")
DASH_RE = re.compile("[\u2013\u2014]")
APPROVE_KEYS = frozenset({"id", "body", "lessons", "extra_lessons", "git_push"})
DISMISS_KEYS = frozenset({"id", "reason"})
MAX_EXTRA_LESSONS = 8
MAX_LESSON_LEN = 400
MAX_REASON = 300
MAX_MD_BYTES = 256 * 1024
NOTIFY_HOUR = 9

LOCKED = (401, {"ok": False, "error": "locked", "message": "PIN authentication required"})


class RouteError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code


# ---------------------------------------------------------------------------
# Worker import (verified, never shadows MFD modules)
# ---------------------------------------------------------------------------
def worker_dir() -> Path:
    raw = os.environ.get("CAVALIER_OSS_WORKER_DIR", "").strip()
    return Path(raw).resolve() if raw else Path(__file__).resolve().parent.parent


_WORKER: dict[str, Any] = {}


def _load_worker() -> dict[str, Any]:
    """Import common, reply_approval, refresh_helper from the worker dir only."""
    wdir = worker_dir()
    if _WORKER.get("dir") == wdir:
        return _WORKER
    if not (wdir / "common.py").is_file() or not (wdir / "reply_approval.py").is_file():
        raise RouteError(503, "worker_unavailable", "OSS worker modules are not installed.")
    if str(wdir) not in sys.path:
        sys.path.append(str(wdir))  # appended, so MFD modules always win name lookups
    mods = {}
    for name in ("common", "reply_approval", "refresh_helper"):
        mod = sys.modules.get(name) or importlib.import_module(name)
        origin = Path(getattr(mod, "__file__", "") or "").resolve()
        if origin.parent != wdir:
            raise RouteError(503, "worker_unavailable", f"module {name} resolved outside the worker dir.")
        mods[name] = mod
    _WORKER.clear()
    _WORKER.update(mods)
    _WORKER["dir"] = wdir
    return _WORKER


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def owns(path: str) -> bool:
    return path in ROUTES


def _now(w: dict[str, Any], now: datetime | None) -> datetime:
    return w["common"].to_nst(now) if now else w["common"].now_nst()


def _state_root(w: dict[str, Any], root: Path | None) -> Path:
    return Path(root) if root else w["common"].worker_root()


def next_0900(t: datetime) -> datetime:
    nine = t.replace(hour=NOTIFY_HOUR, minute=0, second=0, microsecond=0)
    return nine if t < nine else nine + timedelta(days=1)


def _text_errors(w: dict[str, Any], text: str, field: str) -> list[str]:
    errs = []
    if DASH_RE.search(text):
        errs.append(f"{field}: em/en dashes are not allowed, use commas, colons, or hyphens")
    tags = w["common"].find_ai_tags(text)
    if tags:
        errs.append(f"{field}: AI attribution tags are not allowed ({', '.join(sorted(set(t.strip() for t in tags)))[:120]})")
    return errs


def strict_scan_factory(w: dict[str, Any]) -> Callable[[str], tuple[bool, str]]:
    """crew-scan gate that fails closed when the scanner is missing."""
    ra = w["reply_approval"]

    def scan(text: str) -> tuple[bool, str]:
        if not Path(ra.CREW_SCAN).exists():
            if os.environ.get("CAVALIER_OSS_ALLOW_NO_SCAN") == "1":
                return True, "crew-scan skipped by CAVALIER_OSS_ALLOW_NO_SCAN"
            raise RouteError(503, "scanner_unavailable", "crew-scan is not installed; approval is held.")
        return ra.default_scan(text)

    return scan


# ---------------------------------------------------------------------------
# Body validation
# ---------------------------------------------------------------------------
def _require_id(body: Mapping[str, Any]) -> str:
    rid = body.get("id")
    if not isinstance(rid, str) or not ID_RE.match(rid) or ".." in rid:
        raise RouteError(400, "bad_id", "id must be a staged reply id.")
    return rid


def _reject_unknown(body: Mapping[str, Any], allowed: frozenset[str]) -> None:
    extra = sorted(set(body) - allowed)
    if extra:
        raise RouteError(400, "unknown_field", "unexpected field(s): " + ", ".join(extra)[:120])


def validate_approve(w: dict[str, Any], body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise RouteError(400, "bad_request", "JSON object expected.")
    _reject_unknown(body, APPROVE_KEYS)
    rid = _require_id(body)
    text = body.get("body")
    if not isinstance(text, str) or not text.strip():
        raise RouteError(400, "empty", "body must be the final reply text.")
    errs = _text_errors(w, text, "body")

    lessons = body.get("lessons")
    if lessons is not None and lessons != "all":
        if not isinstance(lessons, list) or not all(isinstance(x, str) and ID_RE.match(x) for x in lessons):
            raise RouteError(400, "bad_lessons", "lessons must be \"all\" or a list of lesson ids.")

    extra = body.get("extra_lessons")
    if extra is None:
        extra = []
    if not isinstance(extra, list) or len(extra) > MAX_EXTRA_LESSONS or not all(isinstance(x, str) for x in extra):
        raise RouteError(400, "bad_lessons", f"extra_lessons must be a list of up to {MAX_EXTRA_LESSONS} strings.")
    for i, les in enumerate(extra):
        if len(les) > MAX_LESSON_LEN:
            raise RouteError(400, "bad_lessons", f"extra_lessons[{i}] is longer than {MAX_LESSON_LEN} characters.")
        errs += _text_errors(w, les, f"extra_lessons[{i}]")

    gp = body.get("git_push")
    if gp is not None and not isinstance(gp, dict):
        raise RouteError(400, "bad_git_push", "git_push must be an object or omitted.")
    if errs:
        raise RouteError(400, "invalid_reply", "; ".join(errs))
    return {"id": rid, "body": text, "lessons": lessons, "extra_lessons": [x for x in extra if x.strip()],
            "git_push": gp}


def validate_dismiss(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise RouteError(400, "bad_request", "JSON object expected.")
    _reject_unknown(body, DISMISS_KEYS)
    rid = _require_id(body)
    reason = body.get("reason", "")
    if reason is None:
        reason = ""
    if not isinstance(reason, str) or len(reason) > MAX_REASON:
        raise RouteError(400, "bad_reason", f"reason must be text up to {MAX_REASON} characters.")
    return {"id": rid, "reason": DASH_RE.sub("-", reason)}


# ---------------------------------------------------------------------------
# Route bodies
# ---------------------------------------------------------------------------
def get_priority_replies(w: dict[str, Any], *, root: Path | None, now: datetime | None) -> dict[str, Any]:
    c = w["common"]
    sroot = _state_root(w, root)
    rows = w["reply_approval"].list_pending_replies(sroot)
    ndir = sroot / "notifications"
    sched = c.read_json(ndir / "schedule.json", {}) or {}
    latest = c.read_json(ndir / "latest.json", {}) or {}
    t = _now(w, now)
    if not rows:
        state = "idle"
        fire_at = None
    elif sched.get("fire_at") and not sched.get("sent_at"):
        state = "scheduled"
        fire_at = sched["fire_at"]
    else:
        state = "pending_schedule"  # reply_watcher.py poll/notify will persist this
        fire_at = c.iso(next_0900(t))
    return {
        "ok": True,
        "status": "WAITING_OPERATOR" if rows else "IDLE",
        "count": len(rows),
        "maintainer_count": sum(1 for r in rows if r.get("maintainer")),
        "replies": rows,
        "notification": {
            "state": state,
            "next_fire_at": fire_at,
            "last_sent_at": sched.get("last_sent_at") or latest.get("generated_at"),
            "window": "09:00..21:00 NST, never overnight",
            "timezone": "America/St_Johns",
        },
        "generated_at": c.iso(t),
    }


def post_approve(w: dict[str, Any], body: Any, *, root: Path | None, queue_dir: Path | None,
                 body_dir: Path | None, now: datetime | None,
                 scan: Callable[[str], tuple[bool, str]] | None) -> dict[str, Any]:
    ra = w["reply_approval"]
    clean = validate_approve(w, body)
    scan_fn = scan if scan is not None else strict_scan_factory(w)
    try:
        res = ra.approve_reply(clean["id"], clean["body"], lessons=clean["lessons"],
                               extra_lessons=clean["extra_lessons"], git_push=clean["git_push"],
                               root=_state_root(w, root), queue_dir=queue_dir, body_dir=body_dir, now=now,
                               scan=scan_fn)
    except ra.ApprovalError as exc:
        status = 404 if exc.code == "not_found" else (409 if exc.code == "not_waiting" else 400)
        raise RouteError(status, exc.code, str(exc)) from None
    qname = Path(res["queue_file"]).name
    if not qname.startswith("000_reply_"):
        raise RouteError(500, "queue_name", "approval did not produce a 000_reply item.")
    res["queue_name"] = qname
    res["audit"] = {"action": "OSS_REPLY_APPROVED", "target": clean["id"],
                    "detail": f"queued {qname} ({res.get('lessons_approved', 0)} lesson(s))"}
    return res


def post_dismiss(w: dict[str, Any], body: Any, *, root: Path | None, now: datetime | None) -> dict[str, Any]:
    ra = w["reply_approval"]
    clean = validate_dismiss(body)
    try:
        res = ra.dismiss_reply(clean["id"], clean["reason"], root=_state_root(w, root), now=now)
    except ra.ApprovalError as exc:
        status = 404 if exc.code == "not_found" else (409 if exc.code == "not_waiting" else 400)
        raise RouteError(status, exc.code, str(exc)) from None
    res["audit"] = {"action": "OSS_REPLY_DISMISSED", "target": clean["id"], "detail": clean["reason"][:120]}
    return res


def _latest_md(bdir: Path) -> Path | None:
    files = sorted(bdir.glob("MONDAY-BRIEF-*.md")) if bdir.is_dir() else []
    return files[-1] if files else None


def get_monday_brief(w: dict[str, Any], *, root: Path | None, briefs_dir: Path | None) -> dict[str, Any]:
    c = w["common"]
    bdir = Path(briefs_dir) if briefs_dir else _state_root(w, root) / "briefs"
    card = c.read_json(bdir / "monday-card-latest.json", None)
    md_path = _latest_md(bdir)
    md = ""
    if md_path is not None:
        raw = md_path.read_bytes()[:MAX_MD_BYTES]
        md = raw.decode("utf-8", errors="replace")
    if not isinstance(card, dict) and not md:
        return {"ok": True, "available": False, "card": None, "markdown": "", "file": "",
                "message": "No Monday brief yet. monday_brief.py runs Monday 08:00 NST."}
    stamp = md_path.stem.rsplit("-", 1)[-1] if md_path else ""
    return {"ok": True, "available": True, "card": card if isinstance(card, dict) else None,
            "markdown": DASH_RE.sub("-", md), "file": md_path.name if md_path else "", "date": stamp}


def get_refresh_queue(w: dict[str, Any], *, pr_queue: Path | None) -> dict[str, Any]:
    rh = w["refresh_helper"]
    items = rh.summarize(Path(pr_queue) if pr_queue else None)
    by_cat: dict[str, int] = {}
    for i in items:
        by_cat[i["category"]] = by_cat.get(i["category"], 0) + 1
    return {
        "ok": True,
        "count": len(items),
        "needs_refresh": sum(1 for i in items if i["folder"] == "needs_refresh"),
        "stale": sum(1 for i in items if i["folder"] == "stale"),
        "by_category": by_cat,
        "items": items,
        "markdown": rh.render_markdown(items),
        "note": "Commands are printed only, never run.",
    }


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------
def handle(method: str, path: str, body: Any = None, *, authenticated: Any = False, bridge_ok: bool = False,
           content_type: str | None = None, root: Path | None = None, queue_dir: Path | None = None,
           body_dir: Path | None = None, briefs_dir: Path | None = None, pr_queue: Path | None = None,
           now: datetime | None = None,
           scan: Callable[[str], tuple[bool, str]] | None = None) -> tuple[int, dict[str, Any]]:
    """Return (http_status, json_payload). Never raises; anything unexpected is a calm 500."""
    method = (method or "").upper()
    if path not in ROUTES:
        return 404, {"ok": False, "error": "not_found"}
    pin_ok = authenticated is True
    if not pin_ok:
        if not (bridge_ok is True and method == "GET" and path in BRIDGE_READ_ROUTES):
            return LOCKED[0], dict(LOCKED[1])
    if method == "GET" and path not in GET_ROUTES or method == "POST" and path not in POST_ROUTES:
        return 405, {"ok": False, "error": "method_not_allowed"}
    if method not in ("GET", "POST"):
        return 405, {"ok": False, "error": "method_not_allowed"}
    if method == "POST" and content_type is not None and not content_type.lower().startswith("application/json"):
        return 415, {"ok": False, "error": "unsupported_media_type", "message": "Send application/json."}
    try:
        w = _load_worker()
        if path == P_REPLIES:
            return 200, get_priority_replies(w, root=root, now=now)
        if path == P_BRIEF:
            return 200, get_monday_brief(w, root=root, briefs_dir=briefs_dir)
        if path == P_REFRESH:
            return 200, get_refresh_queue(w, pr_queue=pr_queue)
        if path == P_APPROVE:
            return 200, post_approve(w, body, root=root, queue_dir=queue_dir, body_dir=body_dir, now=now, scan=scan)
        return 200, post_dismiss(w, body, root=root, now=now)
    except RouteError as exc:
        return exc.status, {"ok": False, "error": exc.code, "message": str(exc)}
    except Exception as exc:  # fail closed with no traceback in the response
        sys.stderr.write(f"[oss-worker-routes] {method} {path}: {type(exc).__name__}\n")
        return 500, {"ok": False, "error": "internal_error",
                     "message": "Request failed. Nothing was queued or posted."}
