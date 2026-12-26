"""Read-only CLI Mission Pre-Flight Checker (zero DB writes, zero git index writes, zero path leaks).

Security & privacy invariants:
- Strictly read-only: queries SQLite with SELECT only; zero writes across all SQLite tables
  (including audit_log).
- Workspace slugs resolve strictly via cli_agents.resolve_workspace_slug() allowlist after
  realpath + O_NOFOLLOW symlink checks; rejects "..", slashes, unknown slugs, and raw paths.
- Never echoes absolute filesystem paths, MACs, LAN IPs, or secrets in JSON responses or errors.
- Git inspection uses ONE single subprocess call:
  `git --no-optional-locks -c core.hooksPath=/dev/null status --porcelain=v1 -b -uall`
  with shell=False, allowlisted env + GIT_OPTIONAL_LOCKS=0, and timeout=2.0s so .git/index
  and .git/index.lock are NEVER mutated and repository hooks NEVER execute.
- Strictly decouples cached GPU telemetry (fleet_vitals._slow) from live host CPU temperature
  (fleet_vitals._cpu_temp_c()): when GPU cache is empty (at == 0.0) or age > 45s, GPU thermal
  reports gpu_cache_stale=True and gpu_thermal_status="unknown" while host_cpu_temp_c is
  evaluated independently (>=92C blocked, >=80C warn).
"""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from . import fleet_vitals
from .cli_agents import (
    MAX_CONCURRENT_RUNS,
    CliAgentEngine,
    _agent_definitions,
    _build_subprocess_env,
    _resolve_binary,
    discover_workspaces,
    resolve_workspace_slug,
)
from .db import CavalierDB
from .power_hub import THERMAL_HOT_C, THERMAL_WARN_C, scrub_power_text

STALE_SAMPLE_SECS = 45.0
GIT_PREFLIGHT_TIMEOUT_SECS = 2.0

_LANE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_BRANCH_SAFE_RE = re.compile(r"[^A-Za-z0-9._/-]")
_PATH_SCRUB_RE = re.compile(r"/(?:home|srv|etc|var|root|tmp|usr|opt)/[^\s\"',;)]*")

_LANE_ALIASES: dict[str, str] = {
    "codex": "codex-luna-audit",
    "luna": "codex-luna-audit",
    "astra": "codex-astra-architect",
    "cursor": "cursor-ultra-inspect",
    "diffuser": "diffuser-fleet-probe",
}


def _scrub_preflight_text(raw: Any, max_len: int = 120) -> str:
    text = scrub_power_text(raw, max_len=max_len * 2)
    text = _PATH_SCRUB_RE.sub("[PATH_REDACTED]", text)
    return text.replace("\r", " ").replace("\n", " ").strip()[:max_len]


def _opt_temp_c(raw: Any) -> float | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        f = float(raw)
        if 0.0 < f < 130.0:
            return round(f, 1)
    return None


def _opt_age_s(raw: Any) -> float | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        f = float(raw)
        if f >= 0.0:
            return round(f, 1)
    return None


def _default_cached_thermal() -> dict[str, Any]:
    """Read cached GPU telemetry strictly decoupled from live host CPU temperature."""
    with fleet_vitals._lock:
        slow_at = float(fleet_vitals._slow.get("at") or 0.0)
        gpus = fleet_vitals._slow.get("gpus")

    gpu_age_s: float | None = round(max(0.0, time.monotonic() - slow_at), 1) if slow_at > 0.0 else None
    gpu_temps: list[float] = []
    if slow_at > 0.0 and isinstance(gpus, list):
        for g in gpus:
            if not isinstance(g, dict):
                continue
            t = _opt_temp_c(g.get("temp_c"))
            if t is not None:
                gpu_temps.append(t)

    host_cpu_temp_c = _opt_temp_c(fleet_vitals._cpu_temp_c())
    return {
        "gpu_max_temp_c": max(gpu_temps) if gpu_temps else None,
        "gpu_age_s": gpu_age_s,
        "host_cpu_temp_c": host_cpu_temp_c,
        "source": "cached_fleet_vitals",
    }


