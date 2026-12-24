"""Loopback service integrations for Diffuser, Gateway, Thaladex, and Bridge."""

from __future__ import annotations

from typing import Any

from ..core.config import CavalierConfig
from ..core.http_pool import LoopbackClient, parallel_fetch


class Integrations:
    """Thread-safe loopback adapter bundle driven solely by CavalierConfig."""

    def __init__(self, config: CavalierConfig, client: LoopbackClient | None = None) -> None:
        self.config = config
        self.client = client or LoopbackClient(default_timeout=4.0, block_redirects=True, loopback_only=True)

    def probe_x_bridge(self) -> dict[str, Any]:
        tok = self.config.read_secret(self.config.bridge_token_file)
        hdrs = {"Authorization": f"Bearer {tok}"} if tok else {}
        st, data = self.client.request_json("GET", f"{self.config.bridge_url}/api/x/status", headers=hdrs, timeout=3.0)
        if st == 200 and isinstance(data, dict):
            return {"online": True, **data}
        return {"online": False, "status": st}

    def probe_all_health(self) -> dict[str, Any]:
        def _get(url: str) -> dict[str, Any]:
            st, _ = self.client.request_json("GET", url, timeout=2.0)
            return {"online": 200 <= st < 500 and st != 502, "status": st}

        return parallel_fetch({
            "nod": lambda: _get(f"{self.config.nod_url}/api/health"),
            "bridge": lambda: _get(f"{self.config.bridge_url}/health"),
            "diffuser": lambda: _get(f"{self.config.diffuser_url}/v1/fleet/workers"),
            "gateway": lambda: _get(f"{self.config.gateway_url}/health"),
            "laya": lambda: _get(f"{self.config.laya_url}/health"),
            "arena": lambda: _get(f"{self.config.arena_url}/api/health"),
        }, max_workers=6)

    def fleet_workers(self) -> dict[str, Any]:
        st, data = self.client.request_json("GET", f"{self.config.diffuser_url}/v1/fleet/workers", timeout=4.0)
        if st == 200 and isinstance(data, dict):
            return {"ok": True, "workers": data.get("workers") or []}
        if st == 200 and isinstance(data, list):
            return {"ok": True, "workers": data}
        return {"ok": False, "workers": [], "status": st}

    def fleet_jobs(self, limit: int = 25) -> dict[str, Any]:
        st, data = self.client.request_json(
            "GET",
            f"{self.config.diffuser_url}/v1/fleet/jobs?limit={max(1, min(100, int(limit)))}",
            timeout=4.0,
        )
        if st == 200 and isinstance(data, dict):
            return {"ok": True, "jobs": data.get("jobs") or []}
        return {"ok": False, "jobs": [], "status": st}

    def memory_search(self, query: str) -> dict[str, Any]:
        hdrs = {}
        tok = self.config.read_secret(self.config.nod_token_file)
        if tok:
            hdrs["Authorization"] = f"Bearer {tok}"
        st, data = self.client.request_json(
            "POST",
            f"{self.config.thaladex_bridge_url}/mcp",
            body={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "search", "arguments": {"query": query}}},
            headers=hdrs,
            timeout=5.0,
        )
        if st == 200 and isinstance(data, dict):
            return {"ok": True, "result": data.get("result") or {}}
        return {"ok": False, "status": st, "result": {}}

    def gateway_models(self) -> dict[str, Any]:
        hdrs = {}
        tok = self.config.read_secret(self.config.gateway_token_file)
        if tok:
            hdrs["Authorization"] = f"Bearer {tok}"
        st, data = self.client.request_json("GET", f"{self.config.gateway_url}/v1/models", headers=hdrs, timeout=4.0)
        if st == 200 and isinstance(data, dict):
            return {"ok": True, "models": data.get("data") or []}
        return {"ok": False, "models": [], "status": st}
