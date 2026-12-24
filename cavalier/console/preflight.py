"""Console preflight bridge delegating to 10-check cavalier.core.preflight plus soft playbook checks."""

from __future__ import annotations

import re
from typing import Any

from ..core.config import load_persona
from ..core.preflight import (
    EM_DASH,
    EN_DASH,
    PLATFORM_LIMITS,
    SOFT_LIMITS,
    inspect_image_dimensions,
    normalize_attachments,
    run_preflight as _core_run_preflight,
)


def run_preflight(
    text: str,
    platform: str = "x",
    attachments: Any = None,
    context_type: str = "general",
    *,
    item_kind: str = "post",
    author_handle: str = "",
    persona: dict[str, Any] | None = None,
    cover_path: str = "",
    cover_dimensions: tuple[int, int] | None = None,
    recent_links_today: int = 0,
) -> dict[str, Any]:
    active_persona = persona if persona is not None else load_persona()
    return _core_run_preflight(
        text,
        platform=platform,
        attachments=attachments,
        context_type=context_type,
        item_kind=item_kind,
        author_handle=author_handle,
        persona=active_persona,
        cover_path=cover_path,
        cover_dimensions=cover_dimensions,
        recent_links_today=recent_links_today,
    )


LINK_RE = re.compile(r"(?:https?://|\bx\.com/)[^\s)]+", re.IGNORECASE)
_HANDLE_CLEAN_RE = re.compile(r"[^a-z0-9_]")
_GENERIC_PRAISE_RE = re.compile(
    r"\b(?:great post|let['’]?s go|congrats|congratulations|rank\s*#\s*1|awesome post|love this|this is huge|lfg|well said|so true)\b",
    re.IGNORECASE,
)
_MEASURED_DETAIL_RE = re.compile(
    r"(?:\b\d+(?:\.\d+)?\s*(?:tok/s|t/s|ms|s|sec|secs|min|mins|gb|mb|tb|w|watts|c|ghz|mhz|%|x|fps|gpu|gpus|vram|cu)\b|\b\d{2,}\b)",
    re.IGNORECASE,
)
_TECH_CLAIM_RE = re.compile(
    r"\b(?:benchmark|faster|slower|latency|throughput|tok/s|vram|gpu|npu|local llm|inference|quant|quantized|agent|routing|router|homelab|cluster|memory|context window|speedup|performance|model)\b",
    re.IGNORECASE,
)
_REAL_NUMBER_RE = re.compile(r"\d")


def _norm_handle(handle: Any) -> str:
    h = str(handle or "").strip().lower()
    m = re.search(r"(?:x|twitter)\.com/([a-z0-9_]{1,30})", h)
    if m:
        h = m.group(1)
    return _HANDLE_CLEAN_RE.sub("", h.lstrip("@"))[:30]


def _norm_status_url(url: Any) -> str:
    m = re.search(r"/status/(\d{6,25})", str(url or ""))
    return m.group(1) if m else ""


def _is_emoji_only(text: str) -> bool:
    stripped = LINK_RE.sub("", text or "").strip()
    if not stripped:
        return False
    return len(re.sub(r"[\W_]+", "", stripped, flags=re.UNICODE)) == 0


