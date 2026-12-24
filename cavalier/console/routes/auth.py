"""Public health, PIN authentication, status, and HALT routes."""

from __future__ import annotations

import http.cookies
from typing import Any

from ...core.config import public_persona_view
from ...core.router import RequestContext, RouteResponse

COOKIE_NAME = "cavalier_session"


def _cookie_value(headers: dict[str, str]) -> str | None:
    raw = headers.get("cookie") or ""
    if not raw:
        return None
    jar = http.cookies.SimpleCookie()
    try:
        jar.load(raw)
    except http.cookies.CookieError:
        return None
    morsel = jar.get(COOKIE_NAME)
    return morsel.value if morsel else None


def register(app: Any) -> None:
    r = app.router

    @r.route("GET", r"/api/health", auth="public")
    def _health(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, {"ok": True, "service": "cavalier-console", "version": "1.0.0"}

    @r.route("GET", r"/api/auth/status", auth="public")
    def _auth_status(ctx: RequestContext) -> tuple[int, Any]:
        tok = _cookie_value(ctx.headers)
        unlocked = app.pin_gate.verify_session_token(tok)
        lock_rem = app.pin_gate.lockout_remaining(ctx.client_ip)
        return 200, {
            "ok": True,
            "configured": app.pin_gate.is_configured(),
            "unlocked": unlocked,
            "authenticated": unlocked,
            "lockout_remaining": lock_rem,
            "retry_after_secs": lock_rem,
        }

    @r.route("POST", r"/api/auth/unlock", auth="public", max_bytes=8192)
    def _unlock(ctx: RequestContext) -> RouteResponse:
        pin = str(ctx.body.get("pin") or "")
        ok, res, rem = app.pin_gate.verify_pin(pin, ctx.client_ip)
        if not ok:
            status = 429 if res == "locked_out" else (503 if res == "pin_not_configured" else 401)
            return RouteResponse(
                status=status,
                payload={
                    "ok": False,
                    "unlocked": False,
                    "authenticated": False,
                    "error": res,
                    "lockout_remaining": rem,
                    "retry_after_secs": rem,
                },
            )
        secure_flag = "; Secure" if ctx.headers.get("x-forwarded-proto", "").lower() == "https" else ""
        cookie = f"{COOKIE_NAME}={res}; HttpOnly; SameSite=Strict; Path=/{secure_flag}"
        return RouteResponse(
            status=200,
            payload={"ok": True, "unlocked": True, "authenticated": True},
            headers=[("Set-Cookie", cookie)],
        )

    @r.route("POST", r"/api/auth/lock", auth="public", max_bytes=4096)
    def _lock(ctx: RequestContext) -> RouteResponse:
        app.pin_gate.revoke_session(_cookie_value(ctx.headers))
        cookie = f"{COOKIE_NAME}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"
        return RouteResponse(
            status=200,
            payload={"ok": True, "unlocked": False, "authenticated": False},
            headers=[("Set-Cookie", cookie)],
        )

    @r.route("GET", r"/api/status", auth="pin")
    def _status(_ctx: RequestContext) -> tuple[int, Any]:
        halt_state = app.halt.state()
        pub_persona = public_persona_view(app.config.persona)
        return 200, {
            "ok": True,
            "halted": halt_state["halted"],
            "halt": halt_state,
            "counts": app.db.counts(),
            "persona": pub_persona,
            "timezone": app.config.timezone,
        }

    @r.route("GET", r"/api/timeline", auth="pin")
    def _timeline(ctx: RequestContext) -> tuple[int, Any]:
        lim = int((ctx.query.get("limit") or ["60"])[0] or 60)
        return 200, {"ok": True, "items": app.db.list_audit(limit=lim)}

    @r.route("POST", r"/api/halt", auth="pin", halt_guarded=False, max_bytes=8192)
    def _halt(ctx: RequestContext) -> tuple[int, Any]:
        halted = bool(ctx.body.get("halted", True))
        reason = str(ctx.body.get("reason") or "")
        st = app.halt.set_halted(halted, reason=reason)
        app.db.audit("halt_toggle", "system", f"halted={halted} reason={reason[:120]}")
        return 200, {"ok": True, **st}

    @r.route("GET", r"/api/stream", auth="pin")
    def _stream(_ctx: RequestContext) -> RouteResponse:
        import json
        payload_json = json.dumps({
            "ok": True,
            "halted": app.halt.is_halted(),
            "counts": app.db.counts(),
        })
        sse = f"retry: 15000\nevent: status\ndata: {payload_json}\n\n".encode("utf-8")
        return RouteResponse(
            status=200,
            payload=sse,
            content_type="text/event-stream; charset=utf-8",
            headers=[("X-Accel-Buffering", "no")],
            is_raw=True,
        )