def _parse_porcelain_branch(header_line: str) -> str:
    """Parse branch name from a `git status --porcelain=v1 -b` header line (`## ...`)."""
    body = header_line[2:].strip()
    if not body:
        return "HEAD"
    if body.startswith("HEAD "):
        return "HEAD"
    for prefix in ("No commits yet on ", "Initial commit on "):
        if body.startswith(prefix):
            body = body[len(prefix):].strip()
            break
    if "..." in body:
        body = body.split("...", 1)[0].strip()
    elif " " in body:
        body = body.split(" ", 1)[0].strip()
    cleaned = _BRANCH_SAFE_RE.sub("", body)[:64]
    return cleaned or "HEAD"


def _inspect_git_readonly(ws_dir: Path) -> dict[str, Any]:
    """Run ONE strictly read-only git status call without writing .git/index or running hooks."""
    git_env = _build_subprocess_env("git")
    git_env["GIT_OPTIONAL_LOCKS"] = "0"
    cmd = [
        "git",
        "--no-optional-locks",
        "-C",
        str(ws_dir),
        "-c",
        "core.hooksPath=/dev/null",
        "status",
        "--porcelain=v1",
        "-b",
        "-uall",
    ]
    try:
        proc = subprocess.run(
            cmd,
            env=git_env,
            capture_output=True,
            text=True,
            timeout=GIT_PREFLIGHT_TIMEOUT_SECS,
            shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "is_git_repo": False,
            "branch": None,
            "clean": None,
            "dirty_count": 0,
            "staged_count": 0,
            "unstaged_count": 0,
            "untracked_count": 0,
            "git_error": "git_timeout",
        }
    except OSError:
        return {
            "is_git_repo": False,
            "branch": None,
            "clean": None,
            "dirty_count": 0,
            "staged_count": 0,
            "unstaged_count": 0,
            "untracked_count": 0,
            "git_error": "git_unavailable",
        }

    if proc.returncode != 0:
        err_low = (proc.stderr or "").lower()
        err_code = "not_a_git_repo" if "not a git repository" in err_low else "git_status_failed"
        return {
            "is_git_repo": False,
            "branch": None,
            "clean": None,
            "dirty_count": 0,
            "staged_count": 0,
            "unstaged_count": 0,
            "untracked_count": 0,
            "git_error": err_code,
        }

    branch = "HEAD"
    staged = 0
    unstaged = 0
    untracked = 0
    dirty_count = 0
    for ln in (proc.stdout or "").splitlines():
        if len(ln) < 2:
            continue
        if ln.startswith("##"):
            branch = _parse_porcelain_branch(ln)
            continue
        dirty_count += 1
        xy = ln[:2]
        if xy == "??":
            untracked += 1
        else:
            if xy[0] != " ":
                staged += 1
            if xy[1] != " ":
                unstaged += 1

    return {
        "is_git_repo": True,
        "branch": branch,
        "clean": dirty_count == 0,
        "dirty_count": dirty_count,
        "staged_count": staged,
        "unstaged_count": unstaged,
        "untracked_count": untracked,
        "git_error": None,
    }


