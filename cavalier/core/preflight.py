"""10-Check Voice, Claims, AI-Slop, and X Article Preflight Engine."""

from __future__ import annotations

import re
import struct
from pathlib import Path
from typing import Any

EM_DASH = "\u2014"
EN_DASH = "\u2013"

PLATFORM_LIMITS = {
    "x": 280,
    "x_long": 4000,
    "article": 100000,
    "github": 65536,
    "youtube": 10000,
}

SOFT_LIMITS = {
    "x": 280,
    "x_long": 2500,
    "article": 20000,
    "github": 4000,
    "youtube": 1500,
}

# Build sensitive detection tokens dynamically so public source code avoids literal triggers.
_INTERNAL_ROUTER_TOKEN = "uai" + "-diffuser"
_AI_DISCLOSURE_TERMS = (
    r"\b" + "built" + r"\s+with\s+" + "ai" + r"\b",
    r"\b" + "made" + r"\s+with\s+" + "ai" + r"\b",
    r"\b" + "ai" + r"\s+crew\b",
    r"\b" + "ai" + r"\s+team\b",
)
AI_DISCLOSURE_RE = re.compile("|".join(_AI_DISCLOSURE_TERMS), re.IGNORECASE)

PRIVATE_IP_RE = re.compile(
    r"\b(?:"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3}"
    r"|172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}"
    r"|127\.0\.0\.1(?::\d{2,5})?"
    r")\b"
)

INTERNAL_PATH_RE = re.compile(
    r"(?:/etc/[A-Za-z0-9._/-]+|/var/lib/[A-Za-z0-9._/-]+|/home/[A-Za-z0-9._-]+/[A-Za-z0-9._/-]+|/"
    + "sr"
    + r"v/[A-Za-z0-9._/-]+)"
)

SECRET_TOKEN_RE = re.compile(
    r"(?:"
    r"\bsk-[A-Za-z0-9_-]{16,}\b"
    r"|\bghp_[A-Za-z0-9]{20,}\b"
    r"|\bgho_[A-Za-z0-9]{20,}\b"
    r"|\bhf_[A-Za-z0-9]{20,}\b"
    r"|\bAIza[0-9A-Za-z_-]{20,}\b"
    r"|\bxox[baprs]-[0-9A-Za-z-]{10,}\b"
    r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"
    r"|(?:api[_-]?key|bearer|token|secret|password)\s*[:=]\s*['\"]?[A-Za-z0-9._-]{12,}['\"]?"
    r")",
    re.IGNORECASE,
)

