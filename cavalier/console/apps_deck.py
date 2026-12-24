"""Apps Command Deck backends (REQ-15, v26).

* Live GitHub repos for Operator via the Cavalier X Bridge MCP tool
  `github_list_repos` (bridge token stays server-side).
* n8n workflow listing and a tag-gated one-click trigger. Only workflows tagged
  `cavalier-safe` in n8n may be triggered. Any n8n API key stays server-side.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from ..core.config import load_persona, persona_github_owner
from .integrations import _scrub_text
from .social_engine import call_x_bridge

OWNER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,38}$")
GITHUB_CACHE_TTL_SECS = 60.0
N8N_LOOPBACK = "http://127.0.0.1:5678"
N8N_PUBLIC_URL = "https://n8n.thaladex.app"
CAVALIER_SAFE_TAG = "cavalier-safe"
N8N_API_KEY_FILE = Path(os.environ.get("CAVALIER_N8N_API_KEY_FILE", os.environ.get("CAVALIER_N8N_API_KEY_FILE", "data/config/n8n_api_key")))

_REPO_NAME_RE = re.compile(r"[^A-Za-z0-9._\-]")
_WORKFLOW_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
_WEBHOOK_PATH_RE = re.compile(r"^[A-Za-z0-9_\-/:.]{1,200}$")

_gh_lock = threading.Lock()
_gh_cache: dict[str, Any] = {"ts": 0.0, "owner": "", "data": None}


def get_github_owner() -> str:
    env_val = os.environ.get("CAVALIER_GITHUB_OWNER", "").strip()
    if env_val:
        if ".." not in env_val and OWNER_RE.match(env_val):
            return env_val
        return ""
    return persona_github_owner(load_persona())


def reset_caches() -> None:
    with _gh_lock:
        _gh_cache["ts"] = 0.0
        _gh_cache["owner"] = ""
        _gh_cache["data"] = None


# ---------------------------------------------------------------------------
# GitHub
# ---------------------------------------------------------------------------
def _unwrap_mcp(data: Any) -> dict[str, Any] | None:
    """Extract the JSON tool payload from a JSON-RPC tools/call response."""
    if not isinstance(data, dict):
        return None
    if data.get("error"):
        return None
    res = data.get("result")
    if not isinstance(res, dict):
        return None
    if isinstance(res.get("structuredContent"), dict):
        return res["structuredContent"]
    for part in res.get("content") or []:
        if isinstance(part, dict) and part.get("type") == "text":
            try:
                parsed = json.loads(part.get("text") or "")
            except ValueError:
                continue
            if isinstance(parsed, dict):
                return parsed
    return None


def _clean_repo(r: dict[str, Any], owner: str = "") -> dict[str, Any] | None:
    name = _REPO_NAME_RE.sub("", str(r.get("name") or ""))[:100]
    if not name:
        return None
    resolved_owner = owner or get_github_owner()
    vis = str(r.get("visibility") or "").strip().upper()
    vis = vis if vis in ("PUBLIC", "PRIVATE", "INTERNAL") else "PRIVATE"
    url = str(r.get("url") or "")
    if not url.startswith("https://github.com/"):
        url = f"https://github.com/{resolved_owner}/{name}" if resolved_owner else ""

    def _int(v: Any) -> int:
        try:
            return max(0, int(v or 0))
        except (TypeError, ValueError):
            return 0

    return {
        "name": name,
        "visibility": vis,
        "description": _scrub_text(r.get("description") or "", 240) or "",
        "stars": _int(r.get("stars")),
        "forks": _int(r.get("forks")),
        "language": _scrub_text(r.get("language") or "", 40) or "",
        "archived": bool(r.get("archived")),
        "updated_at": _scrub_text(r.get("updated_at") or "", 40),
        "url": url[:200],
    }


def get_github_repos(refresh: bool = False) -> dict[str, Any]:
    owner = get_github_owner()
    if not owner:
        return {
            "online": False,
            "owner": "",
            "repos": [],
            "error": "github_owner_not_configured",
            "cached": False,
        }
    now = time.monotonic()
    with _gh_lock:
        cached = _gh_cache.get("data")
        cached_owner = str(_gh_cache.get("owner") or "")
        if not refresh and cached is not None and cached_owner == owner and now - float(_gh_cache["ts"]) < GITHUB_CACHE_TTL_SECS:
            return dict(cached, cached=True)

    status, data = call_x_bridge(
        "POST",
        "/mcp",
        body={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "github_list_repos", "arguments": {"visibility": "all", "limit": 25}},
        },
        timeout=20.0,
    )
    payload = _unwrap_mcp(data) if status == 200 else None
    if not payload or not payload.get("ok", True) or not isinstance(payload.get("repos"), list):
        reason = ""
        if isinstance(payload, dict):
            reason = str(payload.get("error") or "")
        elif isinstance(data, dict):
            reason = str(data.get("error") or "")
        return {
            "online": False,
            "owner": owner,
            "repos": [],
            "error": _scrub_text(reason or f"bridge_http_{status}", 120),
            "cached": False,
        }
    resp_owner = str(payload.get("owner") or owner).strip()
    if not resp_owner or ".." in resp_owner or not OWNER_RE.match(resp_owner):
        resp_owner = owner
    repos = [c for c in (_clean_repo(r, owner=resp_owner) for r in payload["repos"] if isinstance(r, dict)) if c]
    out = {"online": True, "owner": resp_owner, "repos": repos}
    with _gh_lock:
        _gh_cache["ts"] = time.monotonic()
        _gh_cache["owner"] = owner
        _gh_cache["data"] = out
    return dict(out, cached=False)


# ---------------------------------------------------------------------------
# n8n
# ---------------------------------------------------------------------------
def _n8n_api_key() -> str:
    env = (os.environ.get("N8N_API_KEY") or "").strip()
    if env:
        return env
    try:
        if N8N_API_KEY_FILE.is_file():
            return N8N_API_KEY_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return ""


def n8n_health() -> bool:
    try:
        with urllib.request.urlopen(f"{N8N_LOOPBACK}/healthz", timeout=3.0) as r:
            return r.status == 200
    except Exception:
        return False


def _n8n_api(path: str, timeout: float = 6.0) -> tuple[int, Any]:
    key = _n8n_api_key()
    if not key:
        return 0, None
    req = urllib.request.Request(
        f"{N8N_LOOPBACK}{path}",
        headers={"X-N8N-API-KEY": key, "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        return exc.code, None
    except Exception:
        return 0, None


def _tag_names(tags: Any) -> list[str]:
    out: list[str] = []
    for t in tags or []:
        name = t.get("name") if isinstance(t, dict) else t
        name = str(name or "").strip()
        if name:
            out.append(name[:60])
    return out


def _psql(sql: str) -> list[list[str]] | None:
    try:
        out = subprocess.check_output(
            ["psql", "-U", "n8n", "-h", "127.0.0.1", "-d", "n8n", "-w", "-t", "-A", "-F", "\x1f", "-c", sql],
            text=True,
            timeout=5,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return None
    return [ln.split("\x1f") for ln in out.splitlines() if ln.strip()]


def _raw_workflows() -> tuple[str, list[dict[str, Any]]]:
    """Return (source, workflows) from the n8n public API, else Postgres, else empty."""
    st, data = _n8n_api("/api/v1/workflows?limit=100")
    if st == 200 and isinstance(data, dict) and isinstance(data.get("data"), list):
        rows = []
        for w in data["data"]:
            if not isinstance(w, dict):
                continue
            rows.append({
                "id": w.get("id"),
                "name": w.get("name"),
                "active": w.get("active"),
                "tags": _tag_names(w.get("tags")),
                "updated_at": w.get("updatedAt"),
            })
        return "api", rows
    rows_sql = _psql(
        'SELECT w.id, w.name, w.active, w."updatedAt", '
        "COALESCE(string_agg(t.name, ','), '') "
        "FROM workflow_entity w "
        "LEFT JOIN workflows_tags wt ON wt.\"workflowId\" = w.id "
        "LEFT JOIN tag_entity t ON t.id = wt.\"tagId\" "
        'GROUP BY w.id, w.name, w.active, w."updatedAt" ORDER BY w."updatedAt" DESC LIMIT 100;'
    )
    if rows_sql is not None:
        rows = []
        for parts in rows_sql:
            if len(parts) >= 5:
                rows.append({
                    "id": parts[0],
                    "name": parts[1],
                    "active": parts[2] == "t",
                    "updated_at": parts[3],
                    "tags": [x for x in parts[4].split(",") if x],
                })
        return "db", rows
    return "none", []


def _clean_workflow(w: dict[str, Any]) -> dict[str, Any] | None:
    wid = str(w.get("id") or "")
    if not _WORKFLOW_ID_RE.match(wid):
        return None
    tags = _tag_names(w.get("tags"))
    return {
        "id": wid,
        "name": _scrub_text(w.get("name") or "Untitled workflow", 120) or "Untitled workflow",
        "active": bool(w.get("active")),
        "tags": [_scrub_text(t, 60) or "" for t in tags],
        "updated_at": _scrub_text(w.get("updated_at") or "", 40),
        "cavalier_safe": CAVALIER_SAFE_TAG in [t.lower() for t in tags],
    }


def list_n8n_workflows() -> dict[str, Any]:
    online = n8n_health()
    source, raw = _raw_workflows() if online else ("none", [])
    wfs = [c for c in (_clean_workflow(w) for w in raw) if c]
    return {
        "online": online,
        "url": N8N_PUBLIC_URL,
        "source": source,
        "api_key_configured": bool(_n8n_api_key()),
        "workflows": wfs,
    }


def valid_workflow_id(wid: Any) -> bool:
    return bool(_WORKFLOW_ID_RE.match(str(wid or "")))


def get_n8n_workflow(wid: str) -> tuple[str, dict[str, Any] | None]:
    """Return (status, workflow) where status is ok | not_found | unavailable.

    Workflow dict carries id, name, active, tags and nodes (server-side only).
    """
    if not valid_workflow_id(wid):
        return "not_found", None
    st, data = _n8n_api(f"/api/v1/workflows/{urllib.parse.quote(wid)}")
    if st == 200 and isinstance(data, dict):
        return "ok", {
            "id": str(data.get("id") or wid),
            "name": str(data.get("name") or ""),
            "active": bool(data.get("active")),
            "tags": _tag_names(data.get("tags")),
            "nodes": data.get("nodes") if isinstance(data.get("nodes"), list) else [],
        }
    if st == 404:
        return "not_found", None
    safe_id = wid.replace("'", "")
    rows = _psql(
        "SELECT w.id, w.name, w.active, w.nodes::text, COALESCE(string_agg(t.name, ','), '') "
        "FROM workflow_entity w "
        "LEFT JOIN workflows_tags wt ON wt.\"workflowId\" = w.id "
        "LEFT JOIN tag_entity t ON t.id = wt.\"tagId\" "
        f"WHERE w.id = '{safe_id}' GROUP BY w.id, w.name, w.active, w.nodes::text;"
    )
    if rows is None:
        return "unavailable", None
    if not rows or len(rows[0]) < 5:
        return "not_found", None
    p = rows[0]
    try:
        nodes = json.loads(p[3] or "[]")
    except ValueError:
        nodes = []
    return "ok", {
        "id": p[0],
        "name": p[1],
        "active": p[2] == "t",
        "tags": [x for x in p[4].split(",") if x],
        "nodes": nodes if isinstance(nodes, list) else [],
    }


def is_cavalier_safe(wf: dict[str, Any] | None) -> bool:
    if not wf:
        return False
    return CAVALIER_SAFE_TAG in [t.lower() for t in _tag_names(wf.get("tags"))]


def trigger_n8n_workflow(wf: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Fire a cavalier-safe workflow through its Webhook trigger node on loopback."""
    hook = None
    for n in wf.get("nodes") or []:
        if isinstance(n, dict) and str(n.get("type") or "").endswith(".webhook") and not n.get("disabled"):
            hook = n
            break
    if not hook:
        return 409, {
            "ok": False,
            "error": "no_webhook_trigger",
            "message": "Workflow has no enabled Webhook trigger node; add one in n8n to allow one-click runs.",
        }
    if not wf.get("active"):
        return 409, {
            "ok": False,
            "error": "workflow_inactive",
            "message": "Workflow is inactive in n8n; activate it so its production webhook is registered.",
        }
    params = hook.get("parameters") if isinstance(hook.get("parameters"), dict) else {}
    hpath = str(params.get("path") or hook.get("webhookId") or "").strip().strip("/")
    method = str(params.get("httpMethod") or "GET").upper()
    if method not in ("GET", "POST"):
        method = "POST"
    if not hpath or not _WEBHOOK_PATH_RE.match(hpath) or ".." in hpath:
        return 409, {"ok": False, "error": "webhook_path_invalid", "message": "Webhook node path is missing or unsupported."}
    url = f"{N8N_LOOPBACK}/webhook/{urllib.parse.quote(hpath, safe='/:._-')}"
    data = None
    headers = {"Accept": "application/json"}
    if method == "POST":
        data = json.dumps({"source": "cavalier-mfd", "workflow_id": wf.get("id")}).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=20.0) as resp:
            body = resp.read(4096).decode("utf-8", "replace")
            return 200, {
                "ok": True,
                "http_status": resp.status,
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
                "response_preview": _scrub_text(body, 280) or "",
            }
    except urllib.error.HTTPError as exc:
        return 502, {
            "ok": False,
            "error": "n8n_rejected",
            "http_status": exc.code,
            "message": f"n8n webhook rejected the trigger (HTTP {exc.code}).",
        }
    except Exception as exc:
        return 503, {"ok": False, "error": "n8n_unreachable", "message": _scrub_text(str(exc), 160) or "n8n unreachable"}
