"""Shared fail-closed HALT manager backed by SQLite and optional flag file."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class HaltManager:
    """Authoritative fail-closed HALT state shared across console, bridge, and Nod.

    When neither db_path nor halt_file is configured, returns False (standalone default).
    Once configured, any unreadable DB, query failure, or flag value of "1" fails closed
    and reports halted=True.
    """

    def __init__(
        self,
        db_path: Path | str | None = None,
        halt_file: Path | str | None = None,
    ) -> None:
        self.db_path = Path(db_path) if db_path else None
        self.halt_file = Path(halt_file) if halt_file else None

    def is_halted(self) -> bool:
        if self.halt_file is not None:
            try:
                if self.halt_file.exists():
                    val = self.halt_file.read_text(encoding="utf-8").strip()
                    if val == "1":
                        return True
            except OSError:
                return True

        if self.db_path is None:
            return False

        if not self.db_path.is_file():
            return True

        try:
            conn = sqlite3.connect(
                f"file:{self.db_path}?mode=ro",
                uri=True,
                timeout=3.0,
            )
            try:
                row = conn.execute(
                    "SELECT value FROM system_state WHERE key = ?",
                    ("halted",),
                ).fetchone()
                if row is None:
                    return False
                return str(row[0]).strip() == "1"
            finally:
                conn.close()
        except sqlite3.Error:
            return True
        except OSError:
            return True

    def state(self) -> dict[str, Any]:
        halted = self.is_halted()
        reason = ""
        updated_at = ""
        if self.db_path is not None and self.db_path.is_file():
            try:
                conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=3.0)
                try:
                    rows = conn.execute(
                        "SELECT key, value, updated_at FROM system_state WHERE key IN (?, ?)",
                        ("halted", "halt_reason"),
                    ).fetchall()
                    for k, v, u in rows:
                        if k == "halted":
                            updated_at = str(u or "")
                        elif k == "halt_reason":
                            reason = str(v or "")
                finally:
                    conn.close()
            except (sqlite3.Error, OSError):
                reason = "halt_state_unreadable_fail_closed"
        return {
            "halted": halted,
            "reason": reason,
            "updated_at": updated_at,
        }

    def set_halted(self, halted: bool, reason: str = "") -> dict[str, Any]:
        now = _utc_now_iso()
        flag_val = "1" if halted else "0"
        if self.db_path is not None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.db_path), timeout=5.0)
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS system_state (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO system_state (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                    """,
                    ("halted", flag_val, now),
                )
                conn.execute(
                    """
                    INSERT INTO system_state (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                    """,
                    ("halt_reason", reason.strip()[:240], now),
                )
                conn.commit()
            finally:
                conn.close()

        if self.halt_file is not None:
            self.halt_file.parent.mkdir(parents=True, exist_ok=True)
            if halted:
                fd = os.open(str(self.halt_file), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                try:
                    os.write(fd, b"1\n")
                finally:
                    os.close(fd)
            else:
                try:
                    self.halt_file.unlink()
                except FileNotFoundError:
                    pass

        return {"halted": bool(halted), "reason": reason.strip()[:240], "updated_at": now}
