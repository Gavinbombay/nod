"""Native loopback bridges from Cavalier MFD to Nod, Thaladex MCP, and local health probes."""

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

_MCP_HEALTH_TTL_SECS = 15.0
_mcp_health_lock = threading.Lock()
_mcp_health_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_APPROVAL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,128}$")

NOD_BASE_URL = os.environ.get("CAVALIER_NOD_URL", "http://127.0.0.1:5840").rstrip("/")
NOD_TOKEN_FILE = Path(os.environ.get("CAVALIER_NOD_TOKEN_FILE", os.environ.get("CAVALIER_NOD_TOKEN_FILE", "data/config/nod.token")))
GATEWAY_BASE_URL = os.environ.get("CAVALIER_GATEWAY_URL", "http://127.0.0.1:5828").rstrip("/")
GATEWAY_TOKEN_FILE = Path(os.environ.get("CAVALIER_GATEWAY_TOKEN_FILE", "/etc/diffuser-openai-gateway/client.token"))
THALADEX_BIN = os.environ.get("CAVALIER_THALADEX_BIN", "/usr/local/bin/thaladex-mcp-stdio")


def _read_token(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def nod_api(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    timeout: float = 15.0,
) -> tuple[int, Any]:
    """Send an authenticated JSON request to Nod on loopback."""
    if (
        not path.startswith("/api/")
        or "\\" in path
        or ".." in path.split("/")
        or "\x00" in path
        or any(ord(ch) < 0x20 for ch in path)
    ):
        return 400, {"error": "invalid_nod_path"}
    tok = _read_token(NOD_TOKEN_FILE)
    if not tok:
        return 503, {"error": "nod_token_missing", "message": "Nod auth token not readable."}

    url = f"{NOD_BASE_URL}{path}"
    headers = {
        "Authorization": f"Bearer {tok}",
        "Accept": "application/json",
    }
    raw: bytes | None = None
    if body is not None:
        raw = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=raw, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(resp.status)
            data_bytes = resp.read()
            if not data_bytes:
                return status, {"ok": True}
            try:
                return status, json.loads(data_bytes.decode("utf-8"))
            except json.JSONDecodeError:
                return status, {"ok": True, "raw": data_bytes.decode("utf-8", errors="replace")[:500]}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(err_body)
        except Exception:
            parsed = {"error": f"nod_http_{exc.code}", "message": err_body[:400]}
        return int(exc.code), parsed
    except Exception as exc:
        return 502, {"error": "nod_unreachable", "message": str(exc)}


def get_nod_workspace_bundle() -> dict[str, Any]:
    """Fetch a compact snapshot of Nod apps, channels, vault metadata, trust, preferences, and MCP status concurrently."""
    from ..core.http_pool import parallel_fetch

    tasks: dict[str, Any] = {
        "apps": lambda: nod_api("GET", "/api/apps", timeout=6.0),
        "channels": lambda: nod_api("GET", "/api/channels", timeout=6.0),
        "vault": lambda: nod_api("GET", "/api/vault", timeout=6.0),
        "trust": lambda: nod_api("GET", "/api/trust", timeout=6.0),
        "prefs": lambda: nod_api("GET", "/api/preferences", timeout=6.0),
        "state": lambda: nod_api("GET", "/api/state", timeout=6.0),
    }

    # Read registered MCP servers from env-configured mcp-servers.json and probe live health concurrently.
    mcp_entries: list[dict[str, str]] = []
    mcp_cfg = Path(os.environ.get("CAVALIER_NOD_MCP_CONFIG", "data/config/mcp-servers.json"))
    if mcp_cfg.is_file():
        try:
            raw_mcp = json.loads(mcp_cfg.read_text(encoding="utf-8"))
            if isinstance(raw_mcp, dict):
                items = raw_mcp.get("servers") or raw_mcp.get("mcpServers") or []
                if isinstance(items, dict):
                    for k, v in items.items():
                        if isinstance(v, dict):
                            mcp_entries.append({
                                "name": str(k),
                                "url": str(v.get("url") or v.get("endpoint") or ""),
                                "token_file": str(v.get("tokenFile") or ""),
                            })
                elif isinstance(items, list):
                    for v in items:
                        if isinstance(v, dict):
                            mcp_entries.append({
                                "name": str(v.get("name", "mcp")),
                                "url": str(v.get("url") or v.get("endpoint") or ""),
                                "token_file": str(v.get("tokenFile") or ""),
                            })
        except Exception:
            pass

    for idx, entry in enumerate(mcp_entries[:8]):
        tasks[f"mcp:{idx}"] = (
            lambda e=entry: probe_mcp_server_health(e["url"], token_file=e["token_file"])
        )

    fetched = parallel_fetch(tasks, max_workers=6, timeout=10.0)

    def _unpack(key: str) -> tuple[int, Any]:
        val = fetched.get(key)
        if isinstance(val, tuple) and len(val) == 2:
            return int(val[0]), val[1]
        return 502, {}

    st_apps, apps = _unpack("apps")
    st_ch, channels = _unpack("channels")
    st_v, vault = _unpack("vault")
    st_tr, trust = _unpack("trust")
    st_pr, prefs = _unpack("prefs")
    st_st, state = _unpack("state")

    mcp_servers: list[dict[str, Any]] = []
    for idx, entry in enumerate(mcp_entries[:8]):
        probe = fetched.get(f"mcp:{idx}")
        info = probe if isinstance(probe, dict) else {"online": False, "error": "unavailable"}
        mcp_servers.append({"name": entry["name"], "url": entry["url"], **info})

    return {
        "apps": apps if st_apps == 200 and isinstance(apps, list) else [],
        "channels": channels if st_ch == 200 and isinstance(channels, dict) else {"channels": []},
        "vault": vault if st_v == 200 and isinstance(vault, list) else [],
        "trust": trust if st_tr == 200 and isinstance(trust, dict) else {},
        "preferences": prefs if st_pr == 200 and isinstance(prefs, dict) else {},
        "mcp_servers": mcp_servers,
        "verifications": (state.get("verificationRequests") or []) if st_st == 200 and isinstance(state, dict) else [],
        "active_tasks": (state.get("tasks") or []) if st_st == 200 and isinstance(state, dict) else [],
        "activity": (state.get("activity") or []) if st_st == 200 and isinstance(state, dict) else [],
        "extras": probe_laya_and_n8n(),
    }


def thaladex_mcp_call(tool_name: str, arguments: dict[str, Any], timeout: float = 12.0) -> tuple[bool, Any]:
    """Call a Thaladex MCP tool via local stdio binary without touching Thaladex source."""
    if not Path(THALADEX_BIN).is_file():
        return False, {"error": "thaladex_binary_missing"}

    msgs = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "cavalier-mfd", "version": "4.0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        },
    ]
    payload = "\n".join(json.dumps(m) for m in msgs) + "\n"
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            [THALADEX_BIN],
            input=payload,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except Exception as exc:
        return False, {"error": "thaladex_exec_failed", "message": str(exc)}

    latency_ms = int((time.monotonic() - t0) * 1000)
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if obj.get("id") == 2:
            if "error" in obj:
                return False, {"error": "thaladex_rpc_error", "detail": obj["error"], "latency_ms": latency_ms}
            res = obj.get("result") or {}
            if res.get("isError"):
                return False, {"error": "thaladex_tool_error", "detail": res, "latency_ms": latency_ms}
            content = res.get("content") or []
            parsed = res
            if content and isinstance(content, list) and isinstance(content[0], dict) and "text" in content[0]:
                try:
                    parsed = json.loads(content[0]["text"])
                except Exception:
                    parsed = {"text": content[0]["text"]}
            return True, {"ok": True, "latency_ms": latency_ms, "result": parsed}

    return False, {"error": "thaladex_no_response", "stderr": proc.stderr[:300], "latency_ms": latency_ms}



