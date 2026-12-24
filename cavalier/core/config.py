"""Centralized environment-driven configuration and persona loader."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_TIMEZONE = "America/St_Johns"


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_path(name: str, default: Path) -> Path:
    raw = os.environ.get(name, "").strip()
    return Path(raw).expanduser() if raw else default


def _default_persona() -> dict[str, Any]:
    return {
        "handle": "@example_builder",
        "display_name": "Example Builder",
        "github_owner": "",
        "hf_owner": "",
        "timezone": DEFAULT_TIMEZONE,
        "brand_rules": {
            "max_images_per_x_post": 1,
            "preferred_x_aspect": "16:9",
            "article_cover_width": 1500,
            "article_cover_height": 600,
            "article_cover_aspect": "5:2",
            "link_drop_daily_cap": 2,
            "bug_image_names": ["bug.png"],
            "no_typographic_dashes": True,
        },
        "repeat_targets": [],
        "skip_authors": [],
        "banned_terms": [],
        "receipts": [],
        "metrics_milestones": {
            "x_followers": [100, 250, 500, 1000, 5000, 10000],
            "github_stars": [10, 50, 100, 500, 1000],
            "hf_downloads": [100, 500, 1000, 5000, 10000],
            "spike_pct": 25,
        },
    }


def load_persona(persona_file: Path | str | None = None) -> dict[str, Any]:
    """Load persona JSON from path or CAVALIER_PERSONA_FILE, falling back safely."""
    base = _default_persona()
    raw_path = str(persona_file or os.environ.get("CAVALIER_PERSONA_FILE", "")).strip()
    if not raw_path:
        return base
    p = Path(raw_path).expanduser()
    if not p.is_file():
        return base
    try:
        loaded = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return base
    if not isinstance(loaded, dict):
        return base

    merged = dict(base)
    for key in (
        "handle",
        "display_name",
        "github_owner",
        "hf_owner",
        "timezone",
        "repeat_targets",
        "skip_authors",
        "banned_terms",
        "receipts",
    ):
        if key in loaded and loaded[key] is not None:
            merged[key] = loaded[key]

    if isinstance(loaded.get("brand_rules"), dict):
        rules = dict(base["brand_rules"])
        rules.update(loaded["brand_rules"])
        merged["brand_rules"] = rules

    if isinstance(loaded.get("metrics_milestones"), dict):
        mm = dict(base["metrics_milestones"])
        mm.update(loaded["metrics_milestones"])
        merged["metrics_milestones"] = mm

    return merged


def public_persona_view(persona: dict[str, Any]) -> dict[str, Any]:
    """Return non-sensitive persona metadata safe for UI and authenticated status."""
    targets = persona.get("repeat_targets") or []
    safe_targets = []
    if isinstance(targets, list):
        for item in targets:
            if isinstance(item, dict) and item.get("handle"):
                safe_targets.append({
                    "handle": str(item.get("handle")),
                    "name": str(item.get("name") or item.get("handle")),
                    "topic": str(item.get("topic") or ""),
                    "cadence_days": int(item.get("cadence_days") or 4),
                    "angle_hint": str(item.get("angle_hint") or ""),
                })
            elif isinstance(item, str) and item.strip():
                safe_targets.append({
                    "handle": item.strip(),
                    "name": item.strip(),
                    "topic": "",
                    "cadence_days": 4,
                    "angle_hint": "",
                })
    return {
        "handle": str(persona.get("handle") or "@example_builder"),
        "display_name": str(persona.get("display_name") or "Example Builder"),
        "github_owner": str(persona.get("github_owner") or ""),
        "hf_owner": str(persona.get("hf_owner") or ""),
        "timezone": str(persona.get("timezone") or DEFAULT_TIMEZONE),
        "repeat_targets": safe_targets,
        "brand_rules": dict(persona.get("brand_rules") or {}),
    }


def _default_ui_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "ui"


@dataclass(slots=True)
class CavalierConfig:
    """Single source of truth for Cavalier ports, URLs, paths, and persona."""

    mfd_host: str = "127.0.0.1"
    mfd_port: int = 5845
    bridge_host: str = "127.0.0.1"
    bridge_port: int = 5843
    nod_url: str = "http://127.0.0.1:5840"
    diffuser_url: str = "http://127.0.0.1:5820"
    gateway_url: str = "http://127.0.0.1:5828"
    streamline_url: str = "http://127.0.0.1:5880"
    thaladex_bridge_url: str = "http://127.0.0.1:5842"
    laya_url: str = "http://127.0.0.1:5846"
    arena_url: str = "http://127.0.0.1:5855"
    n8n_url: str = "http://127.0.0.1:5678"

    data_dir: Path = field(default_factory=lambda: Path.cwd() / "data")
    db_path: Path = field(default_factory=lambda: Path.cwd() / "data" / "cavalier.db")
    media_dir: Path = field(default_factory=lambda: Path.cwd() / "data" / "media")
    proofs_dir: Path = field(default_factory=lambda: Path.cwd() / "data" / "proofs")
    profile_dir: Path = field(default_factory=lambda: Path.cwd() / "data" / "chrome-profile")
    static_dir: Path = field(default_factory=_default_ui_dir)
    handoff_dir: Path | None = None
    hf_export_dir: Path | None = None
    hf_cache_dir: Path | None = None
    metrics_log_path: Path | None = None
    halt_file: Path | None = None
    audit_log_path: Path = field(default_factory=lambda: Path.cwd() / "data" / "window-override-audit.jsonl")

    pin_file: Path = field(default_factory=lambda: Path.cwd() / "config" / "pin.json")
    bridge_token_file: Path = field(default_factory=lambda: Path.cwd() / "config" / "bridge.token")
    operator_token_file: Path = field(default_factory=lambda: Path.cwd() / "config" / "operator.token")
    nod_token_file: Path = field(default_factory=lambda: Path.cwd() / "config" / "nod.token")
    nod_mcp_config: Path | None = None
    gateway_token_file: Path | None = None
    diffuser_token_file: Path | None = None
    laya_token_file: Path | None = None
    arena_token_file: Path | None = None
    hf_token_file: Path | None = None
    streamline_db_path: Path | None = None
    gh_bin: str = "gh"
    chrome_bin: str = "google-chrome"
    xvfb_bin: str = "Xvfb"
    display: str = ":99"
    cdp_port: int = 9222

    timezone: str = DEFAULT_TIMEZONE
    persona_file: Path | None = None
    persona: dict[str, Any] = field(default_factory=_default_persona)

    @classmethod
    def from_env(cls) -> "CavalierConfig":
        data_dir = _env_path("CAVALIER_DATA_DIR", Path.cwd() / "data")
        db_path = _env_path("CAVALIER_DB_PATH", data_dir / "cavalier.db")
        media_dir = _env_path("CAVALIER_MEDIA_DIR", data_dir / "media")
        proofs_dir = _env_path("CAVALIER_PROOFS_DIR", data_dir / "proofs")
        profile_dir = _env_path("CAVALIER_CHROME_PROFILE_DIR", data_dir / "chrome-profile")
        static_dir = _env_path("CAVALIER_UI_DIR", _default_ui_dir())
        audit_log = _env_path("CAVALIER_OVERRIDE_AUDIT_LOG", data_dir / "window-override-audit.jsonl")

        def _opt_path(env_name: str) -> Path | None:
            v = os.environ.get(env_name, "").strip()
            return Path(v).expanduser() if v else None

        persona_path = _opt_path("CAVALIER_PERSONA_FILE")
        persona = load_persona(persona_path)
        tz = os.environ.get("CAVALIER_TIMEZONE", "").strip() or str(persona.get("timezone") or DEFAULT_TIMEZONE)

        cfg_dir = _env_path("CAVALIER_CONFIG_DIR", data_dir / "config")
        mfd_port = _env_int("CAVALIER_MFD_PORT", 5845)
        bridge_port = _env_int("CAVALIER_BRIDGE_PORT", 5843)
        bridge_host = os.environ.get("CAVALIER_BRIDGE_HOST", "127.0.0.1").strip() or "127.0.0.1"
        mfd_host = os.environ.get("CAVALIER_MFD_HOST", "127.0.0.1").strip() or "127.0.0.1"

        return cls(
            mfd_host=mfd_host,
            mfd_port=mfd_port,
            bridge_host=bridge_host,
            bridge_port=bridge_port,
            nod_url=os.environ.get("CAVALIER_NOD_URL", "http://127.0.0.1:5840").rstrip("/"),
            diffuser_url=os.environ.get("CAVALIER_DIFFUSER_URL", "http://127.0.0.1:5820").rstrip("/"),
            gateway_url=os.environ.get("CAVALIER_GATEWAY_URL", "http://127.0.0.1:5828").rstrip("/"),
            streamline_url=os.environ.get("CAVALIER_STREAMLINE_URL", "http://127.0.0.1:5880").rstrip("/"),
            thaladex_bridge_url=os.environ.get("CAVALIER_THALADEX_BRIDGE_URL", "http://127.0.0.1:5842").rstrip("/"),
            laya_url=os.environ.get("CAVALIER_LAYA_URL", "http://127.0.0.1:5846").rstrip("/"),
            arena_url=os.environ.get("CAVALIER_ARENA_URL", "http://127.0.0.1:5855").rstrip("/"),
            n8n_url=os.environ.get("CAVALIER_N8N_URL", "http://127.0.0.1:5678").rstrip("/"),
            data_dir=data_dir,
            db_path=db_path,
            media_dir=media_dir,
            proofs_dir=proofs_dir,
            profile_dir=profile_dir,
            static_dir=static_dir,
            handoff_dir=_opt_path("CAVALIER_HANDOFF_DIR"),
            hf_export_dir=_opt_path("CAVALIER_HF_EXPORT_ROOT"),
            hf_cache_dir=_opt_path("CAVALIER_HF_CACHE_ROOT"),
            metrics_log_path=_opt_path("CAVALIER_METRICS_LOG_PATH"),
            halt_file=_opt_path("CAVALIER_HALT_FILE"),
            audit_log_path=audit_log,
            pin_file=_env_path("CAVALIER_PIN_FILE", cfg_dir / "pin.json"),
            bridge_token_file=_env_path("CAVALIER_X_TOKEN_FILE", cfg_dir / "bridge.token"),
            operator_token_file=_env_path("CAVALIER_X_OPERATOR_TOKEN_FILE", cfg_dir / "operator.token"),
            nod_token_file=_env_path("CAVALIER_NOD_TOKEN_FILE", cfg_dir / "nod.token"),
            nod_mcp_config=_opt_path("CAVALIER_NOD_MCP_CONFIG"),
            gateway_token_file=_opt_path("CAVALIER_GATEWAY_TOKEN_FILE"),
            diffuser_token_file=_opt_path("CAVALIER_DIFFUSER_TOKEN_FILE"),
            laya_token_file=_opt_path("CAVALIER_LAYA_TOKEN_FILE"),
            arena_token_file=_opt_path("CAVALIER_ARENA_TOKEN_FILE"),
            hf_token_file=_opt_path("CAVALIER_HF_TOKEN_FILE"),
            streamline_db_path=_opt_path("CAVALIER_STREAMLINE_DB"),
            gh_bin=os.environ.get("CAVALIER_GH_BIN", "gh").strip() or "gh",
            chrome_bin=os.environ.get("CAVALIER_CHROME_BIN", "google-chrome").strip() or "google-chrome",
            xvfb_bin=os.environ.get("CAVALIER_XVFB_BIN", "Xvfb").strip() or "Xvfb",
            display=os.environ.get("CAVALIER_X_DISPLAY", ":99").strip() or ":99",
            cdp_port=_env_int("CAVALIER_CDP_PORT", 9222),
            timezone=tz,
            persona_file=persona_path,
            persona=persona,
        )

    @property
    def bridge_url(self) -> str:
        return f"http://{self.bridge_host}:{self.bridge_port}"

    def read_secret(self, path: Path | None) -> str:
        if path is None:
            return ""
        try:
            if not path.is_file():
                return ""
            return path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""
