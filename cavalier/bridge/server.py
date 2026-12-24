"""Loopback-only Cavalier Bridge HTTP & MCP server with compact + legacy tool dispatch."""

from __future__ import annotations

import hmac
import json
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from ..core.config import CavalierConfig
from ..core.halt import HaltManager
from ..core.http_pool import LoopbackClient
from ..core.metrics import MetricsLogger
from ..core.router import HttpRouter, RequestContext, RouteResponse
from ..core.shaker import BurstGovernor, ShakerScheduler
from .chrome_driver import ChromeXDriver
from .github_tools import (
    github_audit_repo_checklist,
    github_get_issue,
    github_list_issues,
    github_list_repos,
    github_post_approved_comment,
    github_repo_overview,
    handoff_import_media,
    handoff_list,
    handoff_read,
)
from .hf_tools import hf_account_overview, hf_audit_model_card, hf_local_inventory
from .ops_tools import (
    arena_status,
    homelab_diffuser_jobs,
    homelab_fleet_status,
    homelab_n8n_status,
    homelab_services_health,
    projects_progress_report,
)

_SAFE_ITEM_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_SAFE_GOAL_ID_RE = re.compile(r"^[0-9]{1,18}$")


COMPACT_TOOL_DEFS: list[dict[str, Any]] = [
    {
        "name": "cavalier_social",
        "description": "X, Studio, Articles, and Quiet Metrics. action: status, fetch_mentions, fetch_comments, search_niche, window_override, stage_draft, stage_article, list_threads, list_scout, create_post, update_post, reorder_thread, check_duplicate, archive_items, metrics_summary, metrics_snapshot.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "status", "fetch_mentions", "fetch_comments", "search_niche",
                        "window_override", "stage_draft", "stage_article", "list_threads",
                        "list_scout", "create_post", "update_post", "reorder_thread",
                        "check_duplicate", "archive_items", "metrics_summary", "metrics_snapshot",
                    ],
                },
                "args": {"type": "object"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "cavalier_hud",
        "description": "Present cards, focus nodes, media, or clear the workbench display.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["present", "focus_node", "show_card", "show_media", "clear"]},
                "args": {"type": "object"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "cavalier_code",
        "description": "GitHub and Hugging Face read-only inspection and card audits.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "gh_repos", "gh_overview", "gh_issues", "gh_issue", "gh_audit",
                        "hf_overview", "hf_local", "hf_audit", "handoff_list", "handoff_read",
                    ],
                },
                "args": {"type": "object"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "cavalier_fleet",
        "description": "Fleet status, Diffuser jobs, n8n, service health, and project progress.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "jobs", "n8n", "health", "progress_report", "arena_status"]},
                "args": {"type": "object"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "cavalier_hunts",
        "description": "List or upsert hardware/grant hunt opportunities.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "upsert"]},
                "args": {"type": "object"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "cavalier_focus",
        "description": "Read focus board or add/complete a daily goal.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["get", "add_goal", "complete_goal"]},
                "args": {"type": "object"},
            },
            "required": ["action"],
        },
    },
]

