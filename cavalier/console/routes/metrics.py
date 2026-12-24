"""Quiet Daily Metrics API routes."""

from __future__ import annotations

from typing import Any

from ...core.router import RequestContext, RouteResponse


def register(app: Any) -> None:
    r = app.router

    @r.route("GET", r"/api/social/metrics", auth="pin")
    def _get_metrics(ctx: RequestContext) -> tuple[int, Any]:
        try:
            lim = int((ctx.query.get("limit") or ["30"])[0] or 30)
        except ValueError:
            lim = 30
        return 200, app.metrics.summary(limit=lim)

    @r.route("POST", r"/api/social/metrics/snapshot", auth="pin", halt_guarded=True, max_bytes=65536)
    def _snap_metrics(ctx: RequestContext) -> tuple[int, Any]:
        surfaces = ctx.body.get("surfaces") if isinstance(ctx.body.get("surfaces"), list) else None
        override_data = ctx.body.get("override_data") if isinstance(ctx.body.get("override_data"), dict) else None
        res = app.metrics.take_snapshot(
            surfaces=surfaces,
            override_data=override_data,
            tz_label=app.config.timezone,
        )
        app.db.audit("metrics_snapshot", "metrics", f"quiet={res.get('quiet')} alerts={len(res.get('milestone_alerts') or [])}")
        return 200, res

    @r.route("GET", r"/api/social/metrics/export", auth="pin")
    def _export_metrics(ctx: RequestContext) -> RouteResponse:
        try:
            lim = int((ctx.query.get("limit") or ["90"])[0] or 90)
        except ValueError:
            lim = 90
        md = app.metrics.export_markdown(limit=lim)
        return RouteResponse(
            status=200,
            payload=md.encode("utf-8"),
            content_type="text/markdown; charset=utf-8",
            headers=[("Content-Disposition", 'attachment; filename="metrics-log.md"')],
            is_raw=True,
        )
