"""Read-only Hugging Face Hub client, local export inventory, and O_NOFOLLOW card auditor."""

from __future__ import annotations

import json
import os
import re
import stat
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from ..core.preflight import (
    AI_DISCLOSURE_RE,
    EM_DASH,
    EN_DASH,
    INTERNAL_PATH_RE,
    PRIVATE_IP_RE,
    SECRET_TOKEN_RE,
)

HF_API = "https://huggingface.co/api"
MAX_README_BYTES = 256 * 1024
OWNER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
TARGET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
_INTERNAL_TOKEN = "uai" + "-diffuser"


def read_card_nofollow(path: Path, limit: int = MAX_README_BYTES) -> str:
    """Read a model card strictly as a regular file with O_NOFOLLOW | O_NONBLOCK."""
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    fd = os.open(str(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError("not_regular_file")
        buf = bytearray()
        while len(buf) <= limit:
            chunk = os.read(fd, min(65536, limit - len(buf) + 1))
            if not chunk:
                break
            buf.extend(chunk)
        if len(buf) > limit:
            raise OSError("card_too_large")
        return buf.decode("utf-8", errors="replace")
    finally:
        os.close(fd)


def audit_card_text(text: str, *, banned_terms: list[str] | None = None) -> list[dict[str, str]]:
    """Scan model-card markdown for leaks, dashes, AI-disclosure labels, and metadata."""
    body = text or ""
    findings: list[dict[str, str]] = []
    if EM_DASH in body or EN_DASH in body:
        findings.append({"id": "typographic_dashes", "severity": "FAIL", "detail": "Remove em/en dashes."})
    if PRIVATE_IP_RE.search(body):
        findings.append({"id": "private_ip_leak", "severity": "FAIL", "detail": "Private IP address detected."})
    if INTERNAL_PATH_RE.search(body):
        findings.append({"id": "internal_path_leak", "severity": "FAIL", "detail": "Internal filesystem path detected."})
    if SECRET_TOKEN_RE.search(body):
        findings.append({"id": "secret_leak", "severity": "FAIL", "detail": "Potential token or credential detected."})
    if re.search(rf"\b{re.escape(_INTERNAL_TOKEN)}\b", body, re.IGNORECASE):
        findings.append({"id": "internal_binary_name", "severity": "FAIL", "detail": "Replace internal binary name with Diffuser."})
    if AI_DISCLOSURE_RE.search(body):
        findings.append({"id": "ai_disclosure", "severity": "FAIL", "detail": "Blocked AI-disclosure phrase found."})
    low = body.lower()
    for term in banned_terms or []:
        t = str(term or "").strip()
        if t and t.lower() in low:
            findings.append({"id": "banned_term", "severity": "FAIL", "detail": f"Banned term detected: {t[:24]}"})
    if not body.startswith("---"):
        findings.append({"id": "yaml_frontmatter", "severity": "WARN", "detail": "Missing YAML frontmatter block."})
    return findings


def _read_token(token_file: Path | None) -> str:
    if token_file is None:
        return ""
    try:
        if token_file.is_file():
            return token_file.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def hf_account_overview(
    owner: str,
    *,
    token_file: Path | None = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    clean_owner = (owner or "").strip()
    if not clean_owner or not OWNER_RE.match(clean_owner):
        return {"ok": False, "error": "hf_owner_unconfigured", "models": [], "datasets": []}
    tok = _read_token(token_file)
    headers = {"Accept": "application/json"}
    if tok:
        headers["Authorization"] = f"Bearer {tok}"

    def _get(endpoint: str) -> Any:
        url = f"{HF_API}/{endpoint}?author={urllib.parse.quote(clean_owner)}&limit=50"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace"))

    try:
        models = _get("models")
        datasets = _get("datasets")
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        return {"ok": False, "error": "hf_unavailable", "detail": str(exc)[:180], "models": [], "datasets": []}

    return {
        "ok": True,
        "owner": clean_owner,
        "auth_mode": "token_connected" if tok else "public_readonly",
        "models": [
            {
                "id": str(m.get("id") or ""),
                "downloads": int(m.get("downloads") or 0),
                "likes": int(m.get("likes") or 0),
            }
            for m in (models if isinstance(models, list) else [])
        ],
        "datasets": [
            {
                "id": str(d.get("id") or ""),
                "downloads": int(d.get("downloads") or 0),
                "likes": int(d.get("likes") or 0),
            }
            for d in (datasets if isinstance(datasets, list) else [])
        ],
    }


def hf_local_inventory(export_dir: Path | None = None, cache_dir: Path | None = None) -> dict[str, Any]:
    exports: list[dict[str, Any]] = []
    if export_dir is not None and export_dir.is_dir():
        for entry in sorted(export_dir.iterdir())[:100]:
            if entry.is_dir() and not entry.is_symlink():
                exports.append({
                    "name": entry.name,
                    "has_readme": (entry / "README.md").is_file(),
                })
    cached: list[str] = []
    if cache_dir is not None and cache_dir.is_dir():
        for entry in sorted(cache_dir.iterdir())[:100]:
            if entry.is_dir() and entry.name.startswith("models--"):
                cached.append(entry.name[len("models--"):].replace("--", "/"))
    return {"ok": True, "exports": exports, "cached_models": cached}


def hf_audit_model_card(
    target: str,
    *,
    export_dir: Path | None = None,
    banned_terms: list[str] | None = None,
) -> dict[str, Any]:
    clean = (target or "").strip()
    if not clean or not TARGET_RE.match(clean) or ".." in clean:
        return {"ok": False, "error": "invalid_target"}
    if export_dir is None or not export_dir.is_dir():
        return {"ok": False, "error": "export_dir_unconfigured"}
    root = export_dir.resolve()
    card_path = (root / clean / "README.md")
    try:
        resolved_dir = (root / clean).resolve()
        if not resolved_dir.is_relative_to(root):
            return {"ok": False, "error": "path_outside_export_dir"}
        text = read_card_nofollow(card_path)
    except OSError as exc:
        return {"ok": False, "error": str(exc)[:120]}
    findings = audit_card_text(text, banned_terms=banned_terms)
    fail_count = sum(1 for f in findings if f["severity"] == "FAIL")
    return {
        "ok": fail_count == 0,
        "target": clean,
        "fail_count": fail_count,
        "findings": findings,
    }
