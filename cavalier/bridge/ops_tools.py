"""Arena MCP helpers, AGY/Streamline progress reporter, fail-closed HALT reader, and safe Cavalier Nod updater."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ARENA_URL = os.environ.get("CAVALIER_ARENA_URL", "http://127.0.0.1:5855")
ARENA_TOKEN_FILE = Path(os.environ.get("CAVALIER_ARENA_TOKEN_FILE", os.environ.get("CAVALIER_ARENA_TOKEN_FILE", "data/config/arena.token")))
STREAMLINE_DB = Path(os.environ.get("CAVALIER_STREAMLINE_DB", "/var/lib/streamline/streamline.sqlite3"))
MFD_DB_PATH = Path(os.environ.get("CAVALIER_MFD_DB", os.environ.get("CAVALIER_DB_PATH", "data/cavalier.db")))
OPERATOR_HANDOFF_DIR = Path(os.environ.get("CAVALIER_HANDOFF_DIR", os.environ.get("CAVALIER_HANDOFF_DIR", "data/handoff")))

NOD_REPO_DIR = Path(os.environ.get("CAVALIER_NOD_DIR", os.environ.get("CAVALIER_NOD_DIR", ".")))
NOD_BACKUP_DIR = Path(os.environ.get("CAVALIER_NOD_BACKUP_DIR", "/var/backups/cavalier-nod"))
NOD_HEALTH_URL = os.environ.get("CAVALIER_NOD_HEALTH_URL", "http://127.0.0.1:5840/")
NOD_SERVICE = "cavalier-nod.service"
NOD_PATCH_PATHS = [
    "src/providers/decisions.ts",
    "src/server/composition.ts",
    "src/providers/local-workspace.ts",
    "config",
    "scripts",
    "skills",
]

_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_SECRET_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._\-]{12,}|(?:api[_-]?key|token|secret|password)\s*[:=]\s*[\"']?[A-Za-z0-9._\-/+=]{8,}[\"']?|sk-[A-Za-z0-9_\-]{16,}|gh[pousr]_[A-Za-z0-9]{16,}|hf_[A-Za-z0-9]{16,})"
)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Strictly disable HTTP 3xx redirect following on loopback proxy requests."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise urllib.error.HTTPError(req.full_url, code, "redirect_blocked", headers, fp)


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler)


def sanitize_text(text: str, allow_loopback: bool = False) -> str:
    """Remove em/en dashes, non-loopback IPv4 addresses, and secret-like tokens."""
    out = str(text or "")
    out = out.replace("\u2014", " - ").replace("\u2013", " - ")
    out = _SECRET_RE.sub("[REDACTED]", out)
    if allow_loopback:
        out = _IPV4_RE.sub(lambda m: m.group(0) if m.group(0) == "127.0.0.1" else "[IP_REDACTED]", out)
    else:
        out = _IPV4_RE.sub("[IP_REDACTED]", out)
    return out


def _sanitize_json(obj: Any) -> Any:
    if isinstance(obj, str):
        return sanitize_text(obj, allow_loopback=True)
    if isinstance(obj, list):
        return [_sanitize_json(v) for v in obj]
    if isinstance(obj, dict):
        return {sanitize_text(str(k), allow_loopback=True): _sanitize_json(v) for k, v in obj.items()}
    return obj


def read_mfd_halt_state(db_path: Path = MFD_DB_PATH) -> tuple[bool, str]:
    """Read authoritative HALT state from MFD SQLite DB (read-only). Fails CLOSED on any error."""
    if not db_path.is_file():
        return True, "MFD HALT database unavailable (fail-closed)."
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=3.0)
        try:
            rows = dict(
                conn.execute(
                    "SELECT key, value FROM system_state WHERE key IN ('halted', 'halt_reason')"
                ).fetchall()
            )
        finally:
            conn.close()
    except Exception:
        return True, "MFD HALT state unreadable (fail-closed)."
    val = str(rows.get("halted", "")).strip()
    if val == "0":
        return False, ""
    if val == "1":
        reason = sanitize_text(str(rows.get("halt_reason") or "").strip())
        return True, reason or "Operator kill-switch HALT is engaged."
    return True, "Unexpected MFD HALT state (fail-closed)."


def _arena_token() -> str:
    env_tok = os.environ.get("ARENA_TOKEN", "").strip()
    if env_tok:
        return env_tok
    try:
        if ARENA_TOKEN_FILE.is_file():
            return ARENA_TOKEN_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return ""


def arena_api(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    auth: bool = False,
    timeout: float = 15.0,
) -> tuple[int, Any]:
    url = f"{ARENA_URL.rstrip('/')}{path}"
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        return 400, {"ok": False, "error": "non_loopback_blocked"}
    headers = {"Accept": "application/json"}
    data_bytes = None
    if body is not None:
        data_bytes = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if auth:
        tok = _arena_token()
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(url, data=data_bytes, method=method.upper(), headers=headers)
    try:
        with _NO_REDIRECT_OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, _sanitize_json(json.loads(raw))
            except Exception:
                return resp.status, {"raw": sanitize_text(raw[:1000], allow_loopback=True)}
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            return 502, {"ok": False, "error": "redirect_blocked"}
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, _sanitize_json(json.loads(raw))
        except Exception:
            return exc.code, {"ok": False, "error": sanitize_text(raw[:400], allow_loopback=True)}
    except Exception as exc:
        return 502, {"ok": False, "error": "arena_unreachable", "detail": sanitize_text(str(exc)[:200])}


def arena_status() -> dict[str, Any]:
    h_code, health = arena_api("GET", "/v1/health", auth=False, timeout=8.0)
    f_code, fleet = arena_api("GET", "/v1/fleet", auth=True, timeout=10.0)
    ok = (200 <= h_code < 300) and (200 <= f_code < 300)
    return {
        "ok": ok,
        "health_http": h_code,
        "fleet_http": f_code,
        "health": health,
        "fleet": fleet,
    }


def arena_list_suites() -> dict[str, Any]:
    s_code, suites = arena_api("GET", "/v1/suites", auth=False, timeout=10.0)
    e_code, engines = arena_api("GET", "/v1/engines", auth=False, timeout=10.0)
    ok = (200 <= s_code < 300) and (200 <= e_code < 300)
    return {
        "ok": ok,
        "suites_http": s_code,
        "engines_http": e_code,
        "suites": suites.get("suites", suites) if isinstance(suites, dict) else suites,
        "engines": engines,
    }


def arena_leaderboard(suite_id: str = "") -> dict[str, Any]:
    sid = str(suite_id or "").strip()
    path = "/v1/leaderboard"
    if sid:
        path += "?" + urllib.parse.urlencode({"suite": sid, "suite_id": sid})
    code, data = arena_api("GET", path, auth=False, timeout=10.0)
    if 200 <= code < 300:
        return {"ok": True, "suite_id": sid or None, "data": data}
    return {"ok": False, "http_status": code, "error": data}


def arena_list_runs(run_id: str = "", limit: int = 20) -> dict[str, Any]:
    rid = str(run_id or "").strip()
    if rid:
        encoded = urllib.parse.quote(rid, safe="")
        code, data = arena_api("GET", f"/v1/runs/{encoded}", auth=True, timeout=10.0)
        return {"ok": 200 <= code < 300, "http_status": code, "run": data}
    code, data = arena_api("GET", "/v1/runs", auth=True, timeout=10.0)
    if 200 <= code < 300:
        cap = max(1, min(50, int(limit or 20)))
        if isinstance(data, dict) and isinstance(data.get("runs"), list):
            runs = data["runs"][:cap]
            return {"ok": True, "count": len(runs), "total": len(data["runs"]), "runs": runs}
        if isinstance(data, list):
            return {"ok": True, "count": len(data[:cap]), "total": len(data), "runs": data[:cap]}
        return {"ok": True, "data": data}
    return {"ok": False, "http_status": code, "error": data}


def arena_trigger_run(args: dict[str, Any], check_halt_fn: Any) -> dict[str, Any]:
    halted, halt_reason = check_halt_fn()
    if halted:
        return {
            "ok": False,
            "error": "halted",
            "message": f"HALT is engaged; arena_trigger_run is blocked. {sanitize_text(halt_reason)}".strip(),
        }
    suite_id = str(args.get("suite_id") or args.get("suite") or "").strip()
    family = str(args.get("family") or "").strip()
    if not suite_id or not family:
        return {"ok": False, "error": "invalid_input", "message": "suite_id and family are required."}
    try:
        gate_level = int(args.get("gate_level", args.get("gate", 0)))
    except Exception:
        gate_level = 0
    if gate_level not in (0, 1, 2):
        return {"ok": False, "error": "invalid_input", "message": "gate_level must be 0, 1, or 2."}
    try:
        slices = max(1, min(8, int(args.get("slices", 1))))
    except Exception:
        slices = 1
    skill_mode = str(args.get("skill_mode") or "library").strip().lower()
    if skill_mode not in ("library", "pinned", "naked"):
        return {"ok": False, "error": "invalid_input", "message": "skill_mode must be library, pinned, or naked."}
    payload: dict[str, Any] = {
        "suite_id": suite_id,
        "suite": suite_id,
        "family": family,
        "gate_level": gate_level,
        "gate": gate_level,
        "slices": slices,
        "workers_requested": slices,
        "allow_cloud": bool(args.get("allow_cloud", False)),
        "dry_run": bool(args.get("dry_run", False)),
        "skill_mode": skill_mode,
        "initiator": str(args.get("initiator") or "cavalier").strip() or "cavalier",
    }
    if args.get("planner_model"):
        payload["planner_model"] = str(args["planner_model"]).strip()
    code, data = arena_api("POST", "/v1/runs", body=payload, auth=True, timeout=20.0)
    return {"ok": 200 <= code < 300, "http_status": code, "result": data}


def projects_progress_report(project_limit: int = 10, report_limit: int = 10) -> dict[str, Any]:
    p_lim = max(1, min(25, int(project_limit or 10)))
    r_lim = max(1, min(25, int(report_limit or 10)))
    projects: list[dict[str, Any]] = []
    db_error = ""
    if STREAMLINE_DB.is_file():
        try:
            conn = sqlite3.connect(f"file:{STREAMLINE_DB}?mode=ro", uri=True, timeout=3.0)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT project_id, title, work_kind, profile, state, created_at
                FROM trio_projects
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (p_lim,),
            ).fetchall()
            for r in rows:
                pid = str(r["project_id"])
                stage_rows = conn.execute(
                    "SELECT stage, COUNT(*) AS cnt FROM requirement_rows WHERE project_id = ? GROUP BY stage",
                    (pid,),
                ).fetchall()
                stages = {str(sr["stage"]): int(sr["cnt"]) for sr in stage_rows}
                latest_reqs = conn.execute(
                    """
                    SELECT req_id, stage, statement, updated_at
                    FROM requirement_rows
                    WHERE project_id = ?
                    ORDER BY updated_at DESC
                    LIMIT 5
                    """,
                    (pid,),
                ).fetchall()
                projects.append({
                    "project_id": pid,
                    "title": sanitize_text(str(r["title"])),
                    "work_kind": str(r["work_kind"]),
                    "profile": str(r["profile"]),
                    "state": str(r["state"]),
                    "created_at": str(r["created_at"]),
                    "requirements_by_stage": stages,
                    "total_requirements": sum(stages.values()),
                    "recent_requirements": [
                        {
                            "req_id": str(lr["req_id"]),
                            "stage": str(lr["stage"]),
                            "statement": sanitize_text(str(lr["statement"])[:160]),
                            "updated_at": str(lr["updated_at"]),
                        }
                        for lr in latest_reqs
                    ],
                })
            conn.close()
        except Exception as exc:
            db_error = sanitize_text(str(exc)[:180])
    else:
        db_error = "streamline_db_not_found"

    reports: list[dict[str, Any]] = []
    if OPERATOR_HANDOFF_DIR.is_dir():
        candidates = []
        try:
            for item in OPERATOR_HANDOFF_DIR.iterdir():
                if not item.is_file():
                    continue
                if item.suffix.lower() not in (".md", ".json"):
                    continue
                try:
                    st = item.stat()
                    candidates.append((st.st_mtime, st.st_size, item))
                except OSError:
                    continue
        except OSError:
            candidates = []
        candidates.sort(key=lambda t: t[0], reverse=True)
        for mtime, size, item in candidates[:r_lim]:
            excerpt = ""
            try:
                raw = item.read_text(encoding="utf-8", errors="replace")[:1200]
                if item.suffix.lower() == ".json":
                    try:
                        parsed = json.loads(item.read_text(encoding="utf-8", errors="replace"))
                        if isinstance(parsed, dict):
                            keys = list(parsed.keys())[:10]
                            excerpt = sanitize_text(f"JSON keys: {', '.join(str(k) for k in keys)}")
                        elif isinstance(parsed, list):
                            excerpt = f"JSON array ({len(parsed)} items)"
                        else:
                            excerpt = sanitize_text(raw[:280])
                    except Exception:
                        excerpt = sanitize_text(raw[:280])
                else:
                    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
                    excerpt = sanitize_text(" | ".join(lines[:4])[:320])
            except OSError:
                excerpt = "(unreadable)"
            reports.append({
                "name": sanitize_text(item.name),
                "kind": item.suffix.lower().lstrip("."),
                "modified_utc": datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat(),
                "size_bytes": size,
                "summary": excerpt,
            })

    return {
        "ok": True,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "streamline_projects": projects,
        "streamline_error": db_error or None,
        "handoff_reports": reports,
    }


def _run_cmd(cmd: list[str], cwd: Path | None = None, timeout: int = 120) -> tuple[int, str]:
    env = os.environ.copy()
    extra_path = os.environ.get("CAVALIER_LOCAL_BIN_DIRS", "").strip() or f"{Path.home()}/.local/bin:/opt/node24/bin"
    env["PATH"] = f"{extra_path}:{env.get('PATH', '/usr/bin:/bin')}"
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
        check=False,
    )
    out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    return proc.returncode, sanitize_text(out)


def _check_nod_health(timeout_secs: int = 25) -> tuple[bool, str]:
    deadline = time.time() + timeout_secs
    last_err = "not_checked"
    while time.time() < deadline:
        rc, state = _run_cmd(["systemctl", "is-active", NOD_SERVICE], timeout=10)
        if rc == 0 and state.strip() == "active":
            try:
                req = urllib.request.Request(NOD_HEALTH_URL, method="GET")
                with _NO_REDIRECT_OPENER.open(req, timeout=3.0) as resp:
                    if 200 <= resp.status < 400:
                        return True, f"active + HTTP {resp.status}"
                    last_err = f"HTTP {resp.status}"
            except urllib.error.HTTPError as exc:
                if exc.code in (200, 401, 403):
                    return True, f"active + HTTP {exc.code}"
                last_err = f"HTTP {exc.code}"
            except Exception as exc:
                last_err = str(exc)[:120]
        else:
            last_err = f"systemd={state.strip()}"
        time.sleep(1.5)
    return False, last_err


def _restore_nod_backup(tar_path: Path, prev_commit: str, logs: list[str]) -> bool:
    ok = True
    _run_cmd(["git", "-C", str(NOD_REPO_DIR), "rebase", "--abort"], timeout=20)
    _run_cmd(["git", "-C", str(NOD_REPO_DIR), "merge", "--abort"], timeout=20)
    rc_reset, out_reset = _run_cmd(["git", "-C", str(NOD_REPO_DIR), "reset", "--hard", prev_commit], timeout=30)
    logs.append(f"rollback reset rc={rc_reset}: {out_reset[-200:]}")
    if rc_reset != 0:
        ok = False
    try:
        with tarfile.open(tar_path, "r:gz") as tf:
            for member in tf.getmembers():
                if member.name.startswith("/") or ".." in Path(member.name).parts:
                    continue
                if hasattr(tarfile, "data_filter"):
                    tf.extract(member, path=str(NOD_REPO_DIR), filter="data")
                else:
                    tf.extract(member, path=str(NOD_REPO_DIR))
        logs.append(f"restored backup tarball {tar_path.name}")
    except Exception as exc:
        logs.append(f"backup restore error: {exc}")
        ok = False
    rc_rst, out_rst = _run_cmd(["systemctl", "restart", NOD_SERVICE], timeout=30)
    logs.append(f"rollback restart rc={rc_rst}: {out_rst[-120:]}")
    return ok


def update_cavalier_nod() -> tuple[int, dict[str, Any]]:
    """Safe update for <nod-dir> with backup tarball, stash/reapply, build, health check, and auto-rollback."""
    logs: list[str] = []
    if not NOD_REPO_DIR.is_dir():
        return 502, {"ok": False, "error": "nod_missing", "target": "cavalier-nod", "message": "<nod-dir> not found."}

    try:
        NOD_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return 502, {
            "ok": False,
            "error": "backup_dir_unwritable",
            "target": "cavalier-nod",
            "message": f"Cannot write {NOD_BACKUP_DIR}: {exc}",
        }

    rc_head, prev_commit = _run_cmd(["git", "-C", str(NOD_REPO_DIR), "rev-parse", "HEAD"], timeout=15)
    prev_commit = prev_commit.strip()
    if rc_head != 0 or not prev_commit:
        return 502, {"ok": False, "error": "git_head_failed", "target": "cavalier-nod", "message": "Could not read HEAD."}

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    tar_path = NOD_BACKUP_DIR / f"cavalier-nod-patches-{stamp}.tar.gz"
    backed_up: list[str] = []
    try:
        with tarfile.open(tar_path, "w:gz") as tf:
            for rel in NOD_PATCH_PATHS:
                full = NOD_REPO_DIR / rel
                if full.exists():
                    tf.add(str(full), arcname=rel)
                    backed_up.append(rel)
    except Exception as exc:
        return 502, {
            "ok": False,
            "error": "backup_failed",
            "target": "cavalier-nod",
            "message": f"Backup tarball failed: {exc}",
        }
    if not tar_path.is_file() or tar_path.stat().st_size == 0:
        return 502, {"ok": False, "error": "backup_empty", "target": "cavalier-nod", "message": "Backup tarball is empty."}
    logs.append(f"backup={tar_path} items={len(backed_up)}")

    rc_st, st_out = _run_cmd(["git", "-C", str(NOD_REPO_DIR), "status", "--porcelain", "--untracked-files=no"], timeout=15)
    stashed = False
    if rc_st == 0 and st_out.strip():
        rc_sh, sh_out = _run_cmd(
            ["git", "-C", str(NOD_REPO_DIR), "stash", "push", "-m", f"cavalier-nod-updater-{stamp}"],
            timeout=30,
        )
        logs.append(f"stash rc={rc_sh}: {sh_out[-200:]}")
        if rc_sh != 0:
            return 502, {
                "ok": False,
                "error": "stash_failed",
                "target": "cavalier-nod",
                "backup_path": str(tar_path),
                "rolled_back": False,
                "output": "\n".join(logs)[-1200:],
            }
        stashed = True

    rc_ft, ft_out = _run_cmd(["git", "-C", str(NOD_REPO_DIR), "fetch", "origin", "main"], timeout=90)
    logs.append(f"fetch rc={rc_ft}: {ft_out[-200:]}")
    if rc_ft != 0:
        if stashed:
            _run_cmd(["git", "-C", str(NOD_REPO_DIR), "stash", "pop"], timeout=30)
        return 502, {
            "ok": False,
            "error": "fetch_failed",
            "target": "cavalier-nod",
            "backup_path": str(tar_path),
            "rolled_back": True,
            "output": "\n".join(logs)[-1200:],
        }

    rc_pull, pull_out = _run_cmd(["git", "-C", str(NOD_REPO_DIR), "merge", "--ff-only", "origin/main"], timeout=90)
    if rc_pull != 0:
        rc_pull, pull_out = _run_cmd(["git", "-C", str(NOD_REPO_DIR), "rebase", "origin/main"], timeout=90)
    logs.append(f"pull rc={rc_pull}: {pull_out[-300:]}")
    if rc_pull != 0:
        rb = _restore_nod_backup(tar_path, prev_commit, logs)
        return 502, {
            "ok": False,
            "error": "pull_conflict",
            "target": "cavalier-nod",
            "message": "Pull failed; restored previous commit and Cavalier patches.",
            "backup_path": str(tar_path),
            "rolled_back": rb,
            "output": "\n".join(logs)[-1200:],
        }

    if stashed:
        rc_pop, pop_out = _run_cmd(["git", "-C", str(NOD_REPO_DIR), "stash", "pop"], timeout=45)
        logs.append(f"stash pop rc={rc_pop}: {pop_out[-300:]}")
        if rc_pop != 0:
            rb = _restore_nod_backup(tar_path, prev_commit, logs)
            return 502, {
                "ok": False,
                "error": "patch_conflict",
                "target": "cavalier-nod",
                "message": "Local Cavalier patch conflict on reapply; rolled back safely.",
                "backup_path": str(tar_path),
                "rolled_back": rb,
                "output": "\n".join(logs)[-1200:],
            }

    rc_ins, ins_out = _run_cmd(["pnpm", "install"], cwd=NOD_REPO_DIR, timeout=240)
    logs.append(f"pnpm install rc={rc_ins}: {ins_out[-300:]}")
    if rc_ins != 0:
        rb = _restore_nod_backup(tar_path, prev_commit, logs)
        return 502, {
            "ok": False,
            "error": "install_failed",
            "target": "cavalier-nod",
            "message": "pnpm install failed; rolled back safely.",
            "backup_path": str(tar_path),
            "rolled_back": rb,
            "output": "\n".join(logs)[-1200:],
        }

    rc_bld, bld_out = _run_cmd(["pnpm", "build"], cwd=NOD_REPO_DIR, timeout=240)
    logs.append(f"pnpm build rc={rc_bld}: {bld_out[-300:]}")
    if rc_bld != 0:
        rb = _restore_nod_backup(tar_path, prev_commit, logs)
        return 502, {
            "ok": False,
            "error": "build_failed",
            "target": "cavalier-nod",
            "message": "pnpm build failed; rolled back safely.",
            "backup_path": str(tar_path),
            "rolled_back": rb,
            "output": "\n".join(logs)[-1200:],
        }

    rc_rst, rst_out = _run_cmd(["systemctl", "restart", NOD_SERVICE], timeout=30)
    logs.append(f"restart rc={rc_rst}: {rst_out[-200:]}")
    healthy, health_detail = _check_nod_health(timeout_secs=25)
    logs.append(f"health={healthy} ({health_detail})")
    if rc_rst != 0 or not healthy:
        rb = _restore_nod_backup(tar_path, prev_commit, logs)
        _run_cmd(["pnpm", "install"], cwd=NOD_REPO_DIR, timeout=180)
        _run_cmd(["pnpm", "build"], cwd=NOD_REPO_DIR, timeout=180)
        _run_cmd(["systemctl", "restart", NOD_SERVICE], timeout=30)
        return 502, {
            "ok": False,
            "error": "health_check_failed",
            "target": "cavalier-nod",
            "message": f"Service unhealthy after update ({health_detail}); rolled back.",
            "backup_path": str(tar_path),
            "rolled_back": rb,
            "output": "\n".join(logs)[-1200:],
        }

    _, new_commit = _run_cmd(["git", "-C", str(NOD_REPO_DIR), "rev-parse", "HEAD"], timeout=15)
    new_commit = new_commit.strip()
    return 200, {
        "ok": True,
        "target": "cavalier-nod",
        "message": "Cavalier Nod updated and verified healthy.",
        "previous_commit": prev_commit[:12],
        "new_commit": new_commit[:12],
        "backup_path": str(tar_path),
        "restarted": True,
        "healthy": True,
        "health_detail": health_detail,
        "output": "\n".join(logs)[-1200:],
    }


# ---------------------------------------------------------------------------
# Diffuser Powerd loopback helpers (v1.2)
# ---------------------------------------------------------------------------
_POWER_MAC_RE = re.compile(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b")
_POWER_NODE_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
_POWER_BANNED_KEYS = ("mac", "ip", "broadcast", "addr", "host", "token", "secret", "bearer", "password")


def _powerd_scrub_str(val: Any, limit: int = 200) -> str:
    txt = sanitize_text(str(val or ""), allow_loopback=False)
    txt = _POWER_MAC_RE.sub("[MAC_REDACTED]", txt)
    return txt.strip()[:limit]


def _powerd_scrub_node(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    nid = str(raw.get("id") or raw.get("node") or "").strip().lower()
    if not nid or not _POWER_NODE_RE.match(nid):
        return None
    pm = _powerd_scrub_str(raw.get("power_mode") or "unknown", 32).lower()
    st = _powerd_scrub_str(raw.get("state") or "unknown", 32).lower()
    wol = pm in ("wol_s5", "wol")
    return {
        "id": nid,
        "power_mode": pm,
        "state": st,
        "worker_id": _powerd_scrub_str(raw.get("worker_id") or "", 64) or None,
        "idle_remaining_secs": raw.get("idle_remaining_secs"),
        "lease_remaining_secs": raw.get("lease_remaining_secs"),
        "last_wake_reason": _powerd_scrub_str(raw.get("last_wake_reason") or "", 160) or None,
        "can_wake": wol and st not in ("awake", "waking"),
        "can_lease": pm != "always_on",
        "can_sleep": wol and st in ("awake", "idle", "online"),
    }


def _powerd_request(method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 8.0) -> tuple[int, dict[str, Any]]:
    base = os.environ.get("CAVALIER_POWERD_URL", "http://127.0.0.1:5839").strip().rstrip("/")
    parsed = urllib.parse.urlsplit(base)
    if parsed.scheme.lower() != "http" or (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
        return 503, {"ok": False, "error": "powerd_non_loopback_rejected"}
    bf = os.environ.get("CAVALIER_POWERD_BEARER_FILE", "").strip()
    tok = ""
    if bf:
        try:
            p = Path(bf).expanduser()
            if p.is_file():
                tok = p.read_text(encoding="utf-8").strip()
        except OSError:
            tok = ""
    if not tok:
        return 503, {"ok": False, "error": "powerd_unconfigured"}
    headers = {"Accept": "application/json", "Authorization": f"Bearer {tok}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{base}{path}", data=data, headers=headers, method=method)
    try:
        with _NO_REDIRECT_OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read(256 * 1024).decode("utf-8", errors="replace")
            obj = json.loads(raw) if raw.strip() else {}
            return int(getattr(resp, "status", 200)), obj if isinstance(obj, dict) else {}
    except urllib.error.HTTPError as exc:
        return int(exc.code), {"ok": False, "error": f"powerd_http_{exc.code}"}
    except Exception as exc:
        return 503, {"ok": False, "error": f"powerd_offline:{type(exc).__name__}"}


def powerd_status() -> dict[str, Any]:
    code, data = _powerd_request("GET", "/v1/power/status", timeout=5.0)
    if code != 200 or data.get("ok") is False:
        return {"ok": True, "online": False, "blackout_mode": False, "nodes": [], "error": str(data.get("error") or "powerd_offline")}
    nodes = [n for n in (_powerd_scrub_node(x) for x in (data.get("nodes") or [])) if n is not None]
    return {"ok": True, "online": True, "blackout_mode": bool(data.get("blackout_mode", False)), "nodes": nodes}


def powerd_audit(limit: int = 30) -> dict[str, Any]:
    code, data = _powerd_request("GET", "/v1/power/audit", timeout=5.0)
    if code != 200 or data.get("ok") is False:
        return {"ok": True, "online": False, "audit": [], "error": str(data.get("error") or "powerd_offline")}
    lim = max(1, min(100, int(limit or 30)))
    events = []
    for ev in (data.get("events") or [])[-lim:]:
        if isinstance(ev, dict):
            events.append({
                "ts": _powerd_scrub_str(ev.get("ts") or "", 40),
                "event": _powerd_scrub_str(ev.get("event") or "", 48),
                "node": _powerd_scrub_str(ev.get("node") or "", 32),
                "reason": _powerd_scrub_str(ev.get("reason") or "", 160),
            })
    return {"ok": True, "online": True, "audit": list(reversed(events))}


def powerd_mutate(action: str, args: dict[str, Any], halt_check: Any) -> dict[str, Any]:
    """Execute an operator-only powerd mutation (wake/lease/unpin/sleep). Never cold-shutdown."""
    halted, halt_reason = halt_check()
    if halted:
        return {"ok": False, "error": "halt_active", "message": halt_reason}
    if action not in ("wake", "lease", "unpin", "sleep"):
        return {"ok": False, "error": "disallowed_power_action"}
    node = str(args.get("node") or "").strip().lower()
    if not _POWER_NODE_RE.match(node):
        return {"ok": False, "error": "invalid_node"}
    reason = _powerd_scrub_str(args.get("reason") or "", 160)
    if not reason:
        return {"ok": False, "error": "reason_required"}

    payload: dict[str, Any] = {"node": node, "reason": reason}
    if action == "wake":
        payload["wait"] = bool(args.get("wait", False))
        if args.get("lease_mins") is not None:
            try:
                lm = int(args["lease_mins"])
            except (TypeError, ValueError):
                return {"ok": False, "error": "invalid_lease_mins"}
            if lm < 5 or lm > 240:
                return {"ok": False, "error": "invalid_lease_mins"}
            payload["lease_mins"] = lm
    elif action == "lease":
        try:
            lm = int(args.get("mins") or 0)
        except (TypeError, ValueError):
            return {"ok": False, "error": "invalid_lease_mins"}
        if lm < 5 or lm > 240:
            return {"ok": False, "error": "invalid_lease_mins"}
        payload["mins"] = lm
        payload["duration_mins"] = lm
    elif action == "sleep":
        payload["force"] = False

    code, res = _powerd_request("POST", f"/v1/power/{action}", body=payload, timeout=15.0)
    if code >= 400:
        return {"ok": False, "http_status": code, "error": _powerd_scrub_str(res.get("error") or f"power_{action}_failed", 160)}
    cleaned = {
        k: (_powerd_scrub_str(v, 160) if isinstance(v, str) else v)
        for k, v in res.items()
        if not any(b in str(k).lower() for b in _POWER_BANNED_KEYS) and isinstance(v, (str, int, float, bool))
    }
    return {"ok": True, "action": action, "node": node, "result": cleaned}
