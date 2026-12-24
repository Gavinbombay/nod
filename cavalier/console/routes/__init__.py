"""Modular HTTP route registration for Cavalier Console."""

from __future__ import annotations

from typing import Any

from . import auth, comms, hud, metrics, nod, ops, social


def register_all_routes(app: Any) -> None:
    auth.register(app)
    social.register(app)
    metrics.register(app)
    nod.register(app)
    ops.register(app)
    comms.register(app)
    hud.register(app)
