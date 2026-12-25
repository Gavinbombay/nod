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

_REDACT_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._\-]{8,}|(?:api[_-]?key|token|secret|password|authorization)\s*[:=]\s*[\"']?[A-Za-z0-9._\-/+=]{6,}[\"']?|"
    r"sk-[A-Za-z0-9_\-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|hf_[A-Za-z0-9]{12,}|"
    r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b)"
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
    """Redact secrets, tokens, MACs, non-loopback IPs, and typographic dashes."""
    out = str(text or "").replace("\u2014", " - ").replace("\u2013", "-")
    out = _REDACT_RE.sub("[REDACTED]", out)
    out = scrub_power_text(out, max_len=max(len(out), max_chars))
    if keep_tail and len(out) > max_chars:
        return out[-max_chars:]
    return out[:max_chars]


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
    ) -> None:
        self.db = db
        self.power_hub = power_hub
        self._popen = popen_factory or subprocess.Popen
        self._diffuser_caller = diffuser_caller
        self._diffuser_opener = diffuser_opener or _DIFFUSER_OPENER
        self._lock = threading.Lock()
        self._active: dict[str, dict[str, Any]] = {}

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
                    raw_out = ""
                    raw_err = ""
                    last_flush = [0.0]

                    def _complete_lines_only(text: str) -> str:
                        idx = text.rfind("\n")
                        if idx == -1:
                            return ""
                        return text[: idx + 1]

                    def _flush_live(force: bool = False, final: bool = False) -> None:
                        now_m = time.monotonic()
                        if not force and not final and (now_m - last_flush[0]) < LIVE_FLUSH_INTERVAL_SECS:
                            return
                        with buf_lock:
                            src_out = raw_out if final else _complete_lines_only(raw_out)
                            src_err = raw_err if final else _complete_lines_only(raw_err)
                            snap_out = redact_cli_output(src_out, MAX_LOG_CHARS, keep_tail=True)
                            snap_err = redact_cli_output(src_err, MAX_LOG_CHARS, keep_tail=True)
                            last_flush[0] = now_m
                        self.db.update_cli_agent_run(
                            run_id,
                            {"stdout_excerpt": snap_out, "stderr_excerpt": snap_err},
                        )

                    def _reader(stream: Any, is_err: bool) -> None:
                        nonlocal raw_out, raw_err
                        if stream is None:
                            return
                        try:
                            while True:
                                chunk = stream.readline(MAX_LINE_READ_CHARS)
                                if not chunk:
                                    break
                                with buf_lock:
                                    if is_err:
                                        raw_err = (raw_err + chunk)[-MAX_RAW_TAIL_CHARS:]
                                    else:
                                        raw_out = (raw_out + chunk)[-MAX_RAW_TAIL_CHARS:]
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
                        stdout_clean = redact_cli_output(raw_out, MAX_LOG_CHARS, keep_tail=True)
                        stderr_clean = redact_cli_output(raw_err, MAX_LOG_CHARS, keep_tail=True)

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
