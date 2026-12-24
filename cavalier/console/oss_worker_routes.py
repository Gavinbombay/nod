"""OSS PR queue and worker route helper."""

from __future__ import annotations

from typing import Any

from .db import CavalierDB


def list_oss_queue(db: CavalierDB) -> dict[str, Any]:
    items = db.list_comms(limit=50)
    return {"ok": True, "items": [i for i in items if i.get("platform") == "github"]}
