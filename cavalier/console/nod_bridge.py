"""Nod loopback bridge using concurrent parallel_fetch for fast workspace bundles."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..core.config import CavalierConfig
from ..core.http_pool import LoopbackClient, parallel_fetch

_APPROVAL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,128}$")


class NodBridge:
    """Thread-safe Nod REST client with bounded parallel bundle probing."""

    def __init__(self, config: CavalierConfig, client: LoopbackClient | None = None) -> None:
        self.config = config
        self.client = client or LoopbackClient(default_timeout=10.0, block_redirects=True, loopback_only=True)

    def _headers(self) -> dict[str, str]:
        tok = self.config.read_secret(self.config.nod_token_file)
        return {"Authorization": f"Bearer {tok}"} if tok else {}

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        timeout: float = 10.0,
    ) -> tuple[int, Any]:
        if not path.startswith("/api/"):
            return 400, {"ok": False, "error": "invalid_nod_path"}
        hdrs = self._headers()
        if not hdrs:
            return 503, {"ok": False, "error": "nod_token_missing"}
        url = f"{self.config.nod_url.rstrip('/')}{path}"
        return self.client.request_json(method, url, body=body, headers=hdrs, timeout=timeout)

    def probe_mcp_server(self, url: str, token_file: str = "") -> dict[str, Any]:
        if not url:
            return {"online": False, "error": "missing_url"}
        hdrs: dict[str, str] = {}
        if token_file:
            p = Path(token_file)
            tok = self.config.read_secret(p)
            if tok:
                hdrs["Authorization"] = f"Bearer {tok}"
        st, _ = self.client.request_json(
            "POST",
            url,
            body={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            headers=hdrs,
            timeout=2.5,
        )
        return {"online": 200 <= st < 500 and st != 502, "status": st}

    def get_nod_workspace_bundle(self) -> dict[str, Any]:
        """Fetch apps, channels, vault, trust, prefs, state, and MCP health concurrently."""
        tasks = {
            "apps": lambda: self.request("GET", "/api/apps", timeout=5.0),
            "channels": lambda: self.request("GET", "/api/channels", timeout=5.0),
            "vault": lambda: self.request("GET", "/api/vault", timeout=5.0),
            "trust": lambda: self.request("GET", "/api/trust", timeout=5.0),
            "prefs": lambda: self.request("GET", "/api/preferences", timeout=5.0),
            "state": lambda: self.request("GET", "/api/state", timeout=5.0),
        }

        mcp_entries: list[dict[str, Any]] = []
        cfg_path = self.config.nod_mcp_config
        if cfg_path and cfg_path.is_file():
            try:
                raw = json.loads(cfg_path.read_text(encoding="utf-8"))
                items = raw.get("servers") or raw.get("mcpServers") or [] if isinstance(raw, dict) else []
                if isinstance(items, dict):
                    for k, v in items.items():
                        if isinstance(v, dict):
                            mcp_entries.append({"name": k, "url": str(v.get("url") or ""), "tokenFile": str(v.get("tokenFile") or "")})
                elif isinstance(items, list):
                    for v in items:
                        if isinstance(v, dict):
                            mcp_entries.append({"name": str(v.get("name") or "mcp"), "url": str(v.get("url") or ""), "tokenFile": str(v.get("tokenFile") or "")})
            except (OSError, json.JSONDecodeError):
                pass

        for idx, entry in enumerate(mcp_entries[:8]):
            tasks[f"mcp:{idx}"] = (lambda e=entry: self.probe_mcp_server(e["url"], e["tokenFile"]))

        fetched = parallel_fetch(tasks, max_workers=6, timeout=8.0)

        def _unwrap(key: str, expect_type: type, default: Any) -> Any:
            val = fetched.get(key)
            if isinstance(val, tuple) and len(val) == 2 and val[0] == 200 and isinstance(val[1], expect_type):
                return val[1]
            return default

        mcp_servers = []
        for idx, entry in enumerate(mcp_entries[:8]):
            probe = fetched.get(f"mcp:{idx}")
            info = probe if isinstance(probe, dict) else {"online": False, "error": "unavailable"}
            mcp_servers.append({"name": entry["name"], "url": entry["url"], **info})

        state = _unwrap("state", dict, {})
        return {
            "apps": _unwrap("apps", list, []),
            "channels": _unwrap("channels", dict, {"channels": []}),
            "vault": _unwrap("vault", list, []),
            "trust": _unwrap("trust", dict, {}),
            "preferences": _unwrap("prefs", dict, {}),
            "mcp_servers": mcp_servers,
            "verifications": state.get("verificationRequests") or [],
        }

    def list_approvals(self) -> tuple[int, dict[str, Any]]:
        st, state = self.request("GET", "/api/state", timeout=6.0)
        if st != 200 or not isinstance(state, dict):
            return st, {"ok": False, "approvals": [], "pending_count": 0}
        pending = []
        recent = []
        for msg in state.get("messages") or []:
            if not isinstance(msg, dict):
                continue
            appr = msg.get("approval")
            if not isinstance(appr, dict) or not appr.get("id"):
                continue
            rec = {
                "id": str(appr.get("id") or ""),
                "message_id": str(msg.get("id") or ""),
                "thread_id": str(msg.get("threadId") or state.get("threadId") or ""),
                "bot_id": msg.get("botId"),
                "state": str(appr.get("state") or "pending"),
                "title": str(appr.get("title") or "Approve"),
                "question": str(appr.get("cardQuestion") or msg.get("text") or ""),
            }
            recent.append(rec)
            if rec["state"] == "pending":
                pending.append(rec)
        return 200, {"ok": True, "approvals": pending, "pending_count": len(pending), "recent": recent[-20:]}

    def decide_approval(self, approval_id: str, approved: bool, *, message_id: str = "", thread_id: str = "", text: str = "") -> tuple[int, dict[str, Any]]:
        aid = (approval_id or "").strip()
        if not _APPROVAL_ID_RE.match(aid):
            return 400, {"ok": False, "error": "invalid_approval_id"}
        payload: dict[str, Any] = {
            "text": text.strip() or ("Approve" if approved else "Decline"),
            "replyToMessageId": message_id,
            "approvalAnswer": {"approvalId": aid, "approved": bool(approved)},
        }
        if thread_id:
            payload["threadId"] = thread_id
        st, res = self.request("POST", "/api/messages", body=payload, timeout=15.0)
        return st, {"ok": 200 <= st < 300, "approval_id": aid, "approved": bool(approved), "result": res}