def probe_mcp_server_health(
    url: str,
    token_file: str = "",
    timeout: float = 1.5,
    force: bool = False,
) -> dict[str, Any]:
    """Probe an MCP server endpoint with short timeout and small TTL cache."""
    target = (url or "").strip()
    if not target:
        return {"status": "unconfigured", "online": False, "latency_ms": None}

    now = time.monotonic()
    if not force:
        with _mcp_health_lock:
            cached = _mcp_health_cache.get(target)
            if cached and (now - cached[0]) < _MCP_HEALTH_TTL_SECS:
                return dict(cached[1])

    parts = urllib.parse.urlsplit(target)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        res = {"status": "offline", "online": False, "latency_ms": None, "error": "invalid_url"}
        with _mcp_health_lock:
            _mcp_health_cache[target] = (now, res)
        return dict(res)

    headers: dict[str, str] = {"Accept": "application/json, text/event-stream"}
    if token_file:
        tok = _read_token(Path(token_file))
        if tok:
            headers["Authorization"] = f"Bearer {tok}"

    health_url = f"{parts.scheme}://{parts.netloc}/health"
    t0 = time.monotonic()
    status_str = "offline"
    online = False
    http_code: int | None = None
    err = ""

    # Try /health first, then fall back to probing the configured MCP URL directly.
    for probe_url in (health_url, target):
        req = urllib.request.Request(probe_url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                http_code = int(resp.status)
                if 200 <= http_code < 500:
                    online = True
                    status_str = "connected"
                    err = ""
                    break
        except urllib.error.HTTPError as exc:
            http_code = int(exc.code)
            # 404 on /health means try the actual MCP endpoint next;
            # 400/405/406/401 on the MCP endpoint itself proves the HTTP server is live.
            if probe_url == health_url and http_code == 404:
                continue
            if 200 <= http_code < 500:
                online = True
                status_str = "connected" if http_code != 401 else "auth_error"
                err = "" if online and status_str == "connected" else f"http_{http_code}"
                if status_str != "connected":
                    online = False
                break
            err = f"http_{http_code}"
            break
        except Exception as exc:
            err = str(exc)[:120]
            if probe_url == health_url:
                continue
            break

    res: dict[str, Any] = {
        "status": status_str,
        "online": online,
        "latency_ms": int((time.monotonic() - t0) * 1000),
        "http_status": http_code,
    }
    if err:
        res["error"] = err

    with _mcp_health_lock:
        _mcp_health_cache[target] = (time.monotonic(), res)
    return dict(res)


def list_nod_approvals() -> tuple[int, dict[str, Any]]:
    """Fetch pending Nod approvals from Nod /api/state using Nod bearer token in memory."""
    st, state = nod_api("GET", "/api/state", timeout=6.0)
    if st != 200 or not isinstance(state, dict):
        return st, state if isinstance(state, dict) else {"ok": False, "error": "nod_state_unavailable"}

    messages = state.get("messages") or []
    thread_id = str(state.get("threadId") or "")
    pending: list[dict[str, Any]] = []
    recent: list[dict[str, Any]] = []

    for msg in messages:
        if not isinstance(msg, dict):
            continue
        appr = msg.get("approval")
        if not isinstance(appr, dict) or not appr.get("id"):
            continue
        item = {
            "id": str(appr.get("id") or ""),
            "message_id": str(msg.get("id") or ""),
            "thread_id": str(msg.get("threadId") or thread_id),
            "bot_id": msg.get("botId") or None,
            "state": str(appr.get("state") or "pending"),
            "title": str(appr.get("title") or "Approve"),
            "decline": str(appr.get("decline") or "Decline"),
            "question": str(appr.get("cardQuestion") or msg.get("text") or ""),
            "summary": str(appr.get("summary") or ""),
            "failure": str(appr.get("failure") or ""),
            "created_at": str(msg.get("createdAt") or ""),
        }
        recent.append(item)
        if item["state"] == "pending":
            pending.append(item)

    return 200, {
        "ok": True,
        "approvals": pending,
        "pending_count": len(pending),
        "recent": recent[-20:],
    }


def decide_nod_approval(
    approval_id: str,
    approved: bool,
    message_id: str = "",
    thread_id: str = "",
    bot_id: str | None = None,
    text: str = "",
) -> tuple[int, dict[str, Any]]:
    """Approve or reject a pending Nod approval via Nod POST /api/messages approvalAnswer."""
    aid = str(approval_id or "").strip()
    if not _APPROVAL_ID_RE.match(aid):
        return 400, {"ok": False, "error": "invalid_approval_id", "message": "Invalid approval ID."}

    mid = str(message_id or "").strip()
    tid = str(thread_id or "").strip()
    bid = bot_id
    label_approve = "Approve"
    label_decline = "Decline"

    if not mid:
        st_l, listed = list_nod_approvals()
        if st_l != 200:
            return st_l, listed
        match = next(
            (a for a in (listed.get("approvals") or []) if a.get("id") == aid),
            None,
        )
        if not match:
            return 404, {
                "ok": False,
                "error": "approval_not_found",
                "message": "Pending Nod approval not found or already resolved.",
            }
        mid = str(match.get("message_id") or "")
        tid = tid or str(match.get("thread_id") or "")
        if bid is None:
            bid = match.get("bot_id")
        label_approve = str(match.get("title") or "Approve")
        label_decline = str(match.get("decline") or "Decline")

    payload: dict[str, Any] = {
        "text": (text or "").strip() or (label_approve if approved else label_decline),
        "replyToMessageId": mid,
        "approvalAnswer": {
            "approvalId": aid,
            "approved": bool(approved),
        },
    }
    if tid:
        payload["threadId"] = tid
    if bid:
        payload["botId"] = bid

    st, res = nod_api("POST", "/api/messages", body=payload, timeout=15.0)
    ok = 200 <= st < 300
    return st, {
        "ok": ok,
        "approval_id": aid,
        "approved": bool(approved),
        "nod_status": st,
        "result": res,
    }


def probe_laya_and_n8n() -> dict[str, Any]:
    """Probe optional local LAYA gate (via laya_gate) and local n8n (5678)."""
    try:
        from . import laya_gate
        lg = laya_gate.status(probe=True)
    except Exception:
        lg = {"online": False, "state": "standby", "optional": True, "url": "http://127.0.0.1:5846"}

    laya = {
        "online": bool(lg.get("online")),
        "optional": True,
        "state": str(lg.get("state") or ("online" if lg.get("online") else "standby")),
        "url": str(lg.get("url") or "http://127.0.0.1:5846"),
        "device": lg.get("device") or "Intel Arc 140T (GPU)",
        "model": lg.get("model") or "laya-typed-decisions-fp16",
        "avg_ms": lg.get("avg_ms"),
        "inferences": int(lg.get("inferences") or lg.get("calls") or 0),
        "detail": str(lg.get("detail") or ""),
    }
    if lg.get("last_error"):
        laya["last_error"] = lg["last_error"]

    n8n = {"online": False, "url": "https://n8n.thaladex.app", "loopback": "http://127.0.0.1:5678", "mcp_endpoint": "https://n8n.thaladex.app/mcp-server/http"}
    t1 = time.monotonic()
    try:
        with urllib.request.urlopen("http://127.0.0.1:5678/healthz", timeout=2.5) as r:
            n8n["online"] = (r.status == 200)
            n8n["latency_ms"] = int((time.monotonic() - t1) * 1000)
    except Exception as exc:
        n8n["error"] = str(exc)

    return {"laya": laya, "n8n": n8n}
