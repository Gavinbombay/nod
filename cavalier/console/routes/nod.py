"""Nod proxy, workspace bundle, approvals, and chat routes."""

from __future__ import annotations

from typing import Any

from ...core.router import RequestContext


def register(app: Any) -> None:
    r = app.router

    @r.route("GET", r"/api/nod/workspace", auth="pin")
    def _nod_ws(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, {"ok": True, **app.nod.get_nod_workspace_bundle()}

    @r.route("GET", r"/api/nod/models", auth="pin")
    def _nod_models(_ctx: RequestContext) -> tuple[int, Any]:
        st, data = app.nod.request("GET", "/api/models", timeout=6.0)
        return st, data

    @r.route("GET", r"/api/nod/approvals", auth="pin")
    def _nod_approvals(_ctx: RequestContext) -> tuple[int, Any]:
        return app.nod.list_approvals()

    @r.route("POST", r"/api/nod/approvals/(?P<approval_id>[A-Za-z0-9_-]+)/decide", auth="pin", halt_guarded=True, max_bytes=16384)
    def _nod_decide(ctx: RequestContext) -> tuple[int, Any]:
        if "approved" in ctx.body:
            approved = bool(ctx.body.get("approved"))
        else:
            dec = str(ctx.body.get("decision") or "").strip().lower()
            approved = dec in ("approve", "approved", "allow", "yes")
        return app.nod.decide_approval(
            ctx.params["approval_id"],
            approved,
            message_id=str(ctx.body.get("message_id") or ""),
            thread_id=str(ctx.body.get("thread_id") or ""),
            text=str(ctx.body.get("text") or ""),
        )

    @r.route("GET", r"/api/chat", auth="pin")
    def _chat_hist(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, {"ok": True, "messages": app.db.list_chat(limit=60)}

    @r.route("POST", r"/api/chat", auth="pin", halt_guarded=True, max_bytes=65536)
    def _chat_send(ctx: RequestContext) -> tuple[int, Any]:
        text = str(ctx.body.get("text") or ctx.body.get("message") or "").strip()
        if not text:
            return 400, {"ok": False, "error": "empty_message"}
        app.db.append_chat("user", text)
        st, res = app.nod.request("POST", "/api/messages", body={"text": text}, timeout=20.0)
        return st, {"ok": 200 <= st < 300, "nod": res}

    @r.route("GET", r"/api/chat/live", auth="pin")
    def _chat_live(_ctx: RequestContext) -> tuple[int, Any]:
        st, state = app.nod.request("GET", "/api/state", timeout=5.0)
        if st != 200 or not isinstance(state, dict):
            return 200, {"ok": False, "active": False, "messages": []}
        return 200, {"ok": True, "active": bool(state.get("busy")), "messages": state.get("messages") or []}