COMPACT_DISPATCH_MAP: dict[str, dict[str, str]] = {
    "cavalier_social": {
        "status": "x_status",
        "fetch_mentions": "x_fetch_mentions",
        "fetch_comments": "x_fetch_tweet_comments",
        "search_niche": "x_search_niche",
        "window_override": "x_window_override",
        "stage_draft": "x_stage_social_draft",
        "stage_article": "x_stage_article",
        "list_threads": "social_list_studio_threads",
        "list_scout": "social_list_scout",
        "create_post": "social_create_post",
        "update_post": "social_update_post",
        "reorder_thread": "social_reorder_thread",
        "check_duplicate": "social_check_already_posted",
        "archive_items": "social_archive_items",
        "metrics_summary": "metrics_summary",
        "metrics_snapshot": "metrics_snapshot",
    },
    "cavalier_hud": {
        "present": "hud_present",
        "focus_node": "hud_focus_node",
        "show_card": "hud_show_card",
        "show_media": "hud_show_media",
        "clear": "hud_clear",
    },
    "cavalier_code": {
        "gh_repos": "github_list_repos",
        "gh_overview": "github_repo_overview",
        "gh_issues": "github_list_issues",
        "gh_issue": "github_get_issue",
        "gh_audit": "github_audit_repo_checklist",
        "hf_overview": "hf_account_overview",
        "hf_local": "hf_local_inventory",
        "hf_audit": "hf_audit_model_card",
        "handoff_list": "handoff_list",
        "handoff_read": "handoff_read",
    },
    "cavalier_fleet": {
        "status": "homelab_fleet_status",
        "jobs": "homelab_diffuser_jobs",
        "n8n": "homelab_n8n_status",
        "health": "homelab_services_health",
        "progress_report": "projects_progress_report",
        "arena_status": "arena_status",
    },
    "cavalier_hunts": {
        "list": "hunts_list_opportunities",
        "upsert": "hunts_upsert_opportunity",
    },
    "cavalier_focus": {
        "get": "focus_get_board",
        "add_goal": "focus_add_goal",
        "complete_goal": "focus_complete_goal",
    },
}


