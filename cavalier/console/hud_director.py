"""In-memory HUD director state for Agent-to-Workbench presentations."""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any


class HudDirector:
    """Thread-safe ephemeral state store for cards, focus nodes, and media cues."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {
            "active": False,
            "kind": "",
            "title": "",
            "payload": {},
            "updated_at": "",
        }

    def direct(self, payload: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._state = {
                "active": True,
                "kind": str(payload.get("kind") or payload.get("tool") or "card"),
                "title": str(payload.get("title") or "")[:160],
                "payload": dict(payload),
                "updated_at": now,
            }
            return dict(self._state)

    def clear(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._state = {"active": False, "kind": "", "title": "", "payload": {}, "updated_at": now}
            return dict(self._state)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)
