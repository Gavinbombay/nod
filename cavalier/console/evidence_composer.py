"""Studio Thread & Reply-Chain Evidence Composer (R4-C Fork B).

Strictly read-only citation snippet builder for Living Dossiers (CASE-*) and
completed 2-Wave Blinded Councils (COUNCIL-*).

Security invariants:
- Pure Python 3.12+ stdlib; zero external network calls; zero DB mutations; zero auto-posting.
- Strips secrets, PEM private keys, MAC addresses, RFC1918/link-local IPs, internal host paths,
  <untrusted_external_content> tags, and em/en dashes before returning any text.
- Never mutates or weakens approval_digest on any case or social item.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from pathlib import Path
from typing import Any

from .db import CavalierDB, utc_now

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_TAG_STRIP_RE = re.compile(r"</?untrusted_external_content[^>]*>", re.IGNORECASE)
_PEM_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.MULTILINE,
)
_PEM_UNTERMINATED_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*$",
    re.MULTILINE,
)
_SECRET_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._\-]{8,}|"
    r"(?:api[_-]?key|token|secret|password|authorization)\s*[:=]\s*[\"']?[A-Za-z0-9._\-/+=]{6,}[\"']?|"
    r"sk-[A-Za-z0-9_\-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|hf_[A-Za-z0-9]{12,}|"
    r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b)"
)
_LAN_IP_RE = re.compile(
    r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}|"
    r"169\.254\.\d{1,3}\.\d{1,3})\b"
)
_IPV6_LOCAL_RE = re.compile(r"\b(?:fe80|fc[0-9a-f]{2}|fd[0-9a-f]{2}):[0-9a-fA-F:]+\b", re.IGNORECASE)
_INTERNAL_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:/(?:srv|home|etc|var/lib|Users|opt/colab-cli-venv)/[^\s,;\"'<>()\[\]]+)",
    re.IGNORECASE,
)
_PUBLIC_URL_RE = re.compile(r"^https://(?:github\.com|x\.com|twitter\.com)/[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]+$")
_GH_PR_URL_RE = re.compile(
    r"^https://github\.com/([A-Za-z0-9][A-Za-z0-9._-]{0,38})/([A-Za-z0-9][A-Za-z0-9._-]{0,99})/(?:issues|pull)/([0-9]{1,8})/?$",
    re.IGNORECASE,
)
_GH_PR_TEXT_RE = re.compile(
    r"\b([A-Za-z0-9][A-Za-z0-9._-]{0,38}/[A-Za-z0-9][A-Za-z0-9._-]{0,99}#[0-9]{1,8})\b"
)
_CASE_ID_MENTION_RE = re.compile(r"\b(CASE-[A-Za-z0-9._-]{2,24})\b", re.IGNORECASE)
_COUNCIL_ID_MENTION_RE = re.compile(r"\b(COUNCIL-[A-Za-z0-9._-]{2,24})\b", re.IGNORECASE)
_COMPARE_ID_RE = re.compile(r"^(CASE|COUNCIL|RCPT)-[A-Za-z0-9._-]{1,48}$", re.IGNORECASE)
_RUBRIC_AXES = ("evidence_citations", "specificity", "risk_awareness", "completeness", "total")


def scrub_evidence_text(value: Any, max_chars: int = 600) -> str:
    """Redact secrets, PEMs, MACs, private IPs, internal host paths, tags, and typographic dashes."""
    out = str(value or "").replace("\u2014", " - ").replace("\u2013", "-")
    out = _TAG_STRIP_RE.sub("", out)
    out = _PEM_BLOCK_RE.sub("[REDACTED_PRIVATE_KEY]", out)
    out = _PEM_UNTERMINATED_RE.sub("[REDACTED_PRIVATE_KEY]", out)
    out = _SECRET_RE.sub("[REDACTED]", out)
    out = _LAN_IP_RE.sub("[REDACTED_IP]", out)
    out = _IPV6_LOCAL_RE.sub("[REDACTED_IP]", out)
    out = _INTERNAL_PATH_RE.sub("[PATH_REDACTED]", out)
    out = re.sub(r"\s+", " ", out).strip()
    if len(out) > max_chars:
        out = out[: max(1, max_chars - 3)].rstrip() + "..."
    return out


def _case_digest(case: dict[str, Any]) -> str:
    existing = str(case.get("approval_digest") or "").strip().lower()
    if len(existing) == 64 and all(c in "0123456789abcdef" for c in existing):
        return existing
    canonical = {
        "id": str(case.get("id") or ""),
        "target_kind": str(case.get("target_kind") or ""),
        "target_url": str(case.get("target_url") or ""),
        "title": scrub_evidence_text(case.get("title") or "", 240),
        "verdict": str(case.get("verdict") or ""),
        "updated_at": str(case.get("updated_at") or ""),
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _safe_public_url(url: Any) -> str:
    s = str(url or "").strip()
    if not s or len(s) > 300:
        return ""
    return s if _PUBLIC_URL_RE.match(s) else ""


def _norm_target_url(url: Any) -> str:
    safe = _safe_public_url(url)
    return safe.rstrip("/").lower() if safe else ""


def _case_display_title(case: dict[str, Any], max_chars: int = 140) -> str:
    raw_title = str(case.get("title") or "").strip()
    if raw_title:
        return scrub_evidence_text(raw_title, max_chars)
    repo = str(case.get("repo") or "").strip()
    num = case.get("number")
    if repo and num:
        return scrub_evidence_text(f"{repo}#{num}", max_chars)
    council_obj = case.get("council") if isinstance(case.get("council"), dict) else {}
    inv = council_obj.get("investigator") if isinstance(council_obj.get("investigator"), dict) else {}
    inv_sum = str(inv.get("summary") or "").strip()
    if inv_sum:
        return scrub_evidence_text(inv_sum, max_chars)
    draft = str(case.get("draft_text") or "").strip()
    if draft:
        return scrub_evidence_text(draft, max_chars)
    return scrub_evidence_text(case.get("id") or "", max_chars)


def _case_text_blobs(case: dict[str, Any]) -> list[str]:
    blobs: list[str] = []
    for k in ("title", "draft_text", "target_url", "repo"):
        val = str(case.get(k) or "").strip()
        if val:
            blobs.append(val)
    council_obj = case.get("council") if isinstance(case.get("council"), dict) else {}
    inv = council_obj.get("investigator") if isinstance(council_obj.get("investigator"), dict) else {}
    if str(inv.get("summary") or "").strip():
        blobs.append(str(inv["summary"]))
    for f in (inv.get("findings") or [])[:8]:
        if str(f or "").strip():
            blobs.append(str(f))
    for tr in (case.get("tool_trace") or [])[:16]:
        if not isinstance(tr, dict):
            continue
        for tk in ("summary", "council_id", "target"):
            tv = str(tr.get(tk) or "").strip()
            if tv:
                blobs.append(tv)
    return blobs


def _extract_case_refs(case: dict[str, Any]) -> dict[str, Any]:
    self_id = str(case.get("id") or "").strip().upper()
    norm_url = _norm_target_url(case.get("target_url"))
    repo_prs: set[str] = set()
    case_ids: set[str] = set()
    council_ids: set[str] = set()

    if norm_url:
        m = _GH_PR_URL_RE.match(norm_url)
        if m:
            repo_prs.add(f"{m.group(1).lower()}/{m.group(2).lower()}#{m.group(3)}")
    repo_val = str(case.get("repo") or "").strip()
    num_val = case.get("number")
    if repo_val and num_val and "/" in repo_val:
        repo_prs.add(f"{repo_val.lower()}#{num_val}")

    for blob in _case_text_blobs(case):
        for ref in _GH_PR_TEXT_RE.findall(blob):
            repo_prs.add(ref.lower())
        for cid in _CASE_ID_MENTION_RE.findall(blob):
            up = cid.upper()
            if up != self_id:
                case_ids.add(up)
        for coid in _COUNCIL_ID_MENTION_RE.findall(blob):
            council_ids.add(coid.upper())

    return {
        "target_url": norm_url,
        "repo_prs": repo_prs,
        "case_ids": case_ids,
        "council_ids": council_ids,
    }


def _extract_council_refs(council: dict[str, Any]) -> dict[str, Any]:
    linked_case = str(council.get("case_id") or "").strip().upper()
    case_ids: set[str] = set()
    if linked_case:
        case_ids.add(linked_case)
    repo_prs: set[str] = set()

    blobs: list[str] = [
        str(council.get("prompt") or ""),
        str(council.get("summary") or ""),
    ]
    for prop in (council.get("proposals") or []):
        if not isinstance(prop, dict):
            continue
        for c in (prop.get("citations") or []):
            blobs.append(str(c or ""))
        blobs.append(str(prop.get("summary") or ""))

    for blob in blobs:
        for ref in _GH_PR_TEXT_RE.findall(blob):
            repo_prs.add(ref.lower())
        for cid in _CASE_ID_MENTION_RE.findall(blob):
            case_ids.add(cid.upper())

    return {
        "linked_case_id": linked_case,
        "case_ids": case_ids,
        "repo_prs": repo_prs,
    }


def _case_cited_passage(case: dict[str, Any]) -> str:
    council_obj = case.get("council") if isinstance(case.get("council"), dict) else {}
    inv = council_obj.get("investigator") if isinstance(council_obj.get("investigator"), dict) else {}
    findings = [str(f or "").strip() for f in (inv.get("findings") or []) if str(f or "").strip()]
    if findings:
        return scrub_evidence_text(findings[0], 220)
    for tr in (case.get("tool_trace") or []):
        if isinstance(tr, dict) and str(tr.get("summary") or "").strip():
            return scrub_evidence_text(tr["summary"], 220)
    if str(case.get("draft_text") or "").strip():
        return scrub_evidence_text(case["draft_text"], 220)
    return scrub_evidence_text(case.get("title") or case.get("id") or "", 220)


def _council_cited_passage(council: dict[str, Any]) -> str:
    arb = council.get("arbiter") if isinstance(council.get("arbiter"), dict) else {}
    rationale = str(arb.get("rationale") or "").strip()
    dissent = council.get("minority_dissent") if isinstance(council.get("minority_dissent"), dict) else {}
    dissent_s = str(dissent.get("summary") or "").strip() if dissent.get("present") else ""
    bits = [b for b in (rationale, f"Dissent: {dissent_s}" if dissent_s else "") if b]
    if bits:
        return scrub_evidence_text(" ".join(bits), 220)
    return scrub_evidence_text(council.get("summary") or council.get("prompt") or council.get("id") or "", 220)


class EvidenceComposer:
    """Read-only citation snippet engine backed by CavalierDB."""

    def __init__(self, db: CavalierDB) -> None:
        self.db = db

    def list_sources(self, limit: int = 20) -> dict[str, Any]:
        lim = max(1, min(50, int(limit or 20)))
        items: list[dict[str, Any]] = []

        for case in self.db.list_cases(limit=lim):
            cid = str(case.get("id") or "").strip()
            if not cid:
                continue
            digest = _case_digest(case)
            prefix = digest[:12]
            items.append({
                "source_id": cid,
                "source_type": "case",
                "title": _case_display_title(case, 140),
                "target_kind": scrub_evidence_text(case.get("target_kind") or "case", 40),
                "verdict": scrub_evidence_text(case.get("verdict") or case.get("status") or "", 48),
                "citation_label": f"[{cid} sha256:{prefix}]",
                "digest_sha256": digest,
                "digest_prefix": prefix,
                "updated_at": str(case.get("updated_at") or case.get("created_at") or ""),
            })

        for council in self.db.list_cli_councils(limit=lim):
            if str(council.get("status") or "").upper() != "COMPLETED":
                continue
            cid = str(council.get("id") or "").strip()
            digest = str(council.get("digest_sha256") or "").strip().lower()
            if not cid or len(digest) != 64:
                continue
            prefix = digest[:12]
            arb = council.get("arbiter") if isinstance(council.get("arbiter"), dict) else {}
            winner = scrub_evidence_text(arb.get("winner_label") or "COMPLETED", 40)
            items.append({
                "source_id": cid,
                "source_type": "council",
                "title": scrub_evidence_text(council.get("prompt") or council.get("summary") or cid, 140),
                "target_kind": "blinded_council",
                "verdict": winner,
                "citation_label": f"[{cid} sha256:{prefix}]",
                "digest_sha256": digest,
                "digest_prefix": prefix,
                "updated_at": str(council.get("updated_at") or council.get("created_at") or ""),
            })

        items.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
        return {"ok": True, "sources": items[:lim]}

    def build_snippet(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if not isinstance(payload, dict):
            return 400, {"ok": False, "error": "invalid_payload"}

        case_id = str(payload.get("case_id") or "").strip()
        council_id = str(payload.get("council_id") or "").strip()
        if bool(case_id) == bool(council_id):
            return 400, {
                "ok": False,
                "error": "invalid_source",
                "message": "Provide exactly one of case_id or council_id.",
            }

        try:
            max_chars = int(payload.get("max_chars") or 600)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "invalid_max_chars"}
        max_chars = max(120, min(1200, max_chars))

        if case_id:
            if not ID_RE.match(case_id):
                return 400, {"ok": False, "error": "invalid_case_id"}
            case = self.db.get_case(case_id)
            if not case:
                return 404, {"ok": False, "error": "case_not_found"}
            return 200, self._format_case_snippet(case, max_chars=max_chars)

        if not ID_RE.match(council_id):
            return 400, {"ok": False, "error": "invalid_council_id"}
        council = self.db.get_cli_council(council_id)
        if not council:
            return 404, {"ok": False, "error": "council_not_found"}
        if str(council.get("status") or "").upper() != "COMPLETED":
            return 409, {
                "ok": False,
                "error": "council_not_completed",
                "message": "Only COMPLETED blinded councils can be cited in Studio drafts.",
            }
        return 200, self._format_council_snippet(council, max_chars=max_chars)

    def _format_case_snippet(self, case: dict[str, Any], *, max_chars: int) -> dict[str, Any]:
        cid = str(case.get("id") or "")
        digest = _case_digest(case)
        prefix = digest[:12]
        label = f"[{cid} sha256:{prefix}]"

        title = _case_display_title(case, 140)
        url = _safe_public_url(case.get("target_url"))
        verdict = scrub_evidence_text(case.get("verdict") or "", 48)
        council_obj = case.get("council") if isinstance(case.get("council"), dict) else {}
        inv = council_obj.get("investigator") if isinstance(council_obj.get("investigator"), dict) else {}
        findings = [scrub_evidence_text(f, 140) for f in (inv.get("findings") or []) if str(f or "").strip()][:3]

        citations: list[str] = []
        if url:
            citations.append(url)
        for tr in (case.get("tool_trace") or [])[:6]:
            if not isinstance(tr, dict):
                continue
            summ = scrub_evidence_text(tr.get("summary") or "", 120)
            if summ and summ not in citations:
                citations.append(summ)
            if len(citations) >= 5:
                break

        parts: list[str] = [label]
        if title:
            parts.append(title + ".")
        if verdict:
            parts.append(f"Verdict: {verdict}.")
        if findings:
            parts.append("Evidence: " + "; ".join(findings[:2]) + ".")
        if url:
            parts.append(f"Ref: {url}")

        snippet = scrub_evidence_text(" ".join(parts), max_chars=max_chars)
        return {
            "ok": True,
            "source_id": cid,
            "source_type": "case",
            "citation_label": label,
            "digest_sha256": digest,
            "digest_prefix": prefix,
            "snippet_text": snippet,
            "citations": citations[:5],
            "verified_at": str(case.get("updated_at") or utc_now()),
        }

    def _format_council_snippet(self, council: dict[str, Any], *, max_chars: int) -> dict[str, Any]:
        cid = str(council.get("id") or "")
        digest = str(council.get("digest_sha256") or "").strip().lower()
        prefix = digest[:12]
        label = f"[{cid} sha256:{prefix}]"

        arb = council.get("arbiter") if isinstance(council.get("arbiter"), dict) else {}
        winner = scrub_evidence_text(arb.get("winner_label") or "COMPLETED", 32)
        scores = arb.get("scores") if isinstance(arb.get("scores"), dict) else {}
        sc_a = scores.get("A")
        sc_b = scores.get("B")
        score_str = f" ({sc_a}/20 vs {sc_b}/20)" if (sc_a is not None and sc_b is not None) else ""

        citations: list[str] = []
        seen: set[str] = set()
        for prop in (council.get("proposals") or []):
            if not isinstance(prop, dict):
                continue
            for raw_c in (prop.get("citations") or []):
                clean_c = scrub_evidence_text(raw_c, 96)
                if clean_c and clean_c.lower() not in seen:
                    seen.add(clean_c.lower())
                    citations.append(clean_c)
                if len(citations) >= 6:
                    break

        dissent = council.get("minority_dissent") if isinstance(council.get("minority_dissent"), dict) else {}
        dissent_summary = ""
        if dissent.get("present"):
            dissent_summary = scrub_evidence_text(dissent.get("summary") or "", 140)

        parts: list[str] = [label, f"Blinded Council: {winner}{score_str}."]
        if citations:
            parts.append("Citations: " + ", ".join(citations[:4]) + ".")
        if dissent_summary:
            parts.append(f"Minority dissent: {dissent_summary}")

        snippet = scrub_evidence_text(" ".join(parts), max_chars=max_chars)
        return {
            "ok": True,
            "source_id": cid,
            "source_type": "council",
            "citation_label": label,
            "digest_sha256": digest,
            "digest_prefix": prefix,
            "snippet_text": snippet,
            "citations": citations[:6],
            "verified_at": str(council.get("finished_at") or council.get("updated_at") or utc_now()),
        }

    def find_related_cases(self, case_id: str, *, limit: int = 5) -> tuple[int, dict[str, Any]]:
        """Return deterministic cited earlier cases/councils linked by explicit citation, URL, or repo/PR."""
        cid_raw = str(case_id or "").strip()
        if not cid_raw or not ID_RE.match(cid_raw):
            return 400, {"ok": False, "error": "invalid_case_id"}

        target = self.db.get_case(cid_raw)
        if not target:
            return 404, {"ok": False, "error": "case_not_found"}

        lim = max(1, min(20, int(limit or 5)))
        cur_id = str(target.get("id") or "").strip().upper()
        cur_refs = _extract_case_refs(target)
        matches: list[tuple[int, str, dict[str, Any]]] = []

        for other in self.db.list_cases(limit=200):
            oid = str(other.get("id") or "").strip()
            oid_up = oid.upper()
            if not oid or oid_up == cur_id:
                continue
            other_refs = _extract_case_refs(other)
            reason = ""
            matched_ref = ""
            prio = 99

            if cur_id in other_refs["case_ids"]:
                reason = "explicit_case_citation"
                matched_ref = cur_id
                prio = 0
            elif oid_up in cur_refs["case_ids"]:
                reason = "explicit_case_citation"
                matched_ref = oid
                prio = 0
            elif cur_refs["target_url"] and cur_refs["target_url"] == other_refs["target_url"]:
                reason = "shared_target_url"
                matched_ref = _safe_public_url(other.get("target_url"))
                prio = 1
            else:
                shared_prs = sorted(cur_refs["repo_prs"] & other_refs["repo_prs"])
                if shared_prs:
                    reason = "shared_repo_pr"
                    matched_ref = shared_prs[0]
                    prio = 2

            if not reason:
                continue

            digest = _case_digest(other)
            updated = str(other.get("updated_at") or other.get("created_at") or "")
            matches.append((
                prio,
                updated,
                {
                    "case_id": oid,
                    "source_type": "case",
                    "title": _case_display_title(other, 140),
                    "matched_ref": scrub_evidence_text(matched_ref, 160),
                    "cited_passage": _case_cited_passage(other),
                    "reason": reason,
                    "digest_prefix": digest[:12],
                    "updated_at": updated,
                },
            ))

        for council in self.db.list_cli_councils(limit=100):
            if str(council.get("status") or "").upper() != "COMPLETED":
                continue
            coid = str(council.get("id") or "").strip()
            coid_up = coid.upper()
            digest = str(council.get("digest_sha256") or "").strip().lower()
            if not coid or len(digest) != 64:
                continue
            c_refs = _extract_council_refs(council)
            reason = ""
            matched_ref = ""
            prio = 99

            if c_refs["linked_case_id"] == cur_id or cur_id in c_refs["case_ids"]:
                reason = "explicit_case_citation"
                matched_ref = cur_id
                prio = 0
            elif coid_up in cur_refs["council_ids"]:
                reason = "explicit_case_citation"
                matched_ref = coid
                prio = 0
            else:
                shared_prs = sorted(cur_refs["repo_prs"] & c_refs["repo_prs"])
                if shared_prs:
                    reason = "shared_repo_pr"
                    matched_ref = shared_prs[0]
                    prio = 2

            if not reason:
                continue

            updated = str(council.get("finished_at") or council.get("updated_at") or council.get("created_at") or "")
            matches.append((
                prio,
                updated,
                {
                    "case_id": coid,
                    "source_type": "council",
                    "title": scrub_evidence_text(council.get("prompt") or council.get("summary") or coid, 140),
                    "matched_ref": scrub_evidence_text(matched_ref, 160),
                    "cited_passage": _council_cited_passage(council),
                    "reason": reason,
                    "digest_prefix": digest[:12],
                    "updated_at": updated,
                },
            ))

        # Deterministic sort: strongest link reason first, then newest updated_at, then case_id.
        matches.sort(key=lambda item: (item[0], ""), reverse=False)
        # Re-sort cleanly with priority ASC, updated_at DESC, id ASC.
        by_prio: dict[int, list[tuple[str, dict[str, Any]]]] = {}
        for prio, upd, obj in matches:
            by_prio.setdefault(prio, []).append((upd, obj))
        ordered: list[dict[str, Any]] = []
        for prio in sorted(by_prio.keys()):
            bucket = sorted(by_prio[prio], key=lambda x: (x[0], x[1]["case_id"]), reverse=True)
            ordered.extend(obj for _, obj in bucket)

        return 200, {
            "ok": True,
            "case_id": str(target.get("id") or cid_raw),
            "related": ordered[:lim],
        }

    # ------------------------------------------------------------------
    # R7-B: Read-Only Side-by-Side Receipt / Case Comparison
    # ------------------------------------------------------------------
    def _load_comparable_side(self, raw_id: str) -> tuple[dict[str, Any] | None, dict[str, int] | None]:
        """Load and normalize a CASE-*, COUNCIL-*, or RCPT-* record with strictly scrubbed fields."""
        clean_id = str(raw_id or "").strip()
        m = _COMPARE_ID_RE.match(clean_id)
        if not m:
            return None, None
        prefix = m.group(1).upper()

        if prefix == "CASE":
            rec = self.db.get_case(clean_id)
            if not rec:
                return None, None
            digest = _case_digest(rec)
            checks: dict[str, str] = {}
            pf = rec.get("preflight") if isinstance(rec.get("preflight"), dict) else {}
            if pf:
                if pf.get("ok") is True:
                    checks["preflight"] = "pass"
                elif pf.get("blocked") or pf.get("ok") is False:
                    checks["preflight"] = "blocked"
                else:
                    checks["preflight"] = "warn"
            ap_dig = str(rec.get("approval_digest") or "").strip().lower()
            if len(ap_dig) == 64 and all(c in "0123456789abcdef" for c in ap_dig):
                checks["approval_digest"] = "recorded"
            if str(rec.get("verdict") or "").strip():
                checks["verdict"] = scrub_evidence_text(rec.get("verdict"), 40)
            cits_count = 0
            for tr in (rec.get("tool_trace") or [])[:12]:
                if not isinstance(tr, dict):
                    continue
                tname = scrub_evidence_text(tr.get("tool") or "", 48)
                tstat = scrub_evidence_text(tr.get("status") or "", 24)
                if tname and tstat:
                    checks[f"tool:{tname}"] = tstat
                cits_count += 1
            return {
                "id": str(rec.get("id") or clean_id),
                "source_type": "case",
                "title": _case_display_title(rec, 140),
                "status": scrub_evidence_text(rec.get("status") or "OPEN", 32).upper(),
                "outcome": scrub_evidence_text(rec.get("verdict") or rec.get("status") or "", 48),
                "digest_sha256": digest,
                "digest_prefix": digest[:12],
                "updated_at": str(rec.get("updated_at") or rec.get("created_at") or ""),
                "citations_count": cits_count,
                "checks": checks,
            }, None

        if prefix == "COUNCIL":
            rec = self.db.get_cli_council(clean_id)
            if not rec:
                return None, None
            digest = str(rec.get("digest_sha256") or "").strip().lower()
            if len(digest) != 64:
                digest = ""
            arb = rec.get("arbiter") if isinstance(rec.get("arbiter"), dict) else {}
            dissent = rec.get("minority_dissent") if isinstance(rec.get("minority_dissent"), dict) else {}
            checks = {}
            checks["blinded_arbiter"] = scrub_evidence_text(rec.get("status") or "QUEUED", 24).upper()
            luna_id = str(rec.get("luna_run_id") or "")
            astra_id = str(rec.get("astra_run_id") or "")
            if luna_id:
                lr = self.db.get_cli_agent_run(luna_id)
                if lr:
                    checks["wave1_luna"] = scrub_evidence_text(lr.get("status") or "", 24).upper()
            if astra_id:
                ar = self.db.get_cli_agent_run(astra_id)
                if ar:
                    checks["wave1_astra"] = scrub_evidence_text(ar.get("status") or "", 24).upper()
            if dissent:
                checks["minority_dissent"] = "present" if dissent.get("present") else "none"
            if digest:
                checks["canonical_digest"] = "recorded"

            cits_count = 0
            winner_slot = str(arb.get("winner_slot") or "").strip().upper()
            winning_rubric: dict[str, int] | None = None
            props = rec.get("proposals") if isinstance(rec.get("proposals"), list) else []
            for p in props:
                if not isinstance(p, dict):
                    continue
                cits_count += len(p.get("citations") or [])
                rb = p.get("rubric") if isinstance(p.get("rubric"), dict) else None
                if rb and all(isinstance(rb.get(ax), (int, float)) for ax in _RUBRIC_AXES):
                    if winning_rubric is None or str(p.get("slot") or "").upper() == winner_slot:
                        winning_rubric = {ax: int(rb[ax]) for ax in _RUBRIC_AXES}

            if str(rec.get("status") or "").upper() != "COMPLETED":
                winning_rubric = None

            return {
                "id": str(rec.get("id") or clean_id),
                "source_type": "council",
                "title": scrub_evidence_text(rec.get("prompt") or rec.get("summary") or clean_id, 140),
                "status": scrub_evidence_text(rec.get("status") or "QUEUED", 32).upper(),
                "outcome": scrub_evidence_text(arb.get("winner_label") or rec.get("status") or "", 48),
                "digest_sha256": digest,
                "digest_prefix": digest[:12] if digest else "",
                "updated_at": str(rec.get("finished_at") or rec.get("updated_at") or rec.get("created_at") or ""),
                "citations_count": cits_count,
                "checks": checks,
            }, winning_rubric

        # prefix == "RCPT"
        rec = self.db.get_fleet_receipt(clean_id)
        if not rec:
            return None, None
        art_sha = str(rec.get("artifact_sha256") or "").strip().lower()
        if len(art_sha) != 64:
            art_sha = ""
        checks = {
            "fleet_status": scrub_evidence_text(rec.get("status") or "outcome_unknown", 32),
        }
        if int(rec.get("http_status") or 0) > 0:
            checks["http_status"] = f"HTTP {int(rec['http_status'])}"
        if str(rec.get("idempotency_key") or "").strip():
            checks["idempotency_key"] = "recorded"
        if art_sha:
            checks["artifact_digest"] = "recorded"
        return {
            "id": str(rec.get("receipt_id") or clean_id),
            "source_type": "receipt",
            "title": scrub_evidence_text(f"{rec.get('source') or 'fleet'}: {rec.get('capability') or clean_id}", 140),
            "status": scrub_evidence_text(rec.get("status") or "outcome_unknown", 32).upper(),
            "outcome": scrub_evidence_text(rec.get("status") or "outcome_unknown", 48),
            "digest_sha256": art_sha,
            "digest_prefix": art_sha[:12] if art_sha else "",
            "updated_at": str(rec.get("updated_at") or rec.get("created_at") or ""),
            "citations_count": 1 if art_sha else 0,
            "checks": checks,
        }, None

    def compare_records(self, left_id: str, right_id: str) -> tuple[int, dict[str, Any]]:
        """Read-only comparison of two CASE-*, COUNCIL-*, or RCPT-* records."""
        lid = str(left_id or "").strip()
        rid = str(right_id or "").strip()
        if not lid or not rid or not _COMPARE_ID_RE.match(lid) or not _COMPARE_ID_RE.match(rid):
            return 400, {
                "ok": False,
                "error": "invalid_compare_ids",
                "message": "Both left and right must be valid CASE-*, COUNCIL-*, or RCPT-* identifiers.",
            }
        if lid.upper() == rid.upper():
            return 400, {
                "ok": False,
                "error": "same_compare_ids",
                "message": "Provide two distinct identifiers to compare.",
            }

        left_obj, left_rubric = self._load_comparable_side(lid)
        if left_obj is None:
            return 404, {"ok": False, "error": "compare_target_not_found", "missing": "left", "id": lid}
        right_obj, right_rubric = self._load_comparable_side(rid)
        if right_obj is None:
            return 404, {"ok": False, "error": "compare_target_not_found", "missing": "right", "id": rid}

        l_checks = left_obj.pop("checks", {})
        r_checks = right_obj.pop("checks", {})
        all_check_names = sorted(set(l_checks.keys()) | set(r_checks.keys()))
        checks_diff: list[dict[str, Any]] = []
        diff_count = 0
        for cname in all_check_names:
            ls = str(l_checks.get(cname) or "not recorded")
            rs = str(r_checks.get(cname) or "not recorded")
            chg = ls != rs
            if chg:
                diff_count += 1
            checks_diff.append({
                "check": cname,
                "left_status": ls,
                "right_status": rs,
                "changed": chg,
            })

        outcome_changed = str(left_obj["outcome"]).lower() != str(right_obj["outcome"]).lower()
        digest_changed = str(left_obj["digest_sha256"]) != str(right_obj["digest_sha256"])

        rubric_comparable = (
            left_obj["source_type"] == "council"
            and right_obj["source_type"] == "council"
            and left_rubric is not None
            and right_rubric is not None
        )
        rubric_diff: list[dict[str, Any]] = []
        if rubric_comparable and left_rubric is not None and right_rubric is not None:
            for ax in _RUBRIC_AXES:
                lv = int(left_rubric[ax])
                rv = int(right_rubric[ax])
                rubric_diff.append({"axis": ax, "left": lv, "right": rv, "delta": rv - lv})

        summary_bits: list[str] = []
        if outcome_changed:
            summary_bits.append(f"Outcome changed ({left_obj['outcome'] or 'none'} -> {right_obj['outcome'] or 'none'}).")
        else:
            summary_bits.append(f"Outcome matched ({left_obj['outcome'] or 'none'}).")
        summary_bits.append("Digest changed." if digest_changed else "Digest matched.")
        if all_check_names:
            summary_bits.append(f"{diff_count} of {len(all_check_names)} checks differ.")
        if rubric_comparable and rubric_diff:
            tot = rubric_diff[-1]
            sign = "+" if tot["delta"] > 0 else ""
            summary_bits.append(f"Rubric total {tot['left']}/20 vs {tot['right']}/20 ({sign}{tot['delta']}).")

        return 200, {
            "ok": True,
            "left": left_obj,
            "right": right_obj,
            "outcome_changed": outcome_changed,
            "digest_changed": digest_changed,
            "checks_diff": checks_diff,
            "rubric_comparable": rubric_comparable,
            "rubric_diff": rubric_diff,
            "summary": scrub_evidence_text(" ".join(summary_bits), 240),
        }

    # ------------------------------------------------------------------
    # R10-C: Checksummed Evidence Brief Export (.md + companion .sha256)
    # ------------------------------------------------------------------
    def build_brief_markdown(self, record_id: str) -> tuple[int, dict[str, Any]]:
        """Build pure LF-normalized, strictly scrubbed Markdown brief for CASE-* or completed COUNCIL-*.

        Security & integrity invariants:
        - NO self-referential hash footer inside the Markdown bytes.
        - Returns exact UTF-8 bytes + sha256 hex so companion `.sha256` and `X-Content-SHA256`
          match `sha256sum <ID>-brief.md` byte-for-byte.
        - Re-checks scope on linked related cases and scrubs all text for secrets, PEMs, MACs,
          RFC1918 IPs, internal paths, tags, and em/en dashes.
        """
        raw_id = str(record_id or "").strip()
        if not raw_id or not ID_RE.match(raw_id):
            return 400, {"ok": False, "error": "invalid_record_id"}

        safe_slug = re.sub(r"[^A-Za-z0-9._-]", "_", raw_id)[:64]
        up_id = raw_id.upper()

        if up_id.startswith("COUNCIL-"):
            council = self.db.get_cli_council(raw_id)
            if not council:
                return 404, {"ok": False, "error": "council_not_found"}
            if str(council.get("status") or "").upper() != "COMPLETED":
                return 409, {
                    "ok": False,
                    "error": "council_not_completed",
                    "message": "Only COMPLETED blinded councils can be exported as an evidence brief.",
                }
            md_text = self._render_council_brief_md(council)
            filename = f"{safe_slug}-brief.md"
        else:
            case = self.db.get_case(raw_id)
            if not case:
                return 404, {"ok": False, "error": "case_not_found"}
            md_text = self._render_case_brief_md(case)
            filename = f"{safe_slug}-brief.md"

        # Guarantee strict LF line endings and zero em/en dashes across exact exported bytes.
        norm_md = md_text.replace("\r\n", "\n").replace("\r", "\n").replace("\u2014", " - ").replace("\u2013", "-")
        if not norm_md.endswith("\n"):
            norm_md += "\n"
        md_bytes = norm_md.encode("utf-8")
        digest_hex = hashlib.sha256(md_bytes).hexdigest()
        sha_line = f"{digest_hex}  {filename}\n"
        return 200, {
            "ok": True,
            "record_id": raw_id,
            "filename": filename,
            "sha256_filename": f"{filename}.sha256",
            "sha256": digest_hex,
            "markdown_bytes": md_bytes,
            "sha256_bytes": sha_line.encode("utf-8"),
        }

    def _render_case_brief_md(self, case: dict[str, Any]) -> str:
        cid = scrub_evidence_text(case.get("id") or "", 64)
        title = _case_display_title(case, 180)
        status = scrub_evidence_text(case.get("status") or "OPEN", 32).upper()
        verdict = scrub_evidence_text(case.get("verdict") or "UNSET", 48)
        url = _safe_public_url(case.get("target_url"))
        src_upd = scrub_evidence_text(case.get("source_updated_at") or "", 64)
        ap_dig = str(case.get("approval_digest") or "").strip().lower()
        if not (len(ap_dig) == 64 and all(c in "0123456789abcdef" for c in ap_dig)):
            ap_dig = ""

        lines: list[str] = [
            f"# Evidence Brief: {cid}",
            "",
            f"- Title: {title}",
            f"- Status: {status}",
            f"- Verdict: {verdict}",
        ]
        if url:
            lines.append(f"- Target URL: {url}")
        if src_upd:
            lines.append(f"- Source Updated At: {src_upd}")
        if ap_dig:
            lines.append(f"- Approval Digest (SHA-256): {ap_dig}")

        council_obj = case.get("council") if isinstance(case.get("council"), dict) else {}
        inv = council_obj.get("investigator") if isinstance(council_obj.get("investigator"), dict) else {}
        findings = [scrub_evidence_text(f, 240) for f in (inv.get("findings") or [])[:8] if str(f or "").strip()]
        trace_notes: list[str] = []
        for tr in (case.get("tool_trace") or [])[:10]:
            if not isinstance(tr, dict):
                continue
            tool = scrub_evidence_text(tr.get("tool") or "probe", 48)
            st = scrub_evidence_text(tr.get("status") or "ok", 24)
            summ = scrub_evidence_text(tr.get("summary") or "", 200)
            if summ:
                trace_notes.append(f"[{tool} / {st}] {summ}")

        lines.extend(["", "## Citations and Findings"])
        if findings or trace_notes:
            for f in findings:
                lines.append(f"- {f}")
            for tn in trace_notes:
                lines.append(f"- {tn}")
        else:
            lines.append("- None recorded.")

        pr_chk = scrub_pr_checklist(case.get("pr_checklist"))
        if pr_chk and pr_chk.get("items"):
            lines.extend(["", "## PR Review Checklist"])
            if pr_chk.get("head_sha"):
                lines.append(f"- Reviewed Head SHA: {pr_chk['head_sha']}")
            if pr_chk.get("head_ref") or pr_chk.get("base_ref"):
                lines.append(f"- Branches: {pr_chk.get('head_ref') or 'unknown'} -> {pr_chk.get('base_ref') or 'unknown'}")
            lines.append(f"- Files Reviewed: {int(pr_chk.get('files_reviewed_count') or 0)}")
            if pr_chk.get("diff_truncated"):
                lines.append(f"- WARNING: {pr_chk.get('truncated_warning') or 'Truncated diff (>24 KiB): inspect remaining files manually.'}")
            for it in pr_chk["items"]:
                files_str = ", ".join(it.get("files") or [])
                lines.append(
                    f"- [{it['severity'].upper()} / {it['category']}] {it['title']} "
                    f"(Files: {files_str}) - {it['verify']}"
                )

        # Re-check scope on related earlier cases cleanly via deterministic find_related_cases().
        st_rel, rel_res = self.find_related_cases(str(case.get("id") or ""), limit=5)
        rel_rows = rel_res.get("related") if (st_rel == 200 and isinstance(rel_res, dict)) else []
        lines.extend(["", "## Related Earlier Cases"])
        if rel_rows:
            for r in rel_rows:
                lines.append(
                    f"- {r['case_id']} ({r['source_type']}, reason={r['reason']}, ref={r['matched_ref']}, "
                    f"sha256:{r['digest_prefix']}): {r['cited_passage']}"
                )
        else:
            lines.append("- None linked.")

        return "\n".join(lines) + "\n"

    def _render_council_brief_md(self, council: dict[str, Any]) -> str:
        coid = scrub_evidence_text(council.get("id") or "", 64)
        ws = scrub_evidence_text(council.get("workspace_slug") or "", 64)
        prompt = scrub_evidence_text(council.get("prompt") or "", 240)
        digest = str(council.get("digest_sha256") or "").strip().lower()
        arb = council.get("arbiter") if isinstance(council.get("arbiter"), dict) else {}
        dissent = council.get("minority_dissent") if isinstance(council.get("minority_dissent"), dict) else {}
        reveal = council.get("blind_reveal") if isinstance(council.get("blind_reveal"), dict) else {}

        lines: list[str] = [
            f"# Blinded Council Evidence Brief: {coid}",
            "",
            f"- Workspace: {ws or 'unspecified'}",
            f"- Prompt: {prompt}",
            "- Auto-Execute: false",
            f"- Canonical Receipt SHA-256: {digest}",
            f"- Winner: {scrub_evidence_text(arb.get('winner_label') or 'COMPLETED', 48)}",
            f"- Rationale: {scrub_evidence_text(arb.get('rationale') or '', 280)}",
        ]
        if reveal:
            rev_s = ", ".join(f"{k}={scrub_evidence_text(v, 40)}" for k, v in sorted(reveal.items()))
            lines.append(f"- Post-Arbitration Reveal: {rev_s}")

        lines.extend(["", "## Proposals"])
        for p in (council.get("proposals") or []):
            if not isinstance(p, dict):
                continue
            lbl = scrub_evidence_text(p.get("label") or "Proposal", 32)
            rb = p.get("rubric") if isinstance(p.get("rubric"), dict) else {}
            tot = int(rb.get("total") or 0)
            cits = [scrub_evidence_text(c, 96) for c in (p.get("citations") or [])[:8]]
            lines.append(f"- {lbl} (score {tot}/20): {scrub_evidence_text(p.get('summary') or '', 200)}")
            if cits:
                lines.append(f"  - Citations: {', '.join(cits)}")

        lines.extend(["", "## Minority Dissent"])
        if dissent.get("present"):
            lines.append(f"- Summary: {scrub_evidence_text(dissent.get('summary') or '', 240)}")
            for pt in (dissent.get("points") or [])[:4]:
                lines.append(f"- Point: {scrub_evidence_text(pt, 240)}")
            dcits = [scrub_evidence_text(c, 96) for c in (dissent.get("evidence_citations") or [])[:8]]
            if dcits:
                lines.append(f"- Evidence Citations: {', '.join(dcits)}")
        else:
            lines.append("- None recorded.")

        return "\n".join(lines) + "\n"


def scrub_pr_checklist(raw: Any) -> dict[str, Any]:
    """Re-scrub a PR review checklist dictionary so no sensitive strings ever persist."""
    if not isinstance(raw, dict) or not raw:
        return {}
    items_out: list[dict[str, Any]] = []
    for idx, it in enumerate((raw.get("items") or [])[:12], 1):
        if not isinstance(it, dict):
            continue
        files_clean = [
            scrub_evidence_text(f, 200)
            for f in (it.get("files") or [])[:12]
            if str(f or "").strip()
        ]
        items_out.append({
            "id": scrub_evidence_text(it.get("id") or f"chk-{idx}", 24),
            "category": scrub_evidence_text(it.get("category") or "scope", 24),
            "severity": "warn" if str(it.get("severity") or "").lower() == "warn" else "info",
            "title": scrub_evidence_text(it.get("title") or "", 160),
            "verify": scrub_evidence_text(it.get("verify") or "", 280),
            "files": files_clean,
        })
    diff_trunc = bool(raw.get("diff_truncated", False))
    trunc_warn = (
        scrub_evidence_text(
            raw.get("truncated_warning") or "Truncated diff (>24 KiB): inspect remaining files manually.",
            160,
        )
        if diff_trunc
        else ""
    )
    try:
        files_count = max(0, int(raw.get("files_reviewed_count") or 0))
    except (TypeError, ValueError):
        files_count = 0
    return {
        "head_sha": scrub_evidence_text(raw.get("head_sha") or "", 40),
        "head_ref": scrub_evidence_text(raw.get("head_ref") or "", 120),
        "base_ref": scrub_evidence_text(raw.get("base_ref") or "", 120),
        "diff_truncated": diff_trunc,
        "truncated_warning": trunc_warn,
        "files_reviewed_count": files_count,
        "items": items_out,
    }


def _scan_skills_readonly(skills_dir: Path | None = None, limit: int = 12) -> list[dict[str, Any]]:
    """Read-only O_NOFOLLOW scan of repo skills/*/SKILL.md metadata for Command Palette."""
    if skills_dir is None:
        env_dir = os.environ.get("CAVALIER_SKILLS_DIR", "").strip()
        skills_dir = Path(env_dir).expanduser() if env_dir else (Path(__file__).resolve().parent.parent.parent / "skills")
    try:
        if skills_dir.is_symlink() or not skills_dir.is_dir():
            return []
        root = skills_dir.resolve(strict=True)
    except OSError:
        return []

    out: list[dict[str, Any]] = []
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        children = sorted(root.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []

    for child in children:
        if len(out) >= limit:
            break
        slug = child.name
        if not slug or slug.startswith(".") or not ID_RE.match(slug) or child.is_symlink():
            continue
        skill_file = child / "SKILL.md"
        if skill_file.is_symlink():
            continue
        try:
            resolved = skill_file.resolve(strict=True)
            if not resolved.is_relative_to(root):
                continue
            fd = os.open(str(resolved), flags)
        except OSError:
            continue
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                continue
            with os.fdopen(fd, "rb") as fh:
                fd = -1
                head = fh.read(4096).decode("utf-8", errors="replace")
        finally:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass

        title = slug
        desc = ""
        m_name = re.search(r"(?m)^name:\s*[\"']?([^\n\"']+)[\"']?\s*$", head)
        if m_name:
            title = m_name.group(1).strip()
        m_desc = re.search(r"(?m)^description:\s*[\"']?([^\n\"']+)[\"']?\s*$", head)
        if m_desc:
            desc = m_desc.group(1).strip()
        out.append({
            "id": scrub_evidence_text(slug, 64),
            "type": "SKILL",
            "title": scrub_evidence_text(title, 80),
            "subtitle": scrub_evidence_text(desc or f"Skill: {slug}", 120),
            "target_tab": "runs",
            "subtab": "",
            "nav_only": True,
        })
    return out


def build_palette_index(
    db: CavalierDB,
    *,
    power_hub: Any | None = None,
    skills_dir: Path | None = None,
    max_items: int = 60,
) -> dict[str, Any]:
    """Bounded read-only navigation index (<=60 items) for Command Palette (R8-A)."""
    cap = max(1, min(60, int(max_items or 60)))
    items: list[dict[str, Any]] = []

    for case in db.list_cases(limit=12):
        cid = str(case.get("id") or "").strip()
        if not cid:
            continue
        items.append({
            "id": cid,
            "type": "CASE",
            "title": _case_display_title(case, 90),
            "subtitle": scrub_evidence_text(f"{case.get('status') or 'OPEN'} · {case.get('verdict') or case.get('target_kind') or 'dossier'}", 100),
            "target_tab": "automations",
            "subtab": "",
            "nav_only": True,
        })

    for co in db.list_cli_councils(limit=10):
        coid = str(co.get("id") or "").strip()
        if not coid:
            continue
        arb = co.get("arbiter") if isinstance(co.get("arbiter"), dict) else {}
        items.append({
            "id": coid,
            "type": "COUNCIL",
            "title": scrub_evidence_text(co.get("prompt") or co.get("summary") or coid, 90),
            "subtitle": scrub_evidence_text(f"{co.get('status') or 'QUEUED'} · {arb.get('winner_label') or co.get('workspace_slug') or 'council'}", 100),
            "target_tab": "runs",
            "subtab": "cli",
            "nav_only": True,
        })

    for rcpt in db.list_fleet_receipts(limit=10):
        rid = str(rcpt.get("receipt_id") or rcpt.get("id") or "").strip()
        if not rid:
            continue
        items.append({
            "id": rid,
            "type": "RCPT",
            "title": scrub_evidence_text(f"{rcpt.get('source') or 'fleet'} · {rcpt.get('capability') or rid}", 90),
            "subtitle": scrub_evidence_text(f"{rcpt.get('status') or 'outcome_unknown'} · HTTP {int(rcpt.get('http_status') or 0)}", 100),
            "target_tab": "system",
            "subtab": "",
            "nav_only": True,
        })

    for rb in db.list_runbooks()[:8]:
        rb_id = str(rb.get("id") or "").strip()
        if not rb_id:
            continue
        items.append({
            "id": rb_id,
            "type": "RUNBOOK",
            "title": scrub_evidence_text(rb.get("name") or rb_id, 90),
            "subtitle": scrub_evidence_text(f"Heartbeat ({rb.get('surface') or 'github'}) · {'enabled' if rb.get('enabled') else 'paused'}", 100),
            "target_tab": "automations",
            "subtab": "",
            "nav_only": True,
        })

    if power_hub is not None:
        try:
            pwr = power_hub.get_power_status(audit_limit=1)
        except Exception:
            pwr = {}
        for node in (pwr.get("nodes") or [])[:8]:
            if not isinstance(node, dict):
                continue
            nid = scrub_evidence_text(node.get("id") or "", 32).lower()
            if not nid:
                continue
            items.append({
                "id": nid,
                "type": "NODE",
                "title": scrub_evidence_text(f"Node {nid} ({node.get('role') or 'fleet'})", 90),
                "subtitle": scrub_evidence_text(f"State: {node.get('state') or 'unknown'} · inspect telemetry", 100),
                "target_tab": "system",
                "subtab": "",
                "nav_only": True,
            })

    items.extend(_scan_skills_readonly(skills_dir=skills_dir, limit=12))
    trimmed = items[:cap]
    return {
        "ok": True,
        "count": len(trimmed),
        "max_items": cap,
        "items": trimmed,
    }
