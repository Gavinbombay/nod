"""Bounded CLI Agent Dispatch Engine (Cavalier v1.2).

Security invariants:
- Pure Python 3.12+ stdlib; shell=False EVERYWHERE; fixed argv list; prompt via stdin pipe.
- Strict workspace slug allowlist under CAVALIER_LOCAL_REPOS_ROOT or CAVALIER_CLI_WORKSPACES_JSON,
  verified via realpath + symlink check + O_NOFOLLOW directory open.
- worktree_patch runs ONLY inside an ephemeral `git worktree add --detach` temp dir, captures
  bounded git diff (<= 64 KiB), and ALWAYS removes the temp worktree cleanly on exit/cancel/timeout.
- Max 2 concurrent active runs (429 busy), timeout_secs clamped 10..240, secret/IP/MAC redaction
  on all captured stdout/stderr/diff, clean process-group cancellation via os.killpg.
- If case_id is supplied and exists, appends an evidence trace receipt into that Living Dossier.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from ..core.investigator import wrap_untrusted_content
from .db import CavalierDB, utc_now
from .power_hub import PowerHub, scrub_power_text

MAX_CONCURRENT_RUNS = 2
MIN_TIMEOUT_SECS = 10
MAX_TIMEOUT_SECS = 240
DEFAULT_TIMEOUT_SECS = 90
MAX_LOG_CHARS = 16384
MAX_RAW_TAIL_CHARS = MAX_LOG_CHARS * 2
MAX_LINE_READ_CHARS = 4096
LIVE_FLUSH_INTERVAL_SECS = 0.75
MAX_DIFF_BYTES = 64 * 1024
MAX_UNTRACKED_FILE_BYTES = 256 * 1024

SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
CASE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
CAP_RE = re.compile(r"^[a-z0-9._/-]{1,80}$")
JOB_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,96}$")

_PEM_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.MULTILINE,
)
_PEM_UNTERMINATED_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*$",
    re.MULTILINE,
)
_PEM_BEGIN_LINE_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_PEM_END_LINE_RE = re.compile(r"-----END [A-Z0-9 ]*PRIVATE KEY-----")
_REDACT_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._\-]{8,}|(?:api[_-]?key|token|secret|password|authorization)\s*[:=]\s*[\"']?[A-Za-z0-9._\-/+=]{6,}[\"']?|"
    r"sk-[A-Za-z0-9_\-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|hf_[A-Za-z0-9]{12,}|"
    r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b)"
)
_TRAILING_SECRET_PREFIX_RE = re.compile(
    r"(?i)(?:bearer\s+|(?:api[_-]?key|token|secret|password|authorization)\s*[:=]\s*[\"']?|sk-|gh[pousr]_|hf_)[A-Za-z0-9._\-/+=]*$"
)
_LANE_IDENTITY_RE = re.compile(
    r"(?i)\b(?:codex[-_\s]?luna[-_\s]?audit|codex[-_\s]?astra[-_\s]?architect|"
    r"gpt-6\.2-astra|gpt-6-luna|codex\s+luna|codex\s+astra|"
    r"cursor[-_\s]?ultra[-_\s]?inspect|openai\s+codex|"
    r"luna|astra|anthropic|claude|gemini|grok)\b"
)
_CITATION_FILE_RE = re.compile(
    r"\b(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.(?:py|ts|tsx|js|jsx|rs|go|md|json|toml|yml|yaml|sql|sh|css|html)(?::\d+(?:-\d+)?)?"
)
_CITATION_REF_RE = re.compile(r"\b(?:CASE|RUN|COUNCIL|RCPT|SOC|REQ)-[A-Za-z0-9_-]{2,20}\b|#[1-9]\d{0,6}\b")
_CITATION_CODE_RE = re.compile(r"`([A-Za-z0-9_./:-]{3,64})`")
_CITATION_HTTP_RE = re.compile(r"\b(?:HTTP\s+)?(?:400|401|403|404|409|413|423|429|500|502|503)\b")
_RISK_TERM_RE = re.compile(
    r"(?i)\b(?:halt|rollback|timeout|deadlock|race|atomic|redact|sanitize|escape|symlink|traversal|"
    r"allowlist|overflow|truncat|injection|untrusted|csrf|ssrf|pin|403|423|429|fail[-_\s]?closed)\b"
)
_SLOP_TERM_RE = re.compile(
    r"(?i)\b(?:delve|game[- ]changer|in today's fast[- ]paced|let's dive in|synergy|revolutionary)\b"
)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise urllib.error.HTTPError(req.full_url, code, "redirect_blocked", headers, fp)


_DIFFUSER_OPENER = urllib.request.build_opener(_NoRedirectHandler)


def _is_loopback_http_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(url)
    except Exception:
        return False
    if parsed.scheme.lower() != "http":
        return False
    return (parsed.hostname or "").strip().lower() in ("127.0.0.1", "localhost", "::1")


def redact_cli_output(text: str, max_chars: int = MAX_LOG_CHARS, *, keep_tail: bool = False) -> str:
    """Redact PEM private keys, secrets, tokens, MACs, non-loopback IPs, and dashes BEFORE slicing."""
    out = str(text or "").replace("\u2014", " - ").replace("\u2013", "-")
    out = _PEM_BLOCK_RE.sub("[REDACTED_PRIVATE_KEY]", out)
    out = _PEM_UNTERMINATED_RE.sub("[REDACTED_PRIVATE_KEY]", out)
    out = _REDACT_RE.sub("[REDACTED]", out)
    out = scrub_power_text(out, max_len=max(len(out), max_chars))
    if keep_tail and len(out) > max_chars:
        return out[-max_chars:]
    return out[:max_chars]


class _LineSafeStreamBuffer:
    """Rolling line-buffered CLI output accumulator that redacts BEFORE truncation.

    Guarantees:
    - Live flushes (`final=False`) never emit incomplete trailing lines.
    - Single lines longer than `max_raw_chars` are redacted on their captured prefix,
      marked `raw_truncated=True`, and the remainder of that oversized line is discarded
      until `\\n` so credential prefixes (`token=`, `Bearer `, `sk-`, etc.) can never be
      sliced off while leaving raw secret suffixes intact.
    - Multiline PEM private-key blocks are suppressed from `-----BEGIN ... PRIVATE KEY-----`
      through `-----END ... PRIVATE KEY-----` (or EOF) so key body lines never leak.
    """

    def __init__(self, max_raw_chars: int = MAX_RAW_TAIL_CHARS, max_log_chars: int = MAX_LOG_CHARS) -> None:
        self.max_raw_chars = max(256, int(max_raw_chars))
        self.max_log_chars = max(128, int(max_log_chars))
        self.completed_clean = ""
        self.pending_line = ""
        self.pending_truncated = False
        self.pending_truncated_prefix = ""
        self.raw_truncated = False
        self.in_pem = False

    def _append_completed(self, clean_line: str) -> None:
        self.completed_clean += clean_line
        if len(self.completed_clean) > self.max_raw_chars:
            self.raw_truncated = True
            tail = self.completed_clean[-self.max_raw_chars:]
            first_nl = tail.find("\n")
            if first_nl != -1 and first_nl + 1 < len(tail):
                tail = tail[first_nl + 1:]
            self.completed_clean = tail

    def _redact_complete_line(self, line: str) -> None:
        if self.in_pem:
            m_end = _PEM_END_LINE_RE.search(line)
            if m_end:
                self.in_pem = False
                after = line[m_end.end():].strip()
                if after:
                    self._append_completed(redact_cli_output(after, self.max_raw_chars) + "\n")
            return

        m_beg = _PEM_BEGIN_LINE_RE.search(line)
        if m_beg:
            if _PEM_END_LINE_RE.search(line, m_beg.end()):
                self._append_completed(redact_cli_output(line, self.max_raw_chars) + "\n")
                return
            before = line[:m_beg.start()].strip()
            prefix = (redact_cli_output(before, self.max_raw_chars) + " ") if before else ""
            self._append_completed(f"{prefix}[REDACTED_PRIVATE_KEY]\n")
            self.in_pem = True
            return

        self._append_completed(redact_cli_output(line, self.max_raw_chars) + "\n")

    def _truncate_pending_line(self) -> None:
        if self.pending_truncated:
            return
        self.raw_truncated = True
        self.pending_truncated = True
        if self.in_pem:
            self.pending_truncated_prefix = ""
            self.pending_line = ""
            return
        if _PEM_BEGIN_LINE_RE.search(self.pending_line):
            m_beg = _PEM_BEGIN_LINE_RE.search(self.pending_line)
            before = self.pending_line[:m_beg.start()].strip() if m_beg else ""
            prefix = (redact_cli_output(before, 512) + " ") if before else ""
            self._append_completed(f"{prefix}[REDACTED_PRIVATE_KEY]\n")
            self.pending_truncated_prefix = ""
            self.in_pem = True
            self.pending_line = ""
            return
        redacted = redact_cli_output(self.pending_line, self.max_raw_chars, keep_tail=False)
        redacted = _TRAILING_SECRET_PREFIX_RE.sub("[REDACTED]", redacted)
        self.pending_truncated_prefix = redacted[:min(2048, self.max_log_chars)]
        self.pending_line = ""

    def feed(self, chunk: str) -> None:
        if not chunk:
            return
        pos = 0
        n = len(chunk)
        while pos < n:
            nl = chunk.find("\n", pos)
            if nl == -1:
                seg = chunk[pos:]
                if self.pending_truncated:
                    # Inside an oversized line; check for PEM end if needed, otherwise discard overflow.
                    if self.in_pem and _PEM_END_LINE_RE.search(seg):
                        self.in_pem = False
                else:
                    self.pending_line += seg
                    if len(self.pending_line) > self.max_raw_chars:
                        self._truncate_pending_line()
                break

            seg = chunk[pos:nl]
            pos = nl + 1
            if self.pending_truncated:
                if self.in_pem:
                    if _PEM_END_LINE_RE.search(seg):
                        self.in_pem = False
                elif self.pending_truncated_prefix:
                    self._append_completed(f"{self.pending_truncated_prefix} [LINE_TRUNCATED]\n")
                self.pending_truncated = False
                self.pending_truncated_prefix = ""
                self.pending_line = ""
            else:
                full_line = self.pending_line + seg
                self.pending_line = ""
                if len(full_line) > self.max_raw_chars:
                    self.pending_line = full_line
                    self._truncate_pending_line()
                    if not self.in_pem and self.pending_truncated_prefix:
                        self._append_completed(f"{self.pending_truncated_prefix} [LINE_TRUNCATED]\n")
                    self.pending_truncated = False
                    self.pending_truncated_prefix = ""
                else:
                    self._redact_complete_line(full_line)

    def snapshot(self, *, final: bool = False) -> str:
        text = self.completed_clean
        if final:
            if self.pending_truncated:
                if not self.in_pem and self.pending_truncated_prefix:
                    text = text + f"{self.pending_truncated_prefix} [LINE_TRUNCATED]\n"
            elif self.pending_line and not self.in_pem:
                rem = redact_cli_output(self.pending_line, self.max_raw_chars, keep_tail=False)
                text = text + rem
        return redact_cli_output(text, self.max_log_chars, keep_tail=True)


def _strip_lane_identity(text: str) -> str:
    """Strip self-identifying model or lane names before blinded arbitration."""
    cleaned = redact_cli_output(text, MAX_LOG_CHARS, keep_tail=False)
    return _LANE_IDENTITY_RE.sub("[LANE]", cleaned)


def _extract_evidence_citations(text: str) -> list[str]:
    """Extract verifiable file/line, issue/case, code symbol, and HTTP status citations."""
    found: list[str] = []
    seen: set[str] = set()

    def _add(item: str) -> None:
        val = item.strip()
        if not val or len(val) < 3 or len(val) > 120:
            return
        low = val.lower()
        if low in seen:
            return
        seen.add(low)
        found.append(val)

    for m in _CITATION_FILE_RE.findall(text or ""):
        _add(m)
    for m in _CITATION_REF_RE.findall(text or ""):
        _add(m)
    for m in _CITATION_CODE_RE.findall(text or ""):
        if any(ch in m for ch in ("_", ".", "/", ":", "-")):
            _add(m)
    for m in _CITATION_HTTP_RE.findall(text or ""):
        _add(m.upper())
    return found[:24]


def _score_blinded_proposal(blind_text: str, status: str, citations: list[str]) -> dict[str, int]:
    """Deterministic blinded rubric scoring (0..5 per axis, total 0..20)."""
    text = (blind_text or "").strip()
    if status != "COMPLETED" or not text:
        return {
            "evidence_citations": 0,
            "specificity": 0,
            "risk_awareness": 0,
            "completeness": 0,
            "total": 0,
        }
    has_line_ref = any(":" in c for c in citations)
    cit_score = min(5, len(citations) + (1 if has_line_ref else 0))
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    bullet_lines = sum(1 for ln in lines if ln.startswith(("-", "*", "1.", "2.", "3.")))
    slop_hits = len(_SLOP_TERM_RE.findall(text))
    spec_raw = 1 + min(3, bullet_lines) + (1 if len(text) >= 120 else 0) - slop_hits
    spec_score = max(0, min(5, spec_raw))
    risk_hits = len(set(m.lower() for m in _RISK_TERM_RE.findall(text)))
    risk_score = min(5, risk_hits)
    comp_score = 5 if len(text) >= 80 else max(1, len(text) // 16)
    return {
        "evidence_citations": int(cit_score),
        "specificity": int(spec_score),
        "risk_awareness": int(risk_score),
        "completeness": int(comp_score),
        "total": int(cit_score + spec_score + risk_score + comp_score),
    }


def _build_minority_dissent(winner_prop: dict[str, Any], runner_prop: dict[str, Any]) -> dict[str, Any]:
    """Preserve verifiable minority dissent points and citations from the non-winning proposal."""
    win_cits = {c.lower() for c in (winner_prop.get("citations") or [])}
    run_cits = list(runner_prop.get("citations") or [])
    unique_cits = [c for c in run_cits if c.lower() not in win_cits]
    dissent_cits = unique_cits if unique_cits else run_cits[:6]

    points: list[str] = []
    win_low = str(winner_prop.get("redacted_blind_text") or "").lower()
    for raw_line in str(runner_prop.get("redacted_blind_text") or "").splitlines():
        line = raw_line.strip().lstrip("-* ").strip()
        if len(line) < 18:
            continue
        has_cit = any(c.lower() in line.lower() for c in dissent_cits)
        has_risk = bool(_RISK_TERM_RE.search(line))
        if (has_cit or has_risk) and line.lower() not in win_low:
            points.append(line[:240])
        if len(points) >= 4:
            break
    if not points:
        for raw_line in str(runner_prop.get("redacted_blind_text") or "").splitlines():
            line = raw_line.strip().lstrip("-* ").strip()
            if len(line) >= 18 and line.lower() not in win_low:
                points.append(line[:240])
            if len(points) >= 2:
                break

    present = bool(points or dissent_cits)
    summary = (
        points[0]
        if points
        else (
            f"{runner_prop.get('label', 'Runner-up')} cited {', '.join(dissent_cits[:3])}."
            if dissent_cits
            else "No distinct minority dissent recorded."
        )
    )
    return {
        "present": present,
        "slot": str(runner_prop.get("slot") or ""),
        "label": str(runner_prop.get("label") or ""),
        "summary": summary[:240],
        "points": points[:4],
        "evidence_citations": dissent_cits[:10],
    }


def _compute_council_digest(
    *,
    council_id: str,
    workspace_slug: str,
    case_id: str,
    proposals: list[dict[str, Any]],
    arbiter: dict[str, Any],
    minority_dissent: dict[str, Any],
) -> str:
    """Compute deterministic SHA-256 over canonical sort_keys=True redacted JSON."""
    canonical_doc = {
        "council_id": council_id,
        "workspace_slug": workspace_slug,
        "case_id": case_id,
        "auto_execute": False,
        "proposals": [
            {
                "slot": p.get("slot", ""),
                "label": p.get("label", ""),
                "status": p.get("status", ""),
                "text": p.get("redacted_blind_text", ""),
                "citations": list(p.get("citations") or []),
                "rubric": dict(p.get("rubric") or {}),
            }
            for p in proposals
        ],
        "arbiter": {
            "mode": arbiter.get("mode", ""),
            "winner_slot": arbiter.get("winner_slot", ""),
            "winner_label": arbiter.get("winner_label", ""),
            "score_delta": int(arbiter.get("score_delta") or 0),
            "rationale": arbiter.get("rationale", ""),
            "scores": dict(arbiter.get("scores") or {}),
        },
        "minority_dissent": minority_dissent,
    }
    raw = json.dumps(canonical_doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def parse_unified_diff_stats(diff_text: str) -> list[dict[str, Any]]:
    """Extract safe per-file +add/-del stats and is_new flag from a unified git diff."""
    files: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for line in (diff_text or "").splitlines():
        if line.startswith("diff --git "):
            if cur is not None:
                files.append(cur)
                if len(files) >= 100:
                    cur = None
                    break
            parts = line.split(" b/", 1)
            path = scrub_power_text(parts[1] if len(parts) == 2 else line[11:], max_len=200)
            cur = {"path": path, "additions": 0, "deletions": 0, "is_new": False}
        elif cur is not None:
            if line.startswith("new file mode "):
                cur["is_new"] = True
            elif line.startswith("+") and not line.startswith("+++ "):
                cur["additions"] += 1
            elif line.startswith("-") and not line.startswith("--- "):
                cur["deletions"] += 1
    if cur is not None and len(files) < 100:
        files.append(cur)
    return files


def _collect_safe_untracked_files(wt_dir: Path) -> list[str]:
    """List non-symlink, non-binary, bounded untracked files inside wt_dir (excluding .git)."""
    git_env = _build_subprocess_env("git")
    proc = subprocess.run(
        ["git", "-C", str(wt_dir), "-c", "core.hooksPath=/dev/null", "ls-files", "--others", "--exclude-standard", "-z"],
        env=git_env,
        capture_output=True,
        timeout=10,
        shell=False,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        return []
    wt_root = wt_dir.resolve()
    safe_rels: list[str] = []
    for raw_entry in proc.stdout.split(b"\x00"):
        if not raw_entry:
            continue
        rel = raw_entry.decode("utf-8", errors="ignore").strip()
        if not rel or rel.startswith(".git/") or rel == ".git" or rel.startswith("-") or ".." in rel.split("/"):
            continue
        cand = wt_dir / rel
        try:
            if cand.is_symlink():
                continue
            resolved = cand.resolve(strict=True)
            if not resolved.is_relative_to(wt_root) or not resolved.is_file():
                continue
            st = resolved.stat()
            if st.st_size > MAX_UNTRACKED_FILE_BYTES:
                continue
            with open(resolved, "rb") as fh:
                sample = fh.read(4096)
            if b"\x00" in sample:
                continue
            safe_rels.append(rel)
            if len(safe_rels) >= 100:
                break
        except OSError:
            continue
    return safe_rels


def _allowed_capabilities() -> list[str]:
    raw = os.environ.get("CAVALIER_CLI_ALLOWED_CAPABILITIES", "tool.cpu.sha256/v1").strip()
    caps = [c.strip() for c in raw.split(",") if c.strip() and CAP_RE.match(c.strip())]
    return caps or ["tool.cpu.sha256/v1"]


def _agent_definitions() -> dict[str, dict[str, Any]]:
    codex_bin = os.environ.get("CAVALIER_CLI_CODEX_BIN", "").strip() or "codex"
    cursor_bin = os.environ.get("CAVALIER_CLI_CURSOR_BIN", "").strip() or "cursor-agent"
    return {
        "codex-luna-audit": {
            "id": "codex-luna-audit",
            "name": "Codex Luna Audit",
            "kind": "subprocess",
            "bin": codex_bin,
            "profiles": ["read_only"],
            "default_profile": "read_only",
            "requires_workspace": True,
            "description": "Read-only code and security audit lane (gpt-6-luna, reasoning effort high).",
            "argv_builder": lambda b: [
                b,
                "exec",
                "-m",
                "gpt-6-luna",
                "-c",
                'model_reasoning_effort="high"',
                "-s",
                "read-only",
                "-",
            ],
        },
        "codex-astra-architect": {
            "id": "codex-astra-architect",
            "name": "Codex Astra Architect",
            "kind": "subprocess",
            "bin": codex_bin,
            "profiles": ["read_only"],
            "default_profile": "read_only",
            "requires_workspace": True,
            "description": "Read-only architecture and product synthesis lane (gpt-6.2-astra, reasoning effort high).",
            "argv_builder": lambda b: [
                b,
                "exec",
                "-m",
                "gpt-6.2-astra",
                "-c",
                'model_reasoning_effort="high"',
                "-s",
                "read-only",
                "-",
            ],
        },
        "cursor-ultra-inspect": {
            "id": "cursor-ultra-inspect",
            "name": "Cursor Ultra Inspect",
            "kind": "subprocess",
            "bin": cursor_bin,
            "profiles": ["read_only", "worktree_patch"],
            "default_profile": "read_only",
            "requires_workspace": True,
            "description": "Read-only inspection or isolated ephemeral git worktree patch diff (never mutates live repo).",
            "argv_builder": lambda b: [b, "-p", "--output-format", "text"],
        },
        "diffuser-fleet-probe": {
            "id": "diffuser-fleet-probe",
            "name": "Diffuser Fleet Probe",
            "kind": "diffuser",
            "bin": "",
            "profiles": ["read_only"],
            "default_profile": "read_only",
            "requires_workspace": False,
            "description": "Bounded Diffuser capability probe with optional Wake-on-LAN auto-wake.",
            "allowed_capabilities": _allowed_capabilities(),
        },
    }


def _verify_dir_nofollow(path: Path) -> bool:
    """Confirm path is a real non-symlink directory using O_NOFOLLOW."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_DIRECTORY", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return False
    try:
        st = os.fstat(fd)
        return stat.S_ISDIR(st.st_mode)
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def discover_workspaces() -> dict[str, Path]:
    """Return validated slug -> realpath directory map from env config."""
    found: dict[str, Path] = {}

    raw_json = os.environ.get("CAVALIER_CLI_WORKSPACES_JSON", "").strip()
    if raw_json:
        try:
            parsed = json.loads(raw_json)
        except json.JSONDecodeError:
            parsed = None
        entries: list[tuple[str, str]] = []
        if isinstance(parsed, dict):
            entries = [(str(k), str(v)) for k, v in parsed.items()]
        elif isinstance(parsed, list):
            for item in parsed:
                if isinstance(item, dict) and item.get("slug") and item.get("path"):
                    entries.append((str(item["slug"]), str(item["path"])))
        for raw_slug, raw_path in entries:
            slug = raw_slug.strip()
            if not SLUG_RE.match(slug) or ".." in slug:
                continue
            p_raw = Path(raw_path).expanduser()
            if p_raw.is_symlink() or not _verify_dir_nofollow(p_raw):
                continue
            try:
                found[slug] = p_raw.resolve(strict=True)
            except OSError:
                continue

    root_raw = os.environ.get("CAVALIER_LOCAL_REPOS_ROOT", "").strip()
    if root_raw:
        root_p = Path(root_raw).expanduser()
        if not root_p.is_symlink() and _verify_dir_nofollow(root_p):
            try:
                root_resolved = root_p.resolve(strict=True)
                for child in sorted(root_resolved.iterdir(), key=lambda x: x.name.lower()):
                    slug = child.name
                    if slug.startswith(".") or not SLUG_RE.match(slug) or ".." in slug:
                        continue
                    if child.is_symlink() or not _verify_dir_nofollow(child):
                        continue
                    try:
                        c_res = child.resolve(strict=True)
                    except OSError:
                        continue
                    if c_res == root_resolved or not c_res.is_relative_to(root_resolved):
                        continue
                    found.setdefault(slug, c_res)
            except OSError:
                pass
    return found


