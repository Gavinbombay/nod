"""Core shared modules for Cavalier console and bridge services."""

from .config import (
    CavalierConfig,
    load_persona,
    persona_github_owner,
    persona_handle,
    persona_hf_owner,
    public_persona_view,
)
from .halt import HaltManager
from .http_pool import LoopbackClient, parallel_fetch
from .metrics import MetricsLogger
from .preflight import inspect_image_dimensions, run_preflight
from .router import HttpRouter, RequestContext, RouteSpec
from .shaker import BurstGovernor, ShakerScheduler

__all__ = [
    "BurstGovernor",
    "CavalierConfig",
    "HaltManager",
    "HttpRouter",
    "LoopbackClient",
    "MetricsLogger",
    "RequestContext",
    "RouteSpec",
    "ShakerScheduler",
    "inspect_image_dimensions",
    "load_persona",
    "parallel_fetch",
    "persona_github_owner",
    "persona_handle",
    "persona_hf_owner",
    "public_persona_view",
    "run_preflight",
]
