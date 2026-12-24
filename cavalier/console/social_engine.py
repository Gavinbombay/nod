"""Social engine integrating persona rules, 10-check preflight, and article support."""

from __future__ import annotations

from typing import Any

from ..core.preflight import run_preflight
from .db import CavalierDB


def evaluate_draft(
    db: CavalierDB,
    persona: dict[str, Any],
    *,
    text: str,
    platform: str = "x",
    attachments: Any = None,
    context_type: str = "general",
    item_kind: str = "post",
    author_handle: str = "",
    cover_path: str = "",
) -> dict[str, Any]:
    return run_preflight(
        text,
        platform=platform,
        attachments=attachments,
        context_type=context_type,
        item_kind=item_kind,
        author_handle=author_handle,
        persona=persona,
        cover_path=cover_path,
        recent_links_today=db.count_recent_links_today(),
    )


def score_scout_item(item: dict[str, Any], persona: dict[str, Any]) -> int:
    score = 50
    handle = str(item.get("author_handle") or "").strip().lower()
    if handle and not handle.startswith("@"):
        handle = "@" + handle
    repeat_handles = {
        (str(t.get("handle") if isinstance(t, dict) else t or "").strip().lower())
        for t in (persona.get("repeat_targets") or [])
    }
    skip_handles = {str(s).strip().lower() for s in (persona.get("skip_authors") or [])}
    if handle in skip_handles:
        return 0
    if handle in repeat_handles:
        score += 30
    if len(str(item.get("source_text") or "")) >= 80:
        score += 10
    return min(100, score)
