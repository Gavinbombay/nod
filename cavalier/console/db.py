"""SQLite storage layer preserving 100% live cavalier.db schema compatibility."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..core.metrics import SCHEMA_SQL as METRICS_SCHEMA_SQL


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


CORE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    action TEXT NOT NULL,
    target_id TEXT,
    detail TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    backend TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    latency_ms INTEGER,
    created_at TEXT NOT NULL,
    thinking_json TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS comms_items (
    id TEXT PRIMARY KEY,
    is_sample INTEGER NOT NULL DEFAULT 0,
    platform TEXT NOT NULL,
    source_type TEXT NOT NULL,
    author_handle TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    source_title TEXT NOT NULL,
    source_body TEXT NOT NULL,
    draft_text TEXT NOT NULL,
    attachments_json TEXT NOT NULL DEFAULT '[]',
    context_type TEXT NOT NULL DEFAULT 'general',
    status TEXT NOT NULL DEFAULT 'PENDING',
    provenance_tags_json TEXT NOT NULL DEFAULT '[]',
    approval_receipt_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    project_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    date_nst TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dispatch_queue (
    id TEXT PRIMARY KEY,
    source_comms_id TEXT,
    platform TEXT NOT NULL,
    target_ref TEXT NOT NULL,
    body TEXT NOT NULL,
    attachments_json TEXT NOT NULL DEFAULT '[]',
    context_type TEXT NOT NULL DEFAULT 'general',
    schedule_mode TEXT NOT NULL DEFAULT 'STAGE_DRY_RUN',
    scheduled_for TEXT,
    status TEXT NOT NULL DEFAULT 'STAGED_DRY_RUN',
    cartridge_id TEXT NOT NULL DEFAULT 'diffuser/default',
    receipt_id TEXT NOT NULL,
    preflight_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS opportunities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'giveaway',
    rank INTEGER NOT NULL DEFAULT 50,
    prize TEXT NOT NULL DEFAULT '',
    deadline_nst TEXT NOT NULL DEFAULT '',
    eligibility TEXT NOT NULL DEFAULT '',
    official_url TEXT NOT NULL DEFAULT '',
    rules_url TEXT NOT NULL DEFAULT '',
    rules_verified INTEGER NOT NULL DEFAULT 0,
    identity_track TEXT NOT NULL DEFAULT 'personal',
    status TEXT NOT NULL DEFAULT 'new',
    blocker TEXT NOT NULL DEFAULT '',
    next_step TEXT NOT NULL DEFAULT '',
    niche_fit TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    source_query TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS project_priorities (
    project_id TEXT PRIMARY KEY,
    lane TEXT NOT NULL DEFAULT 'watching',
    priority TEXT NOT NULL DEFAULT 'P2',
    owner_lane TEXT NOT NULL DEFAULT 'agent',
    blocker TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS social_items (
    id TEXT PRIMARY KEY,
    platform TEXT NOT NULL DEFAULT 'x',
    kind TEXT NOT NULL DEFAULT 'comment',
    external_id TEXT UNIQUE,
    author_handle TEXT NOT NULL DEFAULT '',
    author_name TEXT NOT NULL DEFAULT '',
    source_text TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    parent_url TEXT NOT NULL DEFAULT '',
    source_created_at TEXT NOT NULL DEFAULT '',
    user_reply TEXT NOT NULL DEFAULT '',
    proofed_reply TEXT NOT NULL DEFAULT '',
    proof_notes_json TEXT NOT NULL DEFAULT '[]',
    proof_preflight_json TEXT NOT NULL DEFAULT '{}',
    laya_verdict_json TEXT NOT NULL DEFAULT '{}',
    final_text TEXT NOT NULL DEFAULT '',
    media_path TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'INBOX',
    scheduled_at_utc TEXT NOT NULL DEFAULT '',
    scheduled_delta_secs INTEGER NOT NULL DEFAULT 0,
    shipped_at_utc TEXT NOT NULL DEFAULT '',
    live_url TEXT NOT NULL DEFAULT '',
    proof_screenshot TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    niche_tag TEXT NOT NULL DEFAULT '',
    scout_score INTEGER NOT NULL DEFAULT 0,
    scout_angle TEXT NOT NULL DEFAULT '',
    metrics_json TEXT NOT NULL DEFAULT '{}',
    laya_label TEXT NOT NULL DEFAULT '',
    laya_ms INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS system_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS x_live_posts (
    url TEXT PRIMARY KEY,
    posted_at TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    synced_at TEXT NOT NULL
);
"""

