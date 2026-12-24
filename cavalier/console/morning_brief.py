"""Compact Morning Command Brief synthesized from DB counts and health probes."""

from __future__ import annotations

from typing import Any

from .db import CavalierDB


def build_morning_brief(db: CavalierDB, *, halted: bool = False) -> dict[str, Any]:
    counts = db.counts()
    approvals = db.list_social_items(bucket="approvals", limit=20)
    return {
        "ok": True,
        "halted": halted,
        "counts": counts,
        "pending_approvals": len(approvals),
        "summary": (
            "System is halted."
            if halted
            else f"{len(approvals)} waiting operator approval, {counts.get('social_items', 0)} tracked social items."
        ),
    }