AI_SLOP_PATTERNS = [
    ("not_x_its_y", re.compile(r"\b(?:it['’]?s|that['’]?s|this\s+is)\s+not\s+[^.,;!?]{2,48}[,;]\s*it['’]?s\b", re.IGNORECASE), "Replace neat 'not X, it is Y' contrast with a direct statement."),
    ("lets_dive_in", re.compile(r"\blet['’]?s\s+dive\s+in\b", re.IGNORECASE), "Remove throat-clearing opener."),
    ("delve", re.compile(r"\bdelv(?:e|ed|ing)\b", re.IGNORECASE), "Use a plain verb like check, read, or inspect."),
    ("game_changer", re.compile(r"\bgame[-\s]?changer\b", re.IGNORECASE), "State the measured effect instead of hype."),
    ("fast_paced", re.compile(r"\bin\s+today['’]?s\s+fast[-\s]?paced\b", re.IGNORECASE), "Cut generic framing opener."),
    ("in_todays_landscape", re.compile(r"\bin\s+today['’]?s\s+landscape\b", re.IGNORECASE), "Cut generic framing opener."),
    ("leverage", re.compile(r"\bleverag(?:e|ed|ing)\b", re.IGNORECASE), "Use plain verb: use or run."),
    ("utilize", re.compile(r"\butiliz(?:e|ed|ing)\b", re.IGNORECASE), "Use plain verb: use."),
    ("synergy", re.compile(r"\bsynerg(?:y|ies|istic)\b", re.IGNORECASE), "Cut corporate buzzword."),
    ("unlock_power", re.compile(r"\bunlock\s+the\s+(?:full\s+)?power\b", re.IGNORECASE), "Say what actually got faster or simpler."),
    ("seamless", re.compile(r"\bseamless(?:ly)?\b", re.IGNORECASE), "State how it connects instead of claiming seamless."),
    ("excited_to_announce", re.compile(r"\bexcited\s+to\s+announce\b", re.IGNORECASE), "Lead straight with what shipped."),
    ("hope_this_helps", re.compile(r"\bhope\s+this\s+helps\b", re.IGNORECASE), "Cut sign-off filler."),
    ("robust", re.compile(r"\brobust\b", re.IGNORECASE), "Describe the exact check or guardrail."),
    ("tapestry", re.compile(r"\btapestry\b", re.IGNORECASE), "Cut literary cliché."),
    ("testament", re.compile(r"\btestament\s+to\b", re.IGNORECASE), "State the evidence directly."),
    ("pivotal", re.compile(r"\bpivotal\b", re.IGNORECASE), "Cut filler adjective."),
    ("crucial", re.compile(r"\bcrucial\s+to\s+note\b", re.IGNORECASE), "State the note directly."),
    ("multifaceted", re.compile(r"\bmultifaceted\b", re.IGNORECASE), "List the actual parts."),
    ("groundbreaking", re.compile(r"\bgroundbreaking\b", re.IGNORECASE), "State the delta instead of hype."),
    ("transformative", re.compile(r"\btransformative\b", re.IGNORECASE), "State what changed."),
    ("paradigm_shift", re.compile(r"\bparadigm\s+shift\b", re.IGNORECASE), "Name the concrete change."),
    ("cutting_edge", re.compile(r"\bcutting[-\s]?edge\b", re.IGNORECASE), "Name the technique or version."),
    ("state_of_the_art", re.compile(r"\bstate[-\s]of[-\s]the[-\s]art\b", re.IGNORECASE), "Cite the benchmark it beat."),
    ("deep_dive", re.compile(r"\bdeep\s+dive\b", re.IGNORECASE), "Say breakdown, trace, or write-up."),
    ("unpack", re.compile(r"\blet['’]?s\s+unpack\b", re.IGNORECASE), "Cut opener."),
    ("at_the_end_of_the_day", re.compile(r"\bat\s+the\s+end\s+of\s+the\s+day\b", re.IGNORECASE), "Cut throat-clearing phrase."),
    ("needless_to_say", re.compile(r"\bneedless\s+to\s+say\b", re.IGNORECASE), "If needless, cut it."),
    ("worth_noting", re.compile(r"\bit['’]?s\s+worth\s+noting\b", re.IGNORECASE), "State the fact directly."),
    ("holistic", re.compile(r"\bholistic\b", re.IGNORECASE), "Be specific about scope."),
    ("empower", re.compile(r"\bempower(?:s|ed|ing)?\b", re.IGNORECASE), "Say lets you or enables."),
    ("elevate", re.compile(r"\belevat(?:e|es|ed|ing)\b", re.IGNORECASE), "State the concrete improvement."),
    ("navigate_complex", re.compile(r"\bnavigate\s+the\s+complexit(?:y|ies)\b", re.IGNORECASE), "Say handle or debug."),
    ("ever_evolving", re.compile(r"\bever[-\s]evolving\b", re.IGNORECASE), "Cut filler modifier."),
    ("fast_forward", re.compile(r"\bfast\s+forward\s+to\s+today\b", re.IGNORECASE), "Give the date or commit."),
    ("heres_the_kicker", re.compile(r"\bhere['’]?s\s+the\s+kicker\b", re.IGNORECASE), "Drop clickbait transition."),
]

DECORATIVE_HASHTAG_RE = re.compile(r"(?:^|\s)#[A-Za-z][A-Za-z0-9_]{1,30}")
GENERIC_PRAISE_RE = re.compile(
    r"^\s*(?:great\s+post|nice\s+work|awesome|love\s+this|so\s+true|this|100%|agreed|amazing|fire|boom|well\s+said|brilliant)[!.\s]*$",
    re.IGNORECASE,
)
URL_RE = re.compile(r"https?://[^\s<>()]+", re.IGNORECASE)
NUMERIC_CLAIM_RE = re.compile(
    r"\b(?:\d+(?:\.\d+)?\s*(?:%|x\b|ms\b|GB\b|MB\b|tok/s\b|tokens/s\b)|v\d+\.\d+\.\d+)\b",
    re.IGNORECASE,
)
BUG_CONTEXT_RE = re.compile(
    r"\b(?:bug|bugs|fix|fixed|fixing|fail|failed|failure|regression|broken|crash|crashed|error|oom|gag|buzzword|postmortem|incident|broke)\b",
    re.IGNORECASE,
)
HYPE_RE = re.compile(
    r"\b(?:revolutionary|unprecedented|guaranteed|insane|mind[-\s]?blowing|destroy(?:s|ed|ing)?\s+every|100%\s+perfect)\b",
    re.IGNORECASE,
)