def resolve_workspace_slug(slug: str) -> tuple[Path | None, str]:
    """Validate and resolve a workspace slug strictly within configured roots."""
    clean = str(slug or "").strip()
    if not clean:
        return None, "missing_workspace"
    if not SLUG_RE.match(clean) or ".." in clean or "/" in clean or "\\" in clean:
        return None, "invalid_workspace"

    # Explicit root containment check before lookup so symlinked directories are clearly rejected
    root_raw = os.environ.get("CAVALIER_LOCAL_REPOS_ROOT", "").strip()
    if root_raw:
        root_p = Path(root_raw).expanduser()
        if root_p.is_dir() and not root_p.is_symlink():
            cand = root_p / clean
            if cand.is_symlink():
                return None, "invalid_workspace"

    ws_map = discover_workspaces()
    target = ws_map.get(clean)
    if target is None or target.is_symlink() or not _verify_dir_nofollow(target):
        return None, "invalid_workspace"
    return target, ""


_SUBPROCESS_ENV_ALLOWLIST = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "TERM",
    "TZ",
    "TMPDIR",
    "XDG_CONFIG_HOME",
)


def _build_subprocess_env(agent_id: str) -> dict[str, str]:
    """Construct a minimal allowlisted environment for child CLI/git subprocesses."""
    env: dict[str, str] = {}
    for key in _SUBPROCESS_ENV_ALLOWLIST:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    env.setdefault("HOME", str(Path.home()))
    if agent_id.startswith("codex-"):
        codex_home = os.environ.get("CODEX_HOME")
        if codex_home is not None:
            env["CODEX_HOME"] = codex_home
    return env


