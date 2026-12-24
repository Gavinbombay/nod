"""Hardware, grant, and opportunity hunts hub."""

from __future__ import annotations

from typing import Any

from .db import CavalierDB


def list_hunts(db: CavalierDB) -> dict[str, Any]:
    return {"ok": True, "opportunities": db.list_opportunities()}