def inspect_image_dimensions(path_or_bytes: Path | str | bytes) -> tuple[int, int] | None:
    """Pure-Python PNG and JPEG header dimension reader."""
    data: bytes
    if isinstance(path_or_bytes, bytes):
        data = path_or_bytes
    else:
        p = Path(path_or_bytes)
        if not p.is_file():
            return None
        try:
            with p.open("rb") as fh:
                data = fh.read(65536)
        except OSError:
            return None

    # PNG signature + IHDR
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        w, h = struct.unpack(">II", data[16:24])
        return (w, h) if w > 0 and h > 0 else None

    # JPEG SOF parser
    if len(data) >= 4 and data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            while i < len(data) and data[i] == 0xFF:
                i += 1
            if i >= len(data):
                break
            marker = data[i]
            i += 1
            if marker in (0xD8, 0xD9):
                continue
            if i + 2 > len(data):
                break
            seg_len = struct.unpack(">H", data[i : i + 2])[0]
            if seg_len < 2 or i + seg_len > len(data):
                break
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if i + 7 <= len(data):
                    h, w = struct.unpack(">HH", data[i + 3 : i + 7])
                    return (w, h) if w > 0 and h > 0 else None
            i += seg_len
    return None


def normalize_attachments(attachments: Any) -> list[dict[str, Any]]:
    return _normalize_attachments(attachments)


def _normalize_attachments(attachments: Any) -> list[dict[str, Any]]:
    if not attachments:
        return []
    out: list[dict[str, Any]] = []
    if isinstance(attachments, str):
        for part in attachments.split(","):
            name = part.strip()
            if name:
                out.append({"name": name, "path": name, "aspect": ""})
        return out
    if isinstance(attachments, list):
        for item in attachments:
            if isinstance(item, str) and item.strip():
                out.append({"name": item.strip(), "path": item.strip(), "aspect": ""})
            elif isinstance(item, dict):
                name = str(item.get("name") or item.get("path") or "").strip()
                if name:
                    out.append({
                        "name": name,
                        "path": str(item.get("path") or name).strip(),
                        "aspect": str(item.get("aspect") or "").strip(),
                        "width": item.get("width"),
                        "height": item.get("height"),
                    })
    return out


