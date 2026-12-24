"""Focus board and daily goals manager."""

from __future__ import annotations

from typing import Any

from .db import CavalierDB


def get_focus_board(db: CavalierDB) -> dict[str, Any]:
    return {
        "ok": True,
        "goals": db.list_goals(),
        "priorities": db.list_project_priorities(),
    }
