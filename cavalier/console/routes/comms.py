"""Comms triage and dispatch queue routes."""

from __future__ import annotations

from typing import Any

from ...core.router import RequestContext


def register(app: Any) -> None:
    r = app.router

    @r.route("GET", r"/api/comms", auth="pin")
    def _list_comms(ctx: RequestContext) -> tuple[int, Any]:
        status = (ctx.query.get("status") or [""])[0] or None
        return 200, {"ok": True, "items": app.db.list_comms(status=status)}

    @r.route("POST", r"/api/comms/ingest", auth="pin_or_bridge", halt_guarded=True, max_bytes=262144)
    def _ingest_comms(ctx: RequestContext) -> tuple[int, Any]:
        payload = dict(ctx.body)
        if ctx.auth_mode != "pin":
            raw_status = str(payload.get("status") or "PENDING").strip().upper()
            payload["status"] = raw_status if raw_status in ("PENDING", "WAITING_OPERATOR") else "PENDING"
            payload.pop("approval_receipt", None)
            payload.pop("approval_receipt_json", None)
            item = app.db.upsert_comms(payload, restrict_ingest=True)
        else:
            item = app.db.upsert_comms(payload, restrict_ingest=True)
        return 200, {"ok": True, "item": item}

    @r.route("POST", r"/api/comms/(?P<comms_id>[A-Za-z0-9_-]+)/(?P<action>approve|dismiss|archive)", auth="pin", halt_guarded=True, max_bytes=16384)
    def _act_comms(ctx: RequestContext) -> tuple[int, Any]:
        cid = ctx.params["comms_id"]
        act = ctx.params["action"]
        status_map = {
            "approve": "APPROVED",
            "dismiss": "DISMISSED",
            "archive": "ARCHIVED",
        }
        existing = next((c for c in app.db.list_comms(limit=500) if str(c.get("id")) == cid), None)
        if not existing:
            return 404, {"ok": False, "error": "not_found"}
        updated = app.db.upsert_comms({
            **existing,
            "id": cid,
            "status": status_map[act],
            "draft_text": str(ctx.body.get("draft_text") or existing.get("draft_text") or ""),
        })
        app.db.audit(f"comms_{act}", cid, f"status={status_map[act]}")
        return 200, {"ok": True, "item": updated}

    @r.route("GET", r"/api/dispatch", auth="pin")
    def _list_dispatch(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, {"ok": True, "items": app.db.list_dispatch()}