def check_reply_playbook(
    text: str,
    target_handle: str = "",
    linked_post_url: str = "",
    playbook: dict[str, Any] | None = None,
    *,
    is_original: bool = False,
    target_url: str = "",
    posted_target_urls: list[str] | set[str] | None = None,
) -> dict[str, Any]:
    """Soft playbook warnings for an X reply or original draft (advisory only)."""
    body = text or ""
    if playbook is None:
        try:
            from . import playbook_hub
            playbook = playbook_hub.get_playbook()
        except Exception:
            playbook = {}
    pb = playbook if isinstance(playbook, dict) else {}
    warnings: list[dict[str, Any]] = []

    handle = _norm_handle(target_handle)
    repeat_targets = {
        _norm_handle(h)
        for h in (pb.get("repeat_targets") or pb.get("repeat_target_handles") or [])
        if _norm_handle(h)
    }
    if not repeat_targets:
        try:
            from . import playbook_hub
            repeat_targets = {_norm_handle(h) for h in playbook_hub.DEFAULT_REPEAT_TARGETS}
        except Exception:
            repeat_targets = set()

    t_status_id = _norm_status_url(target_url) or _norm_status_url(target_handle)
    if t_status_id:
        prior_ids = {_norm_status_url(u) for u in (posted_target_urls or []) if _norm_status_url(u)}
        for row in (pb.get("log_entries") or []):
            if isinstance(row, dict) and str(row.get("status") or "").lower() == "posted":
                rid = _norm_status_url(row.get("target_url"))
                if rid:
                    prior_ids.add(rid)
        if t_status_id in prior_ids:
            warnings.append({
                "id": "playbook_duplicate_thread",
                "label": "Duplicate Thread",
                "status": "WARN",
                "detail": f"Already replied to status {t_status_id}. Never spam the same thread twice.",
            })

    skip = {str(h).lower() for h in (pb.get("skip_authors") or [])}
    if handle and handle in skip and handle not in repeat_targets:
        hist = (pb.get("author_history") or {}).get(handle) or {}
        when = str(hist.get("date") or "").strip()
        status = str(hist.get("status") or "skip_list").replace("_", " ")
        warnings.append({
            "id": "playbook_repeat_author",
            "label": "Repeat Author",
            "status": "WARN",
            "detail": f"@{handle} is on the playbook skip list ({status}{', ' + when if when else ''}). "
                      "Avoid a cold second reply; continuing a live thread is fine.",
        })

    body_stripped = body.strip()
    if body_stripped and not is_original:
        has_question = "?" in body_stripped
        has_detail = bool(_MEASURED_DETAIL_RE.search(body_stripped))
        if _is_emoji_only(body_stripped):
            warnings.append({
                "id": "playbook_generic_praise",
                "label": "Emoji-Only Reply",
                "status": "WARN",
                "detail": "Emoji-only replies get skipped. Ask a specific question or add a measured rig detail.",
            })
        elif _GENERIC_PRAISE_RE.search(body_stripped) and not (has_question or has_detail):
            warnings.append({
                "id": "playbook_generic_praise",
                "label": "Generic Praise",
                "status": "WARN",
                "detail": "Generic praise without a specific question or measured detail gets ignored.",
            })

    if is_original and body_stripped and _TECH_CLAIM_RE.search(body_stripped) and not _REAL_NUMBER_RE.search(body_stripped):
        warnings.append({
            "id": "playbook_rig_number",
            "label": "Lead With a Real Number",
            "status": "WARN",
            "detail": "Standalone technical posts perform best when leading with a measured number from your own rig.",
        })

    links = LINK_RE.findall(body)
    if len(links) > 1:
        warnings.append({
            "id": "playbook_one_link",
            "label": "One Link Per Reply",
            "status": "WARN",
            "detail": f"{len(links)} links found; the playbook keeps it to one link per reply.",
        })

    target_id = _norm_status_url(linked_post_url)
    if not target_id and len(links) == 1:
        target_id = _norm_status_url(links[0])
    if target_id:
        cap = int(pb.get("link_drop_cap") or 3)
        count = 0
        title = ""
        for url, info in (pb.get("link_drop_counts") or {}).items():
            if _norm_status_url(url) == target_id and isinstance(info, dict):
                count = int(info.get("count") or 0)
                title = str(info.get("title") or "")
                break
        if count >= cap:
            warnings.append({
                "id": "playbook_link_drop_cap",
                "label": "Link-Drop Cap",
                "status": "WARN",
                "detail": f"{title or 'This post'} already has {count} posted drops (cap {cap}). Consider holding this one.",
            })

    return {"ok": True, "warn_count": len(warnings), "warnings": warnings}


__all__ = [
    "EM_DASH",
    "EN_DASH",
    "PLATFORM_LIMITS",
    "SOFT_LIMITS",
    "check_reply_playbook",
    "inspect_image_dimensions",
    "normalize_attachments",
    "run_preflight",
]