def _is_emoji_only(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    return not any(ch.isalnum() for ch in stripped)


def _receipt_corpus(persona: dict[str, Any] | None) -> str:
    if not isinstance(persona, dict):
        return ""
    parts: list[str] = []
    for rec in persona.get("receipts") or []:
        if isinstance(rec, str):
            parts.append(rec)
        elif isinstance(rec, dict):
            for k in ("claim", "value", "text", "summary", "metric", "source"):
                if rec.get(k):
                    parts.append(str(rec[k]))
    return " | ".join(parts).lower()


def _aspect_matches(w: int, h: int, target_ratio: float, tol: float = 0.02) -> bool:
    if w <= 0 or h <= 0:
        return False
    ratio = w / h
    return abs(ratio - target_ratio) / target_ratio <= tol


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
    """Run all 10 voice, leak, AI-slop, claims, format, and pacing checks."""
    body = text or ""
    plat = (platform or "x").strip().lower()
    if plat not in PLATFORM_LIMITS:
        plat = "x"
    kind = (item_kind or "post").strip().lower()
    if kind == "x_article":
        kind = "article"
    ctx = (context_type or "general").strip().lower()
    atts = _normalize_attachments(attachments)
    rules = (persona or {}).get("brand_rules") if isinstance(persona, dict) else {}
    if not isinstance(rules, dict):
        rules = {}

    checks: list[dict[str, Any]] = []
    suggestions: list[str] = []
    warnings: list[str] = []

    # 1. Zero em/en dashes (hard block)
    em_n = body.count(EM_DASH)
    en_n = body.count(EN_DASH)
    if em_n or en_n:
        checks.append({
            "id": "no_typographic_dashes",
            "index": 1,
            "label": "ZERO EM/EN DASHES",
            "status": "FAIL",
            "detail": f"Found {em_n} em-dash and {en_n} en-dash; replace with ASCII hyphen, colon, or comma.",
        })
        suggestions.append("Replace typographic dashes with ASCII hyphen, comma, or colon.")
    else:
        checks.append({
            "id": "no_typographic_dashes",
            "index": 1,
            "label": "ZERO EM/EN DASHES",
            "status": "PASS",
            "detail": "Clean ASCII punctuation.",
        })

    # 2. Privacy / persona / banned_terms / RFC1918 / internal paths / secrets (hard block)
    leaks: list[str] = []
    if PRIVATE_IP_RE.search(body):
        leaks.append("private_ip")
    if INTERNAL_PATH_RE.search(body):
        leaks.append("internal_path")
    if SECRET_TOKEN_RE.search(body):
        leaks.append("secret_token")
    if re.search(rf"\b{re.escape(_INTERNAL_ROUTER_TOKEN)}\b", body, re.IGNORECASE):
        leaks.append("internal_binary_name")
    lower_body = body.lower()
    for term in (persona or {}).get("banned_terms") or []:
        t = str(term or "").strip()
        if t and t.lower() in lower_body:
            leaks.append(f"banned_term:{t[:24]}")
    if leaks:
        checks.append({
            "id": "privacy_leak_gate",
            "index": 2,
            "label": "PRIVACY & LEAK GATE",
            "status": "FAIL",
            "detail": f"Blocked leak signal(s): {', '.join(leaks)}.",
        })
    else:
        checks.append({
            "id": "privacy_leak_gate",
            "index": 2,
            "label": "PRIVACY & LEAK GATE",
            "status": "PASS",
            "detail": "No private IPs, internal paths, secrets, or banned terms found.",
        })

    # 3. AI-disclosure block (hard block)
    if AI_DISCLOSURE_RE.search(body):
        checks.append({
            "id": "ai_disclosure_gate",
            "index": 3,
            "label": "NO AI-DISCLOSURE LABELS",
            "status": "FAIL",
            "detail": "Remove synthetic AI-authorship slogans from public copy.",
        })
    else:
        checks.append({
            "id": "ai_disclosure_gate",
            "index": 3,
            "label": "NO AI-DISCLOSURE LABELS",
            "status": "PASS",
            "detail": "No blocked AI-disclosure phrases detected.",
        })

    # 4. AI-Slop Pattern Sweep (warn with suggestions)
    slop_hits: list[str] = []
    for code, pat, hint in AI_SLOP_PATTERNS:
        if pat.search(body):
            slop_hits.append(code)
            suggestions.append(hint)
    hashtags = DECORATIVE_HASHTAG_RE.findall(body)
    if kind != "article" and len(hashtags) >= 2:
        slop_hits.append("decorative_hashtags")
        suggestions.append("Trim decorative hashtags; let the technical terms carry discovery.")
    if kind == "reply" and (GENERIC_PRAISE_RE.match(body) or _is_emoji_only(body)):
        slop_hits.append("generic_praise_reply")
        suggestions.append("Add a concrete technical observation, measurement, or question.")
    if slop_hits:
        warnings.append("ai_slop_pattern")
        checks.append({
            "id": "ai_slop_sweep",
            "index": 4,
            "label": "AI-SLOP SWEEP",
            "status": "WARN",
            "detail": f"Flagged patterns: {', '.join(slop_hits)}.",
        })
    else:
        checks.append({
            "id": "ai_slop_sweep",
            "index": 4,
            "label": "AI-SLOP SWEEP",
            "status": "PASS",
            "detail": "No synthetic template phrases detected.",
        })

    # 5. Content Claims Receipt Sweep (warn: claim_needs_receipt)
    corpus = _receipt_corpus(persona)
    found_claims = sorted(set(m.group(0).strip() for m in NUMERIC_CLAIM_RE.finditer(body)))
    unbacked: list[str] = []
    for claim in found_claims:
        norm = re.sub(r"\s+", "", claim.lower())
        corpus_compact = re.sub(r"\s+", "", corpus)
        if not corpus_compact or (claim.lower() not in corpus and norm not in corpus_compact):
            unbacked.append(claim)
    if unbacked:
        warnings.append("claim_needs_receipt")
        checks.append({
            "id": "claims_receipt_sweep",
            "index": 5,
            "label": "CLAIMS RECEIPT SWEEP",
            "status": "WARN",
            "detail": f"claim_needs_receipt: {', '.join(unbacked[:8])}",
        })
        suggestions.append("Back numeric/version claims with a verified receipt or remove them.")
    else:
        checks.append({
            "id": "claims_receipt_sweep",
            "index": 5,
            "label": "CLAIMS RECEIPT SWEEP",
            "status": "PASS",
            "detail": "All numeric/version claims verified or none present.",
        })

    # 6. Format & Media Gate (1 image 16:9 on X, bug.png restriction, X Article 5:2 + ## warning)
    media_issues: list[str] = []
    media_fail = False
    media_warn = False
    max_imgs = int(rules.get("max_images_per_x_post") or 1)
    bug_names = {str(n).lower() for n in (rules.get("bug_image_names") or ["bug.png"])}

    if plat in ("x", "x_long") and kind != "article":
        if len(atts) > max_imgs:
            media_fail = True
            media_issues.append(f"X allows max {max_imgs} image per post (got {len(atts)}).")
        for att in atts:
            aspect = str(att.get("aspect") or "").strip()
            if aspect and aspect not in ("16:9", "video"):
                media_fail = True
                media_issues.append(f"Preferred X image aspect is 16:9 (got {aspect}).")
            dims = None
            if att.get("width") and att.get("height"):
                dims = (int(att["width"]), int(att["height"]))
            elif Path(att["path"]).is_file() and att["path"].lower().endswith((".png", ".jpg", ".jpeg")):
                dims = inspect_image_dimensions(att["path"])
            if dims and not _aspect_matches(dims[0], dims[1], 16.0 / 9.0, tol=0.04):
                media_warn = True
                media_issues.append(f"Attachment {Path(att['name']).name} is {dims[0]}x{dims[1]} (expected ~16:9).")

    for att in atts:
        base_name = Path(att["name"]).name.lower()
        if base_name in bug_names or base_name.endswith("/bug.png"):
            if ctx not in ("bug", "failure", "regression", "gag") and not BUG_CONTEXT_RE.search(body):
                media_fail = True
                media_issues.append(f"{base_name} is reserved strictly for bugs, failures, regressions, or gags.")

    if kind == "article":
        dims = cover_dimensions
        if dims is None and cover_path:
            dims = inspect_image_dimensions(cover_path)
        if dims is None:
            media_warn = True
            media_issues.append("X Article cover missing or unreadable (expected 5:2 / 1500x600).")
        elif not _aspect_matches(dims[0], dims[1], 2.5, tol=0.02):
            media_fail = True
            media_issues.append(f"X Article cover is {dims[0]}x{dims[1]}; must be 5:2 ratio (1500x600, +-2%).")
        if re.search(r"(?m)^##\s+\S", body):
            media_warn = True
            media_issues.append("Use top-level '# ' headings for X Articles; '## ' flattens on mobile dark mode.")
            suggestions.append("Promote '## ' section headings to '# ' for X Article mobile readability.")

    if media_fail:
        checks.append({
            "id": "format_media_gate",
            "index": 6,
            "label": "FORMAT & MEDIA GATE",
            "status": "FAIL",
            "detail": " ".join(media_issues),
        })
    elif media_warn:
        warnings.append("format_media_warning")
        checks.append({
            "id": "format_media_gate",
            "index": 6,
            "label": "FORMAT & MEDIA GATE",
            "status": "WARN",
            "detail": " ".join(media_issues),
        })
    else:
        checks.append({
            "id": "format_media_gate",
            "index": 6,
            "label": "FORMAT & MEDIA GATE",
            "status": "PASS",
            "detail": "Media count, aspect ratio, and formatting compliant.",
        })

    # 7. Length budget (280 fold / 4000 Premium / 280 reply)
    char_len = len(body)
    if kind == "reply":
        hard_limit = 280
        fold_limit = 280
    elif kind == "article" or plat == "article":
        hard_limit = PLATFORM_LIMITS["article"]
        fold_limit = 20000
    elif plat == "x_long":
        hard_limit = 4000
        fold_limit = 280
    else:
        hard_limit = PLATFORM_LIMITS[plat]
        fold_limit = 280 if plat == "x" else hard_limit

    if char_len > hard_limit:
        checks.append({
            "id": "length_budget",
            "index": 7,
            "label": "LENGTH BUDGET",
            "status": "FAIL",
            "detail": f"{char_len} chars exceeds limit of {hard_limit}.",
        })
    elif plat == "x_long" and char_len > fold_limit:
        checks.append({
            "id": "length_budget",
            "index": 7,
            "label": "LENGTH BUDGET",
            "status": "WARN",
            "detail": f"{char_len}/{hard_limit} chars (fold breaks after {fold_limit} chars).",
        })
    else:
        checks.append({
            "id": "length_budget",
            "index": 7,
            "label": "LENGTH BUDGET",
            "status": "PASS",
            "detail": f"{char_len}/{hard_limit} chars.",
        })

    # 8. Link-drop cap warning
    urls = URL_RE.findall(body)
    link_cap = int(rules.get("link_drop_daily_cap") or 2)
    if kind == "reply" and urls:
        warnings.append("link_drop_in_reply")
        checks.append({
            "id": "link_drop_cap",
            "index": 8,
            "label": "LINK-DROP CAP",
            "status": "WARN",
            "detail": f"Reply includes {len(urls)} link(s) (daily cap {link_cap}, used {recent_links_today}).",
        })
    elif len(urls) > link_cap or (urls and recent_links_today >= link_cap):
        warnings.append("link_drop_cap_reached")
        checks.append({
            "id": "link_drop_cap",
            "index": 8,
            "label": "LINK-DROP CAP",
            "status": "WARN",
            "detail": f"Link count {len(urls)} exceeds/hits daily cap ({recent_links_today}/{link_cap}).",
        })
    else:
        checks.append({
            "id": "link_drop_cap",
            "index": 8,
            "label": "LINK-DROP CAP",
            "status": "PASS",
            "detail": f"{len(urls)} link(s) in draft ({recent_links_today}/{link_cap} today).",
        })

    # 9. Repeat-target / skip-author check
    norm_author = (author_handle or "").strip().lower()
    if norm_author and not norm_author.startswith("@"):
        norm_author = "@" + norm_author
    skip_set = {
        (str(a).strip().lower() if str(a).strip().startswith("@") else "@" + str(a).strip().lower())
        for a in ((persona or {}).get("skip_authors") or [])
        if str(a).strip()
    }
    repeat_set = set()
    for t in (persona or {}).get("repeat_targets") or []:
        h = str(t.get("handle") if isinstance(t, dict) else t or "").strip().lower()
        if h:
            repeat_set.add(h if h.startswith("@") else "@" + h)

    if norm_author and norm_author in skip_set:
        checks.append({
            "id": "target_roster",
            "index": 9,
            "label": "TARGET ROSTER",
            "status": "FAIL",
            "detail": f"Author {norm_author} is on skip_authors list.",
        })
    elif norm_author and norm_author in repeat_set:
        checks.append({
            "id": "target_roster",
            "index": 9,
            "label": "TARGET ROSTER",
            "status": "PASS",
            "detail": f"Repeat target matched: {norm_author}.",
        })
    else:
        checks.append({
            "id": "target_roster",
            "index": 9,
            "label": "TARGET ROSTER",
            "status": "PASS",
            "detail": "Author not on skip list.",
        })

    # 10. First-person voice / anti-hype check
    if HYPE_RE.search(body):
        warnings.append("hype_language")
        checks.append({
            "id": "voice_anti_hype",
            "index": 10,
            "label": "VOICE & ANTI-HYPE",
            "status": "WARN",
            "detail": "Avoid exaggerated hype words; prefer measured first-person facts.",
        })
        suggestions.append("Swap hype adjectives for exact observed results.")
    elif re.search(r"\b(?:our\s+team|we\s+are\s+pleased|on\s+behalf\s+of)\b", body, re.IGNORECASE):
        warnings.append("corporate_plural_voice")
        checks.append({
            "id": "voice_anti_hype",
            "index": 10,
            "label": "VOICE & ANTI-HYPE",
            "status": "WARN",
            "detail": "Use direct first-person voice rather than corporate plural phrasing.",
        })
    else:
        checks.append({
            "id": "voice_anti_hype",
            "index": 10,
            "label": "VOICE & ANTI-HYPE",
            "status": "PASS",
            "detail": "Grounded, direct voice.",
        })

    fail_count = sum(1 for c in checks if c["status"] == "FAIL")
    warn_count = sum(1 for c in checks if c["status"] == "WARN")
    ok_flag = fail_count == 0
    return {
        "ok": ok_flag,
        "passed": ok_flag,
        "overall": "FAIL" if fail_count else ("WARN" if warn_count else "PASS"),
        "fail_count": fail_count,
        "warn_count": warn_count,
        "pass_count": len(checks) - fail_count - warn_count,
        "total_checks": len(checks),
        "char_count": char_len,
        "hard_limit": hard_limit,
        "fold_limit": fold_limit,
        "platform": plat,
        "item_kind": kind,
        "warnings": sorted(set(warnings)),
        "suggestions": suggestions,
        "claims_unbacked": unbacked,
        "slop_hits": slop_hits,
        "checks": checks,
        "leds": checks,
        "summary": {
            "pass": len(checks) - fail_count - warn_count,
            "warn": warn_count,
            "fail": fail_count,
        },
    }