# Safe additive migrations checked against PRAGMA table_info().
SOCIAL_EXTRA_COLUMNS = (
    ("format_kind", "TEXT NOT NULL DEFAULT 'post'"),
    ("article_title", "TEXT NOT NULL DEFAULT ''"),
    ("cover_path", "TEXT NOT NULL DEFAULT ''"),
)


def _safe_json(val: Any, fallback: Any) -> Any:
    if isinstance(val, (dict, list)):
        return val
    if not val:
        return fallback
    try:
        return json.loads(str(val))
    except json.JSONDecodeError:
        return fallback


SAFE_NON_PIN_SOCIAL_STATUSES = frozenset({"INBOX", "SCOUT", "DRAFTING", "SAVED", "WAITING_OPERATOR"})
PRIVILEGED_SOCIAL_STATUSES = frozenset({"QUEUED", "SCHEDULED", "SHAKER_QUEUED", "SHIPPED", "APPROVED"})
SENSITIVE_SOCIAL_FIELDS = (
    "proof_preflight", "proof_preflight_json",
    "laya_verdict", "laya_verdict_json",
    "approval_receipt", "approval_receipt_json",
    "final_text", "shipped_at_utc", "live_url",
)


def _sanitize_social_payload(payload: dict[str, Any], *, allow_privileged: bool = False) -> dict[str, Any]:
    clean = dict(payload)
    kind = str(clean.get("kind") or "studio").strip().lower()
    raw_status = str(clean.get("status") or ("SCOUT" if kind == "scout" else ("INBOX" if kind in ("comment", "mention", "reply") else "SAVED"))).strip().upper()
    if not allow_privileged:
        for k in SENSITIVE_SOCIAL_FIELDS:
            clean.pop(k, None)
        if raw_status not in SAFE_NON_PIN_SOCIAL_STATUSES:
            raw_status = "SCOUT" if kind == "scout" else ("INBOX" if kind in ("comment", "mention", "reply") else "SAVED")
    clean["status"] = raw_status
    return clean


