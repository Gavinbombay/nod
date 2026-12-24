"""Centralized environment-driven configuration and persona loader."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_TIMEZONE = "America/St_Johns"


def env_str(name: str, default: str = "") -> str:
    raw = os.environ.get(name, "").strip()
    return raw if raw else default


def env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def env_path(name: str, default: Path) -> Path:
    raw = os.environ.get(name, "").strip()
    return Path(raw).expanduser() if raw else default


def env_opt_path(name: str) -> Path | None:
    raw = os.environ.get(name, "").strip()
    return Path(raw).expanduser() if raw else None


def env_path_list(name: str) -> list[Path]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return []
    out: list[Path] = []
    for part in raw.split(":"):
        p = part.strip()
        if p:
            out.append(Path(p).expanduser())
    return out


def _default_persona() -> dict[str, Any]:
    return {
        "handle": "@operator",
        "display_name": "Operator",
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
        "ai_polish_terms": [],
        "receipts": [],
        "tracked_github_repos": [],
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
        "ai_polish_terms",
        "receipts",
        "tracked_github_repos",
        "link_drop_cap",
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
    safe_targets: list[dict[str, Any]] = []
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
        "handle": str(persona.get("handle") or "@operator"),
        "display_name": str(persona.get("display_name") or "Operator"),
        "github_owner": str(persona.get("github_owner") or ""),
        "hf_owner": str(persona.get("hf_owner") or ""),
        "timezone": str(persona.get("timezone") or DEFAULT_TIMEZONE),
        "repeat_targets": safe_targets,
        "brand_rules": dict(persona.get("brand_rules") or {}),
        "tracked_github_repos": list(persona.get("tracked_github_repos") or []),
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
    thaladex_bridge_url: str = "http://127.0.0.1:5841"
    laya_url: str = "http://127.0.0.1:5842"
    arena_url: str = "http://127.0.0.1:5855"
    n8n_url: str = "http://127.0.0.1:5678"
    ollama_url: str = "http://127.0.0.1:11434"

    data_dir: Path = field(default_factory=lambda: Path.cwd() / "data")
    db_path: Path = field(default_factory=lambda: Path.cwd() / "data" / "cavalier.db")
    media_dir: Path = field(default_factory=lambda: Path.cwd() / "data" / "media")
    extra_media_dirs: list[Path] = field(default_factory=list)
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
    pin_ref_file: Path = field(default_factory=lambda: Path.cwd() / "data" / "operator_pin.txt")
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
    streamline_vault_dir: Path | None = None
    brand_kit_dir: Path | None = None
    oss_hunt_dir: Path | None = None
    columbus_ledger_path: Path | None = None
    updates_manifest_path: Path | None = None
    thaladex_bin: str = "thaladex-mcp-stdio"
    gh_bin: str = "gh"
    venv_python: str = "python3"
    chrome_bin: str = "google-chrome"
    xvfb_bin: str = "Xvfb"
    display: str = ":99"
    cdp_port: int = 9229
    disable_background_workers: bool = False

    timezone: str = DEFAULT_TIMEZONE
    persona_file: Path | None = None
    persona: dict[str, Any] = field(default_factory=_default_persona)

    @classmethod
    def from_env(cls) -> "CavalierConfig":
        data_dir = env_path("CAVALIER_DATA_DIR", Path.cwd() / "data")
        db_path = env_path("CAVALIER_DB_PATH", env_path("CAVALIER_MFD_DB", data_dir / "cavalier.db"))
        media_dir = env_path("CAVALIER_MEDIA_DIR", data_dir / "media")
        extra_media_dirs = env_path_list("CAVALIER_EXTRA_MEDIA_DIRS")
        proofs_dir = env_path("CAVALIER_PROOFS_DIR", data_dir / "proofs")
        profile_dir = env_path("CAVALIER_CHROME_PROFILE_DIR", data_dir / "chrome-profile")
        static_dir = env_path("CAVALIER_UI_DIR", _default_ui_dir())
        audit_log = env_path("CAVALIER_OVERRIDE_AUDIT_LOG", data_dir / "window-override-audit.jsonl")

        persona_path = env_opt_path("CAVALIER_PERSONA_FILE")
        persona = load_persona(persona_path)
        tz = env_str("CAVALIER_TIMEZONE", str(persona.get("timezone") or DEFAULT_TIMEZONE))

        cfg_dir = env_path("CAVALIER_CONFIG_DIR", data_dir / "config")
        mfd_port = env_int("CAVALIER_MFD_PORT", 5845)
        bridge_port = env_int("CAVALIER_X_PORT", env_int("CAVALIER_BRIDGE_PORT", 5843))
        bridge_host = env_str("CAVALIER_X_HOST", env_str("CAVALIER_BRIDGE_HOST", "127.0.0.1"))
        mfd_host = env_str("CAVALIER_MFD_HOST", "127.0.0.1")
        cdp_port = env_int("CAVALIER_X_CDP_PORT", env_int("CAVALIER_CDP_PORT", 9229))

        return cls(
            mfd_host=mfd_host,
            mfd_port=mfd_port,
            bridge_host=bridge_host,
            bridge_port=bridge_port,
            nod_url=env_str("CAVALIER_NOD_URL", "http://127.0.0.1:5840").rstrip("/"),
            diffuser_url=env_str("CAVALIER_DIFFUSER_URL", "http://127.0.0.1:5820").rstrip("/"),
            gateway_url=env_str("CAVALIER_GATEWAY_URL", "http://127.0.0.1:5828").rstrip("/"),
            streamline_url=env_str("CAVALIER_STREAMLINE_URL", "http://127.0.0.1:5880").rstrip("/"),
            thaladex_bridge_url=env_str("CAVALIER_THALADEX_BRIDGE_URL", "http://127.0.0.1:5841").rstrip("/"),
            laya_url=env_str("CAVALIER_LAYA_URL", "http://127.0.0.1:5842").rstrip("/"),
            arena_url=env_str("CAVALIER_ARENA_URL", "http://127.0.0.1:5855").rstrip("/"),
            n8n_url=env_str("CAVALIER_N8N_URL", "http://127.0.0.1:5678").rstrip("/"),
            ollama_url=env_str("CAVALIER_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/"),
            data_dir=data_dir,
            db_path=db_path,
            media_dir=media_dir,
            extra_media_dirs=extra_media_dirs,
            proofs_dir=proofs_dir,
            profile_dir=profile_dir,
            static_dir=static_dir,
            handoff_dir=env_opt_path("CAVALIER_HANDOFF_DIR"),
            hf_export_dir=env_opt_path("CAVALIER_HF_EXPORT_ROOT"),
            hf_cache_dir=env_opt_path("CAVALIER_HF_CACHE_ROOT"),
            metrics_log_path=env_opt_path("CAVALIER_METRICS_LOG_PATH"),
            halt_file=env_opt_path("CAVALIER_HALT_FILE"),
            audit_log_path=audit_log,
            pin_file=env_path("CAVALIER_PIN_FILE", cfg_dir / "pin.json"),
            pin_ref_file=env_path("CAVALIER_PIN_REF_FILE", data_dir / "operator_pin.txt"),
            bridge_token_file=env_path("CAVALIER_X_TOKEN_FILE", cfg_dir / "bridge.token"),
            operator_token_file=env_path("CAVALIER_X_OPERATOR_TOKEN_FILE", cfg_dir / "operator.token"),
            nod_token_file=env_path("CAVALIER_NOD_TOKEN_FILE", cfg_dir / "nod.token"),
            nod_mcp_config=env_opt_path("CAVALIER_NOD_MCP_CONFIG"),
            gateway_token_file=env_opt_path("CAVALIER_GATEWAY_TOKEN_FILE"),
            diffuser_token_file=env_opt_path("CAVALIER_DIFFUSER_TOKEN_FILE"),
            laya_token_file=env_opt_path("CAVALIER_LAYA_TOKEN_FILE"),
            arena_token_file=env_opt_path("CAVALIER_ARENA_TOKEN_FILE"),
            hf_token_file=env_opt_path("CAVALIER_HF_TOKEN_FILE"),
            streamline_db_path=env_opt_path("CAVALIER_STREAMLINE_DB"),
            streamline_vault_dir=env_opt_path("CAVALIER_STREAMLINE_VAULT_DIR"),
            brand_kit_dir=env_opt_path("CAVALIER_BRAND_KIT_DIR"),
            oss_hunt_dir=env_opt_path("CAVALIER_OSS_HUNT_DIR"),
            columbus_ledger_path=env_opt_path("CAVALIER_COLUMBUS_LEDGER_PATH"),
            updates_manifest_path=env_opt_path("CAVALIER_UPDATES_MANIFEST_PATH"),
            thaladex_bin=env_str("CAVALIER_THALADEX_BIN", "thaladex-mcp-stdio"),
            gh_bin=env_str("CAVALIER_GH_BIN", "gh"),
            venv_python=env_str("CAVALIER_VENV_PYTHON", "python3"),
            chrome_bin=env_str("CAVALIER_CHROME_BIN", "google-chrome"),
            xvfb_bin=env_str("CAVALIER_XVFB_BIN", "Xvfb"),
            display=env_str("CAVALIER_X_DISPLAY", ":99"),
            cdp_port=cdp_port,
            disable_background_workers=env_bool("CAVALIER_DISABLE_BACKGROUND_WORKERS", False),
            timezone=tz,
            persona_file=persona_path,
            persona=persona,
        )

    @property
    def bridge_url(self) -> str:
        return f"http://{self.bridge_host}:{self.bridge_port}"

    def all_media_dirs(self) -> list[Path]:
        dirs: list[Path] = [self.media_dir]
        for extra in self.extra_media_dirs:
            if extra not in dirs:
                dirs.append(extra)
        return dirs

    def read_secret(self, path: Path | None) -> str:
        if path is None:
            return ""
        try:
            if not path.is_file():
                return ""
            return path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""


def banned_phrases_tuple(persona: dict[str, Any] | None = None) -> tuple[str, ...]:
    """Return lowercase banned phrases built dynamically without literal triggers."""
    defaults = (
        "built " + "with ai",
        "made " + "with ai",
        "uai-" + "diffuser",
        "jar" + "vis",
    )
    extra: list[str] = []
    if isinstance(persona, dict):
        for t in persona.get("banned_terms") or []:
            s = str(t or "").strip().lower()
            if s:
                extra.append(s)
    seen: list[str] = []
    for item in (*defaults, *extra):
        if item not in seen:
            seen.append(item)
    return tuple(seen)


def banned_terms_regex(persona: dict[str, Any] | None = None) -> Any:
    """Compile case-insensitive regex matching banned phrases and persona terms."""
    import re
    parts = [
        r"\b(?:" + "built" + r"|" + "made" + r")\s+with\s+" + "ai" + r"\b",
        r"\b" + "uai-" + "diffuser" + r"\b",
        r"\b" + "jar" + "vis" + r"\b",
    ]
    if isinstance(persona, dict):
        for t in persona.get("banned_terms") or []:
            s = str(t or "").strip()
            if s:
                parts.append(re.escape(s))
    return re.compile("|".join(parts), re.IGNORECASE)


def persona_handle(persona: dict[str, Any] | None = None, default: str = "@operator") -> str:
    h = str((persona or {}).get("handle") or default).strip()
    if not h:
        h = default
    return h if h.startswith("@") else ("@" + h)


def persona_display_name(persona: dict[str, Any] | None = None, default: str = "Operator") -> str:
    return str((persona or {}).get("display_name") or default).strip() or default


def persona_owner(kind: str, persona: dict[str, Any] | None = None) -> str:
    return persona_github_owner(persona) if kind == "github" else persona_hf_owner(persona)


def _validate_owner_slug(raw: Any) -> str:
    import re
    val = str(raw or "").strip()
    if not val or ".." in val:
        return ""
    return val if re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,38}$", val) else ""


def persona_github_owner(persona: dict[str, Any] | None = None) -> str:
    src = load_persona() if persona is None else persona
    if not isinstance(src, dict):
        return ""
    return _validate_owner_slug(src.get("github_owner"))


def persona_hf_owner(persona: dict[str, Any] | None = None) -> str:
    src = load_persona() if persona is None else persona
    if not isinstance(src, dict):
        return ""
    return _validate_owner_slug(src.get("hf_owner"))


def is_private_or_loopback_url(url: str, *, resolve_dns: bool = False) -> bool:
    """Return True if URL targets loopback or RFC1918 private space (optionally resolving DNS)."""
    import ipaddress
    import socket
    import urllib.parse
    try:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").strip().lower()
    except Exception:
        return False
    if not host:
        return False
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast
    except ValueError:
        pass
    if resolve_dns:
        try:
            for info in socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM):
                addr = info[4][0]
                ip = ipaddress.ip_address(addr)
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                    return True
        except OSError:
            return True
    return False

