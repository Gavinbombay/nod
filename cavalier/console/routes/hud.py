"""HUD director routes (PIN for state/clear, PIN or loopback bridge for direct)."""

from __future__ import annotations

from typing import Any

from ...core.router import RequestContext


def register(app: Any) -> None:
    r = app.router

    @r.route("GET", r"/api/hud/state", auth="pin")
    def _hud_state(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, {"ok": True, "hud": app.hud.snapshot()}

    @r.route("POST", r"/api/hud/direct", auth="pin_or_bridge", halt_guarded=True, max_bytes=65536)
    def _hud_direct(ctx: RequestContext) -> tuple[int, Any]:
        return 200, {"ok": True, "hud": app.hud.direct(ctx.body)}

    @r.route("POST", r"/api/hud/clear", auth="pin", halt_guarded=True, max_bytes=4096)
    def _hud_clear(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, {"ok": True, "hud": app.hud.clear()}