class CavalierDB:
    """Thread-safe SQLite repository with idempotent additive migrations."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(CORE_SCHEMA_SQL)
            conn.executescript(METRICS_SCHEMA_SQL)
            cols = {
                str(r[1])
                for r in conn.execute("PRAGMA table_info(social_items)").fetchall()
            }
            for col_name, col_def in SOCIAL_EXTRA_COLUMNS:
                if col_name not in cols:
                    conn.execute(f"ALTER TABLE social_items ADD COLUMN {col_name} {col_def}")
            conn.commit()
        finally:
            conn.close()

    # System state & audit
    def get_state(self, key: str, default: str = "") -> str:
        conn = self._connect()
        try:
            row = conn.execute("SELECT value FROM system_state WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default
        finally:
            conn.close()

    def set_state(self, key: str, value: str) -> None:
        now = utc_now_iso()
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO system_state (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (key, str(value), now),
            )
            conn.commit()
        finally:
            conn.close()

    def is_halted(self) -> bool:
        return self.get_state("halted", "0").strip() == "1"

    def audit(self, action: str, target_id: str | None, detail: str) -> None:
        conn = self._connect()
        try:
            conn.execute(
                "INSERT INTO audit_log (ts, action, target_id, detail) VALUES (?, ?, ?, ?)",
                (utc_now_iso(), str(action), str(target_id) if target_id else None, str(detail)[:1000]),
            )
            conn.commit()
        finally:
            conn.close()

    def list_audit(self, limit: int = 80) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT id, ts, action, target_id, detail FROM audit_log ORDER BY id DESC LIMIT ?",
                (max(1, min(500, int(limit))),),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    # Social items
    def _row_to_social(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["proof_notes"] = _safe_json(d.get("proof_notes_json"), [])
        d["proof_preflight"] = _safe_json(d.get("proof_preflight_json"), {})
        d["laya_verdict"] = _safe_json(d.get("laya_verdict_json"), {})
        d["metrics"] = _safe_json(d.get("metrics_json"), {})
        d.setdefault("format_kind", "post")
        d.setdefault("article_title", "")
        d.setdefault("cover_path", "")
        return d

    def list_social_items(self, bucket: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        cap = max(1, min(1000, int(limit)))
        where = ""
        params: list[Any] = []
        if bucket == "inbox":
            where = "WHERE status IN ('INBOX','DRAFTING','PROOFED','WAITING_OPERATOR') AND kind IN ('comment','mention','reply')"
        elif bucket == "scout":
            where = "WHERE kind = 'scout' AND status NOT IN ('ARCHIVED','PASSED','SHIPPED')"
        elif bucket == "studio":
            where = "WHERE kind = 'studio' AND status NOT IN ('ARCHIVED','SHIPPED')"
        elif bucket == "queue":
            where = "WHERE status IN ('QUEUED','SCHEDULED','SHAKER_QUEUED')"
        elif bucket == "shipped":
            where = "WHERE status = 'SHIPPED'"
        elif bucket == "approvals":
            where = "WHERE status = 'WAITING_OPERATOR'"
        conn = self._connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM social_items {where} ORDER BY updated_at DESC LIMIT ?",
                (*params, cap),
            ).fetchall()
            return [self._row_to_social(r) for r in rows]
        finally:
            conn.close()

    def get_social_item(self, item_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM social_items WHERE id = ?", (item_id,)).fetchone()
            return self._row_to_social(row) if row else None
        finally:
            conn.close()

    def create_social_item(self, payload: dict[str, Any], *, allow_privileged: bool = False) -> dict[str, Any]:
        clean = _sanitize_social_payload(payload, allow_privileged=allow_privileged)
        now = utc_now_iso()
        item_id = str(clean.get("id") or f"soc-{uuid.uuid4().hex[:12]}")
        ext_id = clean.get("external_id") or None
        fmt = str(clean.get("format_kind") or "post").strip().lower()
        if fmt not in ("post", "thread", "article", "video", "reply"):
            fmt = "post"
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO social_items (
                    id, platform, kind, external_id, author_handle, author_name,
                    source_text, source_url, parent_url, source_created_at,
                    user_reply, proofed_reply, proof_notes_json, proof_preflight_json,
                    laya_verdict_json, final_text, media_path, status,
                    scheduled_at_utc, scheduled_delta_secs, niche_tag, scout_score,
                    scout_angle, metrics_json, format_kind, article_title, cover_path,
                    created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    item_id,
                    str(clean.get("platform") or "x"),
                    str(clean.get("kind") or "studio"),
                    ext_id,
                    str(clean.get("author_handle") or ""),
                    str(clean.get("author_name") or ""),
                    str(clean.get("source_text") or ""),
                    str(clean.get("source_url") or ""),
                    str(clean.get("parent_url") or ""),
                    str(clean.get("source_created_at") or ""),
                    str(clean.get("user_reply") or clean.get("text") or ""),
                    str(clean.get("proofed_reply") or ""),
                    json.dumps(clean.get("proof_notes") or []),
                    json.dumps(clean.get("proof_preflight") or {}),
                    json.dumps(clean.get("laya_verdict") or {}),
                    str(clean.get("final_text") or ""),
                    str(clean.get("media_path") or ""),
                    str(clean.get("status") or "SAVED"),
                    str(clean.get("scheduled_at_utc") or ""),
                    int(clean.get("scheduled_delta_secs") or 0),
                    str(clean.get("niche_tag") or ""),
                    int(clean.get("scout_score") or 0),
                    str(clean.get("scout_angle") or ""),
                    json.dumps(clean.get("metrics") or {}),
                    fmt,
                    str(clean.get("article_title") or ""),
                    str(clean.get("cover_path") or ""),
                    now,
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return self.get_social_item(item_id) or {"id": item_id}

    def ingest_social_items(self, items: list[dict[str, Any]], *, allow_privileged: bool = False) -> dict[str, Any]:
        inserted = 0
        skipped = 0
        for raw in items:
            if not isinstance(raw, dict):
                continue
            ext_id = raw.get("external_id")
            if ext_id:
                conn = self._connect()
                try:
                    exists = conn.execute("SELECT 1 FROM social_items WHERE external_id = ?", (str(ext_id),)).fetchone()
                finally:
                    conn.close()
                if exists:
                    skipped += 1
                    continue
            self.create_social_item(raw, allow_privileged=allow_privileged)
            inserted += 1
        return {"inserted": inserted, "skipped": skipped}

    def update_social_item(self, item_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "user_reply", "proofed_reply", "proof_notes_json", "proof_preflight_json",
            "laya_verdict_json", "final_text", "media_path", "status",
            "scheduled_at_utc", "scheduled_delta_secs", "shipped_at_utc",
            "live_url", "proof_screenshot", "error_message", "niche_tag",
            "scout_score", "scout_angle", "metrics_json", "laya_label", "laya_ms",
            "format_kind", "article_title", "cover_path",
        }
        sets: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k in allowed:
                sets.append(f"{k} = ?")
                vals.append(v)
        if not sets:
            return self.get_social_item(item_id)
        sets.append("updated_at = ?")
        vals.append(utc_now_iso())
        vals.append(item_id)
        conn = self._connect()
        try:
            conn.execute(f"UPDATE social_items SET {', '.join(sets)} WHERE id = ?", vals)
            conn.commit()
        finally:
            conn.close()
        return self.get_social_item(item_id)

    def bulk_archive_social(self, item_ids: list[str], status: str = "ARCHIVED") -> int:
        if status != "ARCHIVED":
            raise ValueError("bulk_archive_social only permits status='ARCHIVED'")
        ids = [str(i).strip() for i in item_ids if str(i).strip()]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        conn = self._connect()
        try:
            cur = conn.execute(
                f"UPDATE social_items SET status = ?, updated_at = ? WHERE id IN ({placeholders})",
                ("ARCHIVED", utc_now_iso(), *ids),
            )
            conn.commit()
            return int(cur.rowcount)
        finally:
            conn.close()

    def pass_scout_items(self, item_ids: list[str]) -> int:
        ids = [str(i).strip() for i in item_ids if str(i).strip()]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        conn = self._connect()
        try:
            cur = conn.execute(
                f"UPDATE social_items SET status = 'PASSED', updated_at = ? WHERE kind = 'scout' AND id IN ({placeholders})",
                (utc_now_iso(), *ids),
            )
            conn.commit()
            return int(cur.rowcount)
        finally:
            conn.close()

    def count_recent_links_today(self) -> int:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT final_text, user_reply FROM social_items WHERE status IN ('SHIPPED','QUEUED','SCHEDULED') AND updated_at >= ?",
                (today,),
            ).fetchall()
            return sum(1 for r in rows if "http://" in (r["final_text"] or r["user_reply"] or "") or "https://" in (r["final_text"] or r["user_reply"] or ""))
        finally:
            conn.close()

    def check_duplicate_text(self, text: str) -> dict[str, Any]:
        needle = " ".join((text or "").lower().split())[:120]
        if not needle:
            return {"duplicate": False, "matches": []}
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT url, text, posted_at FROM x_live_posts ORDER BY synced_at DESC LIMIT 100"
            ).fetchall()
            matches = [
                dict(r)
                for r in rows
                if needle[:40] in " ".join((r["text"] or "").lower().split())
            ]
            return {"duplicate": len(matches) > 0, "matches": matches[:5]}
        finally:
            conn.close()

    def upsert_live_posts(self, posts: list[dict[str, Any]]) -> int:
        now = utc_now_iso()
        conn = self._connect()
        count = 0
        try:
            for p in posts:
                url = str(p.get("url") or "").strip()
                if not url:
                    continue
                conn.execute(
                    """
                    INSERT INTO x_live_posts (url, posted_at, text, synced_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(url) DO UPDATE SET posted_at=excluded.posted_at, text=excluded.text, synced_at=excluded.synced_at
                    """,
                    (url, str(p.get("posted_at") or ""), str(p.get("text") or ""), now),
                )
                count += 1
            conn.commit()
            return count
        finally:
            conn.close()

    # Comms & dispatch
    def list_comms(self, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            if status:
                rows = conn.execute(
                    "SELECT * FROM comms_items WHERE status = ? ORDER BY updated_at DESC LIMIT ?",
                    (status, max(1, min(500, int(limit)))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM comms_items ORDER BY updated_at DESC LIMIT ?",
                    (max(1, min(500, int(limit))),),
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def upsert_comms(self, payload: dict[str, Any], *, restrict_ingest: bool = False) -> dict[str, Any]:
        now = utc_now_iso()
        cid = str(payload.get("id") or f"cm-{uuid.uuid4().hex[:10]}")
        req_status = str(payload.get("status") or "PENDING").strip().upper()
        receipt = payload.get("approval_receipt")
        if restrict_ingest:
            if req_status not in ("PENDING", "WAITING_OPERATOR"):
                req_status = "PENDING"
            receipt = None
        conn = self._connect()
        try:
            if restrict_ingest:
                conn.execute(
                    """
                    INSERT INTO comms_items (
                        id, is_sample, platform, source_type, author_handle,
                        source_ref, source_title, source_body, draft_text,
                        attachments_json, context_type, status, provenance_tags_json,
                        approval_receipt_json, created_at, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET
                        draft_text=CASE
                            WHEN comms_items.status IN ('APPROVED','DISMISSED','ARCHIVED') THEN comms_items.draft_text
                            ELSE excluded.draft_text
                        END,
                        status=CASE
                            WHEN comms_items.status IN ('APPROVED','DISMISSED','ARCHIVED') THEN comms_items.status
                            ELSE excluded.status
                        END,
                        updated_at=CASE
                            WHEN comms_items.status IN ('APPROVED','DISMISSED','ARCHIVED') THEN comms_items.updated_at
                            ELSE excluded.updated_at
                        END
                    """,
                    (
                        cid,
                        int(bool(payload.get("is_sample", False))),
                        str(payload.get("platform") or "github"),
                        str(payload.get("source_type") or "issue"),
                        str(payload.get("author_handle") or ""),
                        str(payload.get("source_ref") or ""),
                        str(payload.get("source_title") or ""),
                        str(payload.get("source_body") or ""),
                        str(payload.get("draft_text") or ""),
                        json.dumps(payload.get("attachments") or []),
                        str(payload.get("context_type") or "general"),
                        req_status,
                        json.dumps(payload.get("provenance_tags") or []),
                        None,
                        now,
                        now,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO comms_items (
                        id, is_sample, platform, source_type, author_handle,
                        source_ref, source_title, source_body, draft_text,
                        attachments_json, context_type, status, provenance_tags_json,
                        approval_receipt_json, created_at, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET
                        draft_text=excluded.draft_text,
                        status=excluded.status,
                        updated_at=excluded.updated_at
                    """,
                    (
                        cid,
                        int(bool(payload.get("is_sample", False))),
                        str(payload.get("platform") or "github"),
                        str(payload.get("source_type") or "issue"),
                        str(payload.get("author_handle") or ""),
                        str(payload.get("source_ref") or ""),
                        str(payload.get("source_title") or ""),
                        str(payload.get("source_body") or ""),
                        str(payload.get("draft_text") or ""),
                        json.dumps(payload.get("attachments") or []),
                        str(payload.get("context_type") or "general"),
                        req_status,
                        json.dumps(payload.get("provenance_tags") or []),
                        json.dumps(receipt) if receipt else None,
                        now,
                        now,
                    ),
                )
            conn.commit()
            row = conn.execute("SELECT * FROM comms_items WHERE id = ?", (cid,)).fetchone()
            return dict(row) if row else {"id": cid}
        finally:
            conn.close()

    def list_dispatch(self, limit: int = 100) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM dispatch_queue ORDER BY created_at DESC LIMIT ?",
                (max(1, min(500, int(limit))),),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    # Chat history
    def append_chat(self, role: str, content: str, *, backend: str = "", model: str = "", latency_ms: int | None = None, thinking: Any = None) -> dict[str, Any]:
        now = utc_now_iso()
        tj = json.dumps(thinking) if thinking else ""
        conn = self._connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO chat_messages (role, content, backend, model, latency_ms, created_at, thinking_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (str(role), str(content), str(backend), str(model), latency_ms, now, tj),
            )
            conn.commit()
            return {"id": cur.lastrowid, "role": role, "content": content, "created_at": now}
        finally:
            conn.close()

    def list_chat(self, limit: int = 60) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM chat_messages ORDER BY id DESC LIMIT ?",
                (max(1, min(200, int(limit))),),
            ).fetchall()
            out = [dict(r) for r in reversed(rows)]
            return out
        finally:
            conn.close()

    # Goals & hunts
    def list_goals(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM daily_goals ORDER BY id DESC LIMIT 100").fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def add_goal(self, title: str, project_id: str = "", date_nst: str = "") -> dict[str, Any]:
        now = utc_now_iso()
        d = date_nst or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        conn = self._connect()
        try:
            cur = conn.execute(
                "INSERT INTO daily_goals (title, project_id, status, date_nst, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                (title.strip()[:240], project_id.strip()[:80], "open", d, now, now),
            )
            conn.commit()
            return {"id": cur.lastrowid, "title": title.strip()[:240], "status": "open", "date_nst": d}
        finally:
            conn.close()

    def update_goal_status(self, goal_id: int, status: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            conn.execute(
                "UPDATE daily_goals SET status = ?, updated_at = ? WHERE id = ?",
                (status, utc_now_iso(), int(goal_id)),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM daily_goals WHERE id = ?", (int(goal_id),)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def list_opportunities(self, limit: int = 100) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM opportunities ORDER BY rank ASC, updated_at DESC LIMIT ?",
                (max(1, min(300, int(limit))),),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def upsert_opportunity(self, payload: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        slug = str(payload.get("slug") or f"opp-{uuid.uuid4().hex[:8]}").strip()
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO opportunities (
                    slug, title, category, rank, prize, deadline_nst, eligibility,
                    official_url, rules_url, rules_verified, identity_track, status,
                    blocker, next_step, niche_fit, notes, source_query, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(slug) DO UPDATE SET
                    title=excluded.title,
                    status=excluded.status,
                    notes=excluded.notes,
                    updated_at=excluded.updated_at
                """,
                (
                    slug,
                    str(payload.get("title") or slug),
                    str(payload.get("category") or "giveaway"),
                    int(payload.get("rank") or 50),
                    str(payload.get("prize") or ""),
                    str(payload.get("deadline_nst") or ""),
                    str(payload.get("eligibility") or ""),
                    str(payload.get("official_url") or ""),
                    str(payload.get("rules_url") or ""),
                    int(bool(payload.get("rules_verified", False))),
                    str(payload.get("identity_track") or "personal"),
                    str(payload.get("status") or "new"),
                    str(payload.get("blocker") or ""),
                    str(payload.get("next_step") or ""),
                    str(payload.get("niche_fit") or ""),
                    str(payload.get("notes") or ""),
                    str(payload.get("source_query") or ""),
                    now,
                    now,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM opportunities WHERE slug = ?", (slug,)).fetchone()
            return dict(row) if row else {"slug": slug}
        finally:
            conn.close()

    def list_project_priorities(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM project_priorities ORDER BY priority ASC, project_id ASC").fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def counts(self) -> dict[str, int]:
        conn = self._connect()
        try:
            out: dict[str, int] = {}
            for tbl in ("social_items", "comms_items", "dispatch_queue", "audit_log", "chat_messages", "opportunities", "daily_goals", "x_live_posts"):
                out[tbl] = int(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
            return out
        finally:
            conn.close()