def _evaluate_thermal(sample: dict[str, Any]) -> dict[str, Any]:
    gpu_temp_raw = _opt_temp_c(sample.get("gpu_max_temp_c"))
    gpu_age_s = _opt_age_s(sample.get("gpu_age_s"))
    host_cpu_temp_c = _opt_temp_c(sample.get("host_cpu_temp_c"))

    gpu_cache_stale = bool(gpu_age_s is None or gpu_age_s > STALE_SAMPLE_SECS)
    if gpu_cache_stale:
        gpu_temp_fresh: float | None = None
        gpu_thermal_status = "unknown"
    elif gpu_temp_raw is None:
        gpu_temp_fresh = None
        gpu_thermal_status = "unknown"
    elif gpu_temp_raw >= THERMAL_HOT_C:
        gpu_temp_fresh = gpu_temp_raw
        gpu_thermal_status = "blocked"
    elif gpu_temp_raw >= THERMAL_WARN_C:
        gpu_temp_fresh = gpu_temp_raw
        gpu_thermal_status = "warn"
    else:
        gpu_temp_fresh = gpu_temp_raw
        gpu_thermal_status = "ok"

    if host_cpu_temp_c is None:
        host_thermal_status = "unavailable"
    elif host_cpu_temp_c >= THERMAL_HOT_C:
        host_thermal_status = "blocked"
    elif host_cpu_temp_c >= THERMAL_WARN_C:
        host_thermal_status = "warn"
    else:
        host_thermal_status = "ok"

    fresh_temps = [t for t in (gpu_temp_fresh, host_cpu_temp_c) if t is not None]
    max_temp_c = max(fresh_temps) if fresh_temps else None

    if gpu_thermal_status == "blocked" or host_thermal_status == "blocked":
        overall_status = "blocked"
        reason = "thermal_hot_blocked"
    elif gpu_thermal_status == "warn" or host_thermal_status == "warn":
        overall_status = "warn"
        reason = "thermal_warn_caution"
    elif gpu_cache_stale:
        overall_status = "warn"
        reason = "gpu_thermal_cache_stale"
    elif gpu_thermal_status == "unknown" and host_thermal_status == "unavailable":
        overall_status = "warn"
        reason = "thermal_sensor_unavailable"
    else:
        overall_status = "ok"
        reason = "ok"

    return {
        "status": overall_status,
        "reason": reason,
        "gpu_cache_stale": gpu_cache_stale,
        "gpu_thermal_status": gpu_thermal_status,
        "gpu_max_temp_c": gpu_temp_fresh,
        "gpu_age_s": gpu_age_s,
        "host_cpu_temp_c": host_cpu_temp_c,
        "host_thermal_status": host_thermal_status,
        "max_temp_c": max_temp_c,
        "warn_c": THERMAL_WARN_C,
        "hot_c": THERMAL_HOT_C,
        "stale_threshold_s": STALE_SAMPLE_SECS,
    }


