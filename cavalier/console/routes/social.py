"""Social workbench, preflight, playbook, media, GitHub/HF, and hunts routes."""

from __future__ import annotations

import json
import os
import re
import urllib.parse
from pathlib import Path
from typing import Any

from ...core.router import RequestContext
from ..hunts_hub import list_hunts
from ..playbook_hub import build_public_playbook
from ..social_engine import evaluate_draft
from ..social_platforms import get_github_repos, get_hf_local, get_hf_overview

SAFE_MEDIA_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
ALLOWED_UPLOAD_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".mov", ".webm"})


def register(app: Any) -> None:
    r = app.router

    @r.route("POST", r"/api/preflight", auth="pin_or_bridge", halt_guarded=False, max_bytes=262144)
    def _preflight(ctx: RequestContext) -> tuple[int, Any]:
        b = ctx.body
        res = evaluate_draft(
            app.db,
            app.config.persona,
            text=str(b.get("text") or ""),
            platform=str(b.get("platform") or "x"),
            attachments=b.get("attachments"),
            context_type=str(b.get("context_type") or "general"),
            item_kind=str(b.get("format_kind") or b.get("item_kind") or "post"),
            author_handle=str(b.get("author_handle") or ""),
            cover_path=str(b.get("cover_path") or ""),
        )
        return 200, res

    @r.route("GET", r"/api/social/playbook", auth="pin")
    def _playbook(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, build_public_playbook(
            app.config.persona,
            recent_links_today=app.db.count_recent_links_today(),
        )

    @r.route("GET", r"/api/social/status", auth="pin")
    def _social_status(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, {
            "ok": True,
            "bridge": app.integrations.probe_x_bridge(),
            "counts": app.db.counts(),
        }

    @r.route("GET", r"/api/social/github/repos", auth="pin")
    def _gh_repos(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, get_github_repos(app.config)

    @r.route("GET", r"/api/social/github/issues", auth="pin")
    def _gh_issues(ctx: RequestContext) -> tuple[int, Any]:
        repo = str((ctx.query.get("repo") or [""])[0]).strip()
        kind = str((ctx.query.get("kind") or ["issue"])[0]).strip()
        state = str((ctx.query.get("state") or ["open"])[0]).strip()
        owner = str(app.config.persona.get("github_owner") or "")
        if not repo or not owner:
            return 200, {"ok": True, "items": [], "status": "unavailable"}
        from ...bridge.github_tools import github_list_issues
        res = github_list_issues(owner, repo, kind=kind, state=state, gh_bin=app.config.gh_bin)
        return 200, res

    @r.route("GET", r"/api/social/github/audit", auth="pin")
    def _gh_audit(ctx: RequestContext) -> tuple[int, Any]:
        repo = str((ctx.query.get("repo") or [""])[0]).strip()
        owner = str(app.config.persona.get("github_owner") or "")
        if not repo or not owner:
            return 200, {"ok": True, "checks": [], "status": "unavailable"}
        from ...bridge.github_tools import github_audit_repo_checklist
        return 200, github_audit_repo_checklist(owner, repo, gh_bin=app.config.gh_bin)

    @r.route("GET", r"/api/social/github/priority-replies", auth="pin")
    def _gh_priority_replies(_ctx: RequestContext) -> tuple[int, Any]:
        items = [c for c in app.db.list_comms(limit=100) if c.get("platform") == "github" and c.get("status") in ("PENDING", "WAITING_OPERATOR")]
        return 200, {"ok": True, "items": items}

    @r.route("POST", r"/api/social/github/triage", auth="pin", halt_guarded=True, max_bytes=65536)
    def _gh_triage(ctx: RequestContext) -> tuple[int, Any]:
        b = ctx.body
        item = app.db.upsert_comms({
            "id": str(b.get("id") or "") or None,
            "platform": "github",
            "source_type": str(b.get("source_type") or b.get("kind") or "issue"),
            "author_handle": str(b.get("author_handle") or ""),
            "source_ref": str(b.get("source_ref") or b.get("url") or ""),
            "source_title": str(b.get("source_title") or b.get("title") or ""),
            "source_body": str(b.get("source_body") or b.get("body") or ""),
            "draft_text": str(b.get("draft_text") or ""),
            "status": str(b.get("status") or "PENDING"),
        })
        app.db.audit("github_triage", str(item.get("id")), "staged")
        return 200, {"ok": True, "item": item}

    @r.route("GET", r"/api/social/hf", auth="pin")
    def _hf_overview(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, get_hf_overview(app.config)

    @r.route("GET", r"/api/social/hf/audit", auth="pin")
    def _hf_local(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, get_hf_local(app.config)

    @r.route("GET", r"/api/social/media", auth="pin")
    def _list_media(_ctx: RequestContext) -> tuple[int, Any]:
        mdir = app.config.media_dir
        files = []
        if mdir.is_dir():
            for p in sorted(mdir.iterdir())[:200]:
                if p.is_file() and not p.is_symlink():
                    files.append({"name": p.name, "size": p.stat().st_size, "url": f"/api/social/media/{urllib.parse.quote(p.name)}"})
        return 200, {"ok": True, "files": files}

    @r.route("GET", r"/api/social", auth="pin")
    def _list_social(ctx: RequestContext) -> tuple[int, Any]:
        bucket = (ctx.query.get("bucket") or [""])[0] or None
        return 200, {
            "ok": True,
            "bucket": bucket or "all",
            "items": app.db.list_social_items(bucket=bucket),
            "bridge": app.integrations.probe_x_bridge(),
        }

    @r.route("POST", r"/api/social/new", auth="pin_or_bridge", halt_guarded=True, max_bytes=262144)
    def _new_social(ctx: RequestContext) -> tuple[int, Any]:
        b = ctx.body
        fmt = str(b.get("format_kind") or "post").strip().lower()
        text = str(b.get("user_reply") or b.get("text") or "")
        cover = str(b.get("cover_path") or "")
        pf = evaluate_draft(
            app.db,
            app.config.persona,
            text=text,
            platform=str(b.get("platform") or "x"),
            attachments=b.get("media_path") or b.get("attachments"),
            item_kind=fmt,
            author_handle=str(b.get("author_handle") or ""),
            cover_path=cover,
        )
        payload = dict(b)
        is_pin = ctx.auth_mode == "pin"
        if is_pin:
            req_status = str(payload.get("status") or "SAVED").strip().upper()
            if req_status in ("QUEUED", "SCHEDULED", "SHAKER_QUEUED") and not pf["ok"]:
                return 409, {"ok": False, "error": "preflight_failed", "preflight": pf}
        payload["format_kind"] = fmt
        if is_pin:
            payload["proof_preflight"] = pf
        else:
            # Non-PIN callers cannot supply preflight verdicts or privileged statuses.
            payload.pop("proof_preflight", None)
            payload.pop("proof_preflight_json", None)
            payload.pop("laya_verdict", None)
            payload.pop("laya_verdict_json", None)
            payload.pop("approval_receipt", None)
            payload.pop("approval_receipt_json", None)
            payload.pop("final_text", None)
            payload.pop("shipped_at_utc", None)
            payload.pop("live_url", None)
        item = app.db.create_social_item(payload, allow_privileged=is_pin)
        if not is_pin:
            item = app.db.update_social_item(str(item.get("id")), {"proof_preflight_json": json.dumps(pf)}) or item
        app.db.audit("social_create", item.get("id"), f"kind={item.get('kind')} fmt={fmt} auth={ctx.auth_mode}")
        return 200, {"ok": True, "item": item, "preflight": pf}

    @r.route("POST", r"/api/social/ingest", auth="pin_or_bridge", halt_guarded=True, max_bytes=524288)
    def _ingest_social(ctx: RequestContext) -> tuple[int, Any]:
        items = ctx.body.get("items") or []
        if not isinstance(items, list):
            return 400, {"ok": False, "error": "items_list_required"}
        res = app.db.ingest_social_items(items, allow_privileged=False)
        return 200, {"ok": True, **res}

    @r.route("POST", r"/api/social/check-duplicate", auth="pin_or_bridge", halt_guarded=False, max_bytes=32768)
    def _check_dup(ctx: RequestContext) -> tuple[int, Any]:
        return 200, {"ok": True, **app.db.check_duplicate_text(str(ctx.body.get("text") or ""))}

    @r.route("POST", r"/api/social/bulk-archive", auth="pin_or_bridge", halt_guarded=True, max_bytes=65536)
    def _bulk_archive(ctx: RequestContext) -> tuple[int, Any]:
        ids = ctx.body.get("ids") or []
        if not isinstance(ids, list):
            return 400, {"ok": False, "error": "ids_list_required"}
        req_status = str(ctx.body.get("status") or "ARCHIVED").strip().upper()
        if req_status != "ARCHIVED":
            return 400, {"ok": False, "error": "invalid_archive_status"}
        count = app.db.bulk_archive_social(ids, status="ARCHIVED")
        return 200, {"ok": True, "updated": count}

    @r.route("POST", r"/api/social/thread/reorder", auth="pin_or_bridge", halt_guarded=True, max_bytes=65536)
    def _reorder(ctx: RequestContext) -> tuple[int, Any]:
        order = ctx.body.get("order") or []
        if not isinstance(order, list):
            return 400, {"ok": False, "error": "order_list_required"}
        for idx, item_id in enumerate(order):
            app.db.update_social_item(str(item_id), {"scout_score": max(0, 100 - idx)})
        return 200, {"ok": True, "order": order}

    @r.route("POST", r"/api/social/(?P<item_id>[A-Za-z0-9_-]+)/save-reply", auth="pin_or_bridge", halt_guarded=True, max_bytes=262144)
    def _save_reply(ctx: RequestContext) -> tuple[int, Any]:
        item_id = ctx.params["item_id"]
        existing = app.db.get_social_item(item_id)
        if not existing:
            return 404, {"ok": False, "error": "not_found"}
        reply = str(ctx.body.get("user_reply") or ctx.body.get("text") or "")
        fmt = str(ctx.body.get("format_kind") or existing.get("format_kind") or "post")
        cover = str(ctx.body.get("cover_path") or existing.get("cover_path") or "")
        pf = evaluate_draft(
            app.db,
            app.config.persona,
            text=reply,
            platform=str(existing.get("platform") or "x"),
            attachments=ctx.body.get("media_path") or existing.get("media_path"),
            item_kind=fmt,
            author_handle=str(existing.get("author_handle") or ""),
            cover_path=cover,
        )
        updated = app.db.update_social_item(item_id, {
            "user_reply": reply,
            "format_kind": fmt,
            "article_title": str(ctx.body.get("article_title") or existing.get("article_title") or ""),
            "cover_path": cover,
            "proof_preflight_json": json.dumps(pf),
        })
        return 200, {"ok": True, "item": updated, "preflight": pf}

    @r.route("POST", r"/api/social/(?P<item_id>[A-Za-z0-9_-]+)/proof", auth="pin_or_bridge", halt_guarded=True, max_bytes=262144)
    def _proof(ctx: RequestContext) -> tuple[int, Any]:
        item_id = ctx.params["item_id"]
        existing = app.db.get_social_item(item_id)
        if not existing:
            return 404, {"ok": False, "error": "not_found"}
        text = str(ctx.body.get("text") or existing.get("user_reply") or existing.get("proofed_reply") or "")
        pf = evaluate_draft(
            app.db,
            app.config.persona,
            text=text,
            platform=str(existing.get("platform") or "x"),
            attachments=existing.get("media_path"),
            item_kind=str(existing.get("format_kind") or "post"),
            author_handle=str(existing.get("author_handle") or ""),
            cover_path=str(existing.get("cover_path") or ""),
        )
        updated = app.db.update_social_item(item_id, {
            "proofed_reply": text,
            "proof_preflight_json": json.dumps(pf),
            "status": "PROOFED" if pf["ok"] else existing.get("status", "INBOX"),
        })
        return 200, {"ok": True, "item": updated, "preflight": pf}

    @r.route("POST", r"/api/social/(?P<item_id>[A-Za-z0-9_-]+)/approve", auth="pin", halt_guarded=True, max_bytes=16384)
    def _approve_social(ctx: RequestContext) -> tuple[int, Any]:
        item_id = ctx.params["item_id"]
        existing = app.db.get_social_item(item_id)
        if not existing:
            return 404, {"ok": False, "error": "not_found"}
        text = str(ctx.body.get("final_text") or existing.get("proofed_reply") or existing.get("user_reply") or "")
        pf = evaluate_draft(
            app.db,
            app.config.persona,
            text=text,
            platform=str(existing.get("platform") or "x"),
            attachments=existing.get("media_path"),
            item_kind=str(existing.get("format_kind") or "post"),
            author_handle=str(existing.get("author_handle") or ""),
            cover_path=str(existing.get("cover_path") or ""),
        )
        if not pf["ok"]:
            return 409, {"ok": False, "error": "preflight_failed", "preflight": pf}
        updated = app.db.update_social_item(item_id, {"final_text": text, "status": "QUEUED", "proof_preflight_json": json.dumps(pf)})
        app.db.audit("social_approve", item_id, "queued")
        return 200, {"ok": True, "item": updated, "preflight": pf}

    @r.route("POST", r"/api/social/(?P<item_id>[A-Za-z0-9_-]+)/accept", auth="pin", halt_guarded=True, max_bytes=16384)
    def _accept_social(ctx: RequestContext) -> tuple[int, Any]:
        return _approve_social(ctx)

    @r.route("POST", r"/api/social/(?P<item_id>[A-Za-z0-9_-]+)/hold", auth="pin", halt_guarded=True, max_bytes=16384)
    def _hold_social(ctx: RequestContext) -> tuple[int, Any]:
        item_id = ctx.params["item_id"]
        existing = app.db.get_social_item(item_id)
        if not existing:
            return 404, {"ok": False, "error": "not_found"}
        updated = app.db.update_social_item(item_id, {"status": "WAITING_OPERATOR"})
        app.db.audit("social_hold", item_id, "held")
        return 200, {"ok": True, "item": updated}

    @r.route("POST", r"/api/social/(?P<item_id>[A-Za-z0-9_-]+)/archive", auth="pin", halt_guarded=True, max_bytes=16384)
    def _archive_social(ctx: RequestContext) -> tuple[int, Any]:
        item_id = ctx.params["item_id"]
        existing = app.db.get_social_item(item_id)
        if not existing:
            return 404, {"ok": False, "error": "not_found"}
        updated = app.db.update_social_item(item_id, {"status": "ARCHIVED"})
        app.db.audit("social_archive", item_id, "archived")
        return 200, {"ok": True, "item": updated}

    @r.route("POST", r"/api/social/(?P<item_id>[A-Za-z0-9_-]+)/delta-draft", auth="pin_or_bridge", halt_guarded=True, max_bytes=65536)
    def _delta_draft(ctx: RequestContext) -> tuple[int, Any]:
        item_id = ctx.params["item_id"]
        existing = app.db.get_social_item(item_id)
        if not existing:
            return 404, {"ok": False, "error": "not_found"}
        draft = str(ctx.body.get("draft") or ctx.body.get("user_reply") or existing.get("user_reply") or "").strip()
        if draft:
            updated = app.db.update_social_item(item_id, {"user_reply": draft, "status": "DRAFTING"})
            return 200, {"ok": True, "item": updated, "draft": draft}
        return 200, {"ok": True, "item": existing, "draft": "", "status": "unavailable"}

    @r.route("POST", r"/api/social/scout", auth="pin", halt_guarded=True, max_bytes=32768)
    def _run_scout(ctx: RequestContext) -> tuple[int, Any]:
        bridge = app.integrations.probe_x_bridge()
        if not bridge.get("online"):
            return 200, {"ok": False, "status": "unavailable", "reason": "x_bridge_offline", "items": []}
        return 200, {"ok": True, "status": "queued", "query": str(ctx.body.get("query") or ""), "items": []}

    @r.route("POST", r"/api/social/scout/pass", auth="pin", halt_guarded=True, max_bytes=16384)
    def _scout_pass(ctx: RequestContext) -> tuple[int, Any]:
        item_id = str(ctx.body.get("id") or "")
        if not item_id:
            return 400, {"ok": False, "error": "id_required"}
        updated = app.db.update_social_item(item_id, {"status": "PASSED"})
        return 200, {"ok": True, "item": updated}

    @r.route("POST", r"/api/social/scout/pass-stale", auth="pin", halt_guarded=True, max_bytes=16384)
    def _scout_pass_stale(_ctx: RequestContext) -> tuple[int, Any]:
        scout_items = app.db.list_social_items(bucket="scout", limit=500)
        passed_ids = [str(it["id"]) for it in scout_items if str(it.get("status") or "") in ("INBOX", "SCOUT")]
        count = app.db.pass_scout_items(passed_ids) if passed_ids else 0
        app.db.audit("scout_pass_stale", "scout", f"passed={count}")
        return 200, {"ok": True, "passed": count}

    @r.route("POST", r"/api/social/playbook/repeat-targets", auth="pin", halt_guarded=True, max_bytes=65536)
    def _save_repeat_targets(ctx: RequestContext) -> tuple[int, Any]:
        targets = ctx.body.get("repeat_targets")
        if not isinstance(targets, list):
            return 400, {"ok": False, "error": "repeat_targets_list_required"}
        cleaned = []
        for entry in targets[:100]:
            if isinstance(entry, dict) and str(entry.get("handle") or "").strip():
                cleaned.append({
                    "handle": str(entry.get("handle")).strip(),
                    "name": str(entry.get("name") or entry.get("handle")).strip(),
                    "topic": str(entry.get("topic") or "").strip(),
                    "cadence_days": int(entry.get("cadence_days") or 4),
                    "angle_hint": str(entry.get("angle_hint") or "").strip(),
                })
        app.config.persona["repeat_targets"] = cleaned
        app.db.set_state("repeat_targets_override", json.dumps(cleaned))
        app.db.audit("playbook_repeat_targets", "playbook", f"count={len(cleaned)}")
        return 200, {"ok": True, "repeat_targets": cleaned}

    @r.route("POST", r"/api/social/window-override", auth="pin", halt_guarded=True, max_bytes=8192)
    def _window_ov(ctx: RequestContext) -> tuple[int, Any]:
        tok = app.config.read_secret(app.config.operator_token_file) or app.config.read_secret(app.config.bridge_token_file)
        hdrs = {"Authorization": f"Bearer {tok}"} if tok else {}
        st, data = app.integrations.client.request_json(
            "POST",
            f"{app.config.bridge_url}/api/x/window-override",
            body=ctx.body,
            headers=hdrs,
            timeout=5.0,
        )
        return st, data

    @r.route("GET", r"/api/social/hunts", auth="pin_or_bridge")
    def _get_hunts(_ctx: RequestContext) -> tuple[int, Any]:
        return 200, list_hunts(app.db)

    @r.route("POST", r"/api/social/hunts", auth="pin_or_bridge", halt_guarded=True, max_bytes=65536)
    def _upsert_hunt(ctx: RequestContext) -> tuple[int, Any]:
        row = app.db.upsert_opportunity(ctx.body)
        return 200, {"ok": True, "opportunity": row}

    @r.route("POST", r"/api/social/hunts/run-now", auth="pin", halt_guarded=True, max_bytes=16384)
    def _hunts_run_now(_ctx: RequestContext) -> tuple[int, Any]:
        app.db.audit("hunts_run_now", "hunts", "manual refresh requested")
        return 200, {"ok": True, "status": "checked", **list_hunts(app.db)}

    @r.route("POST", r"/api/social/media/upload", auth="pin", halt_guarded=True, max_bytes=16 * 1024 * 1024)
    def _upload_media(ctx: RequestContext) -> tuple[int, Any]:
        fname = str(ctx.headers.get("x-filename") or "").strip()
        if not fname or not SAFE_MEDIA_NAME_RE.match(fname) or ".." in fname:
            return 400, {"ok": False, "error": "invalid_filename"}
        if Path(fname).suffix.lower() not in ALLOWED_UPLOAD_EXTS:
            return 400, {"ok": False, "error": "unsupported_media_extension"}
        if not ctx.raw_body:
            return 400, {"ok": False, "error": "empty_upload"}
        app.config.media_dir.mkdir(parents=True, exist_ok=True)
        root = app.config.media_dir.resolve()
        dst = (root / fname).resolve()
        if not dst.is_relative_to(root):
            return 400, {"ok": False, "error": "path_outside_media_dir"}
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | (os.O_NOFOLLOW if hasattr(os, "O_NOFOLLOW") else 0)
        fd = os.open(str(dst), flags, 0o644)
        with os.fdopen(fd, "wb") as fh:
            fh.write(ctx.raw_body)
        return 200, {"ok": True, "filename": fname, "bytes": len(ctx.raw_body), "url": f"/api/social/media/{fname}"}