def _resolve_binary(bin_spec: str) -> str | None:
    if not bin_spec:
        return None
    p = Path(bin_spec).expanduser()
    if "/" in bin_spec:
        return str(p) if p.is_file() and os.access(str(p), os.X_OK) else None
    return shutil.which(bin_spec)


class CliAgentEngine:
    """Bounded async CLI agent runner with worktree isolation and clean process-group cancellation."""

    def __init__(
        self,
        db: CavalierDB,
        *,
        power_hub: PowerHub | None = None,
        popen_factory: Callable[..., Any] | None = None,
        diffuser_caller: Callable[..., dict[str, Any]] | None = None,
        diffuser_opener: Any | None = None,
        arbiter_caller: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self.db = db
        self.power_hub = power_hub
        self._popen = popen_factory or subprocess.Popen
        self._diffuser_caller = diffuser_caller
        self._diffuser_opener = diffuser_opener or _DIFFUSER_OPENER
        self._arbiter_caller = arbiter_caller
        self._lock = threading.Lock()
        self._active: dict[str, dict[str, Any]] = {}
        self._active_councils: dict[str, dict[str, Any]] = {}

    def catalog(self) -> dict[str, Any]:
        defs = _agent_definitions()
        ws = discover_workspaces()
        agents_out: list[dict[str, Any]] = []
        for aid, spec in defs.items():
            available = True
            if spec["kind"] == "subprocess":
                available = _resolve_binary(spec["bin"]) is not None
            agents_out.append({
                "id": aid,
                "name": spec["name"],
                "kind": spec["kind"],
                "profiles": list(spec["profiles"]),
                "default_profile": spec["default_profile"],
                "requires_workspace": bool(spec["requires_workspace"]),
                "available": available,
                "description": spec["description"],
                "allowed_capabilities": list(spec.get("allowed_capabilities") or []),
            })
        with self._lock:
            active_count = len(self._active)
        return {
            "ok": True,
            "agents": agents_out,
            "workspaces": sorted(ws.keys()),
            "max_concurrent": MAX_CONCURRENT_RUNS,
            "active_runs": active_count,
            "timeout_bounds": {"min": MIN_TIMEOUT_SECS, "max": MAX_TIMEOUT_SECS, "default": DEFAULT_TIMEOUT_SECS},
        }

    def _attach_receipt_obj(self, run: dict[str, Any]) -> dict[str, Any]:
        rid = str(run.get("receipt_id") or "").strip()
        if rid:
            run = dict(run)
            run["receipt"] = self.db.get_fleet_receipt(rid)
        return run

    def list_runs(self, limit: int = 40) -> dict[str, Any]:
        runs = [self._attach_receipt_obj(r) for r in self.db.list_cli_agent_runs(limit=limit)]
        return {"ok": True, "runs": runs}

    def get_run(self, run_id: str) -> tuple[int, dict[str, Any]]:
        run = self.db.get_cli_agent_run(run_id)
        if not run:
            return 404, {"ok": False, "error": "run_not_found"}
        return 200, {"ok": True, "run": self._attach_receipt_obj(run)}

    def dispatch(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if not isinstance(payload, dict):
            return 400, {"ok": False, "error": "invalid_payload"}

        defs = _agent_definitions()
        agent_id = str(payload.get("agent_id") or "").strip()
        spec = defs.get(agent_id)
        if spec is None:
            return 400, {"ok": False, "error": "unknown_agent", "allowed_agents": sorted(defs.keys())}

        profile = str(payload.get("profile") or spec["default_profile"]).strip().lower()
        if profile not in spec["profiles"]:
            return 400, {"ok": False, "error": "invalid_profile", "allowed_profiles": list(spec["profiles"])}

        prompt = str(payload.get("prompt") or "").strip()
        if not prompt or len(prompt) > 8000:
            return 400, {"ok": False, "error": "invalid_prompt", "message": "Prompt must be 1..8000 characters."}

        try:
            timeout_secs = int(payload.get("timeout_secs") or DEFAULT_TIMEOUT_SECS)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "invalid_timeout"}
        timeout_secs = max(MIN_TIMEOUT_SECS, min(MAX_TIMEOUT_SECS, timeout_secs))

        workspace_slug = str(payload.get("workspace_slug") or "").strip()
        workspace_path: Path | None = None
        if spec["requires_workspace"]:
            workspace_path, ws_err = resolve_workspace_slug(workspace_slug)
            if ws_err or workspace_path is None:
                return 400, {"ok": False, "error": "invalid_workspace", "message": "Workspace slug is not allowlisted or failed containment check."}
        elif workspace_slug:
            workspace_path, ws_err = resolve_workspace_slug(workspace_slug)
            if ws_err:
                return 400, {"ok": False, "error": "invalid_workspace"}

        case_id = str(payload.get("case_id") or "").strip()
        if case_id and not CASE_ID_RE.match(case_id):
            return 400, {"ok": False, "error": "invalid_case_id"}

        auto_wake = bool(payload.get("auto_wake", False))
        capability = str(payload.get("capability") or _allowed_capabilities()[0]).strip()
        if spec["kind"] == "diffuser" and capability not in _allowed_capabilities():
            return 400, {"ok": False, "error": "disallowed_capability", "allowed_capabilities": _allowed_capabilities()}

        resolved_bin = ""
        if spec["kind"] == "subprocess":
            found_bin = _resolve_binary(spec["bin"])
            if not found_bin:
                return 503, {"ok": False, "error": "agent_binary_unavailable", "agent_id": agent_id}
            resolved_bin = found_bin

        run_id = f"RUN-{secrets.token_hex(4).upper()}"
        with self._lock:
            if len(self._active) >= MAX_CONCURRENT_RUNS:
                return 429, {
                    "ok": False,
                    "error": "busy",
                    "message": f"Maximum {MAX_CONCURRENT_RUNS} concurrent CLI agent runs active.",
                }
            cancel_evt = threading.Event()
            self._active[run_id] = {"proc": None, "cancel": cancel_evt, "worktree": None}

        run_rec = self.db.create_cli_agent_run({
            "id": run_id,
            "agent_id": agent_id,
            "workspace_slug": workspace_slug,
            "profile": profile,
            "prompt": prompt[:2000],
            "case_id": case_id,
            "auto_wake": auto_wake,
            "timeout_secs": timeout_secs,
            "status": "QUEUED",
        })
        self.db.log_audit("CLI_AGENT_DISPATCH", run_id, f"agent={agent_id} profile={profile} ws={workspace_slug or 'none'}")

        t = threading.Thread(
            target=self._execute_run,
            kwargs={
                "run_id": run_id,
                "spec": spec,
                "resolved_bin": resolved_bin,
                "workspace_path": workspace_path,
                "workspace_slug": workspace_slug,
                "profile": profile,
                "prompt": prompt,
                "timeout_secs": timeout_secs,
                "auto_wake": auto_wake,
                "capability": capability,
                "case_id": case_id,
            },
            name=f"cli-agent-{run_id}",
            daemon=True,
        )
        t.start()
        return 202, {"ok": True, "run": run_rec}

    def cancel_run(self, run_id: str) -> tuple[int, dict[str, Any]]:
        run = self.db.get_cli_agent_run(run_id)
        if not run:
            return 404, {"ok": False, "error": "run_not_found"}

        with self._lock:
            entry = self._active.get(run_id)
            proc = entry.get("proc") if entry else None
            cancel_evt = entry.get("cancel") if entry else None
            if cancel_evt is not None:
                cancel_evt.set()

        if proc is not None:
            self._terminate_process_group(proc)

        if run["status"] in ("QUEUED", "RUNNING"):
            updated = self.db.update_cli_agent_run(
                run_id,
                {
                    "status": "CANCELLED",
                    "summary": "Cancelled by operator.",
                    "finished_at": utc_now(),
                },
            )
            self.db.log_audit("CLI_AGENT_CANCEL", run_id, "Operator cancelled CLI run")
            return 200, {"ok": True, "run": updated}
        return 200, {"ok": True, "run": run, "already_terminal": True}

    @staticmethod
    def _terminate_process_group(proc: Any) -> None:
        pid = getattr(proc, "pid", None)
        if not pid:
            try:
                proc.terminate()
            except Exception:
                pass
            return
        try:
            pgid = os.getpgid(pid)
            os.killpg(pgid, signal.SIGTERM)
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass
        try:
            proc.wait(timeout=2.0)
        except Exception:
            try:
                pgid = os.getpgid(pid)
                os.killpg(pgid, signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _read_diffuser_token(self) -> str:
        tf = os.environ.get("CAVALIER_DIFFUSER_TOKEN_FILE", "").strip()
        if tf and Path(tf).is_file():
            try:
                return Path(tf).read_text(encoding="utf-8").strip()
            except OSError:
                return ""
        return ""

    def _default_diffuser_probe(
        self,
        capability: str,
        prompt: str,
        timeout_secs: int,
        *,
        run_id: str = "",
    ) -> dict[str, Any]:
        idem_key = f"cav-cli-{run_id}" if run_id else f"cav-cli-{secrets.token_hex(4).upper()}"
        if self._diffuser_caller is not None:
            raw_res = self._diffuser_caller(capability=capability, prompt=prompt, timeout_secs=timeout_secs)
            ok = bool(isinstance(raw_res, dict) and raw_res.get("ok"))
            http_st = int((raw_res or {}).get("http_status") or (raw_res or {}).get("status") or (200 if ok else 500))
            job_id = str((raw_res or {}).get("job_id") or (raw_res or {}).get("id") or "")[:96]
            out_s = redact_cli_output(json.dumps(raw_res, default=str), 4000)
            rec = self.db.create_fleet_receipt({
                "status": "accepted" if ok else "rejected",
                "http_status": http_st,
                "job_id": job_id,
                "idempotency_key": idem_key,
                "capability": capability,
                "source": "cli_probe",
                "run_id": run_id,
                "reason_scrubbed": "" if ok else redact_cli_output(str((raw_res or {}).get("error") or "diffuser_probe_failed"), 240),
                "output_excerpt": out_s if ok else "",
            })
            return {
                **(raw_res if isinstance(raw_res, dict) else {"ok": False}),
                "http_status": http_st,
                "job_id": job_id,
                "idempotency_key": idem_key,
                "receipt_id": rec["receipt_id"],
                "receipt": rec,
            }

        base = os.environ.get("CAVALIER_DIFFUSER_URL", "http://127.0.0.1:5820").strip().rstrip("/")
        if not _is_loopback_http_url(base):
            rec = self.db.create_fleet_receipt({
                "status": "rejected",
                "http_status": 0,
                "job_id": "",
                "idempotency_key": idem_key,
                "capability": capability,
                "source": "cli_probe",
                "run_id": run_id,
                "reason_scrubbed": "diffuser_non_loopback_rejected",
            })
            return {"ok": False, "error": "diffuser_non_loopback_rejected", "receipt_id": rec["receipt_id"], "receipt": rec}

        tok = self._read_diffuser_token()
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Idempotency-Key": idem_key,
        }
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        body = json.dumps({
            "capability": capability,
            "input": {"text": prompt[:1000]},
            "timeout_secs": min(60, int(timeout_secs or 30)),
        }).encode("utf-8")
        req = urllib.request.Request(f"{base}/v1/fleet/jobs", data=body, headers=headers, method="POST")
        try:
            with self._diffuser_opener.open(req, timeout=min(30.0, float(timeout_secs))) as resp:
                code = int(getattr(resp, "status", 200))
                raw = resp.read(64 * 1024).decode("utf-8", errors="replace")
                parsed: dict[str, Any] = {}
                try:
                    obj = json.loads(raw) if raw.strip() else {}
                    if isinstance(obj, dict):
                        parsed = obj
                except Exception:
                    parsed = {}
                job_id = str(
                    parsed.get("job_id")
                    or parsed.get("id")
                    or ((parsed.get("job") or {}).get("job_id") if isinstance(parsed.get("job"), dict) else "")
                    or ""
                ).strip()[:96]
                scrubbed_out = redact_cli_output(raw, 4000)
                rec = self.db.create_fleet_receipt({
                    "status": "accepted",
                    "http_status": code,
                    "job_id": job_id,
                    "idempotency_key": idem_key,
                    "capability": capability,
                    "source": "cli_probe",
                    "run_id": run_id,
                    "reason_scrubbed": "",
                    "output_excerpt": scrubbed_out,
                })
                return {
                    "ok": True,
                    "status": code,
                    "http_status": code,
                    "job_id": job_id,
                    "idempotency_key": idem_key,
                    "output": scrubbed_out,
                    "receipt_id": rec["receipt_id"],
                    "receipt": rec,
                }
        except urllib.error.HTTPError as exc:
            code = int(getattr(exc, "code", 502) or 502)
            err_detail = ""
            try:
                err_raw = exc.read(16 * 1024).decode("utf-8", errors="replace")
                err_obj = json.loads(err_raw) if err_raw.strip() else {}
                if isinstance(err_obj, dict):
                    inner = err_obj.get("error")
                    if isinstance(inner, dict):
                        err_detail = str(inner.get("message") or inner.get("code") or "")
                    else:
                        err_detail = str(err_obj.get("message") or inner or "")
                elif err_raw.strip():
                    err_detail = err_raw.strip()[:160]
            except Exception:
                err_detail = ""
            reason = redact_cli_output(f"diffuser_http_{code}" + (f": {err_detail}" if err_detail else ""), 240)
            rec = self.db.create_fleet_receipt({
                "status": "rejected",
                "http_status": code,
                "job_id": "",
                "idempotency_key": idem_key,
                "capability": capability,
                "source": "cli_probe",
                "run_id": run_id,
                "reason_scrubbed": reason,
            })
            return {
                "ok": False,
                "http_status": code,
                "idempotency_key": idem_key,
                "error": reason,
                "receipt_id": rec["receipt_id"],
                "receipt": rec,
            }
        except Exception as exc:
            reason = f"diffuser_probe_failed:{type(exc).__name__}"
            rec = self.db.create_fleet_receipt({
                "status": "outcome_unknown",
                "http_status": 0,
                "job_id": "",
                "idempotency_key": idem_key,
                "capability": capability,
                "source": "cli_probe",
                "run_id": run_id,
                "reason_scrubbed": reason,
            })
            return {
                "ok": False,
                "http_status": 0,
                "idempotency_key": idem_key,
                "error": reason,
                "receipt_id": rec["receipt_id"],
                "receipt": rec,
            }

    def list_fleet_receipts(self, limit: int = 40) -> dict[str, Any]:
        return {"ok": True, "receipts": self.db.list_fleet_receipts(limit=limit)}

    def check_fleet_receipt(self, receipt_id: str) -> tuple[int, dict[str, Any]]:
        """Strictly read-only GET status lookup on Diffuser /v1/fleet/jobs/{job_id}; NEVER re-POSTs."""
        rec = self.db.get_fleet_receipt(receipt_id)
        if not rec:
            return 404, {"ok": False, "error": "receipt_not_found"}

        job_id = str(rec.get("job_id") or "").strip()
        if not job_id or not JOB_ID_RE.match(job_id):
            updated = self.db.update_fleet_receipt(receipt_id, {"last_checked_at": utc_now()})
            return 200, {
                "ok": True,
                "checked": False,
                "receipt": updated or rec,
                "message": "No Diffuser job_id recorded on this receipt; read-only check skipped without re-submitting.",
            }

        base = os.environ.get("CAVALIER_DIFFUSER_URL", "http://127.0.0.1:5820").strip().rstrip("/")
        if not _is_loopback_http_url(base):
            return 503, {"ok": False, "error": "diffuser_non_loopback_rejected"}

        tok = self._read_diffuser_token()
        headers = {"Accept": "application/json"}
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        req = urllib.request.Request(f"{base}/v1/fleet/jobs/{urllib.parse.quote(job_id)}", headers=headers, method="GET")
        now_ts = utc_now()
        try:
            with self._diffuser_opener.open(req, timeout=8.0) as resp:
                code = int(getattr(resp, "status", 200))
                raw = resp.read(64 * 1024).decode("utf-8", errors="replace")
                scrubbed = redact_cli_output(raw, 4000)
                updated = self.db.update_fleet_receipt(
                    receipt_id,
                    {
                        "status": "accepted",
                        "http_status": code,
                        "reason_scrubbed": "",
                        "output_excerpt": scrubbed,
                        "last_checked_at": now_ts,
                    },
                )
                return 200, {"ok": True, "checked": True, "receipt": updated}
        except urllib.error.HTTPError as exc:
            code = int(getattr(exc, "code", 502) or 502)
            next_st = "rejected" if 400 <= code < 500 else "outcome_unknown"
            updated = self.db.update_fleet_receipt(
                receipt_id,
                {
                    "status": next_st,
                    "http_status": code,
                    "reason_scrubbed": f"diffuser_check_http_{code}",
                    "last_checked_at": now_ts,
                },
            )
            return 200, {"ok": True, "checked": True, "receipt": updated}
        except Exception as exc:
            updated = self.db.update_fleet_receipt(
                receipt_id,
                {
                    "status": "outcome_unknown",
                    "reason_scrubbed": f"diffuser_check_failed:{type(exc).__name__}",
                    "last_checked_at": now_ts,
                },
            )
            return 200, {"ok": True, "checked": False, "receipt": updated}

    def _attach_dossier_receipt(
        self,
        case_id: str,
        *,
        run_id: str,
        agent_id: str,
        workspace_slug: str,
        status: str,
        elapsed_ms: int,
        summary: str,
    ) -> None:
        if not case_id:
            return
        case = self.db.get_case(case_id)
        if not case:
            return
        trace = list(case.get("tool_trace") or [])
        trace.append({
            "step": len(trace) + 1,
            "tool": f"cli_agent:{agent_id}",
            "target": workspace_slug or agent_id,
            "status": "ok" if status == "COMPLETED" else "degraded",
            "ms": elapsed_ms,
            "summary": redact_cli_output(f"[{run_id}] {summary}", max_chars=240),
        })
        self.db.update_case(case_id, {"tool_trace": trace})
        self.db.log_audit("CLI_AGENT_DOSSIER_RECEIPT", case_id, f"Attached {run_id} ({status})")

    def _cleanup_worktree(self, repo_path: Path | None, wt_dir: Path | None) -> None:
        if wt_dir is None:
            return
        if repo_path is not None:
            git_env = _build_subprocess_env("git")
            try:
                subprocess.run(
                    ["git", "-C", str(repo_path), "worktree", "remove", "--force", str(wt_dir)],
                    env=git_env,
                    capture_output=True,
                    text=True,
                    timeout=15,
                    shell=False,
                    check=False,
                )
            except Exception:
                pass
            try:
                subprocess.run(
                    ["git", "-C", str(repo_path), "worktree", "prune"],
                    env=git_env,
                    capture_output=True,
                    text=True,
                    timeout=10,
                    shell=False,
                    check=False,
                )
            except Exception:
                pass
        shutil.rmtree(wt_dir, ignore_errors=True)

    def _execute_run(
        self,
        *,
        run_id: str,
        spec: dict[str, Any],
        resolved_bin: str,
        workspace_path: Path | None,
        workspace_slug: str,
        profile: str,
        prompt: str,
        timeout_secs: int,
        auto_wake: bool,
        capability: str,
        case_id: str,
    ) -> None:
        t0 = time.monotonic()
        self.db.update_cli_agent_run(run_id, {"status": "RUNNING", "started_at": utc_now()})
        wt_dir: Path | None = None
        final_status = "FAILED"
        exit_code: int | None = None
        stdout_clean = ""
        stderr_clean = ""
        diff_clean = ""
        diff_truncated = False
        diff_sha256 = ""
        diff_files: list[dict[str, Any]] = []
        receipt_id = ""
        summary = ""
        error_msg = ""

        try:
            if spec["kind"] == "diffuser":
                if auto_wake and self.power_hub is not None:
                    self.power_hub.wake_for_job(capability=capability, reason=f"cli_probe:{run_id}")
                res = self._default_diffuser_probe(capability, prompt, timeout_secs, run_id=run_id)
                receipt_id = str(res.get("receipt_id") or "")
                if res.get("ok"):
                    final_status = "COMPLETED"
                    exit_code = 0
                    stdout_clean = redact_cli_output(json.dumps(res, default=str), MAX_LOG_CHARS, keep_tail=True)
                    summary = f"Diffuser capability probe {capability} succeeded."
                else:
                    final_status = "FAILED"
                    exit_code = 1
                    error_msg = redact_cli_output(str(res.get("error") or "diffuser_probe_failed"), 240)
                    summary = error_msg
            else:
                exec_cwd = workspace_path
                if profile == "worktree_patch":
                    assert workspace_path is not None
                    tmp_root = Path(tempfile.mkdtemp(prefix="cav-wt-"))
                    wt_dir = tmp_root / "wt"
                    with self._lock:
                        if run_id in self._active:
                            self._active[run_id]["worktree"] = tmp_root
                    wt_proc = subprocess.run(
                        ["git", "-C", str(workspace_path), "-c", "core.hooksPath=/dev/null", "worktree", "add", "--detach", str(wt_dir), "HEAD"],
                        env=_build_subprocess_env("git"),
                        capture_output=True,
                        text=True,
                        timeout=30,
                        shell=False,
                        check=False,
                    )
                    if wt_proc.returncode != 0:
                        raise RuntimeError("worktree_create_failed")
                    exec_cwd = wt_dir

                argv = spec["argv_builder"](resolved_bin)
                env = _build_subprocess_env(spec["id"])
                proc = self._popen(
                    argv,
                    cwd=str(exec_cwd) if exec_cwd else None,
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    shell=False,
                    start_new_session=True,
                )
                with self._lock:
                    if run_id in self._active:
                        self._active[run_id]["proc"] = proc
                        cancel_now = self._active[run_id]["cancel"].is_set()
                    else:
                        cancel_now = True
                if cancel_now:
                    try:
                        if proc.stdin is not None:
                            proc.stdin.close()
                    except Exception:
                        pass
                    self._terminate_process_group(proc)
                    final_status = "CANCELLED"
                    summary = "Cancelled by operator."
                else:
                    # Feed prompt via stdin and IMMEDIATELY close stdin so CLIs waiting on EOF never hang.
                    if proc.stdin is not None:
                        try:
                            proc.stdin.write(prompt)
                            if not prompt.endswith("\n"):
                                proc.stdin.write("\n")
                            proc.stdin.flush()
                        except Exception:
                            pass
                        finally:
                            try:
                                proc.stdin.close()
                            except Exception:
                                pass

                    buf_lock = threading.Lock()
                    out_buf = _LineSafeStreamBuffer(MAX_RAW_TAIL_CHARS, MAX_LOG_CHARS)
                    err_buf = _LineSafeStreamBuffer(MAX_RAW_TAIL_CHARS, MAX_LOG_CHARS)
                    last_flush = [0.0]

                    def _flush_live(force: bool = False, final: bool = False) -> None:
                        now_m = time.monotonic()
                        if not force and not final and (now_m - last_flush[0]) < LIVE_FLUSH_INTERVAL_SECS:
                            return
                        with buf_lock:
                            snap_out = out_buf.snapshot(final=final)
                            snap_err = err_buf.snapshot(final=final)
                            last_flush[0] = now_m
                        self.db.update_cli_agent_run(
                            run_id,
                            {"stdout_excerpt": snap_out, "stderr_excerpt": snap_err},
                        )

                    def _reader(stream: Any, is_err: bool) -> None:
                        if stream is None:
                            return
                        try:
                            while True:
                                chunk = stream.readline(MAX_LINE_READ_CHARS)
                                if not chunk:
                                    break
                                with buf_lock:
                                    if is_err:
                                        err_buf.feed(chunk)
                                    else:
                                        out_buf.feed(chunk)
                                _flush_live(force=False)
                        except Exception:
                            pass
                        finally:
                            try:
                                stream.close()
                            except Exception:
                                pass

                    t_out = threading.Thread(target=_reader, args=(proc.stdout, False), name=f"cli-out-{run_id}", daemon=True)
                    t_err = threading.Thread(target=_reader, args=(proc.stderr, True), name=f"cli-err-{run_id}", daemon=True)
                    t_out.start()
                    t_err.start()

                    timed_out = False
                    try:
                        proc.wait(timeout=timeout_secs)
                    except subprocess.TimeoutExpired:
                        timed_out = True
                        self._terminate_process_group(proc)

                    t_out.join(timeout=2.0)
                    t_err.join(timeout=2.0)

                    with buf_lock:
                        stdout_clean = out_buf.snapshot(final=True)
                        stderr_clean = err_buf.snapshot(final=True)

                    with self._lock:
                        was_cancelled = bool(self._active.get(run_id, {}).get("cancel") and self._active[run_id]["cancel"].is_set())
                    if timed_out:
                        final_status = "TIMED_OUT"
                        error_msg = f"timeout_after_{timeout_secs}s"
                        summary = f"Timed out after {timeout_secs}s."
                    elif was_cancelled:
                        final_status = "CANCELLED"
                        summary = "Cancelled by operator."
                    else:
                        exit_code = int(proc.returncode) if proc.returncode is not None else 0
                        if exit_code == 0:
                            final_status = "COMPLETED"
                            first_line = (stdout_clean.splitlines()[0] if stdout_clean else "Completed.").strip()[:180]
                            summary = first_line or "Completed."
                        else:
                            final_status = "FAILED"
                            error_msg = f"exit_code_{exit_code}"
                            summary = (stderr_clean.splitlines()[0] if stderr_clean else error_msg)[:180]

                if profile == "worktree_patch" and wt_dir is not None and wt_dir.is_dir():
                    git_env = _build_subprocess_env("git")
                    safe_untracked = _collect_safe_untracked_files(wt_dir)
                    if safe_untracked:
                        subprocess.run(
                            ["git", "-C", str(wt_dir), "-c", "core.hooksPath=/dev/null", "add", "-N", "--", *safe_untracked],
                            env=git_env,
                            capture_output=True,
                            timeout=10,
                            shell=False,
                            check=False,
                        )
                    diff_proc = subprocess.run(
                        ["git", "-C", str(wt_dir), "-c", "core.hooksPath=/dev/null", "diff", "HEAD", "--no-ext-diff", "--no-textconv"],
                        env=git_env,
                        capture_output=True,
                        timeout=15,
                        shell=False,
                        check=False,
                    )
                    raw_diff = diff_proc.stdout or b""
                    if len(raw_diff) > MAX_DIFF_BYTES:
                        diff_truncated = True
                        raw_diff = raw_diff[:MAX_DIFF_BYTES]
                    diff_clean = redact_cli_output(raw_diff.decode("utf-8", errors="replace"), MAX_DIFF_BYTES)
                    if diff_clean:
                        diff_sha256 = hashlib.sha256(diff_clean.encode("utf-8")).hexdigest()
                        diff_files = parse_unified_diff_stats(diff_clean)
        except Exception as exc:
            final_status = "FAILED"
            error_msg = f"run_error:{type(exc).__name__}"
            summary = error_msg
        finally:
            if wt_dir is not None:
                self._cleanup_worktree(workspace_path, wt_dir)
                shutil.rmtree(wt_dir.parent, ignore_errors=True)
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            try:
                self.db.update_cli_agent_run(
                    run_id,
                    {
                        "status": final_status,
                        "exit_code": exit_code,
                        "stdout_excerpt": stdout_clean,
                        "stderr_excerpt": stderr_clean,
                        "diff_text": diff_clean,
                        "diff_truncated": diff_truncated,
                        "diff_sha256": diff_sha256,
                        "diff_files": diff_files,
                        "receipt_id": receipt_id,
                        "summary": summary[:240],
                        "error": error_msg[:240],
                        "elapsed_ms": elapsed_ms,
                        "finished_at": utc_now(),
                    },
                )
                self._attach_dossier_receipt(
                    case_id,
                    run_id=run_id,
                    agent_id=spec["id"],
                    workspace_slug=workspace_slug,
                    status=final_status,
                    elapsed_ms=elapsed_ms,
                    summary=summary or final_status,
                )
            except Exception:
                pass
            with self._lock:
                self._active.pop(run_id, None)

    # ------------------------------------------------------------------
    # R2-B: 2-Wave Blinded Adversarial Council (Luna vs Astra)
    # ------------------------------------------------------------------
    def _hydrate_council(self, council: dict[str, Any]) -> dict[str, Any]:
        out = dict(council)
        luna_id = str(out.get("luna_run_id") or "")
        astra_id = str(out.get("astra_run_id") or "")
        out["wave1_runs"] = {
            "luna": self.db.get_cli_agent_run(luna_id) if luna_id else None,
            "astra": self.db.get_cli_agent_run(astra_id) if astra_id else None,
        }
        return out

    def list_councils(self, limit: int = 25) -> dict[str, Any]:
        items = [self._hydrate_council(c) for c in self.db.list_cli_councils(limit=limit)]
        return {"ok": True, "councils": items}

    def get_council(self, council_id: str) -> tuple[int, dict[str, Any]]:
        item = self.db.get_cli_council(council_id)
        if not item:
            return 404, {"ok": False, "error": "council_not_found"}
        return 200, {"ok": True, "council": self._hydrate_council(item)}

    def dispatch_council(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Atomically reserve 2 CLI slots and launch a 2-wave blinded Luna vs Astra council."""
        if not isinstance(payload, dict):
            return 400, {"ok": False, "error": "invalid_payload"}

        prompt = str(payload.get("prompt") or "").strip()
        if not prompt or len(prompt) > 8000:
            return 400, {"ok": False, "error": "invalid_prompt", "message": "Prompt must be 1..8000 characters."}

        try:
            timeout_secs = int(payload.get("timeout_secs") or DEFAULT_TIMEOUT_SECS)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "invalid_timeout"}
        timeout_secs = max(MIN_TIMEOUT_SECS, min(MAX_TIMEOUT_SECS, timeout_secs))

        workspace_slug = str(payload.get("workspace_slug") or "").strip()
        workspace_path, ws_err = resolve_workspace_slug(workspace_slug)
        if ws_err or workspace_path is None:
            return 400, {
                "ok": False,
                "error": "invalid_workspace",
                "message": "Workspace slug is not allowlisted or failed containment check.",
            }

        case_id = str(payload.get("case_id") or "").strip()
        if case_id and not CASE_ID_RE.match(case_id):
            return 400, {"ok": False, "error": "invalid_case_id"}

        defs = _agent_definitions()
        luna_spec = defs["codex-luna-audit"]
        astra_spec = defs["codex-astra-architect"]
        luna_bin = _resolve_binary(luna_spec["bin"])
        astra_bin = _resolve_binary(astra_spec["bin"])
        if not luna_bin or not astra_bin:
            return 503, {"ok": False, "error": "council_binary_unavailable"}

        council_id = f"COUNCIL-{secrets.token_hex(4).upper()}"
        luna_run_id = f"RUN-{secrets.token_hex(4).upper()}"
        astra_run_id = f"RUN-{secrets.token_hex(4).upper()}"
        cancel_evt = threading.Event()

        # Atomic 2-slot reservation under self._lock: never half-start 1 lane when busy.
        with self._lock:
            if (len(self._active) + 2) > MAX_CONCURRENT_RUNS:
                return 429, {
                    "ok": False,
                    "error": "busy",
                    "message": (
                        f"Blinded council requires 2 free CLI agent slots "
                        f"(active={len(self._active)}/{MAX_CONCURRENT_RUNS})."
                    ),
                }
            self._active[luna_run_id] = {"proc": None, "cancel": cancel_evt, "worktree": None, "council_id": council_id}
            self._active[astra_run_id] = {"proc": None, "cancel": cancel_evt, "worktree": None, "council_id": council_id}
            self._active_councils[council_id] = {
                "cancel": cancel_evt,
                "run_ids": [luna_run_id, astra_run_id],
            }

        self.db.create_cli_agent_run({
            "id": luna_run_id,
            "agent_id": "codex-luna-audit",
            "workspace_slug": workspace_slug,
            "profile": "read_only",
            "prompt": prompt[:2000],
            "case_id": case_id,
            "auto_wake": False,
            "timeout_secs": timeout_secs,
            "status": "QUEUED",
        })
        self.db.create_cli_agent_run({
            "id": astra_run_id,
            "agent_id": "codex-astra-architect",
            "workspace_slug": workspace_slug,
            "profile": "read_only",
            "prompt": prompt[:2000],
            "case_id": case_id,
            "auto_wake": False,
            "timeout_secs": timeout_secs,
            "status": "QUEUED",
        })
        council_rec = self.db.create_cli_council({
            "id": council_id,
            "workspace_slug": workspace_slug,
            "prompt": prompt[:2000],
            "case_id": case_id,
            "timeout_secs": timeout_secs,
            "status": "QUEUED",
            "wave": 1,
            "luna_run_id": luna_run_id,
            "astra_run_id": astra_run_id,
        })
        self.db.log_audit(
            "CLI_COUNCIL_DISPATCH",
            council_id,
            f"ws={workspace_slug} luna={luna_run_id} astra={astra_run_id} auto_execute=False",
        )

        t = threading.Thread(
            target=self._execute_council,
            kwargs={
                "council_id": council_id,
                "luna_run_id": luna_run_id,
                "astra_run_id": astra_run_id,
                "luna_spec": luna_spec,
                "astra_spec": astra_spec,
                "luna_bin": luna_bin,
                "astra_bin": astra_bin,
                "workspace_path": workspace_path,
                "workspace_slug": workspace_slug,
                "prompt": prompt,
                "timeout_secs": timeout_secs,
                "case_id": case_id,
                "cancel_evt": cancel_evt,
            },
            name=f"cli-council-{council_id}",
            daemon=True,
        )
        t.start()
        return 202, {"ok": True, "council": self._hydrate_council(council_rec)}

    def cancel_council(self, council_id: str) -> tuple[int, dict[str, Any]]:
        """Atomically cancel both Wave 1 process groups and the council record."""
        rec = self.db.get_cli_council(council_id)
        if not rec:
            return 404, {"ok": False, "error": "council_not_found"}

        procs: list[Any] = []
        run_ids = [r for r in (rec.get("luna_run_id"), rec.get("astra_run_id")) if r]
        with self._lock:
            c_entry = self._active_councils.get(council_id)
            if c_entry is not None:
                c_entry["cancel"].set()
            for rid in run_ids:
                a_entry = self._active.get(rid)
                if a_entry is not None:
                    a_entry["cancel"].set()
                    if a_entry.get("proc") is not None:
                        procs.append(a_entry["proc"])

        for proc in procs:
            self._terminate_process_group(proc)

        now_ts = utc_now()
        for rid in run_ids:
            r_obj = self.db.get_cli_agent_run(rid)
            if r_obj and r_obj.get("status") in ("QUEUED", "RUNNING"):
                self.db.update_cli_agent_run(
                    rid,
                    {"status": "CANCELLED", "summary": "Cancelled with council.", "finished_at": now_ts},
                )

        if rec["status"] in ("QUEUED", "WAVE1_RUNNING", "WAVE2_ARBITRATING"):
            updated = self.db.update_cli_council(
                council_id,
                {"status": "CANCELLED", "summary": "Cancelled by operator.", "finished_at": now_ts},
            )
            self.db.log_audit("CLI_COUNCIL_CANCEL", council_id, "Operator cancelled blinded council")
            return 200, {"ok": True, "council": self._hydrate_council(updated or rec)}
        return 200, {"ok": True, "council": self._hydrate_council(rec), "already_terminal": True}

    def _run_council_wave1_lane(
        self,
        *,
        run_id: str,
        spec: dict[str, Any],
        resolved_bin: str,
        workspace_path: Path,
        prompt: str,
        timeout_secs: int,
        cancel_evt: threading.Event,
        results_box: dict[str, dict[str, Any]],
        lane_key: str,
    ) -> None:
        t0 = time.monotonic()
        self.db.update_cli_agent_run(run_id, {"status": "RUNNING", "started_at": utc_now()})
        final_status = "FAILED"
        exit_code: int | None = None
        stdout_clean = ""
        stderr_clean = ""
        summary = ""
        error_msg = ""
        try:
            argv = spec["argv_builder"](resolved_bin)
            env = _build_subprocess_env(spec["id"])
            proc = self._popen(
                argv,
                cwd=str(workspace_path),
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                shell=False,
                start_new_session=True,
            )
            with self._lock:
                if run_id in self._active:
                    self._active[run_id]["proc"] = proc
                cancel_now = cancel_evt.is_set()
            if cancel_now:
                try:
                    if proc.stdin is not None:
                        proc.stdin.close()
                except Exception:
                    pass
                self._terminate_process_group(proc)
                final_status = "CANCELLED"
                summary = "Cancelled by operator."
            else:
                if proc.stdin is not None:
                    try:
                        proc.stdin.write(prompt)
                        if not prompt.endswith("\n"):
                            proc.stdin.write("\n")
                        proc.stdin.flush()
                    except Exception:
                        pass
                    finally:
                        try:
                            proc.stdin.close()
                        except Exception:
                            pass

                buf_lock = threading.Lock()
                out_buf = _LineSafeStreamBuffer(MAX_RAW_TAIL_CHARS, MAX_LOG_CHARS)
                err_buf = _LineSafeStreamBuffer(MAX_RAW_TAIL_CHARS, MAX_LOG_CHARS)
                last_flush = [0.0]

                def _flush_live(force: bool = False, final: bool = False) -> None:
                    now_m = time.monotonic()
                    if not force and not final and (now_m - last_flush[0]) < LIVE_FLUSH_INTERVAL_SECS:
                        return
                    with buf_lock:
                        snap_out = out_buf.snapshot(final=final)
                        snap_err = err_buf.snapshot(final=final)
                        last_flush[0] = now_m
                    self.db.update_cli_agent_run(run_id, {"stdout_excerpt": snap_out, "stderr_excerpt": snap_err})

                def _reader(stream: Any, is_err: bool) -> None:
                    if stream is None:
                        return
                    try:
                        while True:
                            chunk = stream.readline(MAX_LINE_READ_CHARS)
                            if not chunk:
                                break
                            with buf_lock:
                                if is_err:
                                    err_buf.feed(chunk)
                                else:
                                    out_buf.feed(chunk)
                            _flush_live(force=False)
                    except Exception:
                        pass
                    finally:
                        try:
                            stream.close()
                        except Exception:
                            pass

                t_out = threading.Thread(target=_reader, args=(proc.stdout, False), name=f"council-out-{run_id}", daemon=True)
                t_err = threading.Thread(target=_reader, args=(proc.stderr, True), name=f"council-err-{run_id}", daemon=True)
                t_out.start()
                t_err.start()

                timed_out = False
                try:
                    proc.wait(timeout=timeout_secs)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    self._terminate_process_group(proc)

                t_out.join(timeout=2.0)
                t_err.join(timeout=2.0)

                with buf_lock:
                    stdout_clean = out_buf.snapshot(final=True)
                    stderr_clean = err_buf.snapshot(final=True)

                if timed_out:
                    final_status = "TIMED_OUT"
                    error_msg = f"timeout_after_{timeout_secs}s"
                    summary = f"Timed out after {timeout_secs}s."
                elif cancel_evt.is_set():
                    final_status = "CANCELLED"
                    summary = "Cancelled by operator."
                else:
                    exit_code = int(proc.returncode) if proc.returncode is not None else 0
                    if exit_code == 0:
                        final_status = "COMPLETED"
                        first_line = (stdout_clean.splitlines()[0] if stdout_clean else "Completed.").strip()[:180]
                        summary = first_line or "Completed."
                    else:
                        final_status = "FAILED"
                        error_msg = f"exit_code_{exit_code}"
                        summary = (stderr_clean.splitlines()[0] if stderr_clean else error_msg)[:180]
        except Exception as exc:
            final_status = "FAILED"
            error_msg = f"run_error:{type(exc).__name__}"
            summary = error_msg
        finally:
            if cancel_evt.is_set() and final_status != "CANCELLED":
                final_status = "CANCELLED"
                summary = "Cancelled by operator."
                error_msg = ""
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            try:
                self.db.update_cli_agent_run(
                    run_id,
                    {
                        "status": final_status,
                        "exit_code": exit_code,
                        "stdout_excerpt": stdout_clean,
                        "stderr_excerpt": stderr_clean,
                        "summary": summary[:240],
                        "error": error_msg[:240],
                        "elapsed_ms": elapsed_ms,
                        "finished_at": utc_now(),
                    },
                )
            except Exception:
                pass
            results_box[lane_key] = {
                "run_id": run_id,
                "agent_id": spec["id"],
                "status": final_status,
                "exit_code": exit_code,
                "stdout": stdout_clean,
                "stderr": stderr_clean,
                "summary": summary[:240],
                "error": error_msg[:240],
                "elapsed_ms": elapsed_ms,
            }

    def _attach_council_dossier_receipt(
        self,
        case_id: str,
        *,
        council_id: str,
        workspace_slug: str,
        status: str,
        elapsed_ms: int,
        winner_label: str,
        digest_sha256: str,
        dissent_count: int,
    ) -> None:
        if not case_id:
            return
        case = self.db.get_case(case_id)
        if not case:
            return
        trace = list(case.get("tool_trace") or [])
        trace.append({
            "step": len(trace) + 1,
            "tool": "cli_council:blinded_arbiter",
            "target": workspace_slug,
            "status": "ok" if status == "COMPLETED" else "degraded",
            "ms": elapsed_ms,
            "council_id": council_id,
            "digest_sha256": digest_sha256,
            "summary": redact_cli_output(
                f"[{council_id}] winner={winner_label} sha256={digest_sha256[:16]} dissent_points={dissent_count}",
                max_chars=240,
            ),
        })
        self.db.update_case(case_id, {"tool_trace": trace})
        self.db.log_audit("CLI_COUNCIL_DOSSIER_RECEIPT", case_id, f"Attached {council_id} ({status})")

    def _execute_council(
        self,
        *,
        council_id: str,
        luna_run_id: str,
        astra_run_id: str,
        luna_spec: dict[str, Any],
        astra_spec: dict[str, Any],
        luna_bin: str,
        astra_bin: str,
        workspace_path: Path,
        workspace_slug: str,
        prompt: str,
        timeout_secs: int,
        case_id: str,
        cancel_evt: threading.Event,
    ) -> None:
        t0 = time.monotonic()
        self.db.update_cli_council(council_id, {"status": "WAVE1_RUNNING", "wave": 1, "started_at": utc_now()})
        wave1_results: dict[str, dict[str, Any]] = {}
        final_status = "FAILED"
        proposals: list[dict[str, Any]] = []
        blind_map: dict[str, str] = {}
        arbiter: dict[str, Any] = {}
        minority_dissent: dict[str, Any] = {}
        digest_sha256 = ""
        summary = ""
        error_msg = ""

        try:
            t_luna = threading.Thread(
                target=self._run_council_wave1_lane,
                kwargs={
                    "run_id": luna_run_id,
                    "spec": luna_spec,
                    "resolved_bin": luna_bin,
                    "workspace_path": workspace_path,
                    "prompt": prompt,
                    "timeout_secs": timeout_secs,
                    "cancel_evt": cancel_evt,
                    "results_box": wave1_results,
                    "lane_key": "luna",
                },
                name=f"council-w1-luna-{council_id}",
                daemon=True,
            )
            t_astra = threading.Thread(
                target=self._run_council_wave1_lane,
                kwargs={
                    "run_id": astra_run_id,
                    "spec": astra_spec,
                    "resolved_bin": astra_bin,
                    "workspace_path": workspace_path,
                    "prompt": prompt,
                    "timeout_secs": timeout_secs,
                    "cancel_evt": cancel_evt,
                    "results_box": wave1_results,
                    "lane_key": "astra",
                },
                name=f"council-w1-astra-{council_id}",
                daemon=True,
            )
            t_luna.start()
            t_astra.start()
            t_luna.join()
            t_astra.join()
        finally:
            # Release BOTH Wave 1 CLI slots cleanly BEFORE Wave 2 arbitration begins!
            with self._lock:
                self._active.pop(luna_run_id, None)
                self._active.pop(astra_run_id, None)

        try:
            if cancel_evt.is_set():
                final_status = "CANCELLED"
                summary = "Cancelled by operator."
                return

            self.db.update_cli_council(council_id, {"status": "WAVE2_ARBITRATING", "wave": 2})

            luna_res = wave1_results.get("luna") or {"agent_id": "codex-luna-audit", "status": "FAILED", "stdout": "", "summary": "Failed."}
            astra_res = wave1_results.get("astra") or {"agent_id": "codex-astra-architect", "status": "FAILED", "stdout": "", "summary": "Failed."}

            # Cryptographically randomize A/B assignment.
            if secrets.choice((0, 1)) == 0:
                slot_items = [("A", luna_res), ("B", astra_res)]
            else:
                slot_items = [("A", astra_res), ("B", luna_res)]

            blind_map = {slot: str(res.get("agent_id") or "") for slot, res in slot_items}

            for slot, res in slot_items:
                blind_text = _strip_lane_identity(str(res.get("stdout") or ""))
                wrapped = wrap_untrusted_content(
                    blind_text,
                    source=f"council:proposal_{slot}",
                    max_chars=MAX_LOG_CHARS,
                )
                citations = _extract_evidence_citations(blind_text)
                rubric = _score_blinded_proposal(blind_text, str(res.get("status") or "FAILED"), citations)
                first_ln = (blind_text.splitlines()[0] if blind_text else str(res.get("summary") or "No output.")).strip()[:180]
                proposals.append({
                    "slot": slot,
                    "label": f"Proposal {slot}",
                    "status": str(res.get("status") or "FAILED"),
                    "summary": first_ln,
                    "redacted_blind_text": blind_text,
                    "wrapped_text": wrapped,
                    "citations": citations,
                    "rubric": rubric,
                })

            if cancel_evt.is_set():
                final_status = "CANCELLED"
                summary = "Cancelled by operator."
                return

            prop_a, prop_b = proposals[0], proposals[1]
            score_a = int(prop_a["rubric"]["total"])
            score_b = int(prop_b["rubric"]["total"])
            arbiter_mode = "deterministic_rubric"
            winner_slot = "A" if score_a > score_b else ("B" if score_b > score_a else "TIE")
            rationale = (
                f"Proposal A scored {score_a}/20 ({len(prop_a['citations'])} citations) vs "
                f"Proposal B {score_b}/20 ({len(prop_b['citations'])} citations)."
            )

            # Optional read-only non-CLI arbiter hook receives ONLY wrapped blinded proposals (never lane names).
            if self._arbiter_caller is not None and not cancel_evt.is_set():
                try:
                    ext = self._arbiter_caller(
                        prompt=redact_cli_output(prompt, 2000),
                        proposal_a_wrapped=prop_a["wrapped_text"],
                        proposal_b_wrapped=prop_b["wrapped_text"],
                        rubric_a=dict(prop_a["rubric"]),
                        rubric_b=dict(prop_b["rubric"]),
                    )
                    if isinstance(ext, dict):
                        cand_w = str(ext.get("winner_slot") or "").strip().upper()
                        if cand_w in ("A", "B", "TIE"):
                            winner_slot = cand_w
                            arbiter_mode = "blinded_arbiter"
                        if ext.get("rationale"):
                            rationale = _strip_lane_identity(str(ext["rationale"]))[:320]
                except Exception:
                    pass

            winner_label = f"Proposal {winner_slot}" if winner_slot in ("A", "B") else "TIE"
            arbiter = {
                "mode": arbiter_mode,
                "winner_slot": winner_slot,
                "winner_label": winner_label,
                "score_delta": abs(score_a - score_b),
                "rationale": rationale,
                "scores": {"A": score_a, "B": score_b},
            }

            if winner_slot == "B":
                minority_dissent = _build_minority_dissent(prop_b, prop_a)
            else:
                minority_dissent = _build_minority_dissent(prop_a, prop_b)

            digest_sha256 = _compute_council_digest(
                council_id=council_id,
                workspace_slug=workspace_slug,
                case_id=case_id,
                proposals=proposals,
                arbiter=arbiter,
                minority_dissent=minority_dissent,
            )

            st_a, st_b = prop_a["status"], prop_b["status"]
            if st_a == "COMPLETED" or st_b == "COMPLETED":
                final_status = "COMPLETED"
                summary = f"Blinded council finished: {winner_label} ({score_a} vs {score_b}), sha256={digest_sha256[:12]}."
            elif st_a == "TIMED_OUT" and st_b == "TIMED_OUT":
                final_status = "TIMED_OUT"
                error_msg = f"timeout_after_{timeout_secs}s"
                summary = f"Both Wave 1 lanes timed out after {timeout_secs}s."
            else:
                final_status = "FAILED"
                error_msg = "wave1_lanes_failed"
                summary = "Both Wave 1 lanes failed before arbitration."
        except Exception as exc:
            final_status = "FAILED"
            error_msg = f"council_error:{type(exc).__name__}"
            summary = error_msg
        finally:
            if cancel_evt.is_set() and final_status != "CANCELLED":
                final_status = "CANCELLED"
                summary = "Cancelled by operator."
                error_msg = ""
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            try:
                self.db.update_cli_council(
                    council_id,
                    {
                        "status": final_status,
                        "wave": 2 if final_status == "COMPLETED" else 1,
                        "blind_map": blind_map,
                        "proposals": proposals,
                        "arbiter": arbiter,
                        "minority_dissent": minority_dissent,
                        "digest_sha256": digest_sha256,
                        "summary": summary[:240],
                        "error": error_msg[:240],
                        "elapsed_ms": elapsed_ms,
                        "finished_at": utc_now(),
                    },
                )
                if case_id and digest_sha256:
                    self._attach_council_dossier_receipt(
                        case_id,
                        council_id=council_id,
                        workspace_slug=workspace_slug,
                        status=final_status,
                        elapsed_ms=elapsed_ms,
                        winner_label=str(arbiter.get("winner_label") or final_status),
                        digest_sha256=digest_sha256,
                        dissent_count=len(minority_dissent.get("points") or []),
                    )
            except Exception:
                pass
            with self._lock:
                self._active.pop(luna_run_id, None)
                self._active.pop(astra_run_id, None)
                self._active_councils.pop(council_id, None)
