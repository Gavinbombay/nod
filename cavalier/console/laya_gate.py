"""Optional local LAYA typed-decision gate client."""

from __future__ import annotations

from typing import Any

from ..core.config import CavalierConfig
from ..core.http_pool import LoopbackClient


def laya_status(config: CavalierConfig) -> dict[str, Any]:
    cli = LoopbackClient(default_timeout=2.5, block_redirects=True, loopback_only=True)
    st, data = cli.request_json("GET", f"{config.laya_url}/health", timeout=2.5)
    online = st == 200
    return {
        "ok": True,
        "online": online,
        "optional": True,
        "state": "online" if online else "standby",
        "detail": data if isinstance(data, dict) else {},
    }
