"""Hugging Face Hub & Local Audit tools for the Cavalier X Bridge (v43 REQ-33).

* hf_account_overview: public (or token-authenticated, read-only) listing of the owner's Hub
  models, datasets and spaces. 8s timeout, 60s cache, graceful offline fallback.
* hf_local_inventory: read-only scan of two whitelisted roots (distilled local exports and the
  local Hub cache). Only safe directory names and repo IDs leave this module, never host paths.
* hf_audit_model_card: model-card hygiene audit for one export directory (strict single-segment
  name, traversal rejected).

Nothing here writes, uploads, or pushes to the Hub. Any token is read purely in memory to set an
Authorization header and is never returned, logged, or printed.
"""

from __future__ import annotations

import json
import os
import re
import stat
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from ..core.config import load_persona, persona_hf_owner

HF_API = "https://huggingface.co/api"
HF_WEB = "https://huggingface.co"
HF_TIMEOUT_SECS = 8.0
HF_CACHE_TTL_SECS = 60.0
INVENTORY_TTL_SECS = 60.0
TOKEN_FILES = (Path(os.environ.get("CAVALIER_HF_TOKEN_FILE", "data/config/hf.token")), Path(os.environ.get("CAVALIER_HF_TOKEN_FILE", "data/config/hf.token")))
EXPORT_ROOT = Path(os.environ.get("CAVALIER_HF_EXPORT_ROOT", os.environ.get("CAVALIER_HF_EXPORT_ROOT", "data/exports")))
HUB_CACHE_ROOT = Path(os.environ.get("CAVALIER_HF_CACHE_ROOT", os.environ.get("CAVALIER_HF_CACHE_ROOT", "data/hf-cache")))
MAX_WALK_FILES = 20000
MAX_README_BYTES = 256 * 1024

OWNER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,38}$")


def _hf_owner() -> str:
    env_val = os.environ.get("HF_OWNER", "").strip()
    if env_val:
        if ".." not in env_val and OWNER_RE.match(env_val):
            return env_val
        return ""
    return persona_hf_owner(load_persona())
TARGET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9._/-]")
_SAFE_TAG_RE = re.compile(r"[^A-Za-z0-9._:/+-]")
_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T[0-9:.]+Z?$")