class BridgeApp:
    """Core state container for Cavalier Bridge HTTP + MCP endpoints."""

    def __init__(
        self,
        config: CavalierConfig | None = None,
        *,
        driver: ChromeXDriver | None = None,
        metrics: MetricsLogger | None = None,
        halt: HaltManager | None = None,
    ) -> None:
        self.config = config or CavalierConfig.from_env()
        self.halt = halt or HaltManager(db_path=self.config.db_path, halt_file=self.config.halt_file)
        scheduler = ShakerScheduler(tz_name=self.config.timezone)
        self.governor = BurstGovernor(
            scheduler=scheduler,
            audit_log_path=self.config.audit_log_path,
            halt_checker=self.halt.is_halted,
        )
        self.driver = driver or ChromeXDriver(
            profile_dir=self.config.profile_dir,
            media_dir=self.config.media_dir,
            proofs_dir=self.config.proofs_dir,
            display=self.config.display,
            cdp_port=self.config.cdp_port,
            chrome_bin=self.config.chrome_bin,
            xvfb_bin=self.config.xvfb_bin,
        )
        self.metrics = metrics or MetricsLogger(
            self.config.db_path,
            persona=self.config.persona,
            markdown_log_path=self.config.metrics_log_path,
        )
        self.loopback = LoopbackClient(default_timeout=6.0, block_redirects=True, loopback_only=True)
        self.bridge_token = self.config.read_secret(self.config.bridge_token_file)
        self.operator_token = self.config.read_secret(self.config.operator_token_file)
        self.router = HttpRouter()
        self._register_routes()

    def auth_scope(self, auth_header: str) -> str | None:
        raw = (auth_header or "").strip()
        if raw.lower().startswith("bearer "):
            raw = raw[7:].strip()
        if not raw:
            return None
        if self.operator_token and hmac.compare_digest(raw, self.operator_token):
            return "operator"
        if self.bridge_token and hmac.compare_digest(raw, self.bridge_token):
            return "agent"
        return None

    def _mfd_post(self, path: str, payload: dict[str, Any]) -> tuple[int, Any]:
        headers = {}
        if self.bridge_token:
            headers["X-Cavalier-Bridge-Token"] = self.bridge_token
        url = f"http://{self.config.mfd_host}:{self.config.mfd_port}{path}"
        return self.loopback.request_json("POST", url, body=payload, headers=headers, timeout=8.0)

    def _mfd_get(self, path: str) -> tuple[int, Any]:
        headers = {}
        if self.bridge_token:
            headers["X-Cavalier-Bridge-Token"] = self.bridge_token
        url = f"http://{self.config.mfd_host}:{self.config.mfd_port}{path}"
        return self.loopback.request_json("GET", url, headers=headers, timeout=8.0)

    def dispatch_tool(self, name: str, args: dict[str, Any], *, auth_scope: str = "agent") -> dict[str, Any]:
        tname = (name or "").strip()
        if tname in COMPACT_DISPATCH_MAP:
            action = str(args.get("action") or "").strip()
            mapped = COMPACT_DISPATCH_MAP[tname].get(action)
            if not mapped:
                return {"ok": False, "error": "unknown_action", "tool": tname, "action": action}
            nested = args.get("args")
            merged = dict(nested) if isinstance(nested, dict) else {k: v for k, v in args.items() if k not in ("action", "args")}
            return self.dispatch_tool(mapped, merged, auth_scope=auth_scope)

        # Social & X tools
        if tname == "x_status":
            return {
                "ok": True,
                "driver": self.driver.status_dict(),
                "shaker": self.governor.snapshot(),
                "halted": self.halt.is_halted(),
            }
        if tname == "x_window_override":
            enabled = bool(args.get("enabled", False))
            mins = int(args.get("minutes", 120) or 120)
            reason = str(args.get("reason") or "")
            source = "http_operator" if auth_scope == "operator" else "mcp_agent"
            ok, out = self.governor.apply_window_override(
                enabled=enabled,
                minutes=mins,
                reason=reason,
                source=source,
            )
            return out if isinstance(out, dict) else {"ok": ok}
        if tname == "x_fetch_mentions":
            ov = bool(args.get("override_window", False)) if auth_scope == "operator" else False
            ok, why = self.governor.can_start_fetch(override_window=ov)
            if not ok:
                return {"ok": False, "error": "shaker_hold", "reason": why}
            lim = max(1, min(30, int(args.get("limit", 12) or 12)))
            res = self.driver.fetch_mentions(limit=lim)
            self.governor.mark_burst_end("fetch")
            return res
        if tname == "x_fetch_tweet_comments":
            ov = bool(args.get("override_window", False)) if auth_scope == "operator" else False
            ok, why = self.governor.can_start_fetch(override_window=ov)
            if not ok:
                return {"ok": False, "error": "shaker_hold", "reason": why}
            lim = max(1, min(30, int(args.get("limit", 12) or 12)))
            res = self.driver.fetch_tweet_comments(str(args.get("tweet_url") or ""), limit=lim)
            self.governor.mark_burst_end("fetch")
            return res
        if tname == "x_search_niche":
            ov = bool(args.get("override_window", False)) if auth_scope == "operator" else False
            ok, why = self.governor.can_start_fetch(override_window=ov)
            if not ok:
                return {"ok": False, "error": "shaker_hold", "reason": why}
            res = self.driver.search_niche(
                str(args.get("query") or ""),
                mode=str(args.get("mode") or "live"),
                limit=int(args.get("limit", 10) or 10),
                niche_tag=str(args.get("niche_tag") or ""),
            )
            self.governor.mark_burst_end("fetch")
            return res
        if tname == "x_stage_social_draft":
            payload = dict(args)
            payload.setdefault("kind", "studio")
            payload.setdefault("status", "SAVED")
            _, res = self._mfd_post("/api/social/new", payload)
            return res if isinstance(res, dict) else {"ok": False, "error": "mfd_error"}
        if tname == "x_stage_article":
            payload = {
                "kind": "studio",
                "format_kind": "article",
                "article_title": str(args.get("title") or args.get("article_title") or ""),
                "user_reply": str(args.get("body") or args.get("text") or ""),
                "cover_path": str(args.get("cover_path") or ""),
                "media_path": str(args.get("cover_path") or args.get("media_path") or ""),
                "status": "SAVED",
            }
            _, res = self._mfd_post("/api/social/new", payload)
            return res if isinstance(res, dict) else {"ok": False, "error": "mfd_error"}
        if tname == "metrics_summary":
            return self.metrics.summary(limit=int(args.get("limit", 30) or 30))
        if tname == "metrics_snapshot":
            surfaces = args.get("surfaces") if isinstance(args.get("surfaces"), list) else None
            override_data = (
                args.get("override_data")
                if (auth_scope == "operator" and isinstance(args.get("override_data"), dict))
                else None
            )
            return self.metrics.take_snapshot(
                surfaces=surfaces,
                override_data=override_data,
                tz_label=self.config.timezone,
            )
        if tname == "social_list_studio_threads":
            _, res = self._mfd_get("/api/social?bucket=studio")
            return res if isinstance(res, dict) else {"ok": False, "items": []}
        if tname == "social_list_scout":
            _, res = self._mfd_get("/api/social?bucket=scout")
            return res if isinstance(res, dict) else {"ok": False, "items": []}
        if tname == "social_create_post":
            _, res = self._mfd_post("/api/social/new", dict(args))
            return res if isinstance(res, dict) else {"ok": False}
        if tname == "social_update_post":
            item_id = str(args.get("id") or "").strip()
            if not _SAFE_ITEM_ID_RE.match(item_id):
                return {"ok": False, "error": "invalid_id"}
            _, res = self._mfd_post(f"/api/social/{item_id}/save-reply", dict(args))
            return res if isinstance(res, dict) else {"ok": False}
        if tname == "social_reorder_thread":
            _, res = self._mfd_post("/api/social/thread/reorder", dict(args))
            return res if isinstance(res, dict) else {"ok": False}
        if tname == "social_check_already_posted":
            _, res = self._mfd_post("/api/social/check-duplicate", dict(args))
            return res if isinstance(res, dict) else {"ok": False}
        if tname == "social_archive_items":
            _, res = self._mfd_post("/api/social/bulk-archive", dict(args))
            return res if isinstance(res, dict) else {"ok": False}

        # GitHub / HF / Handoff tools
        gh_owner = str(args.get("owner") or self.config.persona.get("github_owner") or "")
        hf_owner = str(args.get("owner") or self.config.persona.get("hf_owner") or "")
        if tname == "github_list_repos":
            return github_list_repos(gh_owner, visibility=str(args.get("visibility") or "all"), limit=int(args.get("limit", 25) or 25), gh_bin=self.config.gh_bin)
        if tname == "github_repo_overview":
            return github_repo_overview(gh_owner, str(args.get("repo") or ""), gh_bin=self.config.gh_bin)
        if tname == "github_list_issues":
            return github_list_issues(gh_owner, str(args.get("repo") or ""), kind=str(args.get("kind") or "issue"), state=str(args.get("state") or "open"), limit=int(args.get("limit", 15) or 15), gh_bin=self.config.gh_bin)
        if tname == "github_get_issue":
            return github_get_issue(gh_owner, str(args.get("repo") or ""), int(args.get("number", 0) or 0), kind=str(args.get("kind") or "issue"), gh_bin=self.config.gh_bin)
        if tname == "github_audit_repo_checklist":
            return github_audit_repo_checklist(gh_owner, str(args.get("repo") or ""), gh_bin=self.config.gh_bin)
        if tname == "hf_account_overview":
            return hf_account_overview(hf_owner, token_file=self.config.hf_token_file)
        if tname == "hf_local_inventory":
            return hf_local_inventory(self.config.hf_export_dir, self.config.hf_cache_dir)
        if tname == "hf_audit_model_card":
            return hf_audit_model_card(str(args.get("target") or ""), export_dir=self.config.hf_export_dir, banned_terms=self.config.persona.get("banned_terms"))
        if tname == "handoff_list":
            return handoff_list(self.config.handoff_dir, str(args.get("subdir") or ""))
        if tname == "handoff_read":
            return handoff_read(self.config.handoff_dir, str(args.get("rel_path") or ""), int(args.get("max_chars", 32000) or 32000))
        if tname == "handoff_import_media":
            if auth_scope != "operator":
                return {"ok": False, "error": "operator_required"}
            return handoff_import_media(self.config.handoff_dir, self.config.media_dir, str(args.get("rel_path") or ""), str(args.get("target_name") or ""))

        # Fleet & ops tools
        if tname == "homelab_fleet_status":
            return homelab_fleet_status(self.config.diffuser_url)
        if tname == "homelab_diffuser_jobs":
            return homelab_diffuser_jobs(self.config.diffuser_url, limit=int(args.get("limit", 20) or 20))
        if tname == "homelab_n8n_status":
            return homelab_n8n_status(self.config.n8n_url)
        if tname == "homelab_services_health":
            return homelab_services_health({
                "nod": f"{self.config.nod_url}/api/health",
                "diffuser": f"{self.config.diffuser_url}/v1/fleet/workers",
                "n8n": f"{self.config.n8n_url}/healthz",
                "laya": f"{self.config.laya_url}/health",
                "arena": f"{self.config.arena_url}/api/health",
            })
        if tname == "projects_progress_report":
            return projects_progress_report(self.config.streamline_db_path)
        if tname == "arena_status":
            return arena_status(self.config.arena_url)

        # HUD, Hunts, Focus proxies
        if tname in ("hud_present", "hud_focus_node", "hud_show_card", "hud_show_media"):
            _, res = self._mfd_post("/api/hud/direct", {"tool": tname, **args})
            return res if isinstance(res, dict) else {"ok": False}
        if tname == "hud_clear":
            _, res = self._mfd_post("/api/hud/clear", {})
            return res if isinstance(res, dict) else {"ok": False}
        if tname == "hunts_list_opportunities":
            _, res = self._mfd_get("/api/social/hunts")
            return res if isinstance(res, dict) else {"ok": False}
        if tname == "hunts_upsert_opportunity":
            _, res = self._mfd_post("/api/social/hunts", dict(args))
            return res if isinstance(res, dict) else {"ok": False}
        if tname == "focus_get_board":
            _, res = self._mfd_get("/api/focus")
            return res if isinstance(res, dict) else {"ok": False}
        if tname == "focus_add_goal":
            _, res = self._mfd_post("/api/focus/goals", dict(args))
            return res if isinstance(res, dict) else {"ok": False}
        if tname == "focus_complete_goal":
            gid = str(args.get("id") or "").strip()
            if not _SAFE_GOAL_ID_RE.match(gid):
                return {"ok": False, "error": "invalid_id"}
            _, res = self._mfd_post(f"/api/focus/goals/{gid}/done", {})
            return res if isinstance(res, dict) else {"ok": False}

        return {"ok": False, "error": "unknown_tool", "tool": tname}

    def handle_mcp(self, rpc: dict[str, Any], *, auth_scope: str = "agent") -> dict[str, Any]:
        rpc_id = rpc.get("id")
        method = str(rpc.get("method") or "")
        params = rpc.get("params") if isinstance(rpc.get("params"), dict) else {}

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "cavalier-bridge", "version": "1.0.0"},
                },
            }
        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {"tools": COMPACT_TOOL_DEFS},
            }
        if method == "tools/call":
            tname = str(params.get("name") or "")
            targs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            out = self.dispatch_tool(tname, targs, auth_scope=auth_scope)
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=True)}],
                    "isError": not bool(out.get("ok", True)),
                },
            }
        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "error": {"code": -32601, "message": f"Unknown method: {method}"},
        }

    def _register_routes(self) -> None:
        r = self.router

        @r.route("GET", r"/health", auth="public")
        def _health(_ctx: RequestContext) -> tuple[int, Any]:
            return 200, {"ok": True, "service": "cavalier-bridge", "version": "1.0.0"}

        @r.route("POST", r"/mcp", auth="bridge", halt_guarded=False)
        def _mcp(ctx: RequestContext) -> tuple[int, Any]:
            scope = self.auth_scope(ctx.headers.get("authorization", "")) or "agent"
            return 200, self.handle_mcp(ctx.body, auth_scope=scope)

        @r.route("GET", r"/api/x/status", auth="bridge")
        def _x_status(_ctx: RequestContext) -> tuple[int, Any]:
            return 200, self.dispatch_tool("x_status", {})

        @r.route("GET", r"/api/x/window-override", auth="bridge")
        def _get_ov(_ctx: RequestContext) -> tuple[int, Any]:
            snap = self.governor.snapshot()
            return 200, {
                "ok": True,
                "active": snap["window_override_active"],
                "override_until_utc": snap["window_override_until_utc"],
                "remaining_secs": snap["window_override_remaining_secs"],
            }

        @r.route("POST", r"/api/x/window-override", auth="operator", halt_guarded=True)
        def _set_ov(ctx: RequestContext) -> tuple[int, Any]:
            enabled = bool(ctx.body.get("enabled", False))
            mins = int(ctx.body.get("minutes", 120) or 120)
            reason = str(ctx.body.get("reason") or "")
            ok, out = self.governor.apply_window_override(
                enabled=enabled,
                minutes=mins,
                reason=reason,
                source="http_operator",
            )
            return (200 if ok else 409), out

        @r.route("POST", r"/api/x/publish-thread", auth="operator", halt_guarded=True)
        def _pub_thread(ctx: RequestContext) -> tuple[int, Any]:
            posts = ctx.body.get("posts")
            if not isinstance(posts, list):
                return 400, {"ok": False, "error": "posts_list_required"}
            dry_run = bool(ctx.body.get("dry_run", True))
            if not dry_run:
                ok_g, why = self.governor.can_start_publish(override_window=bool(ctx.body.get("override_window", False)))
                if not ok_g:
                    return 429, {"ok": False, "error": "shaker_hold", "reason": why}
            res = self.driver.publish_thread(posts, dry_run=dry_run)
            if not dry_run and res.get("ok"):
                self.governor.mark_burst_end("publish")
            return (200 if res.get("ok") else 409), res

        @r.route("POST", r"/api/x/publish-reply", auth="operator", halt_guarded=True)
        def _pub_reply(ctx: RequestContext) -> tuple[int, Any]:
            dry_run = bool(ctx.body.get("dry_run", True))
            if not dry_run:
                ok_g, why = self.governor.can_start_publish(override_window=bool(ctx.body.get("override_window", False)))
                if not ok_g:
                    return 429, {"ok": False, "error": "shaker_hold", "reason": why}
            res = self.driver.publish_reply(
                str(ctx.body.get("parent_url") or ""),
                str(ctx.body.get("text") or ""),
                media_path=str(ctx.body.get("media_path") or ""),
                dry_run=dry_run,
            )
            if not dry_run and res.get("ok"):
                self.governor.mark_burst_end("publish")
            return (200 if res.get("ok") else 409), res

        @r.route("POST", r"/api/github/comment", auth="operator", halt_guarded=True)
        def _gh_comment(ctx: RequestContext) -> tuple[int, Any]:
            return github_post_approved_comment(
                str(ctx.body.get("url") or ""),
                str(ctx.body.get("body") or ""),
                gh_bin=self.config.gh_bin,
            )


