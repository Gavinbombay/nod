"""Fleet vitals, memory, focus, brief, laya, apps, and updates routes."""

from __future__ import annotations

from typing import Any

from ...core.router import RequestContext
from ..apps_deck import get_n8n_status
from ..fleet_vitals import collect_vitals
from ..focus_hub import get_focus_board
from ..laya_gate import laya_status
from ..morning_brief import build_morning_brief
from ..updates_hub import get_updates_summary


def register(app: Any) -> None:
    r = app.router

    @r.route("GET", r"/api/fleet/vitals", auth="pin")
    def _vitals(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, collect_vitals(app.integrations)

    @r.route("GET", r"/api/fleet/jobs", auth="pin")
    def _jobs(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, app.integrations.fleet_jobs()

    @r.route("GET", r"/api/system", auth="pin")
    def _system(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, {
            "ok": True,
            "services": app.integrations.probe_all_health(),
            "halted": app.halt.is_halted(),
        }

    @r.route("GET", r"/api/memory", auth="pin")
    def _memory(ctx: RequestContext) -> tuple[int, Any]:
        q = (ctx.query.get("q") or [""])[0]
        return 200, app.integrations.memory_search(q)

    @r.route("GET", r"/api/focus", auth="pin_or_bridge")
    def _focus(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, get_focus_board(app.db)

    @r.route("POST", r"/api/focus/goals", auth="pin_or_bridge", halt_guarded=True, max_bytes=16384)
    def _add_goal(ctx: RequestContext) -> tuple[int, Any]:
        title = str(ctx.body.get("title") or "").strip()
        if not title:
            return 400, {"ok": False, "error": "title_required"}
        g = app.db.add_goal(title, str(ctx.body.get("project_id") or ""))
        return 200, {"ok": True, "goal": g}

    @r.route("POST", r"/api/focus/goals/(?P<goal_id>[0-9]+)/done", auth="pin_or_bridge", halt_guarded=True, max_bytes=4096)
    def _done_goal(ctx: RequestContext) -> tuple[int, Any]:
        g = app.db.update_goal_status(int(ctx.params["goal_id"]), "done")
        return (200 if g else 404), ({"ok": True, "goal": g} if g else {"ok": False, "error": "not_found"})

    @r.route("GET", r"/api/brief/morning", auth="pin")
    def _brief(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, build_morning_brief(app.db, halted=app.halt.is_halted())

    @r.route("GET", r"/api/laya/status", auth="pin")
    def _laya(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, laya_status(app.config)

    @r.route("GET", r"/api/apps/n8n", auth="pin")
    def _n8n(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, get_n8n_status(app.config)

    @r.route("GET", r"/api/apps/updates", auth="pin")
    def _updates(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, get_updates_summary()

    @r.route("POST", r"/api/apps/updates/run", auth="pin", halt_guarded=True, max_bytes=8192)
    def _updates_run(_ctx: RequestContext) -> tuple[int, Any]:
        app.db.audit("updates_run", "system", "manual check requested")
        return 200, {"ok": True, "status": "checked", "summary": get_updates_summary()}

    @r.route("GET", r"/api/projects/board", auth="pin")
    def _projects_board(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, {
            "ok": True,
            "projects": app.db.list_project_priorities(),
            "goals": app.db.list_goals(),
        }

    @r.route("GET", r"/api/memory/graph", auth="pin")
    def _memory_graph(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, {
            "ok": True,
            "nodes": [],
            "edges": [],
            "status": "unavailable",
        }
