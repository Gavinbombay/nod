"""Persona-driven playbook hub exposing public rules without leaking banned_terms."""

from __future__ import annotations

from typing import Any

from ..core.config import public_persona_view


def build_public_playbook(persona: dict[str, Any], *, recent_links_today: int = 0) -> dict[str, Any]:
    """Return safe playbook rules, repeat targets, and verified receipt summaries."""
    pub = public_persona_view(persona)
    rules = pub.get("brand_rules") or {}
    receipts_out = []
    for rec in persona.get("receipts") or []:
        if isinstance(rec, dict):
            receipts_out.append({
                "id": str(rec.get("id") or ""),
                "claim": str(rec.get("claim") or rec.get("value") or ""),
                "source": str(rec.get("source") or ""),
                "verified": bool(rec.get("verified", True)),
                "tags": list(rec.get("tags") or []),
            })
        elif isinstance(rec, str) and rec.strip():
            receipts_out.append({"id": "", "claim": rec.strip(), "source": "", "verified": True, "tags": []})

    link_cap = int(rules.get("link_drop_daily_cap") or 2)
    return {
        "ok": True,
        "persona": pub,
        "handle": pub["handle"],
        "display_name": pub["display_name"],
        "repeat_targets": pub["repeat_targets"],
        "brand_rules": rules,
        "receipts": receipts_out,
        "link_drop_cap": {
            "used_today": int(recent_links_today),
            "daily_cap": link_cap,
            "remaining": max(0, link_cap - int(recent_links_today)),
        },
    }
