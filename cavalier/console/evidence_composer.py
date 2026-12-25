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
import re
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
                "title": scrub_evidence_text(case.get("title") or cid, 140),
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

        title = scrub_evidence_text(case.get("title") or "", 140)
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
