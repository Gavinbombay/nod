"""Read-only Social Queue Hygiene & Readiness Audit Summary (zero writes, zero auto-post).

Security & privacy invariants:
- Strictly read-only: queries SQLite social_items with SELECT only; zero DB writes,
  zero outbound HTTP/bridge calls, zero auto-posting.
- Never echoes matched secret substrings, private IPs, file paths, or banned phrases:
  every finding returns strictly {gate, field, status, count} alongside draft ID and a
  scrubbed title.
- Distinguishes "missing_evidence" (unbacked numeric claims, missing referenced media,
  missing article cover) cleanly from hard "failed" gates (dashes, privacy/secret leak,
  AI-disclosure/banned phrases, length overflow, unsafe media path/symlink escape).
- Media existence checks enforce realpath containment + O_NOFOLLOW + S_ISREG regular file
  validation under media_dir.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time
from pathlib import Path
from typing import Any

from ..bridge.github_tools import BANNED_PUBLIC_PHRASES
from ..core.config import load_persona
from ..core.preflight import (
    EM_DASH,
    EN_DASH,
    INTERNAL_PATH_RE,
    NUMERIC_CLAIM_RE,
    PRIVATE_IP_RE,
    SECRET_TOKEN_RE,
    inspect_image_dimensions,
)
from .db import CavalierDB
from .preflight import run_preflight

_NON_SHIPPED_EXCLUDED = frozenset({"SHIPPED", "ARCHIVED", "PASSED"})
_ACTIVE_QUEUE_STATUSES = frozenset({"SAVED", "QUEUED", "SHIPPING", "FAILED"})
_VALID_BUCKETS = frozenset({"all", "queue", "inbox", "scout"})
_DRAFT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_H2_HEADING_RE = re.compile(r"(?m)^##\s+\S")
_H1_HEADING_RE = re.compile(r"(?m)^#\s+\S")
_MAC_ADDR_RE = re.compile(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b")
_EMAIL_ADDR_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_INTERNAL_ROUTER_TOKEN = "uai" + "-diffuser"

# Closed static allowlist of safe privacy_leak_gate categories (R13-B).
# Never echoes raw matched substrings, offsets, lengths, or persona banned_term values.
PRIVACY_LEAK_CATEGORIES = frozenset({
    "private_ip",
    "local_path",
    "secret_token_shape",
    "mac_address",
    "email_addr",
    "internal_binary_name",
    "persona_banned_term",
    "unknown",
})

_SECRET_SCRUB_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._\-]{8,}|"
    r"(?:api[_-]?key|token|secret|password|authorization)\s*[:=]\s*[\"']?[A-Za-z0-9._\-/+=]{6,}[\"']?|"
    r"sk-[A-Za-z0-9_\-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|hf_[A-Za-z0-9]{12,}|"
    r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b|"
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b|"
    r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|"
    r"172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}|169\.254\.\d{1,3}\.\d{1,3}|127\.0\.0\.1(?::\d{2,5})?)\b|"
    r"/(?:srv|home|etc|var/lib|root)/[^\s\"']+)"
)


def classify_privacy_leak_categories(
    body: str,
    check_detail: str = "",
    persona: dict[str, Any] | None = None,
) -> list[str]:
    """Map privacy_leak_gate signals strictly onto the closed PRIVACY_LEAK_CATEGORIES allowlist.

    NEVER forwards check_detail raw (preflight.py embeds banned_term:<term> in detail).
    """
    cats: set[str] = set()
    text = str(body or "")
    detail_low = str(check_detail or "").lower()

    if PRIVATE_IP_RE.search(text) or "private_ip" in detail_low:
        cats.add("private_ip")
    if INTERNAL_PATH_RE.search(text) or "internal_path" in detail_low:
        cats.add("local_path")
    if SECRET_TOKEN_RE.search(text) or "secret_token" in detail_low:
        cats.add("secret_token_shape")
    if _MAC_ADDR_RE.search(text):
        cats.add("mac_address")
    if _EMAIL_ADDR_RE.search(text):
        cats.add("email_addr")
    if re.search(rf"\b{re.escape(_INTERNAL_ROUTER_TOKEN)}\b", text, re.IGNORECASE) or "internal_binary_name" in detail_low:
        cats.add("internal_binary_name")

    has_banned = "banned_term:" in detail_low
    if not has_banned and text:
        low_text = text.lower()
        for term in (persona or {}).get("banned_terms") or []:
            t = str(term or "").strip()
            if t and t.lower() in low_text:
                has_banned = True
                break
    if has_banned:
        cats.add("persona_banned_term")

    safe_cats = sorted(c for c in cats if c in PRIVACY_LEAK_CATEGORIES)
    return safe_cats or ["unknown"]


def _scrub_title(raw: Any, fallback: str, banned_terms: list[str]) -> str:
    text = str(raw or "").replace("\r", " ").replace("\n", " ").strip()
    if not text:
        return fallback
    text = text.replace(EM_DASH, " - ").replace(EN_DASH, "-")
    text = _SECRET_SCRUB_RE.sub("[REDACTED]", text)
    for phrase in BANNED_PUBLIC_PHRASES:
        if phrase:
            text = re.sub(re.escape(phrase), "[REDACTED]", text, flags=re.IGNORECASE)
    for term in banned_terms:
        t = str(term or "").strip()
        if len(t) >= 3:
            text = re.sub(re.escape(t), "[REDACTED]", text, flags=re.IGNORECASE)
    text = " ".join(text.split())[:72].strip()
    return text or fallback


def _inspect_media_nofollow(
    media_dir: Path,
    raw_ref: str,
) -> tuple[str, tuple[int, int] | None]:
    """Verify media_ref strictly inside media_dir using realpath + O_NOFOLLOW.

    Returns (status, dims) where status is one of:
      "ok" | "missing" | "unsafe"
    """
    ref = str(raw_ref or "").strip()
    if not ref:
        return "missing", None
    if "\x00" in ref:
        return "unsafe", None
    try:
        base_real = media_dir.resolve()
    except Exception:
        return "missing", None

    p_ref = Path(ref)
    if p_ref.is_absolute():
        cand = p_ref
    else:
        if ".." in p_ref.parts:
            return "unsafe", None
        cand = base_real / p_ref

    try:
        if cand.is_symlink():
            return "unsafe", None
    except OSError:
        return "unsafe", None

    try:
        resolved = cand.resolve(strict=False)
        resolved.relative_to(base_real)
    except Exception:
        return "unsafe", None

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(cand), flags)
    except FileNotFoundError:
        return "missing", None
    except OSError:
        return "unsafe", None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return "unsafe", None
    finally:
        os.close(fd)

    dims: tuple[int, int] | None = None
    if cand.suffix.lower() in (".png", ".jpg", ".jpeg"):
        try:
            dims = inspect_image_dimensions(str(cand))
        except Exception:
            dims = None
    return "ok", dims


def _normalize_inspected_field(value: Any) -> str:
    """Normalize CRLF/CR line endings to LF and strip outer whitespace."""
    return str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def compute_inspected_sha256(
    article_title: Any,
    body: Any,
    media_path: Any,
    cover_path: Any,
) -> str:
    """Compute canonical SHA-256 hex digest over the 4 audited draft fields.

    Serializes the 4 LF-normalized, stripped strings as compact UTF-8 JSON
    ([article_title, body, media_path, cover_path]) so delimiter strings like
    "---" inside a field cannot collide across field boundaries and browser JS
    JSON.stringify produces identical canonical bytes.
    """
    payload = [
        _normalize_inspected_field(article_title),
        _normalize_inspected_field(body),
        _normalize_inspected_field(media_path),
        _normalize_inspected_field(cover_path),
    ]
    canonical = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _select_draft_body(item: dict[str, Any]) -> str:
    for key in ("final_text", "proofed_reply", "user_reply"):
        val = _normalize_inspected_field(item.get(key))
        if val:
            return val
    return ""


def _count_banned_phrases(text: str) -> int:
    if not text:
        return 0
    low = text.lower()
    return sum(low.count(p) for p in BANNED_PUBLIC_PHRASES if p and p in low)


def _count_unbacked_claims(body: str, persona: dict[str, Any]) -> int:
    if not body:
        return 0
    found = sorted(set(m.group(0).strip() for m in NUMERIC_CLAIM_RE.finditer(body)))
    if not found:
        return 0
    parts: list[str] = []
    for r in (persona or {}).get("receipts") or []:
        if isinstance(r, dict):
            parts.append(str(r.get("claim") or ""))
            parts.append(str(r.get("value") or ""))
            parts.append(str(r.get("source") or ""))
        else:
            parts.append(str(r))
    corpus = " ".join(parts).lower()
    corpus_compact = re.sub(r"\s+", "", corpus)
    unbacked = 0
    for claim in found:
        norm = re.sub(r"\s+", "", claim.lower())
        if not corpus_compact or (claim.lower() not in corpus and norm not in corpus_compact):
            unbacked += 1
    return unbacked


class SocialQueueAuditor:
    """Deterministic, zero-write readiness auditor over banked social_items drafts."""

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

    def _fetch_banked_items(self, bucket: str, limit: int) -> list[dict[str, Any]]:
        if bucket == "all":
            items = self.db.list_social_items(None)
            items = [it for it in items if str(it.get("status") or "").upper() not in _NON_SHIPPED_EXCLUDED]
        else:
            items = self.db.list_social_items(bucket)
        return items[:limit]

    def audit_queue(
        self,
        *,
        bucket: str = "all",
        limit: int = 80,
        draft_id: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        t0 = time.monotonic()
        clean_bucket = str(bucket or "all").strip().lower()
        if clean_bucket not in _VALID_BUCKETS:
            return 400, {"ok": False, "error": "invalid_bucket"}
        try:
            clean_limit = max(1, min(160, int(limit)))
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "invalid_limit"}

        clean_draft_id: str | None = None
        if draft_id is not None:
            if not isinstance(draft_id, str) or any(ch in draft_id for ch in ("\r", "\n", "\x00")):
                return 400, {"ok": False, "error": "invalid_draft_id"}
            clean_draft_id = draft_id.strip()
            if not clean_draft_id or ".." in clean_draft_id or not _DRAFT_ID_RE.match(clean_draft_id):
                return 400, {"ok": False, "error": "invalid_draft_id"}

        persona = self._persona_override if self._persona_override is not None else load_persona()
        banned_terms = [str(t) for t in ((persona or {}).get("banned_terms") or []) if str(t or "").strip()]
        if clean_draft_id is not None:
            single = self.db.get_social_item(clean_draft_id)
            if single is None:
                return 404, {
                    "ok": False,
                    "error": "draft_not_found",
                    "read_only": True,
                    "zero_writes": True,
                    "zero_auto_post": True,
                }
            items = [single]
        else:
            items = self._fetch_banked_items(clean_bucket, clean_limit)

        summary_ready = 0
        summary_warning = 0
        summary_missing = 0
        summary_failed = 0
        gate_counts: dict[str, int] = {}
        privacy_categories: dict[str, int] = {}
        drafts_out: list[dict[str, Any]] = []

        for item in items:
            item_id = str(item.get("id") or "")
            platform = str(item.get("platform") or "x").strip().lower() or "x"
            kind = str(item.get("kind") or "comment").strip().lower() or "comment"
            format_kind = str(item.get("format_kind") or ("article" if kind == "article" else "post")).strip().lower() or "post"
            status = str(item.get("status") or "INBOX").strip().upper()
            article_title = _normalize_inspected_field(item.get("article_title"))
            body = _normalize_inspected_field(_select_draft_body(item))
            media_ref = _normalize_inspected_field(item.get("media_path"))
            cover_ref = _normalize_inspected_field(item.get("cover_path"))
            inspected_sha256 = compute_inspected_sha256(article_title, body, media_ref, cover_ref)
            author_handle = str(item.get("author_handle") or "").strip()

            fallback_title = f"{platform}/{kind} {item_id}".strip()
            title_src = article_title or (body.splitlines()[0] if body else "")
            safe_title = _scrub_title(title_src, fallback_title, banned_terms)

            findings: list[dict[str, Any]] = []

            def _add(
                gate: str,
                field: str,
                sev: str,
                count: int = 1,
                *,
                categories: list[str] | None = None,
            ) -> None:
                c = max(1, int(count))
                entry: dict[str, Any] = {"gate": gate, "field": field, "status": sev, "count": c}
                if categories is not None:
                    safe_c = sorted({str(x) for x in categories if str(x) in PRIVACY_LEAK_CATEGORIES}) or ["unknown"]
                    entry["categories"] = safe_c
                findings.append(entry)
                gate_counts[gate] = gate_counts.get(gate, 0) + c

            if not body:
                if status in _ACTIVE_QUEUE_STATUSES:
                    _add("empty_draft", "text", "failed", 1)
                else:
                    _add("empty_draft", "text", "missing_evidence", 1)

            if article_title:
                title_dashes = article_title.count(EM_DASH) + article_title.count(EN_DASH)
                if title_dashes:
                    _add("no_typographic_dashes", "article_title", "failed", title_dashes)
                title_banned = _count_banned_phrases(article_title)
                if title_banned:
                    _add("banned_public_phrase", "article_title", "failed", title_banned)

            body_banned = _count_banned_phrases(body)
            if body_banned:
                _add("banned_public_phrase", "text", "failed", body_banned)

            attachments: list[dict[str, Any]] = []
            if media_ref:
                m_state, m_dims = _inspect_media_nofollow(self.media_dir, media_ref)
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
                    c_state, c_dims = _inspect_media_nofollow(self.media_dir, cover_ref)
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
                body,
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
                    n_dash = body.count(EM_DASH) + body.count(EN_DASH)
                    _add(cid, "text", "failed", max(1, n_dash))
                elif cid == "privacy_leak_gate":
                    cats = classify_privacy_leak_categories(body, str(chk.get("detail") or ""), persona)
                    _add(cid, "text", "failed", 1, categories=cats)
                    for cat in cats:
                        privacy_categories[cat] = privacy_categories.get(cat, 0) + 1
                    privacy_gate_added = True
                elif cid == "ai_disclosure_gate":
                    _add(cid, "text", "failed", 1)
                elif cid == "claims_receipt_sweep":
                    n_unbacked = _count_unbacked_claims(body, persona)
                    _add(cid, "text", "missing_evidence", max(1, n_unbacked))
                elif cid == "length_budget":
                    _add(cid, "text", "failed" if cstatus == "FAIL" else "warning", 1)
                elif cid == "format_media_gate":
                    if format_kind == "article":
                        h2_n = len(_H2_HEADING_RE.findall(body))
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

            # Catch MAC addresses and email addresses directly even when preflight did not flag them.
            if not privacy_gate_added and body and (_MAC_ADDR_RE.search(body) or _EMAIL_ADDR_RE.search(body)):
                cats = classify_privacy_leak_categories(body, "", persona)
                _add("privacy_leak_gate", "text", "failed", 1, categories=cats)
                for cat in cats:
                    privacy_categories[cat] = privacy_categories.get(cat, 0) + 1

            if format_kind == "article" and body:
                h1_count = len(_H1_HEADING_RE.findall(body))
                if h1_count == 0:
                    _add("article_missing_h1", "text", "warning", 1)

            n_fail = sum(1 for f in findings if f["status"] == "failed")
            n_miss = sum(1 for f in findings if f["status"] == "missing_evidence")
            n_warn = sum(1 for f in findings if f["status"] == "warning")
            if n_fail > 0:
                readiness = "failed"
                summary_failed += 1
            elif n_miss > 0:
                readiness = "missing_evidence"
                summary_missing += 1
            elif n_warn > 0:
                readiness = "warning"
                summary_warning += 1
            else:
                readiness = "ready"
                summary_ready += 1

            drafts_out.append({
                "id": item_id,
                "title": safe_title,
                "platform": platform,
                "kind": kind,
                "format_kind": format_kind,
                "status": status,
                "readiness": readiness,
                "inspected_sha256": inspected_sha256,
                "counts": {
                    "failed": n_fail,
                    "missing_evidence": n_miss,
                    "warning": n_warn,
                },
                "findings": findings,
                "updated_at": str(item.get("updated_at") or ""),
            })

        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
        payload: dict[str, Any] = {
            "ok": True,
            "read_only": True,
            "zero_writes": True,
            "zero_auto_post": True,
            "bucket": clean_bucket,
            "audited_count": len(drafts_out),
            "summary": {
                "ready": summary_ready,
                "warning": summary_warning,
                "missing_evidence": summary_missing,
                "failed": summary_failed,
                "gate_counts": dict(sorted(gate_counts.items())),
                "privacy_categories": dict(sorted(privacy_categories.items())),
            },
            "drafts": drafts_out,
            "elapsed_ms": elapsed_ms,
        }
        if clean_draft_id is not None and drafts_out:
            payload["draft_id"] = clean_draft_id
            payload["draft"] = drafts_out[0]
        return 200, payload
