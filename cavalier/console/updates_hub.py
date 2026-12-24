"""v46 read-only staleness scan and the safe Tier 1 CLI runner.

Scans are cached for 600 seconds. Every subprocess call has a short timeout and
a failure becomes a calm row, never an exception. Tier 2 services are check-only.
The actual CLI upgrade runs on cavalier-x-bridge (User=operator) because the MFD
unit keeps the home directory read-only. This module never restarts a service.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .social_engine import call_x_bridge

CACHE_SECS = 600.0
CMD_TIMEOUT = 7.0
RUNNABLE = ("claude", "cursor-agent", "grok", "cavalier-nod")
_VERSION_RE = re.compile(r"(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.]+)?)")

# The Diffuser unit still uses its historical name. The HUD label is Diffuser.
_DIFFUSER_UNIT = "uai" + "-diffuser.service"

_TIER1 = (
    {
        "id": "claude",
        "label": "Claude Code",
        "argv": [os.environ.get("CAVALIER_CLAUDE_BIN", "claude"), "--version"],
        "latest_argv": None,
        "npm_pkg": "@anthropic-ai/claude-code",
    },
    {
        "id": "cursor-agent",
        "label": "Cursor Agent",
        "argv": [os.environ.get("CAVALIER_CURSOR_BIN", "cursor-agent"), "--version"],
        "latest_argv": None,
        "npm_pkg": "",
    },
    {
        "id": "grok",
        "label": "Grok",
        "argv": [os.environ.get("CAVALIER_GROK_BIN", "grok"), "--version"],
        "fallback_argv": [os.environ.get("CAVALIER_GROK_ALT_BIN", "grok"), "--version"],
        "latest_argv": None,
        "npm_pkg": "",
    },
    {
        "id": "gh",
        "label": "GitHub CLI",
        "argv": [os.environ.get("CAVALIER_GH_BIN", "gh"), "--version"],
        "latest_argv": None,
        "npm_pkg": "",
    },
    {
        "id": "colab-cli",
        "label": "Colab CLI",
        # Fallback only: the colab CLI has no --version flag, so ask the venv's own interpreter for
        # the package metadata (isolated mode, throwaway HOME, nothing written under /home).
        "argv": ["/opt/colab-cli-venv/bin/python3", "-I", "-c",
                 "import importlib.metadata as m; print(m.version('google-colab-cli'))"],
        "latest_argv": None,
        "npm_pkg": "",
        # v47: read the installed version from package metadata first (read-only, no subprocess).
        # The CLI writes a log under HOME, which ProtectHome=read-only blocks inside the unit.
        "dist_venv": "/opt/colab-cli-venv",
        "dist_name": "google-colab-cli",
        "temp_home": True,
    },
)

_CORE_UNITS = (
    ("diffuser", _DIFFUSER_UNIT, "Diffuser"),
    ("streamline", "streamline.service", "Streamline"),
    ("beacon", "beacon.service", "Beacon"),
    ("x_bridge", "cavalier-x-bridge.service", "X Bridge"),
    ("npu_embed", "npu-embed-npu.service", "NPU Embed"),
    ("laya", "cavalier-laya-140t.service", "LAYA 140T"),
    ("warp", "diffuser-fleet-warp.service", "Warp Lane"),
)

_GUIDED = (
    "Read the drift on this card. Do not restart a live service from the MFD.",
    "For n8n, review the release notes, then upgrade from a shell as operator when you are ready.",
    "For Cavalier Nod, confirm the unit is active, then follow the Nod upgrade notes before any restart.",
    "A unit that is failed or activating needs a look. Leave HALT engaged if a job is mid-flight.",
)

_cache: dict[str, Any] = {"at": 0.0, "value": None}
_scan_lock = threading.Lock()  # v47 audit: one scan at a time; concurrent callers share its result
_DIST_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
_NPM_CANDIDATES = (
    os.environ.get("CAVALIER_NPM_BIN", "npm"),
    os.environ.get("CAVALIER_NODE_NPM_BIN", "npm"),
)


def reset_cache() -> None:
    _cache.update(at=0.0, value=None)


def _npm_bin() -> str | None:
    for path in _NPM_CANDIDATES:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    found = shutil.which("npm")
    return found or None


def _run(argv: list[str], timeout: float = CMD_TIMEOUT, env: dict[str, str] | None = None) -> tuple[int, str]:
    try:
        res = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
        text = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
        return res.returncode, text[:400]
    except (OSError, subprocess.SubprocessError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)[:180]
    except Exception as exc:
        return 127, str(exc)[:180]


def _version_of(text: str) -> str | None:
    match = _VERSION_RE.search(text or "")
    return match.group(1) if match else None


def _npm_view(package: str) -> str | None:
    npm = _npm_bin()
    if not npm or not package:
        return None
    code, text = _run([npm, "view", package, "version"], timeout=8.0)
    if code != 0:
        return None
    return _version_of(text) or (text.split()[-1][:40] if text else None)


def _read_pkg_version(path: Path) -> str | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    ver = str(data.get("version") or "").strip()
    return ver[:40] or None


def _unit_state(unit: str) -> str:
    code, text = _run(["systemctl", "is-active", unit], timeout=6.0)
    state = (text.splitlines() or ["unknown"])[-1].strip().lower()
    if code == 0 and state == "active":
        return "active"
    if state in ("active", "inactive", "failed", "activating", "deactivating", "reloading"):
        return state
    return "unknown"


def _norm_dist(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name).lower()


def dist_version(venv: str | Path, dist_name: str) -> str | None:
    """Installed version of `dist_name` from a venv's .dist-info/METADATA. Strictly read-only.

    Never imports or executes anything from the venv, never follows a symlinked dist-info out of
    site-packages, and reads at most 64 KiB of header.
    """
    if not _DIST_NAME_RE.fullmatch(dist_name or ""):
        return None
    root = Path(venv)
    want = _norm_dist(dist_name)
    try:
        lib_dirs = sorted(root.glob("lib/python3*/site-packages"))
    except OSError:
        return None
    for site in lib_dirs:
        try:
            site_real = site.resolve()
            entries = sorted(site.iterdir())
        except OSError:
            continue
        for entry in entries:
            name = entry.name
            if not name.endswith(".dist-info"):
                continue
            stem = name[: -len(".dist-info")]
            dist_part = stem.rsplit("-", 1)[0] if "-" in stem else stem
            if _norm_dist(dist_part) != want:
                continue
            meta = entry / "METADATA"
            try:
                if entry.is_symlink() or meta.is_symlink() or not meta.resolve().is_relative_to(site_real):
                    continue
                with meta.open("r", encoding="utf-8", errors="replace") as fh:
                    head = fh.read(65536)
            except OSError:
                continue
            for line in head.splitlines():
                if not line.strip():
                    break  # end of the RFC 822 header block
                if line.lower().startswith("version:"):
                    ver = _version_of(line.split(":", 1)[1].strip())
                    if ver:
                        return ver
    return None


def _run_with_temp_home(argv: list[str], timeout: float) -> tuple[int, str]:
    """Run a CLI whose logger writes under HOME using a throwaway HOME (ProtectHome safe)."""
    tmp_home = tempfile.mkdtemp(prefix="cav-upd-")
    try:
        env = dict(os.environ)
        env["HOME"] = tmp_home
        env["XDG_CONFIG_HOME"] = os.path.join(tmp_home, ".config")
        env["XDG_CACHE_HOME"] = os.path.join(tmp_home, ".cache")
        env["XDG_STATE_HOME"] = os.path.join(tmp_home, ".local", "state")
        return _run(argv, timeout=timeout, env=env)
    finally:
        shutil.rmtree(tmp_home, ignore_errors=True)


def _tier1_row(spec: dict[str, Any]) -> dict[str, Any]:
    if spec.get("dist_venv") and spec.get("dist_name"):
        meta_ver = dist_version(spec["dist_venv"], spec["dist_name"])
        if meta_ver:
            return {
                "id": spec["id"],
                "label": spec["label"],
                "tier": 1,
                "safe_auto": True,
                "runnable": spec["id"] in RUNNABLE,
                "installed": meta_ver,
                "latest": None,
                "drift": None,
                "ok": True,
                "detail": "",
                "source": "package_metadata",
            }
    argv = list(spec["argv"])
    if not (os.path.isfile(argv[0]) and os.access(argv[0], os.X_OK)):
        fallback = spec.get("fallback_argv")
        if fallback and os.path.isfile(fallback[0]) and os.access(fallback[0], os.X_OK):
            argv = list(fallback)
        else:
            return {
                "id": spec["id"],
                "label": spec["label"],
                "tier": 1,
                "safe_auto": True,
                "runnable": spec["id"] in RUNNABLE,
                "installed": None,
                "latest": None,
                "drift": None,
                "ok": False,
                "detail": "Binary is not reachable.",
            }
    if spec.get("temp_home"):
        code, text = _run_with_temp_home(argv, timeout=8.0)
    else:
        code, text = _run(argv, timeout=8.0)
    installed = _version_of(text) if code == 0 else None
    latest = _npm_view(spec.get("npm_pkg") or "") if spec.get("npm_pkg") else None
    drift = (installed != latest) if installed and latest else None
    return {
        "id": spec["id"],
        "label": spec["label"],
        "tier": 1,
        "safe_auto": True,
        "runnable": spec["id"] in RUNNABLE,
        "installed": installed,
        "latest": latest,
        "drift": drift,
        "ok": code == 0 and bool(installed),
        "detail": "" if installed else "Version command did not answer.",
    }


def _service_rows() -> list[dict[str, Any]]:
    rows = []
    for sid, unit, label in _CORE_UNITS:
        state = _unit_state(unit)
        rows.append({
            "id": sid,
            "label": label,
            "state": state,
            "attention": state in ("failed", "activating", "deactivating", "unknown"),
        })
    return rows


def _n8n_row() -> dict[str, Any]:
    installed = _read_pkg_version(Path(os.environ.get("CAVALIER_N8N_PKG_JSON", "")))
    latest = _npm_view("n8n")
    drift = (installed != latest) if installed and latest else None
    return {
        "id": "n8n",
        "label": "n8n",
        "tier": 2,
        "safe_auto": False,
        "installed": installed,
        "latest": latest,
        "drift": drift,
        "ok": bool(installed),
        "detail": "" if installed else "n8n package version is not readable.",
    }


def _nod_git_drift(repo_dir: str = os.environ.get("CAVALIER_NOD_DIR", ".")) -> dict[str, Any]:
    """Read-only git check of local HEAD vs origin/main (never mutates the repo)."""
    rc_head, head_sha = _run(["git", "-C", repo_dir, "rev-parse", "--short", "HEAD"], timeout=4.0)
    rc_orig, orig_sha = _run(["git", "-C", repo_dir, "rev-parse", "--short", "origin/main"], timeout=4.0)
    rc_cnt, cnt_out = _run(["git", "-C", repo_dir, "rev-list", "--count", "HEAD..origin/main"], timeout=4.0)
    commits_behind: int | None = None
    if rc_cnt == 0:
        try:
            commits_behind = int(cnt_out.strip().splitlines()[-1])
        except (ValueError, IndexError):
            commits_behind = None
    return {
        "head": head_sha.strip() if rc_head == 0 and head_sha.strip() else None,
        "origin_main": orig_sha.strip() if rc_orig == 0 and orig_sha.strip() else None,
        "commits_behind": commits_behind,
    }


def _nod_row() -> dict[str, Any]:
    installed = _read_pkg_version(Path(os.environ.get("CAVALIER_NOD_PKG_JSON", "package.json")))
    state = _unit_state("cavalier-nod.service")
    git_info = _nod_git_drift(os.environ.get("CAVALIER_NOD_DIR", "."))
    behind = git_info.get("commits_behind")
    drift: str | None = None
    latest: str | None = None
    detail = ""
    if not installed:
        detail = "Nod package version is not readable."
    elif behind is not None:
        if behind > 0:
            drift = "behind"
            latest = f"{behind} behind origin/main ({git_info.get('origin_main') or 'origin/main'})"
            detail = f"{behind} commit(s) behind origin/main. 1-click safe update backs up local patches first."
        else:
            drift = "current"
            latest = git_info.get("origin_main") or installed
            detail = f"Up to date with origin/main ({git_info.get('head') or 'HEAD'})."
    return {
        "id": "cavalier-nod",
        "label": "Cavalier Nod",
        "tier": 2,
        "safe_auto": True,
        "installed": installed,
        "latest": latest,
        "drift": drift,
        "commits_behind": behind,
        "head_commit": git_info.get("head"),
        "origin_commit": git_info.get("origin_main"),
        "state": state,
        "attention": state in ("failed", "activating", "deactivating", "unknown") or (behind is not None and behind > 0),
        "ok": bool(installed),
        "detail": detail,
    }


def _disk() -> dict[str, Any]:
    try:
        usage = shutil.disk_usage("/")
    except OSError:
        return {"pct": None, "free_gib": None, "warn": False, "ok": False}
    pct = round(usage.used / usage.total * 100.0, 1) if usage.total else None
    free = round(usage.free / (1024 ** 3), 1)
    return {"pct": pct, "free_gib": free, "warn": bool(pct is not None and pct >= 80.0), "ok": True}


def _tmp_footprint(budget_s: float = 2.5) -> dict[str, Any]:
    started = time.monotonic()
    count = 0
    total = 0
    partial = False
    try:
        entries = list(Path("/tmp").iterdir())
    except OSError:
        return {"count": 0, "total_mib": 0.0, "partial": True}
    for entry in entries:
        name = entry.name
        if not entry.is_dir():
            continue
        if not (name.startswith("cav") or name.startswith("cavalier-")):
            continue
        count += 1
        for dirpath, _dirnames, filenames in os.walk(entry, followlinks=False):
            if time.monotonic() - started > budget_s:
                partial = True
                break
            for filename in filenames:
                try:
                    st = os.lstat(os.path.join(dirpath, filename))
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode):
                    total += st.st_size
        if partial:
            break
    return {"count": count, "total_mib": round(total / (1024 * 1024), 1), "partial": partial}


def _mcp_diet() -> dict[str, Any]:
    mode = "compact"
    count = 6
    live = False
    try:
        req = urllib.request.Request("http://127.0.0.1:5843/health", method="GET")
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, dict):
            if data.get("mcp_mode") in ("compact", "legacy"):
                mode = str(data["mcp_mode"])
                live = True
            if isinstance(data.get("exposed_tool_count"), int):
                count = int(data["exposed_tool_count"])
                live = True
    except Exception:
        live = False
    return {"mcp_mode": mode, "exposed_tool_count": count, "mcp_diet_live": live}


def _scan() -> dict[str, Any]:
    clis: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=5) as pool:
        ordered = list(pool.map(_tier1_row, _TIER1))
    clis.extend(ordered)
    diet = _mcp_diet()
    return {
        "ok": True,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cached": False,
        "tier1": clis,
        "tier2": {
            "n8n": _n8n_row(),
            "cavalier_nod": _nod_row(),
            "services": _service_rows(),
            "guided_plan": list(_GUIDED),
        },
        "hygiene": {"disk": _disk(), "tmp_staging": _tmp_footprint()},
        "mcp_mode": diet["mcp_mode"],
        "exposed_tool_count": diet["exposed_tool_count"],
        "mcp_diet_live": diet["mcp_diet_live"],
    }


def _cache_hit(now: float) -> dict[str, Any] | None:
    cached = _cache.get("value")
    if isinstance(cached, dict) and now - float(_cache.get("at") or 0.0) < CACHE_SECS:
        hit = dict(cached)
        hit["cached"] = True
        hit["cache_age_s"] = round(now - float(_cache["at"]), 1)
        return hit
    return None


def scan_updates(force: bool = False) -> dict[str, Any]:
    if not force:
        hit = _cache_hit(time.monotonic())
        if hit is not None:
            return hit
    gen = int(_cache.get("gen") or 0)
    with _scan_lock:
        # Another request finished a scan while this one waited on the lock: share it.
        if int(_cache.get("gen") or 0) != gen and isinstance(_cache.get("value"), dict):
            hit = dict(_cache["value"])
            hit["cached"] = True
            hit["cache_age_s"] = round(time.monotonic() - float(_cache["at"]), 1)
            return hit
        return _scan_locked()


def _scan_locked() -> dict[str, Any]:
    now = time.monotonic()
    try:
        payload = _scan()
    except Exception:
        payload = {
            "ok": False,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "cached": False,
            "tier1": [],
            "tier2": {"n8n": {}, "cavalier_nod": {}, "services": [], "guided_plan": list(_GUIDED)},
            "hygiene": {"disk": {"pct": None, "free_gib": None, "warn": False, "ok": False}, "tmp_staging": {"count": 0, "total_mib": 0.0, "partial": True}},
            "mcp_mode": "compact",
            "exposed_tool_count": 6,
            "mcp_diet_live": False,
            "error": "scan_failed",
        }
    _cache.update(at=now, value=payload, gen=int(_cache.get("gen") or 0) + 1)
    return dict(payload)


def run_safe_update(target: str) -> dict[str, Any]:
    """Whitelist claude, cursor-agent, grok, and cavalier-nod. Anything else is a 400 rejection."""
    key = str(target or "").strip()
    if key not in RUNNABLE:
        return {
            "ok": False,
            "error": "rejected",
            "status": 400,
            "message": "Target is not on the safe update whitelist.",
        }
    req_timeout = 240.0 if key == "cavalier-nod" else 100.0
    code, data = call_x_bridge("POST", "/api/updates/run", {"target": key}, timeout=req_timeout)
    if not isinstance(data, dict):
        data = {"ok": False, "error": "bad_bridge_payload"}
    status = int(code or 502)
    if status == 400 or data.get("error") == "rejected":
        return {
            "ok": False,
            "error": "rejected",
            "status": 400,
            "message": str(data.get("message") or "Target is not on the safe update whitelist."),
        }
    ok = status == 200 and bool(data.get("ok"))
    out: dict[str, Any] = {
        "ok": ok,
        "status": status,
        "target": key,
        "message": str(data.get("message") or data.get("error") or ("Updated." if ok else "The update did not finish.")),
        "output": str(data.get("output") or "")[:800],
    }
    for extra in ("previous_commit", "new_commit", "backup_path", "restarted", "healthy", "rolled_back"):
        if extra in data:
            out[extra] = data[extra]
    return out