class MissionPreflightChecker:
    """Strictly read-only preflight gate for CLI mission launches."""

    def __init__(
        self,
        db: CavalierDB,
        cli_agents: CliAgentEngine,
        *,
        thermal_provider: Callable[[], dict[str, Any]] | None = None,
        binary_resolver: Callable[[str], str | None] | None = None,
        active_runs_provider: Callable[[], int] | None = None,
    ) -> None:
        self.db = db
        self.cli_agents = cli_agents
        self._thermal_provider = thermal_provider or _default_cached_thermal
        self._binary_resolver = binary_resolver or _resolve_binary
        self._active_runs_provider = active_runs_provider

    def _current_active_runs(self) -> int:
        if self._active_runs_provider is not None:
            return max(0, int(self._active_runs_provider()))
        with self.cli_agents._lock:
            return len(self.cli_agents._active)

    def check(
        self,
        *,
        workspace: str | None = None,
        lane: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        t0 = time.monotonic()
        defs = _agent_definitions()

        selected_lane_id: str | None = None
        if lane is not None and str(lane).strip():
            raw_lane = str(lane).strip().lower()
            if not _LANE_ID_RE.match(raw_lane):
                return 400, {"ok": False, "error": "invalid_lane"}
            resolved_lane = _LANE_ALIASES.get(raw_lane, raw_lane)
            if resolved_lane not in defs:
                return 400, {"ok": False, "error": "unknown_lane"}
            selected_lane_id = resolved_lane

        ws_slug: str | None = None
        ws_dir: Path | None = None
        if workspace is not None and str(workspace).strip():
            raw_ws = str(workspace).strip()
            resolved_dir, ws_err = resolve_workspace_slug(raw_ws)
            if resolved_dir is None:
                err_code = "unknown_workspace" if ws_err == "unknown_workspace" else "invalid_workspace"
                return 400, {"ok": False, "error": err_code}
            ws_slug = raw_ws
            ws_dir = resolved_dir

        lanes_summary: list[dict[str, Any]] = []
        for aid, spec in defs.items():
            if spec["kind"] == "subprocess":
                is_exec = self._binary_resolver(spec["bin"]) is not None
                bin_name = Path(str(spec["bin"])).name
            else:
                is_exec = True
                bin_name = "loopback_http"
            lanes_summary.append({
                "id": aid,
                "name": str(spec["name"]),
                "kind": str(spec["kind"]),
                "requires_workspace": bool(spec["requires_workspace"]),
                "binary_name": bin_name,
                "binary_executable": is_exec,
            })

        if selected_lane_id is not None:
            lane_row = next(r for r in lanes_summary if r["id"] == selected_lane_id)
            lane_check: dict[str, Any] = {
                "selected": selected_lane_id,
                "name": lane_row["name"],
                "kind": lane_row["kind"],
                "requires_workspace": lane_row["requires_workspace"],
                "binary_name": lane_row["binary_name"],
                "binary_executable": lane_row["binary_executable"],
                "status": "ok" if lane_row["binary_executable"] else "blocked",
                "reason": "ok" if lane_row["binary_executable"] else "lane_binary_missing",
            }
        else:
            any_ready = any(r["binary_executable"] for r in lanes_summary)
            lane_check = {
                "selected": None,
                "status": "ok" if any_ready else "blocked",
                "reason": "ok" if any_ready else "no_lane_binaries_available",
                "executable_count": sum(1 for r in lanes_summary if r["binary_executable"]),
                "total_count": len(lanes_summary),
            }

        available_slugs = sorted(discover_workspaces().keys())
        if ws_dir is not None and ws_slug is not None:
            git_info = _inspect_git_readonly(ws_dir)
            if git_info["git_error"]:
                ws_status = "warn"
                ws_reason = str(git_info["git_error"])
            elif git_info["clean"]:
                ws_status = "ok"
                ws_reason = "clean"
            else:
                ws_status = "warn"
                ws_reason = "dirty_worktree"
            workspace_check: dict[str, Any] = {
                "slug": ws_slug,
                "valid": True,
                "status": ws_status,
                "reason": ws_reason,
                **git_info,
            }
        else:
            needs_ws = bool(selected_lane_id is not None and defs[selected_lane_id]["requires_workspace"])
            workspace_check = {
                "slug": None,
                "valid": None,
                "status": "warn" if needs_ws else "ok",
                "reason": "workspace_not_selected" if needs_ws else "optional",
                "is_git_repo": None,
                "branch": None,
                "clean": None,
                "dirty_count": 0,
                "staged_count": 0,
                "unstaged_count": 0,
                "untracked_count": 0,
                "git_error": None,
            }

        active_runs = self._current_active_runs()
        slots_available = max(0, MAX_CONCURRENT_RUNS - active_runs)
        concurrency_check = {
            "active_runs": active_runs,
            "max_concurrent": MAX_CONCURRENT_RUNS,
            "slots_available": slots_available,
            "status": "ok" if active_runs < MAX_CONCURRENT_RUNS else "blocked",
            "reason": "ok" if active_runs < MAX_CONCURRENT_RUNS else "concurrency_limit_reached",
        }

        halted, halt_reason, _ = self.db.is_halted()
        halt_check = {
            "halted": bool(halted),
            "status": "blocked" if halted else "ok",
            "reason": _scrub_preflight_text(halt_reason, 120) if halted else "ok",
        }

        try:
            thermal_raw = self._thermal_provider()
        except Exception:
            thermal_raw = {"gpu_max_temp_c": None, "gpu_age_s": None, "host_cpu_temp_c": None}
        thermal_check = _evaluate_thermal(thermal_raw if isinstance(thermal_raw, dict) else {})

        blocking_reasons: list[str] = []
        warnings: list[str] = []
        for check_name, chk in (
            ("halt", halt_check),
            ("concurrency", concurrency_check),
            ("lane", lane_check),
            ("thermal", thermal_check),
            ("workspace", workspace_check),
        ):
            st = chk["status"]
            if st == "blocked":
                blocking_reasons.append(f"{check_name}:{chk['reason']}")
            elif st == "warn":
                warnings.append(f"{check_name}:{chk['reason']}")

        if blocking_reasons:
            readiness = "blocked"
        elif warnings:
            readiness = "warn"
        else:
            readiness = "ready"

        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
        return 200, {
            "ok": True,
            "read_only": True,
            "zero_writes": True,
            "readiness": readiness,
            "can_launch": readiness != "blocked",
            "blocking_reasons": blocking_reasons,
            "warnings": warnings,
            "checks": {
                "halt": halt_check,
                "concurrency": concurrency_check,
                "lane": lane_check,
                "thermal": thermal_check,
                "workspace": workspace_check,
            },
            "lanes": lanes_summary,
            "available_workspaces": available_slugs,
            "elapsed_ms": elapsed_ms,
        }
