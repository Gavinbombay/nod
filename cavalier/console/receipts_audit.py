"""Read-only CLI Agent Runs and Fleet Receipts Integrity Auditor (zero writes, privacy-strict).

Security, privacy, and correctness invariants:
- Strictly read-only: executes PRAGMA query_only = ON and SELECT-only queries across
  cli_agent_runs, fleet_receipts, and investigation_cases. Zero DB writes across all
  SQLite tables (including audit_log), zero subprocesses, zero outbound network calls.
- Privacy-strict column selection: NEVER selects or echoes prompt, stdout_excerpt,
  stderr_excerpt, diff_text, diff_files_json, summary, or error from cli_agent_runs,
  and NEVER selects or echoes reason_scrubbed, output_excerpt, or idempotency_key from
  fleet_receipts.
- Never exposes raw filesystem paths, hostnames, or private IP addresses in responses.
- Artifact verification enforces kernel-level dir_fd walking with O_DIRECTORY | O_NOFOLLOW
  on every parent component, O_RDONLY | O_NOFOLLOW | O_NONBLOCK on the leaf, S_ISREG
  regular-file checks, bounded byte caps, and constant-time SHA-256 digest comparison.
"""

from __future__ import annotations

import errno
import hashlib
import hmac
import os
import re
import stat
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .cli_agents import MAX_CONCURRENT_RUNS
from .db import CavalierDB

DEFAULT_LIMIT = 50
MIN_LIMIT = 1
MAX_LIMIT = 100
ZOMBIE_GRACE_SECS = 60
DEFAULT_TIMEOUT_SECS = 600
MAX_ARTIFACT_BYTES = 32 * 1024 * 1024
MAX_TOTAL_HASH_BYTES = 128 * 1024 * 1024
HASH_CHUNK_BYTES = 65536
MAX_RUNNING_SCAN = 200

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,96}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")


def _parse_iso_utc(raw: Any) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _safe_entity_id(raw: Any, fallback: str = "[REDACTED_ID]") -> str:
    val = str(raw or "").strip()
    if not val:
        return fallback
    if "/" in val or "\\" in val or ".." in val:
        return fallback
    if not _SAFE_ID_RE.match(val):
        return fallback
    return val


def _validate_limit(raw: Any) -> tuple[int | None, str | None]:
    if raw is None:
        return DEFAULT_LIMIT, None
    if isinstance(raw, bool):
        return None, "limit must be an integer between 1 and 100."
    if isinstance(raw, int):
        val = raw
    else:
        s = str(raw).strip()
        if not s or not re.match(r"^[+-]?\d+$", s):
            return None, "limit must be an integer between 1 and 100."
        try:
            val = int(s)
        except ValueError:
            return None, "limit must be an integer between 1 and 100."
    if val < MIN_LIMIT or val > MAX_LIMIT:
        return None, f"limit must be an integer between {MIN_LIMIT} and {MAX_LIMIT}."
    return val, None


def _clean_rel_artifact_parts(raw_ref: str) -> tuple[str, ...] | None:
    ref = str(raw_ref or "").strip()
    if not ref:
        return None
    if "\x00" in ref or "\\" in ref or ref.startswith("/"):
        return None
    if _DRIVE_PREFIX_RE.match(ref):
        return None
    raw_parts = ref.split("/")
    if not raw_parts:
        return None
    for part in raw_parts:
        if not part or part in (".", ".."):
            return None
    return tuple(raw_parts)


