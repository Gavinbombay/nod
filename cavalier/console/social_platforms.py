"""Multi-Platform Social Hub backends (v43 REQ-33): GitHub management + Hugging Face Hub.

GitHub calls reuse the Apps Deck pattern: JSON-RPC tools/call to the loopback Cavalier X Bridge
(`/mcp`) with the bridge token kept server-side. Every reply staged from here lands in 1 Comms as
a PENDING item that waits for the operator's Approve click; nothing here posts to GitHub.

Hugging Face calls go through the bridge's read-only hf_* tools first. If the bridge does not
offer them (older deploy, offline), the same read-only helper module is loaded directly from the
cavalier-x tree. No token or host path ever leaves this module.
"""

from __future__ import annotations

import importlib.util
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from .apps_deck import _unwrap_mcp, get_github_owner
from .integrations import _scrub_text
from .social_engine import call_x_bridge

REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
EXPORT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
LOGIN_RE = re.compile(r"[^A-Za-z0-9-]")
CACHE_TTL_SECS = 60.0
MAX_DRAFT_CHARS = 4000

_lock = threading.Lock()
_cache: dict[str, tuple[float, Any]] = {}


def reset_caches() -> None:
    with _lock:
        _cache.clear()


def _cached(key: str, refresh: bool) -> Any:
    with _lock:
        hit = _cache.get(key)
        if hit and not refresh and time.monotonic() - hit[0] < CACHE_TTL_SECS:
            return hit[1]
    return None


def _store(key: str, val: Any) -> None:
    with _lock:
        _cache[key] = (time.monotonic(), val)


def valid_repo(name: Any) -> bool:
    s = str(name or "")
    return bool(REPO_RE.match(s)) and ".." not in s


from ..core.config import banned_terms_regex, load_persona, persona_hf_owner
BANNED_UI_RE = banned_terms_regex(load_persona())


def _t(val: Any, n: int = 200) -> str:
    s = str(val or "").replace("\u2014", ", ").replace("\u2013", "-")
    return _scrub_text(BANNED_UI_RE.sub("[banned phrase]", s), n) or ""


def _int(v: Any) -> int:
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


def _gh_url(url: Any, fallback: str, owner: str = "") -> str:
    u = str(url or "")
    resolved = owner or get_github_owner()
    if resolved:
        return u[:240] if u.startswith(f"https://github.com/{resolved}/") else fallback
    return u[:240] if u.startswith("https://github.com/") else fallback