def create_server(app: BridgeApp) -> ThreadingHTTPServer:
    host = app.config.bridge_host
    if host not in ("127.0.0.1", "::1", "localhost"):
        raise ValueError("Cavalier Bridge must bind strictly to loopback.")

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _handle(self) -> None:
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            auth_hdr = self.headers.get("Authorization") or ""
            resp, should_close = app.router.dispatch(
                method=self.command,
                path=parsed.path,
                query=qs,
                headers=self.headers,
                remote_addr=self.client_address[0],
                rfile=self.rfile,
                is_pin_auth=lambda: False,
                is_bridge_auth=lambda: app.auth_scope(auth_hdr) in ("agent", "operator"),
                is_operator_auth=lambda: app.auth_scope(auth_hdr) == "operator",
                is_halted=app.halt.is_halted,
                is_https=False,
            )
            raw = json.dumps(resp.payload, ensure_ascii=False).encode("utf-8")
            if should_close:
                self.close_connection = True
            self.send_response(resp.status)
            for k, v in resp.headers:
                self.send_header(k, v)
            self.send_header("Content-Type", resp.content_type)
            self.send_header("Content-Length", str(len(raw)))
            if should_close:
                self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)

        def do_GET(self) -> None:
            self._handle()

        def do_POST(self) -> None:
            self._handle()

        def do_PUT(self) -> None:
            self._handle()

        def do_PATCH(self) -> None:
            self._handle()

        def do_DELETE(self) -> None:
            self._handle()

    return ThreadingHTTPServer((host, app.config.bridge_port), Handler)