def _verify_artifact_in_root(
    root: Path,
    parts: tuple[str, ...],
    expected_sha256: str,
    remaining_budget: int,
) -> tuple[str, int]:
    """Verify artifact inside root without ever following symlinks on parents or leaf.

    Returns (status, bytes_hashed) where status is one of:
      "verified" | "unhashed" | "hash_mismatch" | "missing" |
      "symlink_escape" | "unsafe_path" | "not_regular_file" |
      "too_large" | "hash_budget_exceeded" | "open_failed"
    """
    try:
        root_real = root.resolve(strict=False)
    except OSError:
        return "missing", 0
    if not root_real.exists() or not root_real.is_dir():
        return "missing", 0

    o_dir = getattr(os, "O_DIRECTORY", 0)
    o_nofollow = getattr(os, "O_NOFOLLOW", 0)
    o_nonblock = getattr(os, "O_NONBLOCK", 0)

    cur_fd = -1
    leaf_fd = -1
    try:
        try:
            cur_fd = os.open(str(root_real), os.O_RDONLY | o_dir)
        except OSError as exc:
            if exc.errno == errno.ENOENT:
                return "missing", 0
            return "open_failed", 0

        for seg in parts[:-1]:
            try:
                st_seg = os.lstat(seg, dir_fd=cur_fd)
            except FileNotFoundError:
                return "missing", 0
            except NotADirectoryError:
                return "unsafe_path", 0
            except OSError:
                return "open_failed", 0
            if stat.S_ISLNK(st_seg.st_mode):
                return "symlink_escape", 0
            if not stat.S_ISDIR(st_seg.st_mode):
                return "unsafe_path", 0
            try:
                next_fd = os.open(seg, os.O_RDONLY | o_dir | o_nofollow, dir_fd=cur_fd)
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    return "symlink_escape", 0
                if exc.errno == errno.ENOENT:
                    return "missing", 0
                if exc.errno == errno.ENOTDIR:
                    return "unsafe_path", 0
                return "open_failed", 0
            os.close(cur_fd)
            cur_fd = next_fd

        leaf_name = parts[-1]
        try:
            st_leaf = os.lstat(leaf_name, dir_fd=cur_fd)
        except FileNotFoundError:
            return "missing", 0
        except OSError:
            return "open_failed", 0
        if stat.S_ISLNK(st_leaf.st_mode):
            return "symlink_escape", 0
        if not stat.S_ISREG(st_leaf.st_mode):
            return "not_regular_file", 0

        try:
            resolved_leaf = (root_real / Path(*parts)).resolve(strict=True)
            if not resolved_leaf.is_relative_to(root_real):
                return "symlink_escape", 0
        except OSError:
            return "missing", 0

        try:
            leaf_fd = os.open(leaf_name, os.O_RDONLY | o_nofollow | o_nonblock, dir_fd=cur_fd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return "symlink_escape", 0
            if exc.errno == errno.ENOENT:
                return "missing", 0
            return "open_failed", 0

        st_open = os.fstat(leaf_fd)
        if not stat.S_ISREG(st_open.st_mode):
            return "not_regular_file", 0
        if st_open.st_size > MAX_ARTIFACT_BYTES:
            return "too_large", 0
        if st_open.st_size > remaining_budget:
            return "hash_budget_exceeded", 0

        hasher = hashlib.sha256()
        total_read = 0
        hard_cap = min(MAX_ARTIFACT_BYTES, remaining_budget)
        while True:
            chunk = os.read(leaf_fd, HASH_CHUNK_BYTES)
            if not chunk:
                break
            total_read += len(chunk)
            if total_read > MAX_ARTIFACT_BYTES:
                return "too_large", total_read
            if total_read > hard_cap:
                return "hash_budget_exceeded", total_read
            hasher.update(chunk)

        if not expected_sha256:
            return "unhashed", total_read
        actual_hex = hasher.hexdigest().lower()
        if hmac.compare_digest(actual_hex, expected_sha256):
            return "verified", total_read
        return "hash_mismatch", total_read
    finally:
        if leaf_fd >= 0:
            try:
                os.close(leaf_fd)
            except OSError:
                pass
        if cur_fd >= 0:
            try:
                os.close(cur_fd)
            except OSError:
                pass


class CliReceiptsAuditor:
    """Strictly read-only integrity auditor for cli_agent_runs and fleet_receipts."""

    def __init__(
        self,
        db: CavalierDB,
        cli_agents: Any | None = None,
        *,
        media_dir: Path | None = None,
        media_dir_provider: Callable[[], Path] | None = None,
        extra_media_dirs: list[Path] | None = None,
        include_env_media_dirs: bool = False,
        active_runs_provider: Callable[[], list[str]] | None = None,
        max_concurrent_runs: int = MAX_CONCURRENT_RUNS,
    ) -> None:
        self.db = db
        self.cli_agents = cli_agents
        self.media_dir = media_dir if media_dir is not None else Path("data/media")
        self._media_dir_provider = media_dir_provider
        self._extra_media_dirs = list(extra_media_dirs) if extra_media_dirs is not None else []
        self._include_env_media_dirs = bool(include_env_media_dirs)
        self._active_runs_provider = active_runs_provider
        self._max_concurrent = max(1, int(max_concurrent_runs or MAX_CONCURRENT_RUNS))

    def _artifact_roots(self) -> list[Path]:
        primary = self._media_dir_provider() if self._media_dir_provider is not None else self.media_dir
        roots: list[Path] = [primary]
        for p in self._extra_media_dirs:
            if p not in roots:
                roots.append(p)
        if self._include_env_media_dirs:
            for raw in os.environ.get("CAVALIER_EXTRA_MEDIA_DIRS", "").split(":"):
                part = raw.strip()
                if part:
                    ep = Path(part).expanduser()
                    if ep not in roots:
                        roots.append(ep)
            fallback = os.environ.get("CAVALIER_FALLBACK_MEDIA_DIR", "").strip()
            if fallback:
                fp = Path(fallback).expanduser()
                if fp not in roots:
                    roots.append(fp)
        return roots

    def _get_active_run_ids(self) -> list[str]:
        if self._active_runs_provider is not None:
            return sorted(str(x) for x in self._active_runs_provider())
        if self.cli_agents is None:
            return []
        lock = getattr(self.cli_agents, "_lock", None)
        active_map = getattr(self.cli_agents, "_active", None)
        if not isinstance(active_map, dict):
            return []
        if lock is not None:
            with lock:
                return sorted(str(k) for k in active_map.keys())
        return sorted(str(k) for k in active_map.keys())

    def _verify_artifact(
        self,
        raw_name: str,
        raw_sha256: str,
        remaining_budget: int,
    ) -> tuple[str, int]:
        parts = _clean_rel_artifact_parts(raw_name)
        if parts is None:
            return "unsafe_path", 0
        sha_clean = str(raw_sha256 or "").strip().lower()
        expected_sha = sha_clean if _SHA256_RE.match(sha_clean) else ""
        if sha_clean and not expected_sha:
            return "invalid_sha256_format", 0

        roots = self._artifact_roots()
        for root in roots:
            status, hashed_bytes = _verify_artifact_in_root(
                root,
                parts,
                expected_sha,
                remaining_budget,
            )
            if status != "missing":
                return status, hashed_bytes
        return "missing", 0

    def audit(
        self,
        *,
        limit: Any = DEFAULT_LIMIT,
        now_utc: datetime | None = None,
    ) -> tuple[int, dict[str, Any]]:
        t0 = time.monotonic()
        clean_limit, lim_err = _validate_limit(limit)
        if lim_err is not None or clean_limit is None:
            return 400, {
                "ok": False,
                "error": "invalid_limit",
                "message": lim_err or "limit must be an integer between 1 and 100.",
            }

        anchor_utc = (
            now_utc.astimezone(timezone.utc)
            if now_utc is not None
            else datetime.now(timezone.utc)
        )

        active_ids_raw = self._get_active_run_ids()
        conn = self.db._connect()
        try:
            conn.execute("PRAGMA query_only = ON")

            runs_rows = conn.execute(
                """
                SELECT id, agent_id, workspace_slug, profile, case_id, timeout_secs,
                       status, exit_code, diff_truncated, receipt_id,
                       started_at, finished_at, elapsed_ms, created_at, updated_at
                FROM cli_agent_runs
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (clean_limit,),
            ).fetchall()

            running_count_row = conn.execute(
                "SELECT COUNT(*) AS c FROM cli_agent_runs WHERE UPPER(status) = 'RUNNING'"
            ).fetchone()
            db_running_count = int(running_count_row["c"]) if running_count_row else 0

            running_rows = conn.execute(
                """
                SELECT id, agent_id, workspace_slug, profile, case_id, timeout_secs,
                       status, exit_code, diff_truncated, receipt_id,
                       started_at, finished_at, elapsed_ms, created_at, updated_at
                FROM cli_agent_runs
                WHERE UPPER(status) = 'RUNNING'
                ORDER BY created_at ASC, id ASC
                LIMIT ?
                """,
                (MAX_RUNNING_SCAN,),
            ).fetchall()

            receipt_rows = conn.execute(
                """
                SELECT id, status, http_status, job_id, capability, source, run_id,
                       artifact_name, artifact_sha256, artifact_mime,
                       last_checked_at, created_at, updated_at
                FROM fleet_receipts
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (clean_limit,),
            ).fetchall()

            # Collect unique foreign references for exact existence checks against full tables.
            ref_run_ids = sorted({
                str(r["run_id"] or "").strip()
                for r in receipt_rows
                if str(r["run_id"] or "").strip()
            })
            existing_run_ids: set[str] = set()
            if ref_run_ids:
                ph = ",".join("?" for _ in ref_run_ids)
                existing_run_ids = {
                    str(row["id"])
                    for row in conn.execute(
                        f"SELECT id FROM cli_agent_runs WHERE id IN ({ph})",
                        ref_run_ids,
                    ).fetchall()
                }

            ref_case_ids = sorted({
                str(r["case_id"] or "").strip()
                for r in runs_rows
                if str(r["case_id"] or "").strip()
            })
            existing_case_ids: set[str] = set()
            if ref_case_ids:
                ph = ",".join("?" for _ in ref_case_ids)
                existing_case_ids = {
                    str(row["id"])
                    for row in conn.execute(
                        f"SELECT id FROM investigation_cases WHERE id IN ({ph})",
                        ref_case_ids,
                    ).fetchall()
                }

            ref_receipt_ids = sorted({
                str(r["receipt_id"] or "").strip()
                for r in runs_rows
                if str(r["receipt_id"] or "").strip()
            })
            existing_receipt_ids: set[str] = set()
            if ref_receipt_ids:
                ph = ",".join("?" for _ in ref_receipt_ids)
                existing_receipt_ids = {
                    str(row["id"])
                    for row in conn.execute(
                        f"SELECT id FROM fleet_receipts WHERE id IN ({ph})",
                        ref_receipt_ids,
                    ).fetchall()
                }
        finally:
            conn.close()

        issues: list[dict[str, Any]] = []

        # 1. Active slot count vs MAX_CONCURRENT_RUNS and DB RUNNING rows.
        active_set = set(active_ids_raw)
        db_running_ids_raw = [str(r["id"]) for r in running_rows]
        db_running_set = set(db_running_ids_raw)
        in_memory_only = sorted(_safe_entity_id(x) for x in (active_set - db_running_set))
        db_running_only = sorted(_safe_entity_id(x) for x in (db_running_set - active_set))
        slot_overflow = (len(active_set) > self._max_concurrent) or (db_running_count > self._max_concurrent)
        slot_mismatch = bool(in_memory_only or db_running_only or (db_running_count != len(active_set)))

        if slot_overflow:
            issues.append({
                "kind": "active_slot_overflow",
                "severity": "error",
                "entity_type": "cli_agent_pool",
                "entity_id": "concurrency_slots",
                "detail_code": "active_runs_exceed_max_concurrent",
                "active_count": len(active_set),
                "db_running_count": db_running_count,
                "max_concurrent": self._max_concurrent,
            })
        if slot_mismatch:
            issues.append({
                "kind": "active_slot_mismatch",
                "severity": "warn",
                "entity_type": "cli_agent_pool",
                "entity_id": "concurrency_slots",
                "detail_code": "in_memory_vs_db_running_mismatch",
                "active_count": len(active_set),
                "db_running_count": db_running_count,
            })

        # 2. RUNNING zombie runs past timeout_secs + 60s (check both audited window and all RUNNING rows).
        seen_zombie_ids: set[str] = set()
        zombie_runs = 0
        running_candidates = list(running_rows)
        seen_running_ids = {str(r["id"]) for r in running_candidates}
        for r in runs_rows:
            if str(r["status"] or "").strip().upper() == "RUNNING" and str(r["id"]) not in seen_running_ids:
                running_candidates.append(r)
                seen_running_ids.add(str(r["id"]))

        for r in running_candidates:
            rid = str(r["id"])
            if rid in seen_zombie_ids:
                continue
            try:
                timeout_secs = max(1, int(r["timeout_secs"] or DEFAULT_TIMEOUT_SECS))
            except (TypeError, ValueError):
                timeout_secs = DEFAULT_TIMEOUT_SECS
            start_dt = _parse_iso_utc(r["started_at"]) or _parse_iso_utc(r["created_at"])
            if start_dt is None:
                seen_zombie_ids.add(rid)
                zombie_runs += 1
                issues.append({
                    "kind": "zombie_run",
                    "severity": "error",
                    "entity_type": "cli_agent_run",
                    "entity_id": _safe_entity_id(rid),
                    "detail_code": "running_missing_timestamp",
                    "timeout_secs": timeout_secs,
                    "grace_secs": ZOMBIE_GRACE_SECS,
                })
                continue
            age_secs = (anchor_utc - start_dt).total_seconds()
            if age_secs > (timeout_secs + ZOMBIE_GRACE_SECS):
                seen_zombie_ids.add(rid)
                zombie_runs += 1
                issues.append({
                    "kind": "zombie_run",
                    "severity": "error",
                    "entity_type": "cli_agent_run",
                    "entity_id": _safe_entity_id(rid),
                    "detail_code": "running_past_timeout_grace",
                    "age_secs": int(age_secs),
                    "timeout_secs": timeout_secs,
                    "grace_secs": ZOMBIE_GRACE_SECS,
                })

        # 3. Orphan case_id and receipt_id references on audited cli_agent_runs.
        orphan_case_refs = 0
        orphan_receipt_refs = 0
        for r in runs_rows:
            run_safe_id = _safe_entity_id(r["id"])
            cid = str(r["case_id"] or "").strip()
            if cid and cid not in existing_case_ids:
                orphan_case_refs += 1
                issues.append({
                    "kind": "orphan_case_ref",
                    "severity": "warn",
                    "entity_type": "cli_agent_run",
                    "entity_id": run_safe_id,
                    "detail_code": "missing_investigation_case",
                    "ref_id": _safe_entity_id(cid),
                })
            rcpt_ref = str(r["receipt_id"] or "").strip()
            if rcpt_ref and rcpt_ref not in existing_receipt_ids:
                orphan_receipt_refs += 1
                issues.append({
                    "kind": "orphan_receipt_ref",
                    "severity": "warn",
                    "entity_type": "cli_agent_run",
                    "entity_id": run_safe_id,
                    "detail_code": "missing_fleet_receipt",
                    "ref_id": _safe_entity_id(rcpt_ref),
                })

        # 4. Audit fleet_receipts: orphan run_id, outcome_unknown, and bounded artifact integrity.
        orphan_run_refs = 0
        outcome_unknown_receipts = 0
        artifacts_checked = 0
        artifacts_verified = 0
        artifacts_missing = 0
        artifacts_hash_mismatch = 0
        artifacts_unhashed = 0
        artifacts_symlink_escapes = 0
        artifacts_unsafe_paths = 0
        artifacts_other_errors = 0
        remaining_hash_budget = MAX_TOTAL_HASH_BYTES

        for rec in receipt_rows:
            rcpt_safe_id = _safe_entity_id(rec["id"])
            ref_run = str(rec["run_id"] or "").strip()
            if ref_run and ref_run not in existing_run_ids:
                orphan_run_refs += 1
                issues.append({
                    "kind": "orphan_run_ref",
                    "severity": "error",
                    "entity_type": "fleet_receipt",
                    "entity_id": rcpt_safe_id,
                    "detail_code": "missing_cli_agent_run",
                    "ref_id": _safe_entity_id(ref_run),
                })

            rec_status = str(rec["status"] or "").strip().lower()
            if rec_status == "outcome_unknown":
                outcome_unknown_receipts += 1
                issues.append({
                    "kind": "outcome_unknown_receipt",
                    "severity": "warn",
                    "entity_type": "fleet_receipt",
                    "entity_id": rcpt_safe_id,
                    "detail_code": "receipt_outcome_unknown",
                })

            art_name = str(rec["artifact_name"] or "").strip()
            art_sha = str(rec["artifact_sha256"] or "").strip()
            if not art_name and art_sha:
                artifacts_checked += 1
                artifacts_other_errors += 1
                issues.append({
                    "kind": "artifact_metadata_incomplete",
                    "severity": "warn",
                    "entity_type": "fleet_receipt",
                    "entity_id": rcpt_safe_id,
                    "detail_code": "sha256_without_artifact_name",
                })
                continue
            if not art_name:
                continue

            artifacts_checked += 1
            art_status, hashed_bytes = self._verify_artifact(
                art_name,
                art_sha,
                remaining_hash_budget,
            )
            remaining_hash_budget = max(0, remaining_hash_budget - hashed_bytes)

            if art_status == "verified":
                artifacts_verified += 1
            elif art_status == "unhashed":
                artifacts_unhashed += 1
                issues.append({
                    "kind": "artifact_unhashed",
                    "severity": "warn",
                    "entity_type": "fleet_receipt",
                    "entity_id": rcpt_safe_id,
                    "detail_code": "artifact_missing_recorded_sha256",
                })
            elif art_status == "missing":
                artifacts_missing += 1
                issues.append({
                    "kind": "artifact_missing",
                    "severity": "error",
                    "entity_type": "fleet_receipt",
                    "entity_id": rcpt_safe_id,
                    "detail_code": "artifact_file_missing",
                })
            elif art_status == "hash_mismatch":
                artifacts_hash_mismatch += 1
                issues.append({
                    "kind": "artifact_hash_mismatch",
                    "severity": "error",
                    "entity_type": "fleet_receipt",
                    "entity_id": rcpt_safe_id,
                    "detail_code": "artifact_sha256_mismatch",
                })
            elif art_status == "symlink_escape":
                artifacts_symlink_escapes += 1
                issues.append({
                    "kind": "artifact_symlink_escape",
                    "severity": "error",
                    "entity_type": "fleet_receipt",
                    "entity_id": rcpt_safe_id,
                    "detail_code": "symlink_escape",
                })
            elif art_status == "unsafe_path":
                artifacts_unsafe_paths += 1
                issues.append({
                    "kind": "artifact_unsafe_path",
                    "severity": "error",
                    "entity_type": "fleet_receipt",
                    "entity_id": rcpt_safe_id,
                    "detail_code": "unsafe_artifact_reference",
                })
            elif art_status == "hash_budget_exceeded":
                artifacts_other_errors += 1
                issues.append({
                    "kind": "artifact_hash_skipped",
                    "severity": "warn",
                    "entity_type": "fleet_receipt",
                    "entity_id": rcpt_safe_id,
                    "detail_code": "hash_budget_exceeded",
                })
            else:
                artifacts_other_errors += 1
                issues.append({
                    "kind": "artifact_integrity_error",
                    "severity": "error",
                    "entity_type": "fleet_receipt",
                    "entity_id": rcpt_safe_id,
                    "detail_code": art_status,
                })

        n_errors = sum(1 for item in issues if item.get("severity") == "error")
        n_warns = sum(1 for item in issues if item.get("severity") == "warn")
        if n_errors > 0:
            overall_status = "issues_found"
        elif n_warns > 0:
            overall_status = "degraded"
        else:
            overall_status = "ok"

        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 3)
        payload: dict[str, Any] = {
            "ok": True,
            "read_only": True,
            "zero_writes": True,
            "status": overall_status,
            "limit": clean_limit,
            "audited_at_utc": anchor_utc.isoformat(),
            "active_slots": {
                "active_count": len(active_set),
                "max_concurrent": self._max_concurrent,
                "db_running_count": db_running_count,
                "slot_overflow": slot_overflow,
                "slot_mismatch": slot_mismatch,
                "in_memory_only_ids": in_memory_only,
                "db_running_only_ids": db_running_only,
            },
            "summary": {
                "runs_audited": len(runs_rows),
                "receipts_audited": len(receipt_rows),
                "zombie_runs": zombie_runs,
                "orphan_run_refs": orphan_run_refs,
                "orphan_case_refs": orphan_case_refs,
                "orphan_receipt_refs": orphan_receipt_refs,
                "outcome_unknown_receipts": outcome_unknown_receipts,
                "artifacts_checked": artifacts_checked,
                "artifacts_verified": artifacts_verified,
                "artifacts_missing": artifacts_missing,
                "artifacts_hash_mismatch": artifacts_hash_mismatch,
                "artifacts_unhashed": artifacts_unhashed,
                "artifacts_symlink_escapes": artifacts_symlink_escapes,
                "artifacts_unsafe_paths": artifacts_unsafe_paths,
                "artifacts_other_errors": artifacts_other_errors,
                "issue_counts": {
                    "error": n_errors,
                    "warn": n_warns,
                },
            },
            "issues": issues,
            "elapsed_ms": elapsed_ms,
        }
        return 200, payload
