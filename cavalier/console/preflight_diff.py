"""Read-only Social Preflight Diff & Gate Transition Explainer (zero writes, zero text leaks).

Security & privacy invariants:
- Strictly read-only: queries SQLite social_items with SELECT only; zero writes across all
  SQLite tables (including audit_log), zero outbound network/bridge calls, zero auto-post.
- Never returns raw draft text, removed/added diff lines, matched secret substrings, private
  IPs, MAC addresses, file paths, or persona banned_term values (even in error responses).
- All privacy leak details are mapped strictly through the closed PRIVACY_LEAK_CATEGORIES
  allowlist from queue_audit.py.
- Supports two deterministic modes:
  1. mode="snapshot" (?draft_id=<id>): compares a draft's stored proofed_reply snapshot
     against its current active 4-field state (final_text / inspected_sha256), returning
     explicit status="no_proofed_snapshot" when proofed_reply is empty.
  2. mode="pair" (?draft_a=<id>&draft_b=<id>): compares two drafts side by side.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from ..core.config import load_persona
from ..core.preflight import EM_DASH, EN_DASH, NUMERIC_CLAIM_RE
from .db import CavalierDB
from .preflight import run_preflight
from .queue_audit import (
    PRIVACY_LEAK_CATEGORIES,
    _ACTIVE_QUEUE_STATUSES,
    _DRAFT_ID_RE,
    _EMAIL_ADDR_RE,
    _H1_HEADING_RE,
    _H2_HEADING_RE,
    _MAC_ADDR_RE,
    _count_banned_phrases,
    _count_unbacked_claims,
    _inspect_media_nofollow,
    _normalize_inspected_field,
    _scrub_title,
    _select_draft_body,
    classify_privacy_leak_categories,
    compute_inspected_sha256,
)

_SEVERITY_RANK = {
    "passed": 0,
    "warning": 1,
    "missing_evidence": 2,
    "failed": 3,
}

_READINESS_RANK = {
    "ready": 0,
    "warning": 1,
    "missing_evidence": 2,
    "failed": 3,
}


def _safe_categories(raw: list[str]) -> list[str]:
    cleaned = sorted({c for c in raw if c in PRIVACY_LEAK_CATEGORIES})
    return cleaned if cleaned else (["unknown"] if raw else [])


def _count_total_claims(body: str) -> int:
    if not body:
        return 0
    return len({m.group(0).strip() for m in NUMERIC_CLAIM_RE.finditer(body)})


def _evaluate_snapshot(
    *,
    item: dict[str, Any],
    body: str,
    media_dir: Path,
    persona: dict[str, Any],
) -> dict[str, Any]:
    item_id = str(item.get("id") or "")
    platform = str(item.get("platform") or "x").strip().lower() or "x"
    kind = str(item.get("kind") or "comment").strip().lower() or "comment"
    format_kind = str(item.get("format_kind") or ("article" if kind == "article" else "post")).strip().lower() or "post"
    status = str(item.get("status") or "INBOX").strip().upper()
    article_title = _normalize_inspected_field(item.get("article_title"))
    media_ref = _normalize_inspected_field(item.get("media_path"))
    cover_ref = _normalize_inspected_field(item.get("cover_path"))
    author_handle = str(item.get("author_handle") or "").strip()
    norm_body = _normalize_inspected_field(body)

    banned_terms = [str(t) for t in ((persona or {}).get("banned_terms") or []) if str(t or "").strip()]
    fallback_title = f"{platform}/{kind} {item_id}".strip()
    safe_title = _scrub_title(article_title, fallback_title, banned_terms) if article_title else fallback_title

    inspected_sha256 = compute_inspected_sha256(article_title, norm_body, media_ref, cover_ref)

    findings: list[dict[str, Any]] = []
    privacy_cats: set[str] = set()

    def _add(
        gate: str,
        field: str,
        sev: str,
        count: int = 1,
        categories: list[str] | None = None,
    ) -> None:
        entry: dict[str, Any] = {
            "gate": gate,
            "field": field,
            "status": sev,
            "count": max(1, int(count)),
        }
        if categories is not None:
            safe_cats = _safe_categories(categories)
            entry["categories"] = safe_cats
            privacy_cats.update(safe_cats)
        findings.append(entry)

    if not norm_body:
        _add("empty_draft", "text", "failed" if status in _ACTIVE_QUEUE_STATUSES else "missing_evidence", 1)

    if article_title:
        title_dashes = article_title.count(EM_DASH) + article_title.count(EN_DASH)
        if title_dashes:
            _add("no_typographic_dashes", "article_title", "failed", title_dashes)
        title_banned = _count_banned_phrases(article_title)
        if title_banned:
            _add("banned_public_phrase", "article_title", "failed", title_banned)

    body_banned = _count_banned_phrases(norm_body)
    if body_banned:
        _add("banned_public_phrase", "text", "failed", body_banned)

    attachments: list[dict[str, Any]] = []
    if media_ref:
        m_state, m_dims = _inspect_media_nofollow(media_dir, media_ref)
        if m_state == "missing":
            _add("media_missing", "media_path", "missing_evidence", 1)
        elif m_state == "unsafe":
            _add("media_path_unsafe", "media_path", "failed", 1)
        else:
            att: dict[str, Any] = {"name": Path(media_ref).name}
            if m_dims is not None:
                att["width"], att["height"] = m_dims
            elif media_ref.lower().endswith((".mp4", ".mov", ".webm")):
                att["aspect"] = "video"
            attachments.append(att)

    cover_dims: tuple[int, int] | None = None
    if format_kind == "article":
        if cover_ref:
            c_state, c_dims = _inspect_media_nofollow(media_dir, cover_ref)
            if c_state == "missing":
                _add("article_cover_missing", "cover_path", "missing_evidence", 1)
            elif c_state == "unsafe":
                _add("media_path_unsafe", "cover_path", "failed", 1)
            else:
                cover_dims = c_dims
        else:
            _add("article_cover_missing", "cover_path", "missing_evidence", 1)

    pf_platform = (
        "x_long"
        if (platform == "x" and (kind in ("studio", "new_post") or format_kind == "article"))
        else platform
    )
    pf_item_kind = "article" if format_kind == "article" else ("reply" if kind in ("comment", "reply", "mention") else "post")
    pf = run_preflight(
        norm_body,
        platform=pf_platform,
        attachments=attachments,
        context_type="general",
        item_kind=pf_item_kind,
        author_handle=author_handle,
        persona=persona,
        cover_path="",
        cover_dimensions=cover_dims,
    )

    privacy_gate_added = False
    for chk in pf.get("checks") or []:
        cid = str(chk.get("id") or "").strip()
        cstatus = str(chk.get("status") or "").strip().upper()
        if cstatus == "PASS" or not cid:
            continue
        if cid == "no_typographic_dashes":
            n_dash = norm_body.count(EM_DASH) + norm_body.count(EN_DASH)
            _add(cid, "text", "failed", max(1, n_dash))
        elif cid == "privacy_leak_gate":
            cats = classify_privacy_leak_categories(norm_body, str(chk.get("detail") or ""), persona)
            _add(cid, "text", "failed", 1, categories=cats)
            privacy_gate_added = True
        elif cid == "ai_disclosure_gate":
            _add(cid, "text", "failed", 1)
        elif cid == "claims_receipt_sweep":
            n_unbacked = _count_unbacked_claims(norm_body, persona)
            _add(cid, "text", "missing_evidence", max(1, n_unbacked))
        elif cid == "length_budget":
            _add(cid, "text", "failed" if cstatus == "FAIL" else "warning", 1)
        elif cid == "format_media_gate":
            if format_kind == "article":
                h2_n = len(_H2_HEADING_RE.findall(norm_body))
                if h2_n:
                    _add("article_h2_flattening", "text", "warning", h2_n)
                if cover_dims is not None and cstatus == "FAIL":
                    _add("article_cover_aspect", "cover_path", "failed", 1)
                elif cstatus == "FAIL":
                    _add(cid, "media_path", "failed", 1)
            else:
                _add(cid, "media_path", "failed" if cstatus == "FAIL" else "warning", 1)
        else:
            _add(cid, "text", "failed" if cstatus == "FAIL" else "warning", 1)

    if not privacy_gate_added and norm_body and (_MAC_ADDR_RE.search(norm_body) or _EMAIL_ADDR_RE.search(norm_body)):
        cats = classify_privacy_leak_categories(norm_body, "", persona)
        _add("privacy_leak_gate", "text", "failed", 1, categories=cats)

    if format_kind == "article" and norm_body and len(_H1_HEADING_RE.findall(norm_body)) == 0:
        _add("article_missing_h1", "text", "warning", 1)

    n_fail = sum(1 for f in findings if f["status"] == "failed")
    n_miss = sum(1 for f in findings if f["status"] == "missing_evidence")
    n_warn = sum(1 for f in findings if f["status"] == "warning")
    if n_fail > 0:
        readiness = "failed"
    elif n_miss > 0:
        readiness = "missing_evidence"
    elif n_warn > 0:
        readiness = "warning"
    else:
        readiness = "ready"

    return {
        "id": item_id,
        "title": safe_title,
        "platform": platform,
        "kind": kind,
        "format_kind": format_kind,
        "status": status,
        "readiness": readiness,
        "inspected_sha256": inspected_sha256,
        "char_count": len(norm_body),
        "word_count": len(norm_body.split()) if norm_body else 0,
        "claim_count": _count_total_claims(norm_body),
        "unbacked_claim_count": _count_unbacked_claims(norm_body, persona),
        "privacy_categories": sorted(privacy_cats),
        "counts": {
            "failed": n_fail,
            "missing_evidence": n_miss,
            "warning": n_warn,
        },
        "findings": findings,
    }


def _index_findings(findings: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    indexed: dict[tuple[str, str], dict[str, Any]] = {}
    for f in findings:
        key = (str(f["gate"]), str(f["field"]))
        prev = indexed.get(key)
        if prev is None:
            indexed[key] = dict(f)
        else:
            prev_rank = _SEVERITY_RANK.get(prev["status"], 0)
            cur_rank = _SEVERITY_RANK.get(f["status"], 0)
            merged = dict(prev)
            merged["count"] = int(prev.get("count", 0)) + int(f.get("count", 0))
            if cur_rank > prev_rank:
                merged["status"] = f["status"]
            if "categories" in prev or "categories" in f:
                merged["categories"] = _safe_categories(
                    list(prev.get("categories") or []) + list(f.get("categories") or [])
                )
            indexed[key] = merged
    return indexed


def _diff_snapshots(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    b_map = _index_findings(before["findings"])
    a_map = _index_findings(after["findings"])
    all_keys = sorted(set(b_map.keys()) | set(a_map.keys()))

    fixed_gates: list[dict[str, Any]] = []
    regressed_gates: list[dict[str, Any]] = []
    unchanged_gates: list[dict[str, Any]] = []

    for key in all_keys:
        gate, field = key
        bf = b_map.get(key)
        af = a_map.get(key)
        b_status = str(bf["status"]) if bf else "passed"
        a_status = str(af["status"]) if af else "passed"
        b_count = int(bf["count"]) if bf else 0
        a_count = int(af["count"]) if af else 0
        b_rank = _SEVERITY_RANK.get(b_status, 0)
        a_rank = _SEVERITY_RANK.get(a_status, 0)

        row: dict[str, Any] = {
            "gate": gate,
            "field": field,
            "before_status": b_status,
            "after_status": a_status,
            "before_count": b_count,
            "after_count": a_count,
            "count_delta": a_count - b_count,
        }
        if gate == "privacy_leak_gate":
            row["before_categories"] = _safe_categories(list(bf.get("categories") or [])) if bf else []
            row["after_categories"] = _safe_categories(list(af.get("categories") or [])) if af else []

        if a_rank < b_rank or (a_rank == b_rank and a_count < b_count):
            fixed_gates.append(row)
        elif a_rank > b_rank or (a_rank == b_rank and a_count > b_count):
            regressed_gates.append(row)
        else:
            unchanged_gates.append(row)

    b_cats = _safe_categories(list(before["privacy_categories"]))
    a_cats = _safe_categories(list(after["privacy_categories"]))
    b_cat_set = set(b_cats)
    a_cat_set = set(a_cats)

    r_before = before["readiness"]
    r_after = after["readiness"]
    rb_rank = _READINESS_RANK.get(r_before, 0)
    ra_rank = _READINESS_RANK.get(r_after, 0)
    if ra_rank < rb_rank:
        direction = "improved"
    elif ra_rank > rb_rank:
        direction = "regressed"
    else:
        direction = "unchanged"

    return {
        "sha256_before": before["inspected_sha256"],
        "sha256_after": after["inspected_sha256"],
        "content_changed": before["inspected_sha256"] != after["inspected_sha256"],
        "readiness_before": r_before,
        "readiness_after": r_after,
        "readiness_direction": direction,
        "char_delta": int(after["char_count"]) - int(before["char_count"]),
        "word_delta": int(after["word_count"]) - int(before["word_count"]),
        "claim_delta": int(after["claim_count"]) - int(before["claim_count"]),
        "unbacked_claim_delta": int(after["unbacked_claim_count"]) - int(before["unbacked_claim_count"]),
        "privacy_categories_before": b_cats,
        "privacy_categories_after": a_cats,
        "privacy_categories_fixed": sorted(b_cat_set - a_cat_set),
        "privacy_categories_added": sorted(a_cat_set - b_cat_set),
        "fixed_gates": fixed_gates,
        "regressed_gates": regressed_gates,
        "unchanged_gates": unchanged_gates,
    }


def _validate_draft_id(raw: str | None) -> str | None:
    if raw is None:
        return None
    val = str(raw).strip()
    if not val or not _DRAFT_ID_RE.match(val):
        return ""
    return val


class SocialPreflightDiffer:
    """Strictly read-only gate transition & privacy-category diff engine for Studio drafts."""

    def __init__(
        self,
        db: CavalierDB,
        *,
        media_dir: Path | str | None = None,
        persona: dict[str, Any] | None = None,
    ) -> None:
        self.db = db
        self.media_dir = Path(media_dir) if media_dir is not None else Path("data/media")
        self._persona_override = persona

    def diff(
        self,
        *,
        draft_id: str | None = None,
        draft_a: str | None = None,
        draft_b: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        t0 = time.monotonic()
        has_single = draft_id is not None
        has_pair = (draft_a is not None) or (draft_b is not None)
        if has_single and has_pair:
            return 400, {"ok": False, "error": "ambiguous_query_mode"}
        if not has_single and not has_pair:
            return 400, {"ok": False, "error": "missing_draft_selector"}

        persona = self._persona_override if self._persona_override is not None else load_persona()

        if has_single:
            clean_id = _validate_draft_id(draft_id)
            if not clean_id:
                return 400, {"ok": False, "error": "invalid_draft_id"}
            item = self.db.get_social_item(clean_id)
            if item is None:
                return 404, {"ok": False, "error": "draft_not_found"}

            current_body = _select_draft_body(item)
            after_snap = _evaluate_snapshot(
                item=item,
                body=current_body,
                media_dir=self.media_dir,
                persona=persona,
            )
            proofed_body = _normalize_inspected_field(item.get("proofed_reply"))
            if not proofed_body:
                elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
                return 200, {
                    "ok": True,
                    "read_only": True,
                    "zero_writes": True,
                    "zero_raw_text": True,
                    "mode": "snapshot",
                    "status": "no_proofed_snapshot",
                    "draft_id": clean_id,
                    "title": after_snap["title"],
                    "sha256_before": None,
                    "sha256_after": after_snap["inspected_sha256"],
                    "content_changed": False,
                    "readiness_before": None,
                    "readiness_after": after_snap["readiness"],
                    "readiness_direction": "unknown",
                    "char_delta": 0,
                    "word_delta": 0,
                    "claim_delta": 0,
                    "unbacked_claim_delta": 0,
                    "privacy_categories_before": [],
                    "privacy_categories_after": after_snap["privacy_categories"],
                    "privacy_categories_fixed": [],
                    "privacy_categories_added": [],
                    "fixed_gates": [],
                    "regressed_gates": [],
                    "unchanged_gates": [
                        {
                            "gate": f["gate"],
                            "field": f["field"],
                            "before_status": None,
                            "after_status": f["status"],
                            "before_count": None,
                            "after_count": f["count"],
                            "count_delta": 0,
                        }
                        for f in after_snap["findings"]
                    ],
                    "current": after_snap,
                    "elapsed_ms": elapsed_ms,
                }

            before_snap = _evaluate_snapshot(
                item=item,
                body=proofed_body,
                media_dir=self.media_dir,
                persona=persona,
            )
            diff_body = _diff_snapshots(before_snap, after_snap)
            elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
            return 200, {
                "ok": True,
                "read_only": True,
                "zero_writes": True,
                "zero_raw_text": True,
                "mode": "snapshot",
                "status": "compared",
                "draft_id": clean_id,
                "title": after_snap["title"],
                **diff_body,
                "before": before_snap,
                "after": after_snap,
                "elapsed_ms": elapsed_ms,
            }

        clean_a = _validate_draft_id(draft_a)
        clean_b = _validate_draft_id(draft_b)
        if not clean_a or not clean_b:
            return 400, {"ok": False, "error": "invalid_draft_id"}
        item_a = self.db.get_social_item(clean_a)
        if item_a is None:
            return 404, {"ok": False, "error": "draft_not_found", "which": "draft_a"}
        item_b = self.db.get_social_item(clean_b)
        if item_b is None:
            return 404, {"ok": False, "error": "draft_not_found", "which": "draft_b"}

        snap_a = _evaluate_snapshot(
            item=item_a,
            body=_select_draft_body(item_a),
            media_dir=self.media_dir,
            persona=persona,
        )
        snap_b = _evaluate_snapshot(
            item=item_b,
            body=_select_draft_body(item_b),
            media_dir=self.media_dir,
            persona=persona,
        )
        diff_body = _diff_snapshots(snap_a, snap_b)
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
        return 200, {
            "ok": True,
            "read_only": True,
            "zero_writes": True,
            "zero_raw_text": True,
            "mode": "pair",
            "status": "compared",
            "draft_a_id": clean_a,
            "draft_b_id": clean_b,
            "sha256_a": snap_a["inspected_sha256"],
            "sha256_b": snap_b["inspected_sha256"],
            **diff_body,
            "draft_a": snap_a,
            "draft_b": snap_b,
            "elapsed_ms": elapsed_ms,
        }
