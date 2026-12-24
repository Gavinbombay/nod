"""Apps deck summarizing GitHub, n8n, and optional integrations."""

from __future__ import annotations

from typing import Any

from ..core.config import CavalierConfig
from ..core.http_pool import LoopbackClient


def get_n8n_status(config: CavalierConfig) -> dict[str, Any]:
    cli = LoopbackClient(default_timeout=2.5, block_redirects=True, loopback_only=True)
    st, _ = cli.request_json("GET", f"{config.n8n_url}/healthz", timeout=2.5)
    return {"ok": True, "online": st == 200, "status": st}