LAN_IP_RE = re.compile(r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b")
SECRET_RE = re.compile(
    r"(?:\bhf_[A-Za-z0-9]{20,}\b|\bsk-[A-Za-z0-9_-]{16,}\b|\bghp_[A-Za-z0-9]{20,}\b|\bgho_[A-Za-z0-9]{20,}\b"
    r"|(?:api[_-]?key|bearer|token|secret|password)\s*[:=]\s*['\"]?[A-Za-z0-9._-]{12,})",
    re.IGNORECASE,
)
PATH_LEAK_RE = re.compile(r"(?:/home/[A-Za-z0-9._-]+|<service-dir>/[A-Za-z0-9._-]+)")
BANNED_PHRASES = ("built " + "with ai", "made " + "with ai", "uai-" + "diffuser", "jar" + "vis")

_hub_lock = threading.Lock()
_hub_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_inv_lock = threading.Lock()
_inv_cache: dict[str, Any] = {"ts": 0.0, "data": None}


def reset_caches() -> None:
    with _hub_lock:
        _hub_cache.clear()
    with _inv_lock:
        _inv_cache.update({"ts": 0.0, "data": None})


# ---------------------------------------------------------------------------
# Token (in-memory only)
# ---------------------------------------------------------------------------
def _read_token() -> str:
    for fp in TOKEN_FILES:
        try:
            if fp.is_file():
                tok = fp.read_text(encoding="utf-8").strip()
                if tok and len(tok) < 400 and "\n" not in tok:
                    return tok
        except OSError:
            continue
    return ""


def auth_mode() -> str:
    return "token_connected" if _read_token() else "public_read_only"


# ---------------------------------------------------------------------------
# Hub overview
# ---------------------------------------------------------------------------
def _hub_get(path: str) -> Any:
    headers = {"Accept": "application/json", "User-Agent": "cavalier-hub/1.0"}
    tok = _read_token()
    if tok:
        headers["Authorization"] = "Bearer " + tok
    req = urllib.request.Request(f"{HF_API}{path}", headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=HF_TIMEOUT_SECS) as resp:
        raw = resp.read(4 * 1024 * 1024).decode("utf-8", "replace")
    return json.loads(raw) if raw else []


def _int(v: Any) -> int:
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


def _clean_hub_item(raw: Any, kind: str) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    rid = _SAFE_ID_RE.sub("", str(raw.get("id") or raw.get("modelId") or ""))[:160]
    if not rid or ".." in rid or rid.count("/") != 1:
        return None
    prefix = {"model": "", "dataset": "datasets/", "space": "spaces/"}[kind]
    last = str(raw.get("lastModified") or raw.get("createdAt") or "")
    tags = [_SAFE_TAG_RE.sub("", str(t))[:48] for t in (raw.get("tags") or []) if isinstance(t, str)]
    return {
        "id": rid,
        "kind": kind,
        "downloads": _int(raw.get("downloads")),
        "likes": _int(raw.get("likes")),
        "lastModified": last if _ISO_RE.match(last) else "",
        "private": bool(raw.get("private")),
        "tags": [t for t in tags if t and not t.startswith(("region:", "deploy:"))][:10],
        "url": f"{HF_WEB}/{prefix}{rid}",
    }


def hf_account_overview(owner: str = "", refresh: bool = False) -> dict[str, Any]:
    owner = (owner or _hf_owner()).strip()
    if not owner:
        return {"ok": False, "error": "hf_owner_not_configured", "owner": "", "auth_mode": auth_mode(), "online": False,
                "models": [], "datasets": [], "spaces": []}
    if ".." in owner or not OWNER_RE.match(owner):
        return {"ok": False, "error": "invalid_owner", "owner": "", "auth_mode": auth_mode(), "online": False,
                "models": [], "datasets": [], "spaces": []}
    now = time.monotonic()
    with _hub_lock:
        hit = _hub_cache.get(owner)
        if hit and not refresh and now - hit[0] < HF_CACHE_TTL_SECS:
            return dict(hit[1], cached=True)

    out: dict[str, Any] = {"ok": True, "owner": owner, "auth_mode": auth_mode(), "online": False, "errors": []}
    q = urllib.parse.quote(owner)
    any_ok = False
    for kind, plural in (("model", "models"), ("dataset", "datasets"), ("space", "spaces")):
        try:
            data = _hub_get(f"/{plural}?author={q}&limit=100")
            rows = data if isinstance(data, list) else []
            items = [c for c in (_clean_hub_item(r, kind) for r in rows) if c]
            items.sort(key=lambda r: r["lastModified"], reverse=True)
            out[plural] = items
            any_ok = True
        except urllib.error.HTTPError as exc:
            out[plural] = []
            out["errors"].append(f"{plural}: HTTP {exc.code}")
        except Exception as exc:  # offline, DNS, timeout, bad JSON
            out[plural] = []
            out["errors"].append(f"{plural}: {type(exc).__name__}")
    out["online"] = any_ok
    out["fetched_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if any_ok:
        with _hub_lock:
            _hub_cache[owner] = (time.monotonic(), out)
    return dict(out, cached=False)


# ---------------------------------------------------------------------------
# Local inventory (read-only)
# ---------------------------------------------------------------------------
def _walk_stats(root: Path) -> tuple[int, int, set[str], set[str]]:
    """(bytes, files, lowercase file names, lowercase suffixes). Never follows symlinks."""
    total = 0
    count = 0
    names: set[str] = set()
    suffixes: set[str] = set()
    try:
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            for fn in filenames:
                if count >= MAX_WALK_FILES:
                    return total, count, names, suffixes
                fp = os.path.join(dirpath, fn)
                try:
                    st = os.lstat(fp)
                except OSError:
                    continue
                if not os.path.islink(fp):
                    total += st.st_size
                count += 1
                low = fn.lower()
                names.add(low)
                suffixes.add(os.path.splitext(low)[1])
    except OSError:
        pass
    return total, count, names, suffixes


def _formats(names: set[str], suffixes: set[str]) -> list[str]:
    fmts = []
    if ".xml" in suffixes and any(n.startswith("openvino") or n.endswith(".xml") for n in names) and ".bin" in suffixes:
        fmts.append("OpenVINO IR")
    if ".onnx" in suffixes:
        fmts.append("ONNX")
    if ".safetensors" in suffixes:
        fmts.append("Safetensors")
    if "pytorch_model.bin" in names or ".pt" in suffixes or ".pth" in suffixes:
        fmts.append("PyTorch")
    if names & {"tokenizer.json", "tokenizer_config.json", "vocab.txt", "sentencepiece.bpe.model", "spm.model"}:
        fmts.append("Tokenizer")
    return fmts


def _mib(n: int) -> float:
    return round(n / (1024 * 1024), 1)


def _scan_exports() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    try:
        if not EXPORT_ROOT.is_dir():
            return out
        entries = sorted(EXPORT_ROOT.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return out
    for d in entries:
        try:
            if d.is_symlink() or not d.is_dir() or not TARGET_RE.match(d.name):
                continue
            size, files, names, suffixes = _walk_stats(d)
            mtime = d.stat().st_mtime
        except OSError:
            continue
        out.append({
            "name": d.name,
            "size_mib": _mib(size),
            "file_count": files,
            "formats": _formats(names, suffixes),
            "has_readme": (d / "README.md").is_file(),
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(mtime)),
        })
    return out


def _repo_id_from_cache_dir(name: str) -> tuple[str, str] | None:
    for prefix, kind in (("models--", "model"), ("datasets--", "dataset"), ("spaces--", "space")):
        if name.startswith(prefix):
            parts = name[len(prefix):].split("--")
            if not parts or not all(parts):
                return None
            rid = "/".join(parts)
            rid = _SAFE_ID_RE.sub("", rid)[:160]
            return (rid, kind) if rid else None
    return None


def _scan_hub_cache() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    try:
        if not HUB_CACHE_ROOT.is_dir():
            return out
        entries = sorted(HUB_CACHE_ROOT.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return out
    for d in entries:
        parsed = _repo_id_from_cache_dir(d.name)
        if not parsed:
            continue
        try:
            if d.is_symlink() or not d.is_dir():
                continue
            size, _files, _n, _s = _walk_stats(d / "blobs")
            snaps = d / "snapshots"
            snap_count = sum(1 for s in snaps.iterdir() if s.is_dir()) if snaps.is_dir() else 0
        except OSError:
            continue
        rid, kind = parsed
        out.append({"repo_id": rid, "kind": kind, "size_mib": _mib(size), "snapshots": snap_count})
    out.sort(key=lambda r: -r["size_mib"])
    return out


def hf_local_inventory(refresh: bool = False) -> dict[str, Any]:
    now = time.monotonic()
    with _inv_lock:
        if not refresh and _inv_cache["data"] is not None and now - float(_inv_cache["ts"]) < INVENTORY_TTL_SECS:
            return dict(_inv_cache["data"], cached=True)
    exports = _scan_exports()
    cache = _scan_hub_cache()
    data = {
        "ok": True,
        "exports": exports,
        "export_root_present": EXPORT_ROOT.is_dir(),
        "export_total_mib": round(sum(e["size_mib"] for e in exports), 1),
        "cache": cache,
        "cache_root_present": HUB_CACHE_ROOT.is_dir(),
        "cache_total_mib": round(sum(c["size_mib"] for c in cache), 1),
    }
    with _inv_lock:
        _inv_cache.update({"ts": time.monotonic(), "data": data})
    return dict(data, cached=False)


# ---------------------------------------------------------------------------
# Model-card audit
# ---------------------------------------------------------------------------
def resolve_export_target(target: Any) -> Path | None:
    """Strict single-segment directory inside EXPORT_ROOT, or None."""
    name = str(target or "").strip()
    if not name or not TARGET_RE.match(name) or ".." in name or "/" in name or "\\" in name:
        return None
    try:
        root = EXPORT_ROOT.resolve()
        cand = (EXPORT_ROOT / name)
        if cand.is_symlink():
            return None
        resolved = cand.resolve()
    except (OSError, RuntimeError):
        return None
    if resolved.parent != root or not resolved.is_dir():
        return None
    return resolved


def _frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    fm: dict[str, str] = {}
    current = ""
    for ln in text[3:end].splitlines():
        if not ln.strip():
            continue
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)$", ln)
        if m:
            current = m.group(1).lower()
            fm[current] = m.group(2).strip()
        elif current and ln.strip().startswith("-"):
            fm[current] = (fm.get(current, "") + " " + ln.strip()).strip()
    return fm


def audit_card_text(text: str) -> list[dict[str, str]]:
    """Hygiene checks on README text. Details never echo matched secrets or paths."""
    checks: list[dict[str, str]] = []
    fm = _frontmatter(text)
    checks.append({"name": "YAML Frontmatter", "status": "PASS" if fm else "FAIL",
                   "detail": "present" if fm else "missing --- metadata block at the top"})
    lic = fm.get("license", "")
    checks.append({"name": "License Field", "status": "PASS" if lic else "FAIL",
                   "detail": f"license: {re.sub(r'[^A-Za-z0-9._-]', '', lic)[:40]}" if lic else "add license: apache-2.0 (or similar)"})
    tags = fm.get("tags", "")
    checks.append({"name": "Tags Field", "status": "PASS" if tags else "WARN",
                   "detail": "tags present" if tags else "add a few tags (reranker, openvino, onnx)"})
    em = text.count("\u2014")
    en = text.count("\u2013")
    checks.append({"name": "Zero Em/En Dashes", "status": "FAIL" if (em or en) else "PASS",
                   "detail": f"{em} em, {en} en dash(es) found" if (em or en) else "clean"})
    low = text.lower()
    banned = [p for p in BANNED_PHRASES if p in low]
    checks.append({"name": "Brand & Naming Guard", "status": "FAIL" if banned else "PASS",
                   "detail": f"{len(banned)} banned phrase(s) found" if banned else "clean"})
    ips = len(LAN_IP_RE.findall(text))
    checks.append({"name": "No LAN IPs", "status": "FAIL" if ips else "PASS",
                   "detail": f"{ips} private address(es) found" if ips else "clean"})
    secrets_found = len(SECRET_RE.findall(text))
    checks.append({"name": "No Secrets", "status": "FAIL" if secrets_found else "PASS",
                   "detail": f"{secrets_found} secret-like pattern(s) found" if secrets_found else "clean"})
    paths = len(PATH_LEAK_RE.findall(text))
    checks.append({"name": "No Host Path Leaks", "status": "FAIL" if paths else "PASS",
                   "detail": f"{paths} host path(s) found" if paths else "clean"})
    return checks


def read_card_nofollow(path: Path, limit: int = MAX_README_BYTES) -> str:
    """v47 audit: open README.md without following a symlink and only if it is a regular file.

    The old is_symlink() check followed by open() was a check-then-use race: a symlink swapped in
    between the two calls could point the audit at any file readable by the bridge user. O_NOFOLLOW
    makes the kernel refuse the swap, O_NONBLOCK stops a planted FIFO from hanging the bridge, and
    fstat on the opened descriptor confirms a regular file.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return ""
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return ""
        raw = os.read(fd, limit)
    except OSError:
        return ""
    finally:
        os.close(fd)
    return raw.decode("utf-8", errors="replace")


def hf_audit_model_card(target: str) -> dict[str, Any]:
    name = str(target or "").strip()
    d = resolve_export_target(name)
    if d is None:
        return {"ok": False, "error": "invalid_target", "target": "", "score": 0, "checks": []}
    checks: list[dict[str, str]] = []
    readme = d / "README.md"
    text = ""
    text = read_card_nofollow(readme)
    checks.append({"name": "README.md Model Card", "status": "PASS" if text else "FAIL",
                   "detail": "present" if text else "missing; add a model card before publishing"})
    if text:
        checks.extend(audit_card_text(text))
    else:
        checks.append({"name": "YAML Frontmatter", "status": "FAIL", "detail": "no model card to check"})
        checks.append({"name": "License Field", "status": "FAIL", "detail": "no model card to check"})

    _size, _files, names, suffixes = _walk_stats(d)
    has_cfg = "config.json" in names
    has_tok = bool(names & {"tokenizer.json", "tokenizer_config.json", "vocab.txt"})
    has_weights = bool(suffixes & {".safetensors", ".onnx", ".pt", ".pth"}) or "pytorch_model.bin" in names \
        or ("openvino_model.bin" in names and "openvino_model.xml" in names)
    checks.append({"name": "config.json", "status": "PASS" if has_cfg else "FAIL", "detail": "present" if has_cfg else "missing"})
    checks.append({"name": "Tokenizer", "status": "PASS" if has_tok else "FAIL", "detail": "present" if has_tok else "missing tokenizer.json"})
    checks.append({"name": "Weights", "status": "PASS" if has_weights else "FAIL",
                   "detail": ", ".join(f for f in _formats(names, suffixes) if f != "Tokenizer") or "no weight files found"})

    passes = sum(1 for c in checks if c["status"] == "PASS")
    warns = sum(1 for c in checks if c["status"] == "WARN")
    fails = sum(1 for c in checks if c["status"] == "FAIL")
    score = int(round(100 * (passes + 0.5 * warns) / max(1, len(checks))))
    return {
        "ok": fails == 0,
        "target": d.name,
        "score": score,
        "summary": {"pass": passes, "warn": warns, "fail": fails},
        "checks": checks,
    }