def mcp_tool(name: str, arguments: dict[str, Any], timeout: float = 25.0) -> tuple[dict[str, Any] | None, str]:
    """Call one bridge MCP tool. Returns (payload, error_reason)."""
    status, data = call_x_bridge(
        "POST",
        "/mcp",
        body={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
        timeout=timeout,
    )
    payload = _unwrap_mcp(data) if status == 200 else None
    if payload is None:
        reason = ""
        if isinstance(data, dict):
            err = data.get("error")
            reason = str(err.get("message") if isinstance(err, dict) else (err or data.get("reason") or ""))
        return None, _t(reason or f"bridge_http_{status}", 120)
    if payload.get("ok") is False:
        return None, _t(payload.get("error") or "tool_failed", 160)
    return payload, ""


# ---------------------------------------------------------------------------
# GitHub
# ---------------------------------------------------------------------------
def _clean_issue(raw: Any, kind: str, repo: str, owner: str = "") -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    num = _int(raw.get("number"))
    if not num:
        return None
    resolved = owner or get_github_owner()
    author = raw.get("author")
    login = author.get("login") if isinstance(author, dict) else author
    seg = "pull" if kind == "pr" else "issues"
    labels = [_t(lb.get("name") if isinstance(lb, dict) else lb, 40) for lb in (raw.get("labels") or [])]
    fallback_url = f"https://github.com/{resolved}/{repo}/{seg}/{num}" if resolved else ""
    return {
        "number": num,
        "kind": kind,
        "title": _t(raw.get("title"), 200),
        "state": _t(raw.get("state") or "OPEN", 12).upper(),
        "author": LOGIN_RE.sub("", str(login or ""))[:40],
        "created_at": _t(raw.get("createdAt"), 40),
        "updated_at": _t(raw.get("updatedAt") or raw.get("createdAt"), 40),
        "labels": [x for x in labels if x][:6],
        "draft": bool(raw.get("isDraft")),
        "url": _gh_url(raw.get("url"), fallback_url, owner=resolved),
    }


def get_repo_overview(repo: str, refresh: bool = False) -> dict[str, Any]:
    if not valid_repo(repo):
        return {"ok": False, "error": "invalid_repo"}
    owner = get_github_owner()
    if not owner:
        return {"ok": False, "online": False, "repo": repo, "error": "github_owner_not_configured"}
    key = f"overview:{owner}:{repo}"
    hit = _cached(key, refresh)
    if hit is not None:
        return dict(hit, cached=True)
    payload, err = mcp_tool("github_repo_overview", {"repo": repo})
    if payload is None:
        return {"ok": False, "online": False, "repo": repo, "error": err}
    commits = []
    for c in payload.get("recent_commits") or []:
        if isinstance(c, dict):
            # Commit author names are deliberately dropped (public persona only).
            commits.append({
                "sha": re.sub(r"[^0-9a-f]", "", str(c.get("sha") or ""))[:7],
                "message": _t(c.get("message"), 120),
                "date": _t(c.get("date"), 40),
            })
    out = {
        "ok": True,
        "online": True,
        "repo": repo,
        "full_name": f"{owner}/{repo}",
        "visibility": _t(payload.get("visibility") or "", 12).upper(),
        "description": _t(payload.get("description"), 300),
        "homepage": _t(payload.get("homepage"), 200) if str(payload.get("homepage") or "").startswith("https://") else "",
        "url": _gh_url(payload.get("url"), f"https://github.com/{owner}/{repo}", owner=owner),
        "default_branch": _t(payload.get("default_branch") or "main", 60),
        "stars": _int(payload.get("stars")),
        "forks": _int(payload.get("forks")),
        "topics": [_t(x, 40) for x in (payload.get("topics") or []) if x][:12],
        "latest_release": _t(payload.get("latest_release"), 60),
        "pushed_at": _t(payload.get("pushed_at"), 40),
        "open_issues": [c for c in (_clean_issue(i, "issue", repo, owner=owner) for i in payload.get("open_issues") or []) if c],
        "open_prs": [c for c in (_clean_issue(i, "pr", repo, owner=owner) for i in payload.get("open_prs") or []) if c],
        "recent_commits": commits[:5],
    }
    _store(key, out)
    return dict(out, cached=False)


def list_issues(repo: str, state: str = "open", kind: str = "issue", refresh: bool = False) -> dict[str, Any]:
    if not valid_repo(repo):
        return {"ok": False, "error": "invalid_repo"}
    st = state if state in ("open", "closed", "all") else "open"
    kinds = ["issue", "pr"] if kind == "all" else (["pr"] if kind == "pr" else ["issue"])
    key = f"issues:{repo}:{st}:{','.join(kinds)}"
    hit = _cached(key, refresh)
    if hit is not None:
        return dict(hit, cached=True)
    items: list[dict[str, Any]] = []
    for k in kinds:
        payload, err = mcp_tool("github_list_issues", {"repo": repo, "kind": k, "state": st, "limit": 15})
        if payload is None:
            return {"ok": False, "online": False, "repo": repo, "error": err, "items": []}
        items.extend(c for c in (_clean_issue(i, k, repo) for i in payload.get("items") or []) if c)
    items.sort(key=lambda i: i["updated_at"], reverse=True)
    out = {"ok": True, "online": True, "repo": repo, "state": st, "kind": kind if kind in ("pr", "all") else "issue", "items": items}
    _store(key, out)
    return dict(out, cached=False)


def audit_repo(repo: str) -> dict[str, Any]:
    if not valid_repo(repo):
        return {"ok": False, "error": "invalid_repo"}
    payload, err = mcp_tool("github_audit_repo_checklist", {"repo": repo}, timeout=45.0)
    if payload is None:
        return {"ok": False, "online": False, "repo": repo, "error": err, "checks": []}
    checks = []
    for c in payload.get("checks") or []:
        if not isinstance(c, dict):
            continue
        status = str(c.get("status") or "").upper()
        checks.append({
            "name": _t(c.get("check") or c.get("name"), 80),
            "status": status if status in ("PASS", "WARN", "FAIL") else "WARN",
            "detail": _t(c.get("detail"), 200),
        })
    summary = {s.lower(): sum(1 for c in checks if c["status"] == s) for s in ("PASS", "WARN", "FAIL")}
    return {
        "ok": True,
        "online": True,
        "repo": repo,
        "summary": summary,
        "checks": checks,
        "recommended_fixes": [_t(f, 200) for f in (payload.get("recommended_fixes") or [])][:10],
    }


def validate_triage(body: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    repo = str(body.get("repo") or "").strip()
    if not valid_repo(repo):
        return None, "invalid_repo"
    try:
        number = int(body.get("number"))
    except (TypeError, ValueError):
        return None, "invalid_number"
    if number < 1 or number > 99_999_999:
        return None, "invalid_number"
    kind = str(body.get("kind") or "issue").strip().lower()
    if kind not in ("issue", "pr"):
        return None, "invalid_kind"
    draft = str(body.get("draft_reply") or "").strip()
    if not draft:
        return None, "empty_draft"
    if len(draft) > MAX_DRAFT_CHARS:
        return None, "draft_too_long"
    return {
        "repo": repo,
        "number": number,
        "kind": kind,
        "draft_text": draft,
        "author_handle": LOGIN_RE.sub("", str(body.get("author") or ""))[:40] or "github-user",
        "source_summary": _t(body.get("title") or f"{'PR' if kind == 'pr' else 'Issue'} #{number}", 200),
    }, ""


def stage_triage(clean: dict[str, Any], local_ingest) -> dict[str, Any]:
    """Stage a GitHub reply into 1 Comms via the bridge tool. Never posts to GitHub.

    `local_ingest(payload) -> item` is used only when the bridge is unreachable, so the
    operator's draft still lands in the same approval-gated Comms queue.
    """
    owner = get_github_owner()
    if not owner:
        return {"ok": False, "via": "local", "error": "github_owner_not_configured", "target_url": ""}
    payload, err = mcp_tool("github_triage_to_comms", clean, timeout=20.0)
    seg = "pull" if clean["kind"] == "pr" else "issues"
    target = f"https://github.com/{owner}/{clean['repo']}/{seg}/{clean['number']}"
    if payload is not None:
        resp = payload.get("response") if isinstance(payload.get("response"), dict) else {}
        item = resp.get("item") if isinstance(resp.get("item"), dict) else {}
        return {"ok": True, "via": "bridge", "target_url": target, "comms_id": _t(item.get("id"), 40),
                "status": "WAITING_OPERATOR", "message": "Staged in Comms. Nothing is posted until you press Approve."}
    unreachable = any(s in err for s in ("x_bridge_offline", "x_bridge_token_missing", "Unknown tool", "bridge_http_5"))
    if not unreachable or "timed out" in err:
        return {"ok": False, "via": "bridge", "error": err or "bridge_failed", "target_url": target}
    item = local_ingest({
        "platform": "github",
        "source_type": "pr" if clean["kind"] == "pr" else "issue",
        "author_handle": f"@{clean['author_handle']}",
        "source_ref": target,
        "source_title": f"{owner}/{clean['repo']} #{clean['number']}",
        "source_body": f"[{owner}/{clean['repo']} #{clean['number']}] {clean['source_summary']}",
        "draft_text": clean["draft_text"],
        "context_type": "github_reply",
    })
    return {"ok": True, "via": "local", "target_url": target, "comms_id": str(item.get("id") or ""),
            "status": "WAITING_OPERATOR", "message": "Staged in Comms. Nothing is posted until you press Approve."}


# ---------------------------------------------------------------------------
# Hugging Face
# ---------------------------------------------------------------------------
_hf_mod: Any = None


def load_hf_tools() -> Any:
    """Direct read-only fallback: import hf_tools.py from the cavalier-x tree (or None)."""
    global _hf_mod
    if _hf_mod is not None:
        return _hf_mod
    roots = [os.environ.get("CAVALIER_X_DIR", ""), str(Path(__file__).resolve().parent.parent / "cavalier-x"), os.environ.get("CAVALIER_BRIDGE_DIR", ".")]
    for r in roots:
        if not r:
            continue
        fp = Path(r) / "hf_tools.py"
        try:
            if not fp.is_file():
                continue
            spec = importlib.util.spec_from_file_location("cavalier_hf_tools", fp)
            if spec is None or spec.loader is None:
                continue
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        except Exception:
            continue
        _hf_mod = mod
        return mod
    return None


def _hf_call(tool: str, args: dict[str, Any], direct) -> dict[str, Any] | None:
    payload, _err = mcp_tool(tool, args, timeout=20.0)
    if payload is not None:
        return payload
    mod = load_hf_tools()
    if mod is None:
        return None
    try:
        return direct(mod)
    except Exception:
        return None


def _clean_hub_list(rows: Any, kind: str) -> list[dict[str, Any]]:
    out = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        rid = re.sub(r"[^A-Za-z0-9._/-]", "", str(r.get("id") or ""))[:160]
        url = str(r.get("url") or "")
        if not rid or not url.startswith("https://huggingface.co/"):
            continue
        out.append({
            "id": rid, "kind": kind, "downloads": _int(r.get("downloads")), "likes": _int(r.get("likes")),
            "lastModified": _t(r.get("lastModified"), 40), "private": bool(r.get("private")),
            "tags": [_t(x, 48) for x in (r.get("tags") or [])][:10], "url": url[:240],
        })
    return out


def get_hf_hub(refresh: bool = False) -> dict[str, Any]:
    key = "hf:hub"
    hit = _cached(key, refresh)
    if hit is not None:
        return dict(hit, cached=True)
    ov = _hf_call("hf_account_overview", {"refresh": bool(refresh)}, lambda m: m.hf_account_overview(refresh=refresh)) or {}
    inv = _hf_call("hf_local_inventory", {"refresh": bool(refresh)}, lambda m: m.hf_local_inventory(refresh=refresh)) or {}
    default_owner = (os.environ.get("HF_OWNER") or "").strip() or persona_hf_owner(load_persona())
    owner = str(ov.get("owner") or default_owner).strip()
    owner = owner if re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,38}$", owner) and ".." not in owner else ""
    exports = []
    for e in inv.get("exports") or []:
        if isinstance(e, dict) and EXPORT_NAME_RE.match(str(e.get("name") or "")):
            exports.append({
                "name": str(e["name"]),
                "size_mib": float(e.get("size_mib") or 0),
                "file_count": _int(e.get("file_count")),
                "formats": [_t(f, 24) for f in (e.get("formats") or [])][:6],
                "has_readme": bool(e.get("has_readme")),
                "updated_at": _t(e.get("updated_at"), 40),
            })
    cache = []
    for c in inv.get("cache") or []:
        rid = re.sub(r"[^A-Za-z0-9._/-]", "", str((c or {}).get("repo_id") or ""))[:160]
        if rid and ".." not in rid:
            cache.append({"repo_id": rid, "kind": _t(c.get("kind") or "model", 10), "size_mib": float(c.get("size_mib") or 0),
                          "snapshots": _int(c.get("snapshots"))})
    out = {
        "owner": owner,
        "auth_mode": "token_connected" if ov.get("auth_mode") == "token_connected" else "public_read_only",
        "hub": {
            "online": bool(ov.get("online")),
            "models": _clean_hub_list(ov.get("models"), "model"),
            "datasets": _clean_hub_list(ov.get("datasets"), "dataset"),
            "spaces": _clean_hub_list(ov.get("spaces"), "space"),
        },
        "local_exports": exports,
        "local_cache": cache,
        "totals": {
            "exports_mib": round(sum(e["size_mib"] for e in exports), 1),
            "cache_mib": round(sum(c["size_mib"] for c in cache), 1),
        },
        "inventory_online": bool(inv),
    }
    _store(key, out)
    return dict(out, cached=False)


def audit_hf_export(target: str) -> tuple[int, dict[str, Any]]:
    name = str(target or "").strip()
    if not EXPORT_NAME_RE.match(name) or ".." in name:
        return 400, {"ok": False, "error": "invalid_target", "message": "Pick an export name from the list."}
    res = _hf_call("hf_audit_model_card", {"target": name}, lambda m: m.hf_audit_model_card(name))
    if res is None:
        return 503, {"ok": False, "error": "hf_tools_unavailable", "message": "Model-card audit is unavailable right now."}
    if res.get("error") == "invalid_target":
        return 404, {"ok": False, "error": "not_found", "message": "No export with that name."}
    checks = []
    for c in res.get("checks") or []:
        if isinstance(c, dict):
            st = str(c.get("status") or "").upper()
            checks.append({"name": _t(c.get("name"), 60), "status": st if st in ("PASS", "WARN", "FAIL") else "WARN",
                           "detail": _t(c.get("detail"), 160)})
    return 200, {
        "ok": bool(res.get("ok")),
        "target": name,
        "score": max(0, min(100, _int(res.get("score")))),
        "summary": {s.lower(): sum(1 for c in checks if c["status"] == s) for s in ("PASS", "WARN", "FAIL")},
        "checks": checks,
    }
